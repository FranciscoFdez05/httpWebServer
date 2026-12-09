"""Configuración de arranque del servidor.

Reúne en un solo objeto todo lo que antes se resolvía en variables sueltas al
importar app.py: rutas de datos, puertos, política de proxy y cookies y el
timeout de la base de datos. Se construye UNA vez por aplicación en
`ConfigServidor.desdeEntorno()` y se inyecta en `crearApp`, así que un test
puede crear una aplicación con otra configuración sin tocar el entorno global.

Lo que el administrador puede cambiar desde la web (límites de subida, cuotas,
política de contraseñas) NO vive aquí: eso lo lee `AjustesDinamicos` en cada
petición, porque un valor capturado al arrancar dejaría a cada worker de
gunicorn con una copia distinta.
"""

from __future__ import annotations

import configparser
import logging
import os
from dataclasses import dataclass

import ajustes
import tls

log = logging.getLogger("httpWebServer")

RAIZ_PROYECTO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUTA_CONFIG_INI = os.path.join(RAIZ_PROYECTO, "config.ini")

VALORES_VERDADEROS = frozenset({"1", "true", "yes", "on", "si", "sí"})
VALORES_FALSOS = frozenset({"0", "false", "no", "off"})


class LectorAjustes:
    """Lee un ajuste con la regla de siempre: manda el entorno, luego config.ini.

    config.ini son los valores de fábrica: viaja con el código y se actualiza
    con él, así que editarlo en el servidor choca con cada git pull. El entorno
    (.env, que no se versiona) manda sobre él, y es ahí donde se configura una
    instalación concreta.

    Args:
        rutaIni: Ruta del config.ini de fábrica. Si no existe se usan los
            valores por defecto de cada llamada.
    """

    def __init__(self, rutaIni: str = RUTA_CONFIG_INI) -> None:
        self._ini = configparser.ConfigParser()
        self._ini.read(rutaIni)

    def texto(self, seccion: str, clave: str, env: str, defecto: object) -> str:
        """Valor en bruto del ajuste.

        Args:
            seccion: Sección de config.ini.
            clave: Clave dentro de la sección.
            env: Variable de entorno que lo sobrescribe.
            defecto: Valor si no está ni en el entorno ni en config.ini.

        Returns:
            El valor como texto.
        """
        valor = os.environ.get(env, "").strip()
        if valor:
            return valor
        return self._ini.get(seccion, clave, fallback=str(defecto))

    def entero(self, seccion: str, clave: str, env: str, defecto: int) -> int:
        """Valor entero del ajuste; si no es numérico avisa y usa `defecto`."""
        valor = self.texto(seccion, clave, env, defecto)
        try:
            return int(str(valor).strip())
        except (TypeError, ValueError):
            log.warning("Valor no numérico para %s (%s); se usa %s", env, valor, defecto)
            return defecto

    def booleano(self, seccion: str, clave: str, env: str, defecto: bool) -> bool:
        """Valor booleano del ajuste; lo ilegible cae en `defecto`."""
        valor = self.texto(seccion, clave, env, defecto).strip().lower()
        if valor in VALORES_VERDADEROS:
            return True
        if valor in VALORES_FALSOS:
            return False
        return bool(defecto)


@dataclass(frozen=True)
class ConfigServidor:
    """Configuración fija durante la vida del proceso.

    Attributes:
        dataDir: Directorio de datos (base de datos, subidas, estado TLS).
        uploadDir: Donde se guardan los ficheros subidos.
        dbPath: Ruta de la base de datos SQLite.
        serverPort: Puerto HTTP de la aplicación.
        httpsPort: Puerto HTTPS que publica Caddy.
        behindProxy: Si hay un proxy ajeno con TLS delante.
        secureCookies: Si las cookies llevan siempre la marca Secure.
        cookiesPorEsquema: Si la política de cookies se decide por petición
            (HTTP y HTTPS conviviendo con el Caddy propio).
        dbTimeoutS: Segundos de espera ante una base de datos bloqueada.
        secretKey: Clave de sesión del entorno, o None para generarla.
    """

    dataDir: str
    uploadDir: str
    dbPath: str
    serverPort: int
    httpsPort: int
    behindProxy: bool
    secureCookies: bool
    cookiesPorEsquema: bool
    dbTimeoutS: int
    secretKey: str | None

    @classmethod
    def desdeEntorno(cls, lector: LectorAjustes | None = None) -> ConfigServidor:
        """Construye la configuración a partir del entorno y config.ini.

        Args:
            lector: Lector de ajustes; inyectable para tests.

        Returns:
            La configuración resuelta.
        """
        lector = lector or LectorAjustes()
        dataDir = os.environ.get("DATA_DIR") or os.path.join(RAIZ_PROYECTO, "data")

        # behind_proxy activa dos cosas que solo son correctas detrás de un proxy con
        # TLS: leer las cabeceras X-Forwarded-* (si no, el log y el bloqueo por intentos
        # verían siempre la IP del proxy, y el bloqueo sería inútil) y marcar las
        # cookies como Secure. Ponerlo a true sin proxy rompe el login; dejarlo a false
        # detrás de uno deja las cookies viajando sin la marca Secure.
        behindProxy = lector.booleano("security", "behind_proxy", "BEHIND_PROXY", False)
        secureCookies, cookiesPorEsquema = cls._politicaCookies(
            lector.texto("security", "secure_cookies", "SECURE_COOKIES", "auto"),
            behindProxy,
        )
        return cls(
            dataDir=dataDir,
            uploadDir=os.path.join(dataDir, "uploads"),
            dbPath=os.path.join(dataDir, "app.db"),
            serverPort=lector.entero("server", "port", "PORT", tls.PUERTO_HTTP_POR_DEFECTO),
            httpsPort=lector.entero(
                "server", "https_port", "HTTPS_PORT", tls.PUERTO_HTTPS_POR_DEFECTO
            ),
            behindProxy=behindProxy,
            secureCookies=secureCookies,
            cookiesPorEsquema=cookiesPorEsquema,
            # Segundos que una petición espera a que se libere la base de datos antes de
            # rendirse. Con subidas grandes y varios workers, 5 s (el valor por defecto de
            # sqlite3) se queda corto.
            dbTimeoutS=lector.entero("server", "db_timeout_seconds", "DB_TIMEOUT_SECONDS", 30),
            secretKey=os.environ.get("SECRET_KEY") or None,
        )

    @staticmethod
    def _politicaCookies(valor: str, behindProxy: bool) -> tuple[bool, bool]:
        """Traduce SECURE_COOKIES a (siempre Secure, decidir por esquema).

        Con el Caddy propio, HTTP y HTTPS conviven en dos puertos del mismo host, y
        la política de las cookies tiene que ser POR PETICIÓN, no una para todo:

          · Por https llevan Secure y un nombre propio (sufijo _https). Las cookies
            no distinguen puertos, y Chromium no deja que un origen en claro
            sobrescriba una cookie Secure del mismo nombre: con un nombre compartido,
            quien hubiera entrado antes por HTTPS ya no podría iniciar sesión por HTTP.
          · Por http, sin Secure (el navegador la descartaría y el login entraría en
            bucle) y con el nombre de siempre, para no cerrar las sesiones abiertas.

        BEHIND_PROXY=true significa lo contrario: un proxy ajeno con TLS para todo,
        sin puerto en claro. Ahí Secure va siempre, como antes.
        """
        valor = str(valor).strip().lower()
        if valor == "auto":
            return behindProxy, not behindProxy
        return valor in VALORES_VERDADEROS, False


class AjustesDinamicos:
    """Ajustes que el administrador cambia desde Administración → Ajustes.

    Se leen en cada llamada a través de ajustes.py (que tiene su propia caché
    con invalidación por fichero), nunca se capturan al arrancar.

    Args:
        dataDir: Directorio de datos donde ajustes.py guarda los cambios.
    """

    def __init__(self, dataDir: str) -> None:
        self.dataDir = dataDir

    def valor(self, clave: str):
        """Valor actual de cualquier ajuste definido en ajustes.DEFINICIONES."""
        return ajustes.valor(clave, self.dataDir)

    def limiteSubidaMb(self) -> int:
        """Tope por petición de subida en MB; 0 es sin límite."""
        return self.valor("max_upload_mb")

    def lanSinLimite(self) -> bool:
        """Si las peticiones desde la LAN se saltan el tope de subida."""
        return self.valor("lan_sin_limite")

    def cuotaUsuarioMb(self) -> int:
        """Cuota de disco por usuario en MB; 0 es sin cuota."""
        return self.valor("user_quota_mb")

    def discoReservadoMb(self) -> int:
        """MB que siempre deben quedar libres en el volumen."""
        return self.valor("min_free_disk_mb")

    def longitudMinimaPassword(self) -> int:
        """Longitud mínima de contraseña."""
        return self.valor("min_password_length")

    def intentosMaximosLogin(self) -> int:
        """Fallos de login permitidos por IP dentro de la ventana."""
        return self.valor("login_max_attempts")

    def ventanaLoginMinutos(self) -> int:
        """Duración de la ventana de intentos de login, en minutos."""
        return self.valor("login_window_minutes")

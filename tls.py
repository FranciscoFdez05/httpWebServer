"""HTTPS de la red local, con un Caddy propio delante que termina el TLS.

Misma arquitectura que WebsTools y PorfolioManager: cada proyecto tiene SU
Caddy, con su CA interna y su certificado, y esta aplicación lo gobierna desde
Administración → HTTPS.

**Por qué no lo hace gunicorn.** Lee el certificado al arrancar, así que
activar el HTTPS desde la interfaz obligaba a reiniciar el contenedor. Además,
generar los certificados a mano traía detrás renovarlos, reemitirlos cuando
cambia una IP y mantener una CA propia. Caddy hace las tres cosas solo: emite
con su CA interna (`tls internal`) y renueva el certificado antes de que
caduque, sin que nadie toque nada.

**Por qué no se arranca Caddy desde aquí.** Sería `docker compose up` desde
dentro del contenedor, y eso exige montarle el socket de Docker a la
aplicación: cualquier fallo de esta pasaría a ser root en el host. Caddy está
**siempre levantado** y este módulo lo *reconfigura en caliente* por su API de
admin, que vive en la red interna de Compose y no se publica al host.

**Dos puertos.** El HTTP (7080 de fábrica) sirve SIEMPRE en claro, también con
el HTTPS activo: un certificado que deja de valer no deja a nadie fuera. El
HTTPS (7443) va aparte. Los dos se pueden elegir en el panel; se guardan en
`/data/tls/estado.json` y los publican docker-up.sh y docker-update.sh, porque
Docker solo abre puertos al crear el contenedor.

**Activar son dos pasos**, y emitir y encender no pueden ser el mismo:

    1. Emitir   POST /load (claro + página de prueba en el puerto HTTPS) → caddy:2019
                Caddy emite el certificado y crea la CA; se descarga e instala
                en cada aparato, y se comprueba desde él con la página de prueba.
    2. Activar  POST /load → el puerto HTTPS sirve la aplicación.

Patrones: `ClienteCaddy` es un Adapter de la API de admin (único punto de E/S
con el proxy, sustituible en los tests), `AlmacenEstado` un Repository del
estado en disco, y `ServicioTls` recibe ambos por inyección de dependencias.
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import logging
import os
import re
import socket
import ssl
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("httpWebServer")

# Corto a propósito: Caddy está a un salto de red y estas llamadas ocurren
# dentro de una petición del navegador. Si no contesta en unos segundos no está
# lento, está roto.
TIMEOUT_ADMIN = 10
TIMEOUT_PRUEBA = 5

# Identificador fijo que Caddy da a su CA interna.
CA_INTERNA = "local"

PUERTO_HTTP_POR_DEFECTO = 7080
PUERTO_HTTPS_POR_DEFECTO = 7443
# Por debajo de 1024 el contenedor necesitaría privilegios para escuchar.
PUERTO_MIN = 1024
PUERTO_MAX = 65535

# Una lista más larga suele ser un error de pegado, no una necesidad: cada
# nombre es una entrada más en el certificado.
MAX_NOMBRES = 20

# Los dos contenedores arrancan a la vez y depends_on no espera a que Caddy
# escuche. 10 x 2 s cubre de sobra esa ventana sin retrasar nada (va en un hilo).
REINTENTOS_ARRANQUE = 10
ESPERA_REINTENTO = 2

# Caddy emite durante la carga de la configuración; el margen es para la
# primera vez, que además tiene que generar la raíz y la intermedia.
INTENTOS_CA = 8
ESPERA_CA = 1

# Restos del HTTPS anterior (gunicorn con CA propia). Ver migrarLegado().
FLAG_LEGADO = "enabled"
FLAG_LEGADO_MIGRADO = "enabled.migrado-a-caddy"

_ESTADO_POR_DEFECTO = {
    "activado": False,
    "nombres": [],
    "actualizado": None,
    "puertoHttp": None,
    "puertoHttps": None,
}


# ── Excepciones del dominio ───────────────────────────────────────────────────

class ErrorTls(Exception):
    """Fallo de una operación de HTTPS que se puede contar al administrador."""

    def __init__(self, mensaje: str):
        super().__init__(mensaje)
        self.mensaje = mensaje


class ErrorValidacion(ErrorTls):
    """Datos que el administrador puede corregir (nombres, puertos)."""


class ErrorConflicto(ErrorTls):
    """La operación no tiene sentido en el estado actual (sin Caddy, sin certificado...)."""


class ErrorCaddy(ErrorTls):
    """El proxy no acepta la configuración o no responde."""


# ── Configuración ─────────────────────────────────────────────────────────────

def puertoValido(valor) -> int | None:
    """El puerto como entero si está en rango, o None.

    Args:
        valor: lo que haya en el JSON, en el entorno o en el formulario.

    Returns:
        El puerto, o None si no es un entero entre PUERTO_MIN y PUERTO_MAX.

    Example:
        >>> puertoValido("7443"), puertoValido(80), puertoValido(True)
        (7443, None, None)
    """
    # bool es subclase de int: True no puede colarse como puerto 1.
    if isinstance(valor, bool):
        return None
    try:
        puerto = int(str(valor).strip())
    except (TypeError, ValueError):
        return None
    return puerto if PUERTO_MIN <= puerto <= PUERTO_MAX else None


@dataclass(frozen=True)
class ConfigTls:
    """Lo que el módulo necesita saber del despliegue. Se construye una vez.

    Attributes:
        dataDir: directorio de datos; el estado vive en `<dataDir>/tls`.
        adminUrl: URL de la API de admin de Caddy. Vacía = no hay Caddy
            (ejecución sin Docker) y el panel queda en modo informativo.
        upstreamHost: nombre de la app en la red de Compose, a donde reenvía Caddy.
        puertoHttp: puerto HTTP publicado ahora.
        puertoApp: puerto en el que escucha la app. En Docker es el mismo que
            el HTTP (cada uno en su contenedor); None = igual que puertoHttp.
        puertoHttps: puerto HTTPS publicado ahora.
        puertosDeEnv: qué puertos ("http", "https") vienen fijados en .env:
            esos no se pueden cambiar desde el panel.
        lanIps: IPs del servidor en la LAN, calculadas en el host.
        httpsBloqueado: HTTPS_ENABLED=false, la salida de emergencia.
    """

    dataDir: str
    adminUrl: str = ""
    upstreamHost: str = "httpwebserver"
    puertoHttp: int = PUERTO_HTTP_POR_DEFECTO
    puertoHttps: int = PUERTO_HTTPS_POR_DEFECTO
    puertoApp: int | None = None
    puertosDeEnv: frozenset = field(default_factory=frozenset)
    lanIps: tuple = ()
    httpsBloqueado: bool = False

    @classmethod
    def desdeEntorno(cls, dataDir: str, puertoHttp: int, puertoHttps: int) -> "ConfigTls":
        """Lee las variables que fijan docker-compose.yml y los scripts del host.

        Args:
            dataDir: directorio de datos de la aplicación.
            puertoHttp: puerto HTTP ya resuelto por app.py (PORT o config.ini).
            puertoHttps: puerto HTTPS ya resuelto por app.py (HTTPS_PORT o config.ini).

        Returns:
            La configuración del despliegue actual.
        """
        entorno = os.environ
        lanIps = tuple(entorno.get("HOST_LAN_IPS", "").replace(",", " ").split())
        return cls(
            dataDir=dataDir,
            adminUrl=entorno.get("CADDY_ADMIN_URL", "").strip().rstrip("/"),
            upstreamHost=entorno.get("CADDY_UPSTREAM_HOST", "").strip() or "httpwebserver",
            puertoHttp=puertoHttp,
            puertoHttps=puertoHttps,
            puertosDeEnv=frozenset(entorno.get("PUERTOS_DE_ENV", "").split()),
            lanIps=lanIps,
            httpsBloqueado=entorno.get("HTTPS_ENABLED", "").strip().lower() == "false",
        )


# ── Estado en disco (Repository) ──────────────────────────────────────────────

class AlmacenEstado:
    """Lee y escribe `<dataDir>/tls/estado.json`.

    Vive en el volumen de datos y no en config.ini ni en .env: el primero se
    monta en solo lectura y el segundo ni siquiera está dentro del contenedor.
    Lo leen también docker-up.sh y docker-update.sh para saber qué puertos
    publicar, así que el formato (una clave por línea) es parte del contrato.
    """

    def __init__(self, dataDir: str):
        self.directorio = Path(dataDir) / "tls"
        self.fichero = self.directorio / "estado.json"

    def leer(self) -> dict:
        """Estado guardado, o los valores por defecto si no hay fichero.

        Nunca lanza: un JSON corrupto no puede tumbar la aplicación. Uno
        ilegible se trata como «HTTPS desactivado», que es lo que siempre
        funciona.

        Returns:
            Diccionario con activado, nombres, actualizado, puertoHttp y puertoHttps.
        """
        try:
            datos = json.loads(self.fichero.read_text("utf-8"))
        except FileNotFoundError:
            return dict(_ESTADO_POR_DEFECTO)
        except (OSError, ValueError) as error:
            log.warning("[tls] estado.json ilegible (%s); se asume HTTPS desactivado", error)
            return dict(_ESTADO_POR_DEFECTO)
        if not isinstance(datos, dict):
            return dict(_ESTADO_POR_DEFECTO)
        return {
            "activado": bool(datos.get("activado")),
            "nombres": normalizarNombres(datos.get("nombres") or []),
            "actualizado": datos.get("actualizado"),
            # Un valor raro (editado a mano) se ignora: vale el puerto publicado.
            "puertoHttp": puertoValido(datos.get("puertoHttp")),
            "puertoHttps": puertoValido(datos.get("puertoHttps")),
        }

    def guardar(self, **cambios) -> dict:
        """Mezcla `cambios` con lo guardado y lo escribe de forma atómica.

        Args:
            **cambios: claves del estado a sustituir.

        Returns:
            El estado tal como ha quedado escrito.
        """
        estado = {
            **self.leer(),
            **cambios,
            "actualizado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self._asegurarDirectorio()
        # Temporal + rename en el mismo directorio: quien lea el fichero (otro
        # worker o los scripts del host) nunca ve un JSON a medio escribir.
        descriptor, temporal = tempfile.mkstemp(dir=self.directorio, prefix=".estado-")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as f:
                json.dump(estado, f, indent=2)
            os.replace(temporal, self.fichero)
        except OSError:
            try:
                os.remove(temporal)
            except OSError:
                pass
            raise
        return estado

    def _asegurarDirectorio(self) -> None:
        self.directorio.mkdir(parents=True, exist_ok=True)
        try:
            # 700 como el Dockerfile: ahí quedan también los restos del HTTPS
            # anterior, incluida la clave de aquella CA.
            os.chmod(self.directorio, 0o700)
        except OSError:
            pass  # en Windows no aplica


# ── Nombres ───────────────────────────────────────────────────────────────────

# Etiquetas de un nombre de host (letras, dígitos, guion; el guion bajo se
# admite porque hay nombres de LAN que lo usan), con un comodín opcional delante.
_RE_NOMBRE_HOST = re.compile(
    r"^(\*\.)?(?=.{1,253}$)[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
    r"(?:\.[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?)*$"
)


def _esNombreValido(nombre: str) -> bool:
    if not nombre:
        return False
    try:
        ipaddress.ip_address(nombre)
        return True
    except ValueError:
        return bool(_RE_NOMBRE_HOST.match(nombre))


def _esIp(nombre: str) -> bool:
    try:
        ipaddress.ip_address(nombre)
        return True
    except ValueError:
        return False


def normalizarNombres(nombres) -> list[str]:
    """Limpia la lista que llega del formulario y quita duplicados.

    Se acepta que peguen una URL entera, que es lo que el administrador tiene
    en la barra del navegador. Lo que no es un nombre o una IP válidos se
    descarta: el nombre acaba escrito tal cual en el Caddyfile, y un salto de
    línea, una llave o un «#» cambiarían lo que Caddy interpreta.

    Args:
        nombres: iterable de cadenas, o una cadena separada por espacios o comas.

    Returns:
        Nombres en minúsculas, sin esquema, ruta ni puerto, únicos y válidos.

    Example:
        >>> normalizarNombres(["https://192.168.1.50:7443/", "Servidor.LAN", "a b"])
        ['192.168.1.50', 'servidor.lan']
    """
    if isinstance(nombres, str):
        nombres = nombres.replace(",", " ").split()
    limpios = []
    for bruto in nombres or []:
        nombre = str(bruto).strip().lower()
        for prefijo in ("https://", "http://"):
            if nombre.startswith(prefijo):
                nombre = nombre[len(prefijo):]
        nombre = nombre.split("/")[0]
        if nombre.startswith("["):                       # [IPv6]:puerto
            nombre = nombre[1:].split("]")[0]
        elif nombre.count(":") == 1:                     # con un solo ":" no es IPv6
            nombre = nombre.split(":")[0]
        nombre = nombre.rstrip(".")
        if _esNombreValido(nombre) and nombre not in limpios:
            limpios.append(nombre)
    return limpios


def conLocalhost(nombres: list[str]) -> list[str]:
    """La lista del administrador más localhost y 127.0.0.1, que van SIEMPRE.

    Por localhost entran las comprobaciones del propio servidor; no añaden
    riesgo porque solo valen desde el propio host.
    """
    efectivos = list(nombres)
    for fijo in ("localhost", "127.0.0.1"):
        if fijo not in efectivos:
            efectivos.append(fijo)
    return efectivos


def _comodinCubre(patron: str, nombre: str) -> bool:
    # "*.casa.lan" cubre "nas.casa.lan" pero no "casa.lan" ni "a.b.casa.lan":
    # es la regla de los navegadores, un comodín vale para UNA etiqueta.
    if not patron.startswith("*.") or _esIp(nombre):
        return False
    resto = nombre.split(".", 1)
    return len(resto) == 2 and resto[1] == patron[2:]


def cubre(nombres: list[str], nombre: str) -> bool:
    """True si un certificado emitido para `nombres` sirve a quien entra por `nombre`.

    Args:
        nombres: nombres del certificado.
        nombre: dirección por la que se entra (con o sin puerto).

    Returns:
        True si está cubierto. Sin nombre que comprobar devuelve True: no hay
        nada que objetar.

    Example:
        >>> cubre(["*.casa.lan"], "nas.casa.lan:7443")
        True
    """
    objetivo = normalizarNombres([nombre])
    if not objetivo:
        return True
    efectivos = conLocalhost(normalizarNombres(nombres))
    return objetivo[0] in efectivos or any(_comodinCubre(p, objetivo[0]) for p in efectivos)


def hostSinPuerto(host: str) -> str:
    """Quita el puerto (y los corchetes de IPv6) de una cabecera Host.

    Example:
        >>> hostSinPuerto("[fe80::1]:7080"), hostSinPuerto("192.168.1.5:7080")
        ('fe80::1', '192.168.1.5')
    """
    host = (host or "").strip()
    if host.startswith("["):
        return host[1:].split("]")[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def nombrePorDefecto(nombres: list[str], lanIps: tuple = ()) -> str | None:
    """Nombre cuyo certificado se entrega cuando el cliente no dice cuál quiere.

    Quien entra por IP no manda SNI (el estándar lo prohíbe para IPs) y Caddy
    buscaría el certificado por la IP local de la conexión, que dentro de
    Docker es la del contenedor (172.x): cortaría el handshake. Se prefiere la
    IP de la LAN, luego la primera IP y, si no hay ninguna, el primer nombre.

    Args:
        nombres: nombres ya normalizados.
        lanIps: IPs del servidor en la LAN.

    Returns:
        El nombre elegido, o None si la lista está vacía.

    Example:
        >>> nombrePorDefecto(["nas.casa", "192.168.1.50"])
        '192.168.1.50'
    """
    if not nombres:
        return None
    for ip in lanIps:
        if ip in nombres:
            return ip
    for nombre in nombres:
        if _esIp(nombre):
            return nombre
    return next((n for n in nombres if not n.startswith("*.")), nombres[0])


def esLoopback(nombre: str) -> bool:
    """True si la dirección solo vale desde el propio servidor.

    Example:
        >>> esLoopback("localhost"), esLoopback("::1"), esLoopback("192.168.1.50")
        (True, True, False)
    """
    if nombre == "localhost":
        return True
    try:
        return ipaddress.ip_address(nombre).is_loopback
    except ValueError:
        return False


def origen(esquema: str, host: str, puerto: int) -> str:
    """Origen esquema://host:puerto, con corchetes si el host es una IPv6.

    Example:
        >>> origen("http", "fe80::1", 7080)
        'http://[fe80::1]:7080'
    """
    return f"{esquema}://[{host}]:{puerto}" if ":" in host else f"{esquema}://{host}:{puerto}"


# ── Configuración de Caddy ────────────────────────────────────────────────────

# Va dentro de un token entrecomillado del Caddyfile: ni comillas dobles ni
# llaves (Caddy las tomaría por placeholders).
PAGINA_PRUEBA = (
    "<!doctype html><html lang='es'><head><meta charset='utf-8'>"
    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<title>El certificado funciona</title></head>"
    "<body style='font-family:system-ui,sans-serif;max-width:32em;margin:12vh auto;"
    "padding:0 1.5em;line-height:1.6;color:#1a1a1a;background:#fff'>"
    "<h1 style='font-size:1.35em'>El certificado funciona en este aparato</h1>"
    "<p>Est&aacute;s viendo esta p&aacute;gina cifrada y sin ning&uacute;n aviso del "
    "navegador, as&iacute; que la autoridad de httpWebServer est&aacute; "
    "instalada y es de confianza aqu&iacute;.</p>"
    "<p>Cierra esta pesta&ntilde;a y activa el HTTPS con tranquilidad: es el mismo "
    "certificado.</p></body></html>"
)


def _bloqueGlobal(nombres: list[str] | None, porDefecto: str | None) -> str:
    """Bloque global del Caddyfile.

    - admin en :2019 dentro de la red de Compose, con orígenes limitados.
    - Con TLS: `disable_redirects` (el redirector escucharía en el 80, que no se
      publica), `skip_install_trust` (la CA se instala en los aparatos, no en el
      contenedor) y `default_sni`/`fallback_sni` para quien entra por IP.
    - Sin TLS: `auto_https off`, o Caddy intentaría gestionar certificados.
    """
    bloque = "{\n\tadmin :2019 {\n\t\torigins caddy:2019 localhost:2019 127.0.0.1:2019\n\t}\n"
    if not nombres:
        return bloque + "\tauto_https off\n}\n\n"
    bloque += "\tauto_https disable_redirects\n\tskip_install_trust\n"
    if porDefecto:
        bloque += f"\tdefault_sni {porDefecto}\n\tfallback_sni {porDefecto}\n"
    return bloque + "}\n\n"


def _proxy(upstream: str, puertoApp: int) -> str:
    # Sin `encode` y sin timeouts en el transporte, a propósito: las subidas no
    # tienen límite de tiempo (un timeout cortaría a mitad un fichero de varios
    # GB) y comprimir al vuelo quitaría el Content-Length a las descargas, con
    # lo que wget y el navegador dejarían de saber cuánto falta.
    return f"\treverse_proxy {upstream}:{puertoApp}\n"


def construirCaddyfile(
    nombres: list[str],
    puertoHttp: int,
    puertoHttps: int,
    upstream: str,
    modo: str = "claro",
    lanIps: tuple = (),
    puertoApp: int | None = None,
) -> str:
    """Configuración completa de Caddy para el modo pedido.

    Se genera Caddyfile y no el JSON nativo porque la API de admin sabe
    adaptarlo y esto se puede leer. El puerto HTTP sigue SIEMPRE en claro, con
    `http://` explícito para que el HTTPS automático no lo toque.

    Args:
        nombres: nombres del certificado, ya normalizados.
        puertoHttp: puerto en claro (Caddy escucha y la app también, en su contenedor).
        puertoHttps: puerto cifrado.
        upstream: host de la app en la red de Compose.
        modo: "claro" (solo HTTP), "prueba" (HTTPS sirve solo la página de
            prueba, para emitir el certificado y comprobarlo antes de activar)
            o "activo" (HTTPS sirve la aplicación).
        lanIps: IPs de la LAN, para elegir el nombre por defecto.
        puertoApp: puerto de la app; None = el mismo que puertoHttp.

    Returns:
        El Caddyfile como texto.

    Raises:
        ValueError: si el modo no es uno de los tres.
    """
    if modo not in ("claro", "prueba", "activo"):
        raise ValueError(f"Modo de Caddy desconocido: {modo}")
    proxy = _proxy(upstream, puertoApp or puertoHttp)
    if modo == "claro" or not nombres:
        # Sin nombres no hay certificado posible: mejor accesible en claro que
        # un proxy que rechaza todo y deja al administrador fuera.
        return _bloqueGlobal(None, None) + f":{puertoHttp} {{\n{proxy}}}\n"

    sitios = ", ".join(f"https://{nombre}:{puertoHttps}" for nombre in conLocalhost(nombres))
    claro = f"http://:{puertoHttp} {{\n{proxy}}}\n\n"
    if modo == "activo":
        cifrado = f"{sitios} {{\n\ttls internal\n{proxy}}}\n"
    else:
        # El Access-Control-Allow-Origin deja al panel leer la respuesta con
        # fetch y distinguir «este aparato no se fía» de «no llega»; lo que
        # expone es una frase fija. No hace reverse_proxy a nada.
        cifrado = (
            f"{sitios} {{\n"
            "\ttls internal\n"
            '\theader Content-Type "text/html; charset=utf-8"\n'
            '\theader Access-Control-Allow-Origin "*"\n'
            '\theader Cache-Control "no-store"\n'
            f'\trespond "{PAGINA_PRUEBA}" 200\n'
            "}\n"
        )
    return _bloqueGlobal(nombres, nombrePorDefecto(nombres, lanIps)) + claro + cifrado


# ── API de admin de Caddy (Adapter) ───────────────────────────────────────────

class ClienteCaddy:
    """Habla con la API de admin de Caddy. Único punto de E/S con el proxy."""

    def __init__(self, adminUrl: str, timeout: float = TIMEOUT_ADMIN):
        self.adminUrl = adminUrl.rstrip("/")
        self.timeout = timeout

    def _pedir(self, ruta: str, datos: bytes | None = None, tipo: str | None = None) -> bytes:
        peticion = urllib.request.Request(f"{self.adminUrl}{ruta}", data=datos)
        if tipo:
            peticion.add_header("Content-Type", tipo)
        with urllib.request.urlopen(peticion, timeout=self.timeout) as respuesta:
            return respuesta.read()

    def cargar(self, caddyfile: str) -> None:
        """Sustituye la configuración en marcha.

        Caddy valida antes de aplicar: si no es válida responde 400 y no toca la
        configuración en marcha, así que nadie se queda sin conexión.

        Raises:
            ErrorCaddy: si el proxy la rechaza o no responde.
        """
        try:
            self._pedir("/load", caddyfile.encode("utf-8"), "text/caddyfile")
        except urllib.error.HTTPError as error:
            detalle = error.read().decode("utf-8", "replace").strip()[:400]
            raise ErrorCaddy(f"Caddy rechazó la configuración ({error.code}): {detalle}") from error
        except OSError as error:
            raise ErrorCaddy(
                f"No se puede hablar con el proxy en {self.adminUrl}: {error}. "
                "Comprueba que el contenedor httpWebServer-caddy está en marcha."
            ) from error

    def raizCa(self) -> str:
        """Certificado raíz de la CA interna, en PEM.

        Se pide por la API y no leyendo el volumen de Caddy, que es de otro
        contenedor y no hace falta montar aquí.

        Raises:
            ErrorCaddy: si el proxy no responde o aún no ha generado la CA.
        """
        try:
            datos = json.loads(self._pedir(f"/pki/ca/{CA_INTERNA}"))
        except urllib.error.HTTPError as error:
            raise ErrorCaddy(
                f"El proxy no ha devuelto la CA ({error.code}): se genera al emitir el primer certificado."
            ) from error
        except (OSError, ValueError) as error:
            raise ErrorCaddy(f"No se puede hablar con el proxy en {self.adminUrl}: {error}") from error
        raiz = datos.get("root_certificate", "") if isinstance(datos, dict) else ""
        if not raiz.strip():
            raise ErrorCaddy("El proxy responde pero aún no ha generado su CA: emite el certificado primero.")
        return raiz

    def configuracion(self) -> bytes:
        """La configuración cargada, en el JSON nativo de Caddy.

        Raises:
            ErrorCaddy: si el proxy no responde.
        """
        try:
            return self._pedir("/config/")
        except OSError as error:
            raise ErrorCaddy(f"No se puede hablar con el proxy en {self.adminUrl}: {error}") from error

    def disponible(self) -> bool:
        """True si la API de admin contesta."""
        try:
            self.configuracion()
            return True
        except ErrorCaddy:
            return False


# ── Comprobaciones TLS de bajo nivel ──────────────────────────────────────────

def huellaSha256(pem: str) -> str:
    """Huella SHA-256 de un certificado PEM, en el formato que enseñan los sistemas.

    Sirve para comprobar en el móvil que el certificado instalado es este y no
    otro: iOS, Android y Windows la muestran igual, en pares hexadecimales.
    """
    der = ssl.PEM_cert_to_DER_cert(pem)
    return hashlib.sha256(der).hexdigest().upper()


def huellaEnPares(huella: str) -> str:
    """Huella en pares separados por «:», como la enseñan Android, iOS y Windows.

    Example:
        >>> huellaEnPares("0A1B2C")
        '0A:1B:2C'
    """
    return ":".join(huella[i:i + 2] for i in range(0, len(huella), 2))


def _resumenCertificado(cert: dict) -> dict:
    """Qué cubre y hasta cuándo, de un certificado ya validado (formato de getpeercert)."""
    nombres = [v for clave, v in cert.get("subjectAltName", ()) if clave in ("DNS", "IP Address")]
    caduca, horas = None, None
    bruto = cert.get("notAfter")
    if bruto:
        try:
            fin = ssl.cert_time_to_seconds(bruto)
        except ValueError:
            fin = None
        if fin is not None:
            caduca = datetime.fromtimestamp(fin, timezone.utc).isoformat(timespec="minutes")
            # En horas y no en días: los certificados de la CA interna de Caddy
            # duran 12 h y se renuevan solos. En días saldría siempre «0» y
            # parecería que está a punto de caducar.
            horas = int((fin - time.time()) // 3600)
    return {"cubre": nombres, "caduca": caduca, "horas": horas}


def probarNombre(host: str, puerto: int, raizPem: str, nombre: str,
                 timeout: float = TIMEOUT_PRUEBA) -> dict:
    """Handshake real contra el proxy pidiendo `nombre`, como lo haría el navegador.

    Se conecta al proxy por su nombre en la red de Compose: los nombres del
    certificado valen desde fuera y dentro del contenedor no tienen por qué
    resolver. Se valida contra `raizPem`, la misma CA que se descarga.

    Args:
        host: dónde escucha Caddy, visto desde la app.
        puerto: puerto HTTPS.
        raizPem: CA raíz en PEM.
        nombre: nombre que se presenta (SNI y comprobación del certificado).
        timeout: segundos como mucho para conectar y negociar.

    Returns:
        nombre, ok, error, cubre, caduca y horas.
    """
    salida = {"nombre": nombre, "ok": False, "error": None, "cubre": [], "caduca": None, "horas": None}
    try:
        contexto = ssl.create_default_context(cadata=raizPem)
    except ssl.SSLError as error:
        salida["error"] = f"La CA del proxy no es un certificado legible: {error}"
        return salida
    try:
        with socket.create_connection((host, puerto), timeout=timeout) as bruto:
            with contexto.wrap_socket(bruto, server_hostname=nombre) as seguro:
                salida.update(_resumenCertificado(seguro.getpeercert() or {}))
                salida["ok"] = True
    except ssl.SSLCertVerificationError as error:
        salida["error"] = f"El certificado no vale para este nombre: {error.verify_message or error.reason}"
    except ssl.SSLError as error:
        salida["error"] = f"El proxy no ha levantado el TLS: {error.reason or error}"
    except OSError as error:
        salida["error"] = f"No se puede conectar con el proxy: {error}"
    return salida


def probarAplicacionPorHttps(host: str, puerto: int, raizPem: str,
                             timeout: float = TIMEOUT_PRUEBA) -> dict:
    """Pide /api/health por el puerto HTTPS y comprueba que contesta ESTA aplicación.

    Se presenta como localhost, que va siempre en el certificado.

    Returns:
        escucha, llegaALaApp, version y error.
    """
    salida = {"escucha": False, "llegaALaApp": False, "version": None, "error": None}
    try:
        contexto = ssl.create_default_context(cadata=raizPem)
        bruto = socket.create_connection((host, puerto), timeout=timeout)
    except (OSError, ssl.SSLError) as error:
        salida["error"] = str(error) or error.__class__.__name__
        return salida

    salida["escucha"] = True
    conexion = http.client.HTTPConnection("localhost", puerto, timeout=timeout)
    try:
        conexion.sock = contexto.wrap_socket(bruto, server_hostname="localhost")
        conexion.request("GET", "/api/health", headers={"Host": f"localhost:{puerto}"})
        cuerpo = conexion.getresponse().read(4096)
        try:
            datos = json.loads(cuerpo)
        except ValueError:
            datos = None
        # "version" solo la manda /api/health de esta app: un 200 de la página
        # de prueba (o de cualquier otra cosa) no cuenta.
        if isinstance(datos, dict) and "version" in datos:
            salida["llegaALaApp"] = True
            salida["version"] = datos["version"]
    except ssl.SSLError as error:
        salida["error"] = f"Escucha, pero el TLS no levanta: {error.reason or error}"
    except (OSError, http.client.HTTPException) as error:
        salida["error"] = f"Escucha, pero no responde como la aplicación: {error.__class__.__name__}"
    finally:
        conexion.close()
        bruto.close()
    return salida


# ── Servicio ──────────────────────────────────────────────────────────────────

class ServicioTls:
    """Operaciones del panel de HTTPS. Sin Flask: lo que llega son datos planos.

    Args:
        config: despliegue actual.
        cliente: adaptador de la API de Caddy; por defecto uno real con config.adminUrl.
        almacen: repositorio del estado; por defecto el de config.dataDir.
    """

    def __init__(self, config: ConfigTls, cliente: ClienteCaddy | None = None,
                 almacen: AlmacenEstado | None = None):
        self.config = config
        self.cliente = cliente or ClienteCaddy(config.adminUrl)
        self.almacen = almacen or AlmacenEstado(config.dataDir)

    # ── Consultas ────────────────────────────────────────────────────────────

    def gestionado(self) -> bool:
        """True si hay un Caddy delante al que reconfigurar (despliegue con Docker)."""
        return bool(self.config.adminUrl)

    def httpsActivo(self) -> bool:
        """True si el HTTPS está encendido, tiene nombres y no está bloqueado por .env."""
        if self.config.httpsBloqueado:
            return False
        estado = self.almacen.leer()
        return estado["activado"] and bool(estado["nombres"])

    def puertoHttpPedido(self) -> int:
        """Puerto HTTP que se publicará en el próximo arranque."""
        if "http" in self.config.puertosDeEnv:
            return self.config.puertoHttp
        return self.almacen.leer()["puertoHttp"] or self.config.puertoHttp

    def puertoHttpsPedido(self) -> int:
        """Puerto HTTPS que se publicará en el próximo arranque."""
        if "https" in self.config.puertosDeEnv:
            return self.config.puertoHttps
        return self.almacen.leer()["puertoHttps"] or self.config.puertoHttps

    def puertosPendientes(self) -> bool:
        """True si hay un puerto elegido que Docker todavía no publica."""
        return (self.puertoHttpPedido() != self.config.puertoHttp
                or self.puertoHttpsPedido() != self.config.puertoHttps)

    def nombresSugeridos(self, hostActual: str) -> list[str]:
        """Direcciones con las que el panel emite el certificado.

        La dirección por la que ha llegado el administrador (por definición
        funciona), las IPs de la LAN, que son las que se olvidan y las que
        hacen falta para entrar desde el móvil, y las que ya estaban guardadas,
        para que reemitir no deje fuera un nombre que ya se usaba.

        Si se pasan de MAX_NOMBRES se recortan por el final: lo guardado es lo
        único que puede haberse quedado viejo.
        """
        guardados = self.almacen.leer()["nombres"]
        return normalizarNombres([hostActual, *self.config.lanIps, *guardados])[:MAX_NOMBRES]

    def raizCa(self) -> str:
        """La CA para descargar.

        Raises:
            ErrorConflicto: sin Caddy.
            ErrorCaddy: el proxy no responde o aún no hay CA.
        """
        self._exigirCaddy()
        return self.cliente.raizCa()

    def estadoPublico(self, hostActual: str) -> dict:
        """Todo lo que necesita el panel para pintarse.

        Args:
            hostActual: dirección por la que ha llegado la petición, sin puerto.
        """
        estado = self.almacen.leer()
        proxy = self.gestionado() and self.cliente.disponible()
        raiz = None
        if proxy:
            try:
                raiz = self.cliente.raizCa()
            except ErrorCaddy:
                raiz = None
        return {
            "gestionado": self.gestionado(),
            "proxyDisponible": proxy,
            "activado": self.httpsActivo(),
            "bloqueadoPorEnv": self.config.httpsBloqueado,
            "nombres": estado["nombres"],
            "hayCertificado": bool(estado["nombres"]) and raiz is not None,
            "actualizado": estado["actualizado"],
            "caDisponible": raiz is not None,
            "huellaCa": huellaSha256(raiz) if raiz else None,
            "hostActual": hostActual,
            "cubreHostActual": cubre(estado["nombres"], hostActual) if estado["nombres"] else None,
            "nombresSugeridos": estado["nombres"] or self.nombresSugeridos(hostActual),
            "puertoHttp": self.config.puertoHttp,
            "puertoHttps": self.config.puertoHttps,
            "puertoHttpPedido": self.puertoHttpPedido(),
            "puertoHttpsPedido": self.puertoHttpsPedido(),
            "puertosPendientes": self.puertosPendientes(),
            "puertosDeEnv": sorted(self.config.puertosDeEnv),
        }

    def _hostParaAparatos(self, hostActual: str) -> str | None:
        """Host que sirve a otro aparato de la LAN para llegar al servidor.

        Quien abre el panel desde el propio servidor entra por localhost, que
        en el móvil apuntaría al móvil: se cambia por la IP de la LAN.
        """
        validos = normalizarNombres([hostActual])
        host = validos[0] if validos else None
        if (host is None or esLoopback(host)) and self.config.lanIps:
            return self.config.lanIps[0]
        return host

    def urlCaParaAparatos(self, hostActual: str) -> str | None:
        """URL de descarga de la CA para abrirla desde otro aparato (el QR).

        Va siempre por el puerto HTTP: el aparato todavía no confía en la CA,
        y por HTTPS el navegador cortaría la descarga con un aviso. Lo que
        protege frente a una CA cambiada por el camino es comparar la huella.

        Args:
            hostActual: dirección por la que ha llegado la petición, sin puerto.

        Returns:
            La URL, o None si no hay una dirección válida que poner.
        """
        host = self._hostParaAparatos(hostActual)
        return origen("http", host, self.config.puertoHttp) + "/ca.crt" if host else None

    def origenHttps(self, hostActual: str, otroAparato: bool = False) -> str | None:
        """Origen HTTPS al que mandar al usuario, solo con el HTTPS activo.

        Se mantiene la dirección por la que ha entrado si el certificado la
        cubre (es la que conoce); si no, la que Caddy sirve por defecto.

        Args:
            hostActual: dirección por la que ha llegado la petición, sin puerto.
            otroAparato: True si la dirección es para otro aparato (el QR):
                entonces nunca se devuelve localhost.

        Returns:
            El origen https://host:puerto, o None con el HTTPS apagado.
        """
        if not self.httpsActivo():
            return None
        nombres = self.almacen.leer()["nombres"]
        host = self._hostParaAparatos(hostActual) if otroAparato else (
            normalizarNombres([hostActual]) or [None])[0]
        if host is None or not cubre(nombres, host) or host.startswith("*."):
            host = nombrePorDefecto(nombres, self.config.lanIps)
        return origen("https", host, self.config.puertoHttps) if host else None

    # ── Operaciones ──────────────────────────────────────────────────────────

    def _exigirCaddy(self) -> None:
        if not self.gestionado():
            raise ErrorConflicto(
                "El HTTPS solo se gestiona desde aquí en el despliegue con Docker, que trae "
                "su propio contenedor de Caddy. Sin Docker, pon delante tu propio proxy con "
                "TLS y BEHIND_PROXY=true."
            )

    def _aplicar(self, modo: str, nombres: list[str]) -> None:
        self.cliente.cargar(construirCaddyfile(
            nombres, self.config.puertoHttp, self.config.puertoHttps,
            self.config.upstreamHost, modo, self.config.lanIps, self.config.puertoApp,
        ))

    def _esperarCa(self) -> str:
        ultimo = None
        for intento in range(INTENTOS_CA):
            try:
                return self.cliente.raizCa()
            except ErrorCaddy as error:
                ultimo = error
                if intento < INTENTOS_CA - 1:
                    time.sleep(ESPERA_CA)
        raise ErrorCaddy(f"El proxy aceptó la configuración pero no llegó a emitir el certificado. {ultimo}")

    @staticmethod
    def validarNombres(nombres) -> list[str]:
        """Normaliza la lista y comprueba que se puede emitir con ella.

        Raises:
            ErrorValidacion: lista vacía o demasiado larga.
        """
        limpios = normalizarNombres(nombres)
        if not limpios:
            raise ErrorValidacion(
                "Hace falta al menos un nombre o dirección IP válidos: el certificado solo "
                "vale para los nombres que se declaren."
            )
        if len(limpios) > MAX_NOMBRES:
            raise ErrorValidacion(f"Demasiados nombres (máximo {MAX_NOMBRES}).")
        return limpios

    def emitirCertificado(self, nombres, hostActual: str) -> list[str]:
        """Emite (o reemite) el certificado para `nombres`.

        Con el HTTPS apagado, el puerto HTTPS pasa a servir solo la página de
        prueba: desde este momento la CA existe y se puede instalar y comprobar
        en cada aparato con calma. Con el HTTPS ya activo, se reemite en
        caliente con la MISMA CA (los aparatos no hay que tocarlos); es lo que
        se usa al cambiar la IP del servidor.

        Args:
            nombres: lista tal como llega del formulario.
            hostActual: dirección por la que ha llegado la petición.

        Returns:
            Los nombres normalizados con los que se ha emitido.

        Raises:
            ErrorConflicto: sin Caddy o con el HTTPS bloqueado por .env.
            ErrorValidacion: nombres no válidos, o con el HTTPS activo una lista
                que deja fuera la dirección por la que se está entrando.
            ErrorCaddy: el proxy no acepta la configuración o no llega a emitir.
        """
        self._exigirCaddy()
        self._exigirNoBloqueado()
        limpios = self.validarNombres(nombres)
        activo = self.httpsActivo()
        if activo and not cubre(limpios, hostActual):
            raise ErrorValidacion(
                f"Con el HTTPS activo la lista tiene que incluir {hostActual}, que es por "
                "donde estás entrando: si no, el certificado dejaría de valer para ti."
            )
        self._aplicar("activo" if activo else "prueba", limpios)
        self._esperarCa()
        # Se guardan los nombres aunque no se encienda nada: el panel los
        # recuerda si se recarga la página entre instalar la CA (que lleva a
        # los ajustes del móvil y de vuelta) y pulsar Activar.
        self.almacen.guardar(activado=activo, nombres=limpios)
        log.info("[tls] Certificado emitido para %s (HTTPS %s)",
                 ", ".join(limpios), "activo" if activo else "aún sin activar")
        return limpios

    def activar(self, hostActual: str) -> dict:
        """Enciende el HTTPS con los nombres ya emitidos.

        Se rechaza si el certificado no cubre la dirección por la que se está
        entrando: al saltar a https:// por esa misma dirección el navegador
        cortaría.

        Raises:
            ErrorConflicto: sin Caddy, bloqueado por .env o sin certificado emitido.
            ErrorValidacion: el certificado no cubre la dirección actual.
            ErrorCaddy: el proxy no acepta la configuración.
        """
        self._exigirCaddy()
        self._exigirNoBloqueado()
        nombres = self.almacen.leer()["nombres"]
        if not nombres:
            raise ErrorConflicto("Antes de activar hay que emitir el certificado.")
        if not cubre(nombres, hostActual):
            raise ErrorValidacion(
                f"Estás entrando por {hostActual} y el certificado no cubre esa dirección. "
                f"Añade {hostActual} a la lista y vuelve a emitir el certificado."
            )
        self._aplicar("activo", nombres)
        log.info("[tls] HTTPS activado en el %d para %s", self.config.puertoHttps, ", ".join(nombres))
        return self.almacen.guardar(activado=True)

    def desactivar(self) -> dict:
        """Apaga el HTTPS. El puerto HTTP sigue igual, y la CA se conserva en Caddy.

        Raises:
            ErrorConflicto: sin Caddy.
            ErrorCaddy: el proxy no acepta la configuración.
        """
        self._exigirCaddy()
        self._aplicar("claro", [])
        log.info("[tls] HTTPS desactivado desde el panel")
        return self.almacen.guardar(activado=False)

    def levantarComprobacion(self) -> int:
        """Deja en pie el puerto HTTPS para abrirlo desde el aparato.

        La página de prueba no sobrevive a un reinicio (al arrancar se reaplica
        el estado, y con el HTTPS apagado no hay TLS): sin esto «Comprobar en
        este aparato» daría conexión rechazada y parecería un problema del
        certificado.

        Returns:
            El puerto HTTPS publicado.

        Raises:
            ErrorConflicto: sin Caddy o sin certificado emitido.
            ErrorCaddy: el proxy no acepta la configuración.
        """
        self._exigirCaddy()
        if self.httpsActivo():
            return self.config.puertoHttps
        nombres = self.almacen.leer()["nombres"]
        if not nombres:
            raise ErrorConflicto("Todavía no hay ningún certificado que comprobar: emítelo primero.")
        if not self._paginaDePruebaCargada():
            self._aplicar("prueba", nombres)
        return self.config.puertoHttps

    def _paginaDePruebaCargada(self) -> bool:
        try:
            cargada = self.cliente.configuracion()
        except ErrorCaddy:
            return False
        return f":{self.config.puertoHttps}".encode() in cargada

    def elegirPuertos(self, puertoHttp, puertoHttps) -> dict:
        """Valida y guarda los puertos. Se publican al recrear los contenedores.

        Un puerto fijado en .env no se toca: el valor que llega del formulario
        para él se ignora.

        Raises:
            ErrorValidacion: fuera de rango o iguales.
            ErrorConflicto: cambiar el HTTPS con el HTTPS activo (los aparatos
                ya apuntan ahí).
        """
        http = self.puertoHttpPedido() if "http" in self.config.puertosDeEnv else puertoValido(puertoHttp)
        https = self.puertoHttpsPedido() if "https" in self.config.puertosDeEnv else puertoValido(puertoHttps)
        if http is None or https is None:
            raise ErrorValidacion(f"Los puertos tienen que ser números entre {PUERTO_MIN} y {PUERTO_MAX}.")
        if http == https:
            raise ErrorValidacion("El puerto HTTP y el HTTPS tienen que ser distintos.")
        if self.httpsActivo() and https != self.puertoHttpsPedido():
            raise ErrorConflicto(
                "Con el HTTPS activo su puerto no se cambia: los aparatos ya apuntan a él. "
                "Desactívalo antes."
            )
        estado = self.almacen.guardar(puertoHttp=http, puertoHttps=https)
        log.info("[tls] Puertos elegidos: HTTP %d, HTTPS %d (publicados ahora: %d y %d)",
                 http, https, self.config.puertoHttp, self.config.puertoHttps)
        return estado

    def _exigirNoBloqueado(self) -> None:
        if self.config.httpsBloqueado:
            raise ErrorConflicto(
                "HTTPS_ENABLED=false en .env fuerza el servidor a HTTP. Quítalo y vuelve "
                "a levantar con ./docker-up.sh para poder gestionar el HTTPS."
            )

    # ── Diagnóstico ──────────────────────────────────────────────────────────

    def diagnosticar(self, hostActual: str) -> dict:
        """Batería de comprobaciones del HTTPS, de la más básica a la más completa.

        Cada paso depende del anterior, y el primero que falla dice qué
        arreglar; los siguientes se marcan como omitidos en vez de acumular
        errores que son consecuencia del primero. Nunca lanza.

        Args:
            hostActual: dirección por la que ha llegado la petición.

        Returns:
            `pasos` (lista de {titulo, estado: ok/aviso/error/omitido, detalle}),
            `nombres` (resultado del handshake nombre a nombre) y `ok` (sin errores).
        """
        pasos: list[dict] = []
        resultadoNombres: list[dict] = []

        def anotar(titulo: str, estado: str, detalle: str = "") -> None:
            pasos.append({"titulo": titulo, "estado": estado, "detalle": detalle})

        def omitirResto(*titulos: str) -> None:
            for titulo in titulos:
                anotar(titulo, "omitido", "Depende de un paso anterior que ha fallado.")

        titulos = (
            "Proxy Caddy", "Certificado emitido", "CA interna",
            "Certificado por nombre", "Puerto HTTPS lleva a la aplicación",
        )
        estado = self.almacen.leer()

        if not self.gestionado():
            anotar(titulos[0], "error", "Sin Caddy delante (ejecución sin Docker): no hay HTTPS que comprobar.")
            omitirResto(*titulos[1:])
            return {"pasos": pasos, "nombres": [], "ok": False}
        if not self.cliente.disponible():
            anotar(titulos[0], "error",
                   f"La API de admin no contesta en {self.config.adminUrl}. Mira «docker compose ps» "
                   "y «docker compose logs caddy».")
            omitirResto(*titulos[1:])
            return {"pasos": pasos, "nombres": [], "ok": False}
        anotar(titulos[0], "ok", f"La API de admin contesta en {self.config.adminUrl}.")

        if not estado["nombres"]:
            anotar(titulos[1], "error", "Todavía no se ha emitido ningún certificado.")
            omitirResto(*titulos[2:])
            return {"pasos": pasos, "nombres": [], "ok": False}
        anotar(titulos[1], "ok", "Para " + ", ".join(estado["nombres"]) + " (más localhost).")

        try:
            # Sin el HTTPS activo, la página de prueba tiene que estar cargada
            # para que haya algo que contestar en el puerto HTTPS.
            if not self.httpsActivo() and not self._paginaDePruebaCargada():
                self._aplicar("prueba", estado["nombres"])
            raiz = self._esperarCa()
        except ErrorCaddy as error:
            anotar(titulos[2], "error", error.mensaje)
            omitirResto(*titulos[3:])
            return {"pasos": pasos, "nombres": [], "ok": False}
        anotar(titulos[2], "ok", f"Huella SHA-256 {huellaSha256(raiz)}")

        host = urllib.parse.urlsplit(self.config.adminUrl).hostname or "caddy"
        puerto = self.config.puertoHttps
        resultadoNombres = [probarNombre(host, puerto, raiz, n) for n in conLocalhost(estado["nombres"])]
        fallidos = [r["nombre"] for r in resultadoNombres if not r["ok"]]
        if fallidos:
            anotar(titulos[3], "error", "No validan contra la CA: " + ", ".join(fallidos))
        else:
            anotar(titulos[3], "ok",
                   f"Los {len(resultadoNombres)} nombres validan contra la CA en el puerto {puerto}. "
                   "Caddy renueva el certificado solo antes de que caduque.")

        if self.httpsActivo():
            app = probarAplicacionPorHttps(host, puerto, raiz)
            if app["llegaALaApp"]:
                anotar(titulos[4], "ok", f"/api/health responde por HTTPS (versión {app['version']}).")
            else:
                anotar(titulos[4], "error", app["error"] or "Responde algo que no es esta aplicación.")
        else:
            anotar(titulos[4], "omitido",
                   "El HTTPS aún no está activo: el puerto sirve la página de prueba.")

        if not cubre(estado["nombres"], hostActual):
            anotar("Dirección actual", "aviso",
                   f"Estás entrando por {hostActual} y el certificado no la cubre: el navegador "
                   "avisará por esa dirección aunque la CA esté instalada.")
        if self.puertosPendientes():
            anotar("Puertos", "aviso",
                   f"Hay puertos elegidos ({self.puertoHttpPedido()}/{self.puertoHttpsPedido()}) que "
                   "Docker aún no publica: ejecuta ./docker-up.sh en el servidor.")

        ok = all(p["estado"] != "error" for p in pasos)
        return {"pasos": pasos, "nombres": resultadoNombres, "ok": ok}

    # ── Arranque ─────────────────────────────────────────────────────────────

    def migrarLegado(self) -> bool:
        """Retira el interruptor del HTTPS anterior (gunicorn con CA propia).

        Con Caddy delante, gunicorn sirve siempre en claro. Si la bandera vieja
        se quedase, una vuelta atrás a una imagen anterior arrancaría gunicorn
        con TLS detrás de un Caddy que le habla en claro, y no contestaría a
        nadie. Se renombra en vez de borrarse, y los certificados viejos no se
        tocan: son datos del administrador.

        Returns:
            True si había algo que migrar.
        """
        directorio = Path(self.config.dataDir) / "tls"
        bandera = directorio / FLAG_LEGADO
        if not bandera.exists():
            return False
        try:
            os.replace(bandera, directorio / FLAG_LEGADO_MIGRADO)
        except OSError as error:
            log.warning("[tls] No se pudo retirar la bandera del HTTPS anterior: %s", error)
            return False
        log.warning(
            "[tls] El HTTPS anterior (certificado propio servido por gunicorn) ya no se usa. "
            "Ahora lo gestiona Caddy: entra en Administración → HTTPS, emite el certificado "
            "e instala la CA nueva en tus aparatos."
        )
        return True

    def converger(self) -> bool:
        """Reaplica en Caddy el estado guardado. No lanza.

        Caddy arranca con el Caddyfile mínimo y recupera con --resume la última
        configuración, pero las dos se pueden separar (volumen de configuración
        borrado, puerto cambiado: lo recuperado apuntaría al viejo). La app
        tiene que poder levantar aunque el proxy esté caído, o no habría
        interfaz desde la que arreglarlo.

        Returns:
            True si la configuración quedó aplicada.
        """
        if not self.gestionado():
            return False
        self.migrarLegado()
        estado = self.almacen.leer()
        modo = "activo" if self.httpsActivo() else "claro"
        ultimo = None
        for intento in range(REINTENTOS_ARRANQUE):
            try:
                self._aplicar(modo, estado["nombres"])
                break
            except ErrorCaddy as error:
                ultimo = error
                if intento < REINTENTOS_ARRANQUE - 1:
                    time.sleep(ESPERA_REINTENTO)
        else:
            log.warning("[tls] No se ha podido aplicar la configuración del proxy: %s", ultimo)
            return False

        if modo == "activo":
            log.info("[tls] HTTPS activo en el %d para %s; el %d sigue en claro",
                     self.config.puertoHttps, ", ".join(estado["nombres"]), self.config.puertoHttp)
        elif self.config.httpsBloqueado:
            log.warning("[tls] HTTPS_ENABLED=false: el proxy sirve solo en claro en el %d", self.config.puertoHttp)
        else:
            log.info("[tls] HTTPS desactivado: el proxy sirve en claro en el %d", self.config.puertoHttp)
        if self.puertosPendientes():
            log.warning("[tls] Hay puertos elegidos en el panel que Docker aún no publica: "
                        "ejecuta ./docker-up.sh")
        return True

    def convergerEnSegundoPlano(self) -> threading.Thread | None:
        """Lanza converger() en un hilo para no retrasar el arranque.

        Returns:
            El hilo lanzado, o None si no hay Caddy con el que converger.
        """
        if not self.gestionado():
            return None
        hilo = threading.Thread(target=self.converger, name="tls-converger", daemon=True)
        hilo.start()
        return hilo

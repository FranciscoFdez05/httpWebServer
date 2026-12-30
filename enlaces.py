"""Enlaces temporales de archivos y carpetas, para pasarlos por QR a otro aparato.

Lógica sin Flask: app.py comprueba quién puede crear un enlace, lee el
formulario y pinta las páginas; aquí se decide qué es un enlace válido y se
guarda. Los tests lo prueban sin levantar la aplicación.

Seguridad:
    · El token son 32 bytes de `secrets` (256 bits): adivinarlo no es viable,
      así que no hace falta frenar intentos en /s/.
    · En la base de datos solo se guarda su SHA-256. Una copia de app.db (una
      copia de seguridad, el volumen montado en otra máquina) no sirve para
      descargar nada. Un hash sin sal basta porque el token ya es aleatorio y
      largo: no hay diccionario contra el que probar.
    · El token en claro solo existe en la respuesta que crea el enlace. Por eso
      el QR se genera en ese momento y no se puede volver a enseñar después.

Un enlace puede llevar contraseña y un máximo de usos. Los de carpeta son de dos
tipos: descargar su contenido, o dejar archivos en ella sin ver lo que hay.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from werkzeug.security import check_password_hash, generate_password_hash

import tls

PREFIJO_RUTA = "/s/"
BYTES_TOKEN = 32

# Lista cerrada a propósito: un plazo libre acaba siendo «un año», que es lo
# mismo que hacer el archivo público sin que aparezca como tal en la lista.
CADUCIDADES = {
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
}
ETIQUETAS_CADUCIDAD = {
    "15m": "15 minutos",
    "1h": "1 hora",
    "24h": "24 horas",
    "7d": "7 días",
}
CADUCIDAD_POR_DEFECTO = "1h"

LONGITUD_MINIMA_CLAVE = 6
LONGITUD_MAXIMA_CLAVE = 200
USOS_MAXIMOS = 10_000

TIPO_DESCARGA = "descarga"
TIPO_SUBIDA = "subida"
TIPOS_CARPETA = frozenset({TIPO_DESCARGA, TIPO_SUBIDA})

ESQUEMA = """
    -- created_by sin CASCADE: que se borre la cuenta de quien lo creó no
    -- revoca el enlace (el archivo sigue existiendo y sigue siendo de su
    -- dueño). Si se borra el archivo, sus enlaces se van con él.
    CREATE TABLE IF NOT EXISTS share_links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_id INTEGER NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        created_by INTEGER,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        password_hash TEXT,
        max_uses INTEGER,
        uses INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE,
        FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
    );
    CREATE INDEX IF NOT EXISTS idx_share_links_file ON share_links (file_id, expires_at);
    CREATE INDEX IF NOT EXISTS idx_share_links_expires ON share_links (expires_at);
"""

ESQUEMA_CARPETAS = """
    -- Aquí created_by sí es CASCADE: un enlace de carpeta solo enseña lo que su
    -- creador puede gestionar, y sin creador no hay contra qué comprobarlo.
    CREATE TABLE IF NOT EXISTS folder_links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        folder_id INTEGER NOT NULL,
        kind TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        created_by INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        password_hash TEXT,
        max_uses INTEGER,
        uses INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (folder_id) REFERENCES folders(id) ON DELETE CASCADE,
        FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_folder_links_folder ON folder_links (folder_id, expires_at);
"""

# token_urlsafe usa el alfabeto base64url; cualquier otra cosa en la ruta no
# puede ser un token y se descarta sin ir a la base de datos.
_PATRON_RUTA_CON_TOKEN = re.compile(r"^(/[sc]/)[A-Za-z0-9_-]+")


class CaducidadNoValida(ValueError):
    """La caducidad pedida no está en CADUCIDADES."""


class OpcionNoValida(ValueError):
    """Contraseña o máximo de usos que no se acepta; el mensaje es para mostrar."""


@dataclass(frozen=True)
class Opciones:
    """Restricciones opcionales de un enlace.

    Attributes:
        claveHash: Hash de la contraseña, o None si no lleva.
        maximo: Usos permitidos, o None si no hay tope.
    """

    claveHash: str | None = None
    maximo: int | None = None


def leerOpciones(clave: str, maximo: str) -> Opciones:
    """Interpreta los campos del formulario; vacíos significan sin restricción.

    Raises:
        OpcionNoValida: Si alguno no vale.
    """
    if clave and not LONGITUD_MINIMA_CLAVE <= len(clave) <= LONGITUD_MAXIMA_CLAVE:
        raise OpcionNoValida(
            f"La contraseña del enlace debe tener entre {LONGITUD_MINIMA_CLAVE} y "
            f"{LONGITUD_MAXIMA_CLAVE} caracteres.")
    texto = maximo.strip()
    usos = None
    if texto:
        usos = int(texto) if texto.isascii() and texto.isdigit() and len(texto) <= 6 else 0
        if not 1 <= usos <= USOS_MAXIMOS:
            raise OpcionNoValida(f"El máximo debe ser un número entre 1 y {USOS_MAXIMOS}.")
    return Opciones(generate_password_hash(clave) if clave else None, usos)


def claveCorrecta(claveHash: str, escrita: str) -> bool:
    """Comprueba la contraseña de un enlace."""
    return check_password_hash(claveHash, escrita[:LONGITUD_MAXIMA_CLAVE])


def migrar(db: sqlite3.Connection) -> None:
    """Crea las tablas y añade las columnas que falten en las antiguas."""
    db.executescript(ESQUEMA)
    db.executescript(ESQUEMA_CARPETAS)
    columnas = {f["name"] for f in db.execute("PRAGMA table_info(share_links)")}
    for columna, tipo in (("password_hash", "TEXT"), ("max_uses", "INTEGER"),
                          ("uses", "INTEGER NOT NULL DEFAULT 0")):
        if columna not in columnas:
            db.execute(f"ALTER TABLE share_links ADD COLUMN {columna} {tipo}")


@dataclass(frozen=True)
class EnlaceCreado:
    """Enlace recién creado: la única vez que se conoce el token en claro.

    Attributes:
        id: Id de la fila en share_links.
        token: Token en claro, para la URL. No se guarda en ningún sitio.
        expiraEn: Instante de caducidad.
    """

    id: int
    token: str
    expiraEn: datetime


def generarToken() -> str:
    """Token aleatorio apto para una URL (43 caracteres base64url)."""
    return secrets.token_urlsafe(BYTES_TOKEN)


def hashToken(token: str) -> str:
    """SHA-256 en hexadecimal del token, que es lo que se guarda y se busca.

    Example:
        >>> len(hashToken("abc"))
        64
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def duracionDe(caducidad: str) -> timedelta:
    """Duración de una de las caducidades permitidas.

    Args:
        caducidad: Clave de CADUCIDADES, como llega del formulario.

    Returns:
        La duración.

    Raises:
        CaducidadNoValida: Si no es una de las permitidas.
    """
    try:
        return CADUCIDADES[caducidad]
    except KeyError:
        raise CaducidadNoValida(f"Caducidad no permitida: {caducidad!r}") from None


def rutaSinToken(ruta: str) -> str:
    """Ruta apta para el log y el registro de peticiones: sin el token.

    Quien lee los logs o el registro de Ajustes no debe poder copiar de ahí
    un enlace vigente.

    Example:
        >>> rutaSinToken("/s/AbC-123_x/descargar"), rutaSinToken("/upload")
        ('/s/***/descargar', '/upload')
    """
    return _PATRON_RUTA_CON_TOKEN.sub(r"\1***", ruta, count=1)


def seRestringeAcceso(visibilidadAntes: str, compartidosAntes: Iterable[int],
                      visibilidadDespues: str, compartidosDespues: Iterable[int]) -> bool:
    """Si un cambio de permisos deja fuera a alguien que antes podía ver el archivo.

    Es la condición para revocar los enlaces: si el dueño cierra el acceso, un
    enlace que siguiera vivo sería una puerta trasera a lo que acaba de cerrar.
    Si solo lo amplía, los enlaces ya enviados siguen valiendo.

    Args:
        visibilidadAntes: 'public' o 'private' antes del cambio.
        compartidosAntes: Ids con acceso individual antes del cambio.
        visibilidadDespues: 'public' o 'private' después del cambio.
        compartidosDespues: Ids con acceso individual después del cambio.

    Returns:
        True si el acceso se ha restringido.

    Example:
        >>> seRestringeAcceso("public", [], "private", [2])
        True
        >>> seRestringeAcceso("private", [2], "private", [2, 3])
        False
    """
    if visibilidadDespues == "public":
        return False
    if visibilidadAntes == "public":
        return True
    return bool(set(compartidosAntes) - set(compartidosDespues))


def opcionesDeOrigen(origenActual: str | None, otros: Iterable[str]) -> list[str]:
    """Orígenes que se ofrecen para meter en el QR, el preferido primero.

    Un origen de loopback (localhost, 127.x, ::1) en el móvil apunta al propio
    móvil, así que solo se ofrece si no hay ninguna otra opción: sin LAN
    conocida es mejor un QR que solo sirve en el servidor que ninguno.

    Args:
        origenActual: Origen por el que se ha abierto la página, ya validado,
            o None si el Host de la petición no era válido.
        otros: IPs de la LAN y nombres del HTTPS, como orígenes completos.

    Returns:
        Orígenes únicos, en orden de preferencia. Vacío si no hay ninguno.

    Example:
        >>> opcionesDeOrigen("http://localhost:7080", ["http://192.168.1.5:7080"])
        ['http://192.168.1.5:7080']
    """
    candidatos = [origenActual] if origenActual else []
    candidatos.extend(otros)
    unicos = list(dict.fromkeys(o for o in candidatos if o))
    utiles = [o for o in unicos if not tls.esLoopback(urlsplit(o).hostname or "")]
    return utiles or unicos


class RepositorioEnlaces:
    """Acceso a la tabla share_links.

    Las fechas se guardan como ISO 8601 en UTC, que es lo que da
    `datetime.now(timezone.utc).isoformat()` en app.py: con el mismo formato
    en todas las filas, comparar las cadenas es comparar los instantes.

    Args:
        conexion: Conexión SQLite; el repositorio no la abre ni la cierra.
    """

    def __init__(self, conexion: sqlite3.Connection) -> None:
        self.conexion = conexion

    def crear(self, fileId: int, creadoPor: int, caducidad: str,
              ahora: datetime, opciones: Opciones = Opciones()) -> EnlaceCreado:
        """Crea un enlace y confirma. De paso purga los caducados.

        Args:
            fileId: Archivo al que da acceso.
            creadoPor: Usuario que lo crea.
            caducidad: Clave de CADUCIDADES.
            ahora: Instante actual, con zona horaria.
            opciones: Contraseña y máximo de descargas.

        Returns:
            El enlace, con el token en claro.

        Raises:
            CaducidadNoValida: Si la caducidad no es una de las permitidas.
        """
        expiraEn = ahora + duracionDe(caducidad)
        token = generarToken()
        self._purgarCaducados(ahora)
        cursor = self.conexion.execute(
            "INSERT INTO share_links (file_id, token_hash, created_by, created_at, expires_at, "
            "password_hash, max_uses) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (fileId, hashToken(token), creadoPor, ahora.isoformat(), expiraEn.isoformat(),
             opciones.claveHash, opciones.maximo),
        )
        self.conexion.commit()
        return EnlaceCreado(id=cursor.lastrowid, token=token, expiraEn=expiraEn)

    def vigentePorToken(self, token: str, ahora: datetime) -> sqlite3.Row | None:
        """Enlace vigente con ese token, junto con los datos de su archivo.

        Args:
            token: Token en claro, tal como llega en la URL.
            ahora: Instante actual, con zona horaria.

        Returns:
            Una fila con las columnas de `files` más `link_id`,
            `link_expires_at`, `link_password_hash` y `link_max_uses`, o None si
            no existe, ha caducado o ha agotado sus usos.
        """
        return self.conexion.execute(
            """
            SELECT f.*, l.id AS link_id, l.expires_at AS link_expires_at,
                   l.password_hash AS link_password_hash, l.max_uses AS link_max_uses
            FROM share_links l JOIN files f ON f.id = l.file_id
            WHERE l.token_hash = ? AND l.expires_at > ?
              AND (l.max_uses IS NULL OR l.uses < l.max_uses)
            """,
            (hashToken(token), ahora.isoformat()),
        ).fetchone()

    def vigentesDeFichero(self, fileId: int, ahora: datetime) -> list[sqlite3.Row]:
        """Enlaces vigentes de un archivo, el que antes caduca primero.

        Returns:
            Filas con `id`, `created_at`, `expires_at`, `password_hash`,
            `max_uses`, `uses` y `creator_name` (None si la cuenta que lo creó
            ya no existe).
        """
        return self.conexion.execute(
            """
            SELECT l.id, l.created_at, l.expires_at, l.password_hash, l.max_uses, l.uses,
                   u.username AS creator_name
            FROM share_links l LEFT JOIN users u ON u.id = l.created_by
            WHERE l.file_id = ? AND l.expires_at > ?
              AND (l.max_uses IS NULL OR l.uses < l.max_uses)
            ORDER BY l.expires_at
            """,
            (fileId, ahora.isoformat()),
        ).fetchall()

    def gastar(self, linkId: int) -> bool:
        """Cuenta un uso y confirma. False si ya no le quedaban."""
        return _gastar(self.conexion, "share_links", linkId, 1)

    def revocar(self, linkId: int, fileId: int) -> bool:
        """Revoca un enlace de un archivo y confirma.

        Se exige el archivo además del id para que nadie pueda revocar el
        enlace de otro archivo cambiando el número en la URL.

        Returns:
            True si existía y se ha borrado.
        """
        cursor = self.conexion.execute(
            "DELETE FROM share_links WHERE id = ? AND file_id = ?", (linkId, fileId)
        )
        self.conexion.commit()
        return cursor.rowcount > 0

    def revocarDeFichero(self, fileId: int) -> int:
        """Revoca todos los enlaces de un archivo, SIN confirmar.

        No confirma porque se usa dentro del cambio de permisos, que confirma
        todo junto: o cambian los permisos y caen los enlaces, o ninguna cosa.

        Returns:
            Cuántos enlaces se han revocado.
        """
        cursor = self.conexion.execute(
            "DELETE FROM share_links WHERE file_id = ?", (fileId,)
        )
        return cursor.rowcount

    def _purgarCaducados(self, ahora: datetime) -> None:
        """Borra los enlaces caducados, sin confirmar.

        Un enlace caducado ya no sirve para nada; se borra al crear uno nuevo
        para que la tabla no crezca sin una tarea aparte.
        """
        self.conexion.execute(
            "DELETE FROM share_links WHERE expires_at <= ?", (ahora.isoformat(),)
        )


def _gastar(conexion: sqlite3.Connection, tabla: str, linkId: int, usos: int) -> bool:
    # Comprobar y sumar en la misma sentencia: con dos descargas a la vez, un
    # SELECT previo dejaría pasar las dos en el último uso.
    gastado = conexion.execute(
        f"UPDATE {tabla} SET uses = uses + ? "
        "WHERE id = ? AND (max_uses IS NULL OR uses + ? <= max_uses)", (usos, linkId, usos)
    ).rowcount > 0
    conexion.commit()
    return gastado


class RepositorioEnlacesCarpeta:
    """Acceso a la tabla folder_links.

    Args:
        conexion: Conexión SQLite; el repositorio no la abre ni la cierra.
    """

    def __init__(self, conexion: sqlite3.Connection) -> None:
        self.conexion = conexion

    def crear(self, carpetaId: int, tipo: str, creadoPor: int, caducidad: str,
              ahora: datetime, opciones: Opciones) -> EnlaceCreado:
        """Crea un enlace y confirma. De paso purga los caducados.

        Raises:
            CaducidadNoValida: Si la caducidad no es una de las permitidas.
            OpcionNoValida: Si el tipo no existe.
        """
        if tipo not in TIPOS_CARPETA:
            raise OpcionNoValida("Elige si el enlace es para descargar o para subir.")
        expiraEn = ahora + duracionDe(caducidad)
        token = generarToken()
        self.conexion.execute("DELETE FROM folder_links WHERE expires_at <= ?", (ahora.isoformat(),))
        cursor = self.conexion.execute(
            "INSERT INTO folder_links (folder_id, kind, token_hash, created_by, created_at, "
            "expires_at, password_hash, max_uses) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (carpetaId, tipo, hashToken(token), creadoPor, ahora.isoformat(), expiraEn.isoformat(),
             opciones.claveHash, opciones.maximo),
        )
        self.conexion.commit()
        return EnlaceCreado(id=cursor.lastrowid, token=token, expiraEn=expiraEn)

    def vigentePorToken(self, token: str, ahora: datetime) -> sqlite3.Row | None:
        """Enlace vigente con ese token, con la carpeta y quien lo creó."""
        return self.conexion.execute(
            """
            SELECT l.*, c.name AS folder_name, c.owner_id, u.is_admin AS creator_is_admin
            FROM folder_links l
            JOIN folders c ON c.id = l.folder_id JOIN users u ON u.id = l.created_by
            WHERE l.token_hash = ? AND l.expires_at > ?
              AND (l.max_uses IS NULL OR l.uses < l.max_uses)
            """,
            (hashToken(token), ahora.isoformat()),
        ).fetchone()

    def vigentesDeCarpeta(self, carpetaId: int, ahora: datetime) -> list[sqlite3.Row]:
        """Enlaces vigentes de una carpeta, el que antes caduca primero."""
        return self.conexion.execute(
            """
            SELECT l.*, u.username AS creator_name
            FROM folder_links l JOIN users u ON u.id = l.created_by
            WHERE l.folder_id = ? AND l.expires_at > ?
              AND (l.max_uses IS NULL OR l.uses < l.max_uses)
            ORDER BY l.expires_at
            """,
            (carpetaId, ahora.isoformat()),
        ).fetchall()

    def archivosDe(self, enlace: sqlite3.Row) -> list[sqlite3.Row]:
        """Archivos que enseña un enlace de descarga.

        Solo los que su creador puede gestionar: en una carpeta puede haber
        archivos de otra persona, y no es quién para sacarlos fuera.
        """
        return self.conexion.execute(
            "SELECT * FROM files WHERE folder_id = ? AND (? OR uploader_id = ?) "
            "ORDER BY original_name, id",
            (enlace["folder_id"], enlace["creator_is_admin"], enlace["created_by"]),
        ).fetchall()

    def gastar(self, linkId: int, usos: int = 1) -> bool:
        """Cuenta usos y confirma. False si no le quedaban tantos."""
        return _gastar(self.conexion, "folder_links", linkId, usos)

    def revocar(self, linkId: int, carpetaId: int) -> bool:
        """Revoca un enlace de esa carpeta y confirma."""
        cursor = self.conexion.execute(
            "DELETE FROM folder_links WHERE id = ? AND folder_id = ?", (linkId, carpetaId))
        self.conexion.commit()
        return cursor.rowcount > 0

    def revocarDescargas(self, carpetaId: int | None) -> int:
        """Revoca los de descarga de una carpeta, SIN confirmar.

        Se usa al restringir el acceso a un archivo que está en ella. Los de
        subida se quedan: no enseñan nada.
        """
        return self.conexion.execute(
            "DELETE FROM folder_links WHERE folder_id = ? AND kind = ?", (carpetaId, TIPO_DESCARGA)
        ).rowcount

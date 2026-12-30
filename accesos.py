"""Registro de peticiones y de archivos por dirección IP, y bloqueo de direcciones.

Lógica sin Flask: app.py solo le pasa la conexión y los datos de la petición,
y los tests pueden probarla sin levantar la aplicación.

También es la salida de emergencia si un bloqueo deja fuera al administrador.
En el servidor:

    docker exec httpWebServer python accesos.py listar
    docker exec httpWebServer python accesos.py desbloquear 192.168.1.50
"""

import argparse
import ipaddress
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta

# El historial es para ver qué está pasando, no un archivo: sin los dos topes
# la base de datos crecería con cada clic, y va en el mismo volumen (y en las
# mismas copias) que los datos que sí importan.
DIAS_HISTORIAL = 7
MAX_PETICIONES = 50_000

# Saber quién se llevó un archivo interesa semanas después, y son muchas menos
# filas que las peticiones.
DIAS_HISTORIAL_ARCHIVOS = 90
MAX_MOVIMIENTOS = 50_000

PETICIONES_POR_PAGINA = 100
MOVIMIENTOS_POR_PAGINA = 100
MAX_DIRECCIONES_RESUMEN = 50

# La ruta la escribe el cliente: sin recorte, cada petición podría guardar
# varios KB de basura.
LONGITUD_MAXIMA_RUTA = 300
LONGITUD_MAXIMA_MOTIVO = 200

TIMEOUT_DB_S = 10

# Consultas que hace la propia web sola (healthcheck de Docker y barra del
# pie). Registrarlas enterraría las peticiones que sí dicen algo.
RUTAS_SIN_REGISTRO = frozenset({"/api/health", "/api/ping", "/api/estado"})

ACCION_SUBIDA = "subida"
ACCION_REEMPLAZO = "reemplazo"
ACCION_DESCARGA = "descarga"
ACCION_DESCARGA_ENLACE = "descarga_enlace"
ACCION_SUBIDA_ENLACE = "subida_enlace"

ETIQUETAS_ACCION = {
    ACCION_SUBIDA: "Subida",
    ACCION_REEMPLAZO: "Reemplazo",
    ACCION_DESCARGA: "Descarga",
    ACCION_DESCARGA_ENLACE: "Descarga (enlace QR)",
    ACCION_SUBIDA_ENLACE: "Subida (enlace)",
}

ESQUEMA = """
    -- AUTOINCREMENT y no el rowid a secas: la purga por número de filas se
    -- apoya en que los id crecen siempre y no se reutilizan.
    CREATE TABLE IF NOT EXISTS request_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        requested_at TEXT NOT NULL,
        ip TEXT NOT NULL,
        username TEXT NOT NULL DEFAULT '',
        method TEXT NOT NULL,
        path TEXT NOT NULL,
        status INTEGER NOT NULL,
        took_ms INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_request_log_ip ON request_log (ip, id);
    CREATE INDEX IF NOT EXISTS idx_request_log_date ON request_log (requested_at);

    -- El nombre va copiado y sin clave ajena a files: el historial tiene que
    -- seguir diciendo qué archivo era después de borrarlo.
    CREATE TABLE IF NOT EXISTS file_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        logged_at TEXT NOT NULL,
        ip TEXT NOT NULL,
        username TEXT NOT NULL DEFAULT '',
        action TEXT NOT NULL,
        file_name TEXT NOT NULL,
        size_bytes INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_file_log_ip ON file_log (ip, id);
    CREATE INDEX IF NOT EXISTS idx_file_log_date ON file_log (logged_at);

    CREATE TABLE IF NOT EXISTS blocked_networks (
        network TEXT PRIMARY KEY,
        reason TEXT NOT NULL DEFAULT '',
        blocked_at TEXT NOT NULL
    );
"""

Direccion = ipaddress.IPv4Address | ipaddress.IPv6Address
Red = ipaddress.IPv4Network | ipaddress.IPv6Network

REDES_LOCALES = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))


class ErrorBloqueo(ValueError):
    """Bloqueo rechazado; el mensaje va dirigido al administrador."""


@dataclass(frozen=True)
class Peticion:
    """Una petición atendida, tal como se guarda en el registro."""

    ip: str
    usuario: str
    metodo: str
    ruta: str
    codigo: int
    duracionMs: int


@dataclass(frozen=True)
class Movimiento:
    """Una subida o descarga de un archivo, tal como se guarda en el registro."""

    ip: str
    usuario: str
    accion: str
    archivo: str
    tamano: int


def leerDireccion(ip: str | None) -> Direccion | None:
    """Interpreta una IP en texto.

    Args:
        ip: IPv4 o IPv6; una IPv4 sobre IPv6 (::ffff:192.168.1.7) se reduce a
            la IPv4, o el mismo aparato aparecería como dos y un bloqueo por
            IPv4 no le afectaría.

    Returns:
        La dirección, o None si no es una IP válida.
    """
    try:
        direccion = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return None
    return getattr(direccion, "ipv4_mapped", None) or direccion


def normalizarIp(ip: str | None) -> str:
    """Forma canónica de una IP, o el texto recibido si no es una IP."""
    direccion = leerDireccion(ip)
    return str(direccion) if direccion else (ip or "").strip()


def validarRed(texto: str, ipActual: str | None) -> Red:
    """Comprueba que una IP o red se puede bloquear.

    Args:
        texto: IP suelta o red en notación CIDR, tal como llega del formulario.
        ipActual: IP desde la que se pide el bloqueo.

    Returns:
        La red a bloquear; una IP suelta es una red de una sola dirección.

    Raises:
        ErrorBloqueo: si no es una IP ni una red, o si incluye al propio
            administrador o a localhost.

    Example:
        >>> str(validarRed("192.168.1.77/24", "10.0.0.2"))
        '192.168.1.0/24'
    """
    try:
        red = ipaddress.ip_network(normalizarIp(texto), strict=False)
    except ValueError:
        raise ErrorBloqueo(
            "Escribe una IP (192.168.1.50) o una red (192.168.1.0/24) válida."
        ) from None
    propia = leerDireccion(ipActual)
    if propia is not None and propia in red:
        raise ErrorBloqueo(f"No puedes bloquear {red}: incluye tu propia dirección ({propia}).")
    # Por localhost entran las comprobaciones del propio servidor.
    if any(red.version == local.version and red.overlaps(local) for local in REDES_LOCALES):
        raise ErrorBloqueo(f"No puedes bloquear {red}: incluye al propio servidor (localhost).")
    return red


def mostrarRed(red: str) -> str:
    """Texto de una red guardada, sin el sufijo cuando es una sola IP."""
    leida = ipaddress.ip_network(red)
    return str(leida.network_address) if leida.num_addresses == 1 else str(leida)


class RepositorioPeticiones:
    """Acceso a la tabla `request_log`.

    Args:
        conexion: Conexión SQLite con `row_factory = sqlite3.Row`; el
            repositorio no la abre ni la cierra.
    """

    def __init__(self, conexion: sqlite3.Connection) -> None:
        self.conexion = conexion

    def registrar(self, peticion: Peticion, cuando: datetime) -> None:
        """Guarda una petición y purga lo que sale del historial.

        Args:
            peticion: Petición ya atendida.
            cuando: Instante con zona horaria UTC.
        """
        cursor = self.conexion.execute(
            "INSERT INTO request_log (requested_at, ip, username, method, path, status, took_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cuando.isoformat(), normalizarIp(peticion.ip), peticion.usuario, peticion.metodo,
             peticion.ruta[:LONGITUD_MAXIMA_RUTA], peticion.codigo, peticion.duracionMs),
        )
        # En cada escritura y no en una tarea aparte: las dos condiciones van
        # por índice y casi siempre borran cero o una fila.
        self.conexion.execute(
            "DELETE FROM request_log WHERE id <= ?", (cursor.lastrowid - MAX_PETICIONES,)
        )
        self.conexion.execute(
            "DELETE FROM request_log WHERE requested_at < ?",
            ((cuando - timedelta(days=DIAS_HISTORIAL)).isoformat(),),
        )
        self.conexion.commit()

    def resumenPorIp(self) -> list[sqlite3.Row]:
        """Peticiones, errores y última visita de cada IP, la más reciente primero."""
        return self.conexion.execute(
            "SELECT ip, COUNT(*) AS total, SUM(status >= 400) AS errores, "
            "MAX(requested_at) AS ultima FROM request_log "
            "GROUP BY ip ORDER BY ultima DESC LIMIT ?",
            (MAX_DIRECCIONES_RESUMEN,),
        ).fetchall()

    def contar(self, ip: str = "") -> int:
        """Número de peticiones guardadas, de una IP o de todas si va vacía."""
        return self.conexion.execute(
            "SELECT COUNT(*) FROM request_log WHERE (? = '' OR ip = ?)", (ip, ip)
        ).fetchone()[0]

    def listar(self, ip: str = "", pagina: int = 1) -> list[sqlite3.Row]:
        """Una página de peticiones, las más recientes primero.

        Args:
            ip: Filtra por esta IP; vacía, todas.
            pagina: Número de página, desde 1.
        """
        return self.conexion.execute(
            "SELECT * FROM request_log WHERE (? = '' OR ip = ?) ORDER BY id DESC LIMIT ? OFFSET ?",
            (ip, ip, PETICIONES_POR_PAGINA, (pagina - 1) * PETICIONES_POR_PAGINA),
        ).fetchall()


class RepositorioArchivos:
    """Acceso a la tabla `file_log`: qué IP sube y descarga cada archivo.

    Args:
        conexion: Conexión SQLite con `row_factory = sqlite3.Row`; el
            repositorio no la abre ni la cierra.
    """

    def __init__(self, conexion: sqlite3.Connection) -> None:
        self.conexion = conexion

    def registrar(self, movimientos: list[Movimiento], cuando: datetime) -> None:
        """Guarda los movimientos de una petición y purga lo que sale del historial.

        Args:
            movimientos: Uno por archivo; una subida puede traer varios.
            cuando: Instante con zona horaria UTC.
        """
        self.conexion.executemany(
            "INSERT INTO file_log (logged_at, ip, username, action, file_name, size_bytes) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(cuando.isoformat(), normalizarIp(m.ip), m.usuario, m.accion, m.archivo, m.tamano)
             for m in movimientos],
        )
        self.conexion.execute(
            "DELETE FROM file_log WHERE id <= (SELECT MAX(id) FROM file_log) - ?",
            (MAX_MOVIMIENTOS,),
        )
        self.conexion.execute(
            "DELETE FROM file_log WHERE logged_at < ?",
            ((cuando - timedelta(days=DIAS_HISTORIAL_ARCHIVOS)).isoformat(),),
        )
        self.conexion.commit()

    def contar(self, ip: str = "") -> int:
        """Número de movimientos guardados, de una IP o de todas si va vacía."""
        return self.conexion.execute(
            "SELECT COUNT(*) FROM file_log WHERE (? = '' OR ip = ?)", (ip, ip)
        ).fetchone()[0]

    def listar(self, ip: str = "", pagina: int = 1) -> list[sqlite3.Row]:
        """Una página de movimientos, los más recientes primero.

        Args:
            ip: Filtra por esta IP; vacía, todas.
            pagina: Número de página, desde 1.
        """
        return self.conexion.execute(
            "SELECT * FROM file_log WHERE (? = '' OR ip = ?) ORDER BY id DESC LIMIT ? OFFSET ?",
            (ip, ip, MOVIMIENTOS_POR_PAGINA, (pagina - 1) * MOVIMIENTOS_POR_PAGINA),
        ).fetchall()


class RepositorioBloqueos:
    """Acceso a la tabla `blocked_networks`.

    Los bloqueos van en la base de datos y no en memoria para que valgan al
    momento en todos los workers de gunicorn.

    Args:
        conexion: Conexión SQLite con `row_factory = sqlite3.Row`; el
            repositorio no la abre ni la cierra.
    """

    def __init__(self, conexion: sqlite3.Connection) -> None:
        self.conexion = conexion

    def listar(self) -> list[sqlite3.Row]:
        """Bloqueos en vigor, el más reciente primero."""
        return self.conexion.execute(
            "SELECT network, reason, blocked_at FROM blocked_networks ORDER BY blocked_at DESC"
        ).fetchall()

    def redes(self) -> list[Red]:
        """Las redes bloqueadas, para comprobar varias IPs con una sola consulta."""
        filas = self.conexion.execute("SELECT network FROM blocked_networks")
        return [ipaddress.ip_network(fila["network"]) for fila in filas]

    def bloquear(self, red: Red, motivo: str, cuando: datetime) -> bool:
        """Bloquea una red ya validada con `validarRed`.

        Returns:
            False si ya estaba bloqueada.
        """
        cursor = self.conexion.execute(
            "INSERT OR IGNORE INTO blocked_networks (network, reason, blocked_at) VALUES (?, ?, ?)",
            (str(red), motivo.strip()[:LONGITUD_MAXIMA_MOTIVO], cuando.isoformat()),
        )
        self.conexion.commit()
        return cursor.rowcount > 0

    def desbloquear(self, texto: str) -> bool:
        """Quita un bloqueo.

        Args:
            texto: La misma IP o red que se bloqueó.

        Returns:
            False si no había ningún bloqueo con esa IP o red exactas.
        """
        try:
            red = ipaddress.ip_network(normalizarIp(texto), strict=False)
        except ValueError:
            return False
        cursor = self.conexion.execute(
            "DELETE FROM blocked_networks WHERE network = ?", (str(red),)
        )
        self.conexion.commit()
        return cursor.rowcount > 0


def estaBloqueada(ip: str | None, redes: list[Red]) -> bool:
    """Si la IP cae dentro de alguna de las redes bloqueadas."""
    direccion = leerDireccion(ip)
    return direccion is not None and any(direccion in red for red in redes)


def main(argumentos: list[str] | None = None) -> int:
    """Línea de comandos para ver y quitar bloqueos desde el servidor.

    Args:
        argumentos: Argumentos; por defecto, los del proceso.

    Returns:
        Código de salida: 0 si todo fue bien, 1 si no había nada que quitar o
        no existe la base de datos.
    """
    analizador = argparse.ArgumentParser(description="Bloqueos de direcciones IP.")
    ordenes = analizador.add_subparsers(dest="orden", required=True)
    ordenes.add_parser("listar", help="muestra los bloqueos en vigor")
    quitar = ordenes.add_parser("desbloquear", help="quita el bloqueo de una IP o red")
    quitar.add_argument("red", help="la misma IP o red que aparece en el listado")
    opciones = analizador.parse_args(argumentos)

    carpetaDatos = os.environ.get(
        "DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    )
    rutaDb = os.path.join(carpetaDatos, "app.db")
    # sqlite3.connect crearía una base de datos vacía en una ruta equivocada.
    if not os.path.exists(rutaDb):
        sys.stderr.write(f"No existe la base de datos {rutaDb}.\n")
        return 1
    with closing(sqlite3.connect(rutaDb, timeout=TIMEOUT_DB_S)) as conexion:
        conexion.row_factory = sqlite3.Row
        bloqueos = RepositorioBloqueos(conexion)
        if opciones.orden == "listar":
            for fila in bloqueos.listar():
                sys.stdout.write(f"{mostrarRed(fila['network'])}\t{fila['reason']}\n")
            return 0
        if not bloqueos.desbloquear(opciones.red):
            sys.stderr.write(f"{opciones.red} no está bloqueada.\n")
            return 1
        sys.stdout.write(f"{opciones.red} desbloqueada.\n")
        return 0


if __name__ == "__main__":
    sys.exit(main())

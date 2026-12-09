"""Acceso a SQLite: conexión, esquema y conexión por petición."""

from __future__ import annotations

import logging
import mimetypes
import os
import sqlite3

from flask import Flask, current_app, g

log = logging.getLogger("httpWebServer")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    must_change_password INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL UNIQUE,
    uploader_id INTEGER NOT NULL,
    visibility TEXT NOT NULL DEFAULT 'private', -- 'public' or 'private'
    uploaded_at TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    FOREIGN KEY (uploader_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS file_shares (
    file_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (file_id, user_id),
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- Intentos de login fallidos, para poder frenar la fuerza bruta. Va en
-- la base de datos y no en memoria a propósito: con varios workers de
-- gunicorn, un contador en memoria cuenta por proceso y el atacante solo
-- tiene que repartir los intentos para no llegar nunca al límite.
CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT NOT NULL,
    username TEXT NOT NULL DEFAULT '',
    attempted_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_attempts
    ON login_attempts (ip, attempted_at);
"""

# Índices añadidos después del esquema original. Sin ellos, el listado de la
# página principal, la cuota de cada usuario y la comprobación de "compartido
# conmigo" recorren la tabla entera en cada petición. Van aparte del esquema
# porque las tablas pueden venir de una versión antigua y las columnas de
# `files` se añaden más abajo, antes de indexarlas.
INDICES = """
CREATE INDEX IF NOT EXISTS idx_files_uploader ON files (uploader_id);
CREATE INDEX IF NOT EXISTS idx_files_visibility ON files (visibility, uploaded_at);
CREATE INDEX IF NOT EXISTS idx_files_uploaded ON files (uploaded_at);
CREATE INDEX IF NOT EXISTS idx_file_shares_user ON file_shares (user_id);
"""

MIME_POR_DEFECTO = "application/octet-stream"


def conectar(ruta: str, timeoutS: int = 30) -> sqlite3.Connection:
    """Conexión con los PRAGMA que hacen falta para servir con varios workers.

    En modo journal clásico un escritor bloquea a TODOS los lectores, así que
    con los 2 workers de gunicorn bastaba una subida en curso para que otra
    petición muriera con «database is locked». WAL deja que lectores y escritor
    convivan, y busy_timeout convierte el choque entre dos escritores en una
    espera corta en vez de un error inmediato.

    Args:
        ruta: Ruta del fichero de la base de datos.
        timeoutS: Segundos de espera ante un bloqueo.

    Returns:
        Una conexión con `row_factory = sqlite3.Row`.
    """
    conexion = sqlite3.connect(ruta, timeout=timeoutS)
    conexion.row_factory = sqlite3.Row
    conexion.execute("PRAGMA foreign_keys = ON")
    conexion.execute("PRAGMA journal_mode = WAL")
    conexion.execute("PRAGMA synchronous = NORMAL")
    conexion.execute(f"PRAGMA busy_timeout = {int(timeoutS) * 1000}")
    return conexion


def inicializarEsquema(rutaDb: str, uploadDir: str, timeoutS: int = 30) -> None:
    """Crea las tablas que falten y migra las de versiones antiguas.

    Args:
        rutaDb: Ruta de la base de datos.
        uploadDir: Directorio de subidas, para rellenar los metadatos de las
            filas que vengan de antes de que existieran las columnas.
        timeoutS: Segundos de espera ante un bloqueo.
    """
    conexion = conectar(rutaDb, timeoutS)
    try:
        conexion.executescript(ESQUEMA)
        _migrarColumnasDeFicheros(conexion, uploadDir)
        conexion.executescript(INDICES)
        conexion.commit()
    finally:
        conexion.close()


def _migrarColumnasDeFicheros(conexion: sqlite3.Connection, uploadDir: str) -> None:
    """Añade size_bytes y mime_type a `files` si vienen de una versión vieja."""
    existentes = {fila["name"] for fila in conexion.execute("PRAGMA table_info(files)")}
    anadidas = False
    if "size_bytes" not in existentes:
        conexion.execute("ALTER TABLE files ADD COLUMN size_bytes INTEGER NOT NULL DEFAULT 0")
        anadidas = True
    if "mime_type" not in existentes:
        conexion.execute(
            "ALTER TABLE files ADD COLUMN mime_type TEXT NOT NULL "
            f"DEFAULT '{MIME_POR_DEFECTO}'"
        )
        anadidas = True
    if not anadidas:
        return
    filas = conexion.execute("SELECT id, original_name, stored_name FROM files").fetchall()
    for fila in filas:
        rutaFichero = os.path.join(uploadDir, fila["stored_name"])
        if not os.path.exists(rutaFichero):
            continue
        conexion.execute(
            "UPDATE files SET size_bytes = ?, mime_type = ? WHERE id = ?",
            (
                os.path.getsize(rutaFichero),
                mimetypes.guess_type(fila["original_name"])[0] or MIME_POR_DEFECTO,
                fila["id"],
            ),
        )


def obtenerDb() -> sqlite3.Connection:
    """Conexión de la petición en curso; se abre la primera vez que se pide."""
    if "db" not in g:
        config = current_app.extensions["servidor"].config
        g.db = conectar(config.dbPath, config.dbTimeoutS)
    return g.db


def cerrarDb(exception: BaseException | None = None) -> None:
    """Cierra la conexión de la petición, si se abrió."""
    conexion = g.pop("db", None)
    if conexion is not None:
        conexion.close()


def registrar(app: Flask) -> None:
    """Engancha el cierre de la conexión al final de cada contexto."""
    app.teardown_appcontext(cerrarDb)

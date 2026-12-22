"""Carpetas para organizar los archivos.

Una carpeta solo agrupa: no cambia quién puede ver un archivo ni dónde está en
el disco, así que mover no toca el cifrado, los permisos ni los enlaces QR.
Hay un único nivel y cada archivo está en una carpeta o en ninguna.

Lógica sin Flask: app.py comprueba permisos y traduce las excepciones a
mensajes.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Iterable

LONGITUD_MAXIMA_NOMBRE = 80

# El nombre es único por dueño: dos usuarios pueden tener cada uno su «Fotos».
ESQUEMA = """
CREATE TABLE IF NOT EXISTS folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL COLLATE NOCASE,
    owner_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (owner_id, name),
    FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
);
"""


class ErrorCarpeta(Exception):
    """Operación sobre una carpeta que no se puede hacer.

    Args:
        mensaje: Texto listo para mostrar al usuario.
    """

    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


def migrar(db: sqlite3.Connection) -> None:
    """Crea la tabla y añade la columna a `files` si faltan.

    SET NULL y no CASCADE: borrar una carpeta (o la cuenta de su dueño) saca
    los archivos de ella, nunca los borra.
    """
    db.executescript(ESQUEMA)
    columnas = {fila["name"] for fila in db.execute("PRAGMA table_info(files)")}
    if "folder_id" not in columnas:
        db.execute(
            "ALTER TABLE files ADD COLUMN folder_id INTEGER "
            "REFERENCES folders(id) ON DELETE SET NULL"
        )
    db.execute("CREATE INDEX IF NOT EXISTS idx_files_folder ON files (folder_id)")


def nombreValido(propuesto: str) -> str:
    """Limpia el nombre de una carpeta.

    Admite espacios y tildes, al contrario que el de un archivo, porque nunca
    llega al disco ni a una cabecera.

    Raises:
        ErrorCarpeta: Si queda vacío, es muy largo o lleva caracteres de
            control o invisibles.
    """
    nombre = " ".join(unicodedata.normalize("NFC", propuesto or "").split())
    if not nombre:
        raise ErrorCarpeta("Escribe un nombre para la carpeta.")
    if len(nombre) > LONGITUD_MAXIMA_NOMBRE:
        raise ErrorCarpeta(
            f"El nombre de la carpeta no puede superar {LONGITUD_MAXIMA_NOMBRE} caracteres."
        )
    # Cc y Cf: controles y marcas invisibles, que permitirían dos carpetas con
    # el mismo nombre a la vista o darle la vuelta al texto.
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in nombre):
        raise ErrorCarpeta("El nombre de la carpeta tiene caracteres no permitidos.")
    return nombre


def confirmaNombre(nombre: str, escrito: str) -> bool:
    """Si lo escrito para confirmar el borrado es el nombre de la carpeta.

    Distingue mayúsculas; los espacios de más no cuentan, como al crearla.
    """
    return " ".join(unicodedata.normalize("NFC", escrito).split()) == nombre


class RepositorioCarpetas:
    """Acceso a la tabla `folders`. Quien llama confirma la transacción."""

    _CONSULTA = (
        "SELECT c.*, u.username AS owner_name "
        "FROM folders c JOIN users u ON u.id = c.owner_id "
    )
    _ORDEN = " ORDER BY c.name, u.username"

    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db

    def obtener(self, carpetaId: int) -> sqlite3.Row | None:
        return self._db.execute(self._CONSULTA + "WHERE c.id = ?", (carpetaId,)).fetchone()

    def todas(self) -> list[sqlite3.Row]:
        return self._db.execute(self._CONSULTA + self._ORDEN).fetchall()

    def deUsuario(self, userId: int) -> list[sqlite3.Row]:
        return self._db.execute(
            self._CONSULTA + "WHERE c.owner_id = ?" + self._ORDEN, (userId,)
        ).fetchall()

    def crear(self, nombre: str, ownerId: int, creadaEn: str) -> int:
        """Raises: ErrorCarpeta si el dueño ya tiene una con ese nombre."""
        try:
            return self._db.execute(
                "INSERT INTO folders (name, owner_id, created_at) VALUES (?, ?, ?)",
                (nombre, ownerId, creadaEn),
            ).lastrowid
        except sqlite3.IntegrityError as exc:
            raise ErrorCarpeta(f"Ya existe una carpeta «{nombre}».") from exc

    def renombrar(self, carpetaId: int, nombre: str) -> None:
        """Raises: ErrorCarpeta si el dueño ya tiene otra con ese nombre."""
        try:
            self._db.execute("UPDATE folders SET name = ? WHERE id = ?", (nombre, carpetaId))
        except sqlite3.IntegrityError as exc:
            raise ErrorCarpeta(f"Ya existe una carpeta «{nombre}».") from exc

    def borrar(self, carpetaId: int) -> None:
        """Borra la carpeta; sus archivos quedan sin carpeta (SET NULL)."""
        self._db.execute("DELETE FROM folders WHERE id = ?", (carpetaId,))

    def mover(self, fileIds: Iterable[int], carpetaId: int | None) -> None:
        """Mete los archivos en la carpeta, o los saca si es None.

        La subconsulta los deja sin carpeta si la borraron justo antes, en vez
        de fallar por la clave ajena.
        """
        self._db.executemany(
            "UPDATE files SET folder_id = (SELECT id FROM folders WHERE id = ?) WHERE id = ?",
            [(carpetaId, fileId) for fileId in fileIds],
        )

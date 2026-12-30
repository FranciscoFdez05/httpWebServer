"""Papelera: los archivos eliminados se pueden recuperar durante unos días.

Eliminar mueve la fila de `files` a `trash` y deja el contenido en el disco tal
como está. Es una tabla aparte y no una marca en `files` a propósito: ninguna
consulta existente (descarga, vista previa, enlaces, permisos) puede enseñar
por descuido un archivo eliminado, porque allí ya no está.

Los enlaces QR no se guardan: caen al eliminar y no vuelven al restaurar. Los
permisos y la carpeta, sí.

Lógica sin Flask. Quien llama confirma la transacción, y borra del disco solo
después de confirmarla.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

# uploader_id queda a NULL si se borra la cuenta: el archivo sigue recuperable,
# pero ya solo por la administración.
ESQUEMA = """
CREATE TABLE IF NOT EXISTS trash (
    id INTEGER PRIMARY KEY,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL UNIQUE,
    uploader_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    uploader_name TEXT NOT NULL,
    visibility TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    mime_type TEXT NOT NULL,
    encrypted INTEGER NOT NULL,
    modified_at TEXT,
    folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL,
    shared_users TEXT NOT NULL DEFAULT '[]',
    deleted_at TEXT NOT NULL,
    deleted_by TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trash_uploader ON trash (uploader_id);
CREATE INDEX IF NOT EXISTS idx_trash_deleted ON trash (deleted_at);
"""


class RepositorioPapelera:
    """Acceso a la tabla `trash`.

    Args:
        db: Conexión SQLite con `row_factory = sqlite3.Row`.
    """

    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db

    def tirar(self, fileId: int, eliminadoPor: str, cuando: datetime) -> bool:
        """Mueve un archivo de `files` a la papelera, con el mismo id.

        Returns:
            False si el archivo ya no estaba en `files`.
        """
        # Se conserva el id para que sus direcciones vuelvan a valer al
        # restaurarlo. files usa AUTOINCREMENT, así que nadie lo reutiliza.
        compartidos = [f["user_id"] for f in self._db.execute(
            "SELECT user_id FROM file_shares WHERE file_id = ? ORDER BY user_id", (fileId,))]
        movido = self._db.execute(
            """
            INSERT INTO trash (id, original_name, stored_name, uploader_id, uploader_name,
                               visibility, uploaded_at, size_bytes, mime_type, encrypted,
                               modified_at, folder_id, shared_users, deleted_at, deleted_by)
            SELECT f.id, f.original_name, f.stored_name, f.uploader_id, u.username,
                   f.visibility, f.uploaded_at, f.size_bytes, f.mime_type, f.encrypted,
                   f.modified_at, f.folder_id, ?, ?, ?
            FROM files f JOIN users u ON u.id = f.uploader_id WHERE f.id = ?
            """,
            (json.dumps(compartidos), cuando.isoformat(), eliminadoPor, fileId),
        ).rowcount
        if not movido:
            return False
        self._db.execute("DELETE FROM files WHERE id = ?", (fileId,))
        return True

    def listar(self, userId: int | None = None) -> list[sqlite3.Row]:
        """Lo eliminado, lo más reciente primero; de un usuario o de todos (None)."""
        return self._db.execute(
            "SELECT * FROM trash WHERE (? IS NULL OR uploader_id = ?) ORDER BY deleted_at DESC, id DESC",
            (userId, userId),
        ).fetchall()

    def obtener(self, fileId: int) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM trash WHERE id = ?", (fileId,)).fetchone()

    def restaurar(self, fileId: int, duenoSiFalta: int) -> bool:
        """Devuelve un archivo a `files` con sus permisos y su carpeta.

        Args:
            fileId: Id del archivo.
            duenoSiFalta: Quién pasa a ser el autor si su cuenta ya no existe.

        Returns:
            False si ya no estaba en la papelera.
        """
        fila = self.obtener(fileId)
        if fila is None:
            return False
        # Primero el INSERT ... SELECT: si la purga se adelanta entre la lectura
        # y este punto, no inserta nada en vez de resucitar una fila sin archivo.
        restaurado = self._db.execute(
            """
            INSERT INTO files (id, original_name, stored_name, uploader_id, visibility,
                               uploaded_at, size_bytes, mime_type, encrypted, modified_at, folder_id)
            SELECT id, original_name, stored_name, COALESCE(uploader_id, ?), visibility,
                   uploaded_at, size_bytes, mime_type, encrypted, modified_at, folder_id
            FROM trash WHERE id = ?
            """,
            (duenoSiFalta, fileId),
        ).rowcount
        if not restaurado:
            return False
        # Solo los usuarios que siguen existiendo.
        self._db.executemany(
            "INSERT OR IGNORE INTO file_shares (file_id, user_id) SELECT ?, id FROM users WHERE id = ?",
            [(fileId, uid) for uid in json.loads(fila["shared_users"])],
        )
        self._db.execute("DELETE FROM trash WHERE id = ?", (fileId,))
        return True

    def borrar(self, fileId: int) -> str | None:
        """Quita la fila. Devuelve el nombre en disco a borrar, o None si no estaba."""
        fila = self._db.execute(
            "DELETE FROM trash WHERE id = ? RETURNING stored_name", (fileId,)).fetchone()
        return fila["stored_name"] if fila else None

    def purgar(self, dias: int, ahora: datetime) -> list[str]:
        """Quita lo que lleva más de `dias` días. Devuelve los nombres en disco."""
        limite = (ahora - timedelta(days=dias)).isoformat()
        return [f["stored_name"] for f in self._db.execute(
            "DELETE FROM trash WHERE deleted_at <= ? RETURNING stored_name", (limite,)).fetchall()]

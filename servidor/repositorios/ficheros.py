"""Repositorio de ficheros subidos y de sus permisos individuales."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable


class RepositorioFicheros:
    """Acceso a las tablas `files` y `file_shares`.

    Los métodos de escritura NO confirman salvo que se diga: una subida de
    varios ficheros o un cambio de permisos se confirma entero con `confirmar`,
    o se deshace con `deshacer` si algo falla a la mitad.

    Args:
        conexion: Conexión SQLite; el repositorio no la abre ni la cierra.
    """

    def __init__(self, conexion: sqlite3.Connection) -> None:
        self.conexion = conexion

    def confirmar(self) -> None:
        """Confirma la transacción en curso."""
        self.conexion.commit()

    def deshacer(self) -> None:
        """Deshace la transacción en curso."""
        self.conexion.rollback()

    def porId(self, fileId: int) -> sqlite3.Row | None:
        """Fichero por id, o None."""
        return self.conexion.execute(
            "SELECT * FROM files WHERE id = ?", (fileId,)
        ).fetchone()

    def visiblesPara(self, userId: int | None, esAdmin: bool) -> list[sqlite3.Row]:
        """Ficheros que puede ver un usuario, del más reciente al más antiguo.

        Args:
            userId: Id del usuario, o None para un visitante sin sesión.
            esAdmin: La administración lo ve todo.

        Returns:
            Filas de `files` con el nombre del autor en `uploader_name`.
        """
        if esAdmin:
            return self.conexion.execute(
                """
                SELECT f.*, u.username AS uploader_name
                FROM files f JOIN users u ON f.uploader_id = u.id
                ORDER BY f.uploaded_at DESC
                """
            ).fetchall()
        if userId is None:
            return self.conexion.execute(
                """
                SELECT f.*, u.username AS uploader_name
                FROM files f JOIN users u ON f.uploader_id = u.id
                WHERE f.visibility = 'public'
                ORDER BY f.uploaded_at DESC
                """
            ).fetchall()
        # EXISTS en vez de LEFT JOIN + DISTINCT: el JOIN multiplicaba cada
        # fichero por cada persona con la que estaba compartido y luego había
        # que deduplicar (DISTINCT sobre todas las columnas, con su ordenación).
        # EXISTS se para en la primera coincidencia y usa la clave primaria de
        # file_shares.
        return self.conexion.execute(
            """
            SELECT f.*, u.username AS uploader_name
            FROM files f
            JOIN users u ON f.uploader_id = u.id
            WHERE f.visibility = 'public'
               OR f.uploader_id = ?
               OR EXISTS (
                   SELECT 1 FROM file_shares s
                   WHERE s.file_id = f.id AND s.user_id = ?
               )
            ORDER BY f.uploaded_at DESC
            """,
            (userId, userId),
        ).fetchall()

    def estaCompartido(self, fileId: int, userId: int) -> bool:
        """Si el fichero está compartido individualmente con el usuario."""
        fila = self.conexion.execute(
            "SELECT 1 FROM file_shares WHERE file_id = ? AND user_id = ?",
            (fileId, userId),
        ).fetchone()
        return fila is not None

    def idsCompartidos(self, fileId: int) -> set[int]:
        """Ids de los usuarios con acceso individual al fichero."""
        return {
            fila["user_id"]
            for fila in self.conexion.execute(
                "SELECT user_id FROM file_shares WHERE file_id = ?", (fileId,)
            )
        }

    def bytesDeUsuario(self, userId: int) -> int:
        """Bytes que ocupan los ficheros subidos por el usuario."""
        fila = self.conexion.execute(
            "SELECT COALESCE(SUM(size_bytes), 0) AS total FROM files WHERE uploader_id = ?",
            (userId,),
        ).fetchone()
        return fila["total"]

    def nombresGuardadosDe(self, userId: int) -> list[str]:
        """Nombres en disco de todos los ficheros de un usuario."""
        return [
            fila["stored_name"]
            for fila in self.conexion.execute(
                "SELECT stored_name FROM files WHERE uploader_id = ?", (userId,)
            )
        ]

    def insertar(self, originalName: str, storedName: str, uploaderId: int,
                 visibility: str, uploadedAt: str, sizeBytes: int, mimeType: str) -> int:
        """Inserta un fichero sin confirmar.

        Returns:
            El id del fichero.
        """
        cursor = self.conexion.execute(
            "INSERT INTO files (original_name, stored_name, uploader_id, visibility, "
            "uploaded_at, size_bytes, mime_type) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (originalName, storedName, uploaderId, visibility, uploadedAt, sizeBytes, mimeType),
        )
        return cursor.lastrowid

    def fijarVisibilidad(self, fileId: int, visibility: str) -> None:
        """Cambia la visibilidad sin confirmar."""
        self.conexion.execute(
            "UPDATE files SET visibility = ? WHERE id = ?", (visibility, fileId)
        )

    def reemplazarCompartidos(self, fileId: int, userIds: Iterable[int]) -> None:
        """Deja exactamente esos usuarios con acceso individual, sin confirmar.

        Los permisos individuales se reescriben por completo en cada guardado:
        así desmarcar a alguien le retira el acceso.
        """
        self.conexion.execute("DELETE FROM file_shares WHERE file_id = ?", (fileId,))
        self.anadirCompartidos(fileId, userIds)

    def anadirCompartidos(self, fileId: int, userIds: Iterable[int]) -> None:
        """Da acceso individual a esos usuarios, sin confirmar."""
        self.conexion.executemany(
            "INSERT OR IGNORE INTO file_shares (file_id, user_id) VALUES (?, ?)",
            ((fileId, userId) for userId in userIds),
        )

    def fijarTamano(self, fileId: int, sizeBytes: int) -> None:
        """Actualiza el tamaño y confirma."""
        self.conexion.execute(
            "UPDATE files SET size_bytes = ? WHERE id = ?", (sizeBytes, fileId)
        )
        self.conexion.commit()

    def borrar(self, fileId: int) -> None:
        """Borra el fichero (y en cascada sus permisos) y confirma."""
        self.conexion.execute("DELETE FROM files WHERE id = ?", (fileId,))
        self.conexion.commit()

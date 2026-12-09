"""Repositorio de usuarios."""

from __future__ import annotations

import sqlite3


class RepositorioUsuarios:
    """Acceso a la tabla `users`.

    Args:
        conexion: Conexión SQLite; el repositorio no la abre ni la cierra.
    """

    def __init__(self, conexion: sqlite3.Connection) -> None:
        self.conexion = conexion

    def porId(self, userId: int | str) -> sqlite3.Row | None:
        """Usuario por id, o None."""
        return self.conexion.execute(
            "SELECT * FROM users WHERE id = ?", (userId,)
        ).fetchone()

    def porNombre(self, username: str) -> sqlite3.Row | None:
        """Usuario por nombre exacto, o None."""
        return self.conexion.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()

    def existeAdmin(self) -> bool:
        """Si hay al menos una cuenta de administración."""
        fila = self.conexion.execute(
            "SELECT 1 FROM users WHERE is_admin = 1 LIMIT 1"
        ).fetchone()
        return fila is not None

    def crear(self, username: str, passwordHash: str, esAdmin: bool,
              debeCambiarPassword: bool) -> int:
        """Inserta un usuario y confirma.

        Returns:
            El id del usuario creado.

        Raises:
            sqlite3.IntegrityError: Si el nombre ya existe.
        """
        cursor = self.conexion.execute(
            "INSERT INTO users (username, password_hash, is_admin, must_change_password) "
            "VALUES (?, ?, ?, ?)",
            (username, passwordHash, int(esAdmin), int(debeCambiarPassword)),
        )
        self.conexion.commit()
        return cursor.lastrowid

    def cambiarPassword(self, userId: int, passwordHash: str,
                        debeCambiarPassword: bool) -> None:
        """Sustituye el hash de la contraseña y confirma."""
        self.conexion.execute(
            "UPDATE users SET password_hash = ?, must_change_password = ? WHERE id = ?",
            (passwordHash, int(debeCambiarPassword), userId),
        )
        self.conexion.commit()

    def borrarNoAdmin(self, userId: int) -> bool:
        """Borra un usuario que no sea administrador y confirma.

        Returns:
            True si se borró alguna fila.
        """
        cursor = self.conexion.execute(
            "DELETE FROM users WHERE id = ? AND is_admin = 0", (userId,)
        )
        self.conexion.commit()
        return cursor.rowcount > 0

    def todos(self) -> list[sqlite3.Row]:
        """Todos los usuarios, administradores primero."""
        return self.conexion.execute(
            "SELECT * FROM users ORDER BY is_admin DESC, username"
        ).fetchall()

    def otros(self, excluirId: int) -> list[sqlite3.Row]:
        """Id y nombre de todos menos `excluirId`, por nombre."""
        return self.conexion.execute(
            "SELECT id, username FROM users WHERE id != ? ORDER BY username", (excluirId,)
        ).fetchall()

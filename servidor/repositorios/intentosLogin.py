"""Repositorio de intentos de login fallidos."""

from __future__ import annotations

import sqlite3

# Recorta el nombre guardado: el campo lo escribe cualquiera y no hace falta
# más para reconocer un ataque en el registro.
LONGITUD_MAXIMA_USERNAME = 150


class RepositorioIntentosLogin:
    """Acceso a la tabla `login_attempts`.

    Las fechas se guardan como ISO 8601 en UTC con zona, así que comparar las
    cadenas equivale a comparar instantes y el índice (ip, attempted_at) sirve
    para todas las consultas.

    Args:
        conexion: Conexión SQLite; el repositorio no la abre ni la cierra.
    """

    def __init__(self, conexion: sqlite3.Connection) -> None:
        self.conexion = conexion

    def resumenDesde(self, ip: str, desdeIso: str) -> tuple[int, str | None]:
        """Cuántos fallos tiene la IP desde `desdeIso` y cuándo fue el primero.

        Una sola fila agregada en vez de traer todos los intentos: con un
        ataque en marcha puede haber cientos por IP.

        Returns:
            (número de intentos, fecha ISO del más antiguo o None).
        """
        fila = self.conexion.execute(
            "SELECT COUNT(*) AS total, MIN(attempted_at) AS primero "
            "FROM login_attempts WHERE ip = ? AND attempted_at >= ?",
            (ip, desdeIso),
        ).fetchone()
        return fila["total"], fila["primero"]

    def registrar(self, ip: str, username: str, cuandoIso: str, purgarAntesDe: str) -> None:
        """Apunta un fallo y purga los que ya salieron de la ventana.

        La purga va aquí, en la escritura, y no en la comprobación: así un
        login correcto o una comprobación no escriben nunca en la base de
        datos, y la tabla sigue sin crecer sin fin sin una tarea aparte.
        """
        self.conexion.execute(
            "DELETE FROM login_attempts WHERE attempted_at < ?", (purgarAntesDe,)
        )
        self.conexion.execute(
            "INSERT INTO login_attempts (ip, username, attempted_at) VALUES (?, ?, ?)",
            (ip, username[:LONGITUD_MAXIMA_USERNAME], cuandoIso),
        )
        self.conexion.commit()

    def limpiar(self, ip: str) -> None:
        """Olvida los fallos de una IP (tras un login correcto)."""
        self.conexion.execute("DELETE FROM login_attempts WHERE ip = ?", (ip,))
        self.conexion.commit()

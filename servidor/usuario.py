"""Modelo de usuario para Flask-Login."""

from __future__ import annotations

import sqlite3

from flask_login import UserMixin


class User(UserMixin):
    """Usuario con sesión, construido a partir de una fila de `users`.

    Args:
        row: Fila de la tabla `users`.
    """

    def __init__(self, row: sqlite3.Row) -> None:
        self.id = row["id"]
        self.username = row["username"]
        self.is_admin = bool(row["is_admin"])
        self.must_change_password = bool(row["must_change_password"])

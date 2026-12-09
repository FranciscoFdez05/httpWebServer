"""Piezas compartidas por los blueprints."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from functools import wraps
from typing import TypeVar

from flask import abort
from flask_login import current_user, login_required

from servidor.contexto import contexto, repoFicheros
from servidor.servicios.autenticacion import validarPassword

Vista = TypeVar("Vista", bound=Callable)


def soloAdmin(vista: Vista) -> Vista:
    """Exige sesión iniciada y cuenta de administración (403 si no lo es).

    Sustituye al `if not current_user.is_admin: abort(403)` que se repetía al
    principio de cada vista de administración.
    """
    @wraps(vista)
    def envoltura(*args, **kwargs):
        if not current_user.is_admin:
            abort(403)
        return vista(*args, **kwargs)

    return login_required(envoltura)  # type: ignore[return-value]


def ficheroOAbortar(fileId: int) -> sqlite3.Row:
    """Fila del fichero, o un 404 si no existe."""
    fila = repoFicheros().porId(fileId)
    if fila is None:
        abort(404)
    return fila


def motivoPasswordInvalida(password: str, username: str = "") -> str | None:
    """Valida una contraseña con la longitud mínima vigente en este momento."""
    minimo = contexto().ajustes.longitudMinimaPassword()
    return validarPassword(password, username, minimo)

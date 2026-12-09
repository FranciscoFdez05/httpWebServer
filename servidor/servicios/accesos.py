"""Quién puede ver y gestionar cada fichero, y cómo se interpreta el formulario
de visibilidad."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from typing import Protocol

from servidor.repositorios import RepositorioFicheros

PUBLICO = "public"
PRIVADO = "private"
OPCION_SOLO_YO = "private_me"
OPCION_SELECCION = "private_select"


class UsuarioActual(Protocol):
    """Lo que estas reglas necesitan saber del usuario (Flask-Login o un test)."""

    is_authenticated: bool
    is_admin: bool
    id: int


def visibilidadDeOpcion(opcion: str) -> str:
    """Traduce la opción del formulario a la columna `visibility`."""
    return PUBLICO if opcion == PUBLICO else PRIVADO


def opcionActual(visibility: str, compartidos: set[int]) -> str:
    """Opción del formulario que corresponde al estado guardado."""
    if visibility == PUBLICO:
        return PUBLICO
    return OPCION_SELECCION if compartidos else OPCION_SOLO_YO


def idsParaCompartir(opcion: str, seleccionados: Iterable[str], autorId: int) -> list[int]:
    """Ids válidos con los que compartir, según la opción elegida.

    Solo cuenta con "private_select"; descarta lo que no sea un número y al
    propio autor, que ya tiene acceso.
    """
    if opcion != OPCION_SELECCION:
        return []
    ids = {int(valor) for valor in seleccionados if valor.isdigit()}
    ids.discard(autorId)
    return sorted(ids)


def puedeGestionar(usuario: UsuarioActual, fichero: sqlite3.Row) -> bool:
    """Autor o administración: puede cambiar permisos y limpiar metadatos."""
    return usuario.is_authenticated and (
        usuario.is_admin or usuario.id == fichero["uploader_id"]
    )


def puedeVer(usuario: UsuarioActual, fichero: sqlite3.Row,
             repositorio: RepositorioFicheros) -> bool:
    """Si el usuario puede descargar o previsualizar el fichero."""
    if fichero["visibility"] == PUBLICO:
        return True
    if not usuario.is_authenticated:
        return False
    if puedeGestionar(usuario, fichero):
        return True
    return repositorio.estaCompartido(fichero["id"], usuario.id)

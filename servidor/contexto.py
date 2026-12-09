"""Estado compartido de una aplicación y accesos rápidos desde las rutas.

Todo lo que antes eran globales de app.py (configuración, servicio TLS,
versión) cuelga ahora de `app.extensions["servidor"]`. Cada aplicación creada
con `crearApp` tiene el suyo, así que dos aplicaciones en el mismo proceso
(los tests) no se pisan.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from flask import current_app, request

import tls
from servidor.config import AjustesDinamicos, ConfigServidor
from servidor.db import obtenerDb
from servidor.repositorios import (
    RepositorioFicheros,
    RepositorioIntentosLogin,
    RepositorioUsuarios,
)
from servidor.servicios.version import ComprobadorVersion

CLAVE_EXTENSION = "servidor"


@dataclass
class ContextoServidor:
    """Dependencias de la aplicación, creadas una vez en `crearApp`.

    Attributes:
        config: Configuración fija del proceso.
        ajustes: Ajustes que se cambian desde la web.
        tls: Servicio del HTTPS con Caddy.
        version: Versión del código en marcha.
        comprobadorVersion: Consulta de la versión publicada.
    """

    config: ConfigServidor
    ajustes: AjustesDinamicos
    tls: tls.ServicioTls
    version: str
    comprobadorVersion: ComprobadorVersion
    _adminConfirmado: bool = False
    _cerrojo: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def hayAdmin(self) -> bool:
        """Si existe ya una cuenta de administración.

        Se comprobaba con una consulta en CADA petición. Una vez que existe no
        puede desaparecer (el borrado de usuarios excluye a los
        administradores), así que basta con confirmarlo una vez por proceso.
        """
        if self._adminConfirmado:
            return True
        if RepositorioUsuarios(obtenerDb()).existeAdmin():
            with self._cerrojo:
                self._adminConfirmado = True
            return True
        return False


def contexto() -> ContextoServidor:
    """Contexto de la aplicación en curso."""
    return current_app.extensions[CLAVE_EXTENSION]


def repoUsuarios() -> RepositorioUsuarios:
    """Repositorio de usuarios sobre la conexión de la petición."""
    return RepositorioUsuarios(obtenerDb())


def repoFicheros() -> RepositorioFicheros:
    """Repositorio de ficheros sobre la conexión de la petición."""
    return RepositorioFicheros(obtenerDb())


def repoIntentos() -> RepositorioIntentosLogin:
    """Repositorio de intentos de login sobre la conexión de la petición."""
    return RepositorioIntentosLogin(obtenerDb())


def ipCliente() -> str:
    """IP de origen de la petición (ya corregida por ProxyFix si procede)."""
    return request.remote_addr or "desconocida"

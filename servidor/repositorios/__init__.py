"""Repositorios: todo el SQL de la aplicación, agrupado por tabla.

Cada repositorio recibe la conexión ya abierta (inyección de dependencias), así
que la misma clase sirve para la conexión por petición de Flask y para una
conexión suelta en un test.
"""

from servidor.repositorios.ficheros import RepositorioFicheros
from servidor.repositorios.intentosLogin import RepositorioIntentosLogin
from servidor.repositorios.usuarios import RepositorioUsuarios

__all__ = ["RepositorioFicheros", "RepositorioIntentosLogin", "RepositorioUsuarios"]

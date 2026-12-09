"""Petición con subida directa al disco y límite de tamaño por petición.

Werkzeug, por su cuenta, escribe cada fichero que llega en un temporal del
sistema y luego lo copia al destino en trozos de 16 KB. Son dos escrituras
completas del fichero (y una lectura entera de más) para algo que puede
ocupar varios GB: en una LAN rápida el cuello de botella pasa a ser el disco,
no la red, y la subida va a la mitad de lo que podría.

Aquí el temporal se crea YA en el directorio de subidas, así que está en el
mismo sistema de ficheros que el destino final y guardar es un rename: cero
bytes copiados.
"""

from __future__ import annotations

import logging
import os
import tempfile

from flask import Request as PeticionBase
from flask import current_app, g
from werkzeug.datastructures import FileStorage

from servidor.servicios.almacenamiento import PREFIJO_TEMPORAL

log = logging.getLogger("httpWebServer")

CLAVE_TEMPORALES = "temporales_de_subida"
BUFFER_COPIA = 1024 * 1024


class PeticionConSubidaDirecta(PeticionBase):
    """Petición de Flask con dos cambios: temporales en el directorio de
    subidas y un límite de tamaño propio de cada petición.

    El límite se fija en `limiteBytes` desde un before_request. Antes se
    escribía en app.config["MAX_CONTENT_LENGTH"], que es compartido por todos
    los hilos de waitress: una subida desde la LAN (sin límite) y otra de
    fuera (con límite) atendidas a la vez podían quedarse cada una con el
    límite de la otra. Flask 3.1 ya permite fijarlo por petición, pero
    requirements.txt fija la 3.0, así que se resuelve aquí para las dos.
    """

    limiteBytes: int | None = None
    _limiteFijado: bool = False

    @property
    def max_content_length(self) -> int | None:  # noqa: D401 - nombre de Werkzeug
        """Límite de la petición si se fijó; si no, el de la configuración."""
        if self._limiteFijado:
            return self.limiteBytes
        return super().max_content_length

    @max_content_length.setter
    def max_content_length(self, valor: int | None) -> None:
        self.fijarLimite(valor)

    def fijarLimite(self, limiteBytes: int | None) -> None:
        """Fija el tope de tamaño del cuerpo para ESTA petición (None = sin tope)."""
        self.limiteBytes = limiteBytes
        self._limiteFijado = True

    def _get_file_stream(self, total_content_length, content_type,
                         filename=None, content_length=None):
        if not filename:
            # Un campo normal del formulario (visibility, csrf_token…): sigue
            # yendo en memoria como siempre.
            return super()._get_file_stream(
                total_content_length, content_type, filename, content_length
            )
        uploadDir = current_app.extensions["servidor"].config.uploadDir
        descriptor, rutaTemporal = tempfile.mkstemp(dir=uploadDir, prefix=PREFIJO_TEMPORAL)
        # Se cierra el descriptor y se vuelve a abrir por ruta: un fichero
        # abierto con os.fdopen tiene como .name el número del descriptor, y
        # es por .name por donde guardar_subida averigua que puede renombrar
        # en vez de copiar.
        os.close(descriptor)
        flujo = open(rutaTemporal, "rb+")  # noqa: SIM115 - se cierra en el teardown
        # Si la subida se corta a la mitad (el navegador cancela, la red se
        # cae, el límite de tamaño la rechaza) nadie llegará a renombrar este
        # fichero: se apunta para cerrarlo y borrarlo al terminar la petición.
        g.setdefault(CLAVE_TEMPORALES, []).append(flujo)
        return flujo


def guardarSubida(archivo: FileStorage, destino: str) -> None:
    """Deja en `destino` el fichero recibido, sin copiarlo si se puede evitar.

    Args:
        archivo: Fichero del formulario.
        destino: Ruta final dentro del directorio de subidas.
    """
    flujo = archivo.stream
    origen = getattr(flujo, "name", None)
    if isinstance(origen, str) and os.path.dirname(origen) == os.path.dirname(destino):
        # Cerrar antes de renombrar no es opcional: en Windows, mover o borrar
        # un fichero con un descriptor abierto encima falla.
        flujo.close()
        os.replace(origen, destino)
        # mkstemp crea con 600; los ficheros que escribía save() quedaban en
        # 644. Se iguala para no dejar el volumen con dos permisos distintos
        # según la versión con la que se subió cada cosa.
        os.chmod(destino, 0o644)
        pendientes = g.get(CLAVE_TEMPORALES)
        if pendientes and flujo in pendientes:
            pendientes.remove(flujo)      # ya no hay nada que limpiar al final
        return

    # Camino de reserva: si algún día Werkzeug deja de usar este gancho, o la
    # parte venía en memoria por ser diminuta, se copia como siempre. El búfer
    # de 1 MB en vez de los 16 KB de la biblioteca ahorra la mayor parte de las
    # llamadas al sistema en un fichero grande.
    archivo.save(destino, buffer_size=BUFFER_COPIA)


def borrarTemporalesDeSubida(exc: BaseException | None = None) -> None:
    """Cierra la petición sin dejar basura.

    Una subida que termina bien renombra su temporal y no deja nada que
    borrar; una que se corta (cancelada, red caída, rechazada por tamaño) sí,
    y esos bytes ya escritos ocupan disco hasta que alguien los encuentre.
    """
    for flujo in g.pop(CLAVE_TEMPORALES, []):
        try:
            flujo.close()
        except OSError as error:
            log.debug("No se pudo cerrar el temporal %s: %s", flujo.name, error)
        try:
            os.remove(flujo.name)
        except OSError:
            # En Windows también salta aquí si algo mantiene el fichero
            # abierto. El barrido de arranque lo recogerá más adelante.
            log.debug("Temporal %s pendiente para el barrido de arranque", flujo.name)

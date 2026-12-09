"""Recepción de subidas: comprobación de disco y cuota, registro y permisos."""

from __future__ import annotations

import logging
import mimetypes
import os
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from werkzeug.utils import secure_filename

from servidor.errores import ErrorSubida
from servidor.repositorios import RepositorioFicheros
from servidor.servicios import accesos
from servidor.servicios.almacenamiento import MB, borrarDeDisco, espacioLibreMb
from servidor.servicios.autenticacion import ahora

log = logging.getLogger("httpWebServer")

MIME_POR_DEFECTO = "application/octet-stream"


class ArchivoSubido(Protocol):
    """Lo que el servicio usa de un FileStorage de Werkzeug."""

    filename: str | None


GuardarArchivo = Callable[[ArchivoSubido, str], None]


@dataclass(frozen=True)
class ResultadoSubida:
    """Resultado de una subida de uno o varios ficheros.

    Attributes:
        subidos: Ficheros guardados y registrados.
        interrumpido: Motivo por el que se cortó antes de terminar, o None.
    """

    subidos: int
    interrumpido: str | None = None


class ServicioSubidas:
    """Guarda en disco y registra los ficheros de una petición de subida.

    Args:
        repositorio: Repositorio de ficheros (transacción de la petición).
        uploadDir: Directorio de subidas.
        guardar: Función que deja un archivo recibido en una ruta (inyectada:
            en producción renombra el temporal de la petición; en un test
            puede escribir bytes sin más).
        discoReservadoMb: MB que siempre deben quedar libres.
        cuotaUsuarioMb: Cuota por usuario; 0 es sin cuota.
        espacioLibre: Función que da los MB libres; inyectable para tests.
    """

    def __init__(self, repositorio: RepositorioFicheros, uploadDir: str,
                 guardar: GuardarArchivo, discoReservadoMb: int, cuotaUsuarioMb: int,
                 espacioLibre: Callable[[str], int | None] = espacioLibreMb) -> None:
        self.repositorio = repositorio
        self.uploadDir = uploadDir
        self.guardar = guardar
        self.reserva = discoReservadoMb
        self.cuota = cuotaUsuarioMb
        self.espacioLibre = espacioLibre

    def _hayDiscoLibre(self) -> bool:
        libre = self.espacioLibre(self.uploadDir)
        return libre is None or libre > self.reserva

    def comprobarDiscoAntesDeEmpezar(self) -> None:
        """Antes de aceptar nada: si el disco ya está al límite, mejor decirlo
        que empezar a escribir y dejar el volumen sin sitio ni para que la
        base de datos pueda registrar lo que acaba de pasar.

        Raises:
            ErrorSubida: Si no queda más que la reserva.
        """
        if not self._hayDiscoLibre():
            log.error("Subida rechazada: solo quedan %s MB libres",
                      self.espacioLibre(self.uploadDir))
            raise ErrorSubida("No hay espacio suficiente en el servidor. Avisa al administrador.")

    def subir(self, archivos: Sequence[ArchivoSubido], uploaderId: int,
              opcionVisibilidad: str, seleccionados: Sequence[str]) -> ResultadoSubida:
        """Guarda y registra los archivos en una sola transacción.

        Si un fichero no cabe (disco o cuota) se para ahí: lo ya guardado se
        queda, porque rehacer una subida entera porque el último fichero no
        cabía sería peor que decir exactamente dónde se cortó. Si algo falla
        de forma inesperada, se deshace la transacción y se borra del disco
        todo lo escrito en esta petición, para no dejar ficheros sin fila.

        Raises:
            ErrorSubida: Si el disco ya estaba lleno antes de empezar.
        """
        self.comprobarDiscoAntesDeEmpezar()
        visibility = accesos.visibilidadDeOpcion(opcionVisibilidad)
        compartirCon = accesos.idsParaCompartir(opcionVisibilidad, seleccionados, uploaderId)
        uploadedAt = ahora().isoformat()
        # Lo ocupado se consulta una vez y se va sumando; antes se repetía la
        # consulta por cada fichero de la misma petición.
        usadoBytes = self.repositorio.bytesDeUsuario(uploaderId) if self.cuota > 0 else 0
        escritos: list[str] = []
        interrumpido = None
        try:
            for archivo in archivos:
                originalName = secure_filename(archivo.filename or "")
                if not originalName:
                    continue
                storedName = f"{uuid.uuid4().hex}_{originalName}"
                destino = os.path.join(self.uploadDir, storedName)
                self.guardar(archivo, destino)
                escritos.append(storedName)
                sizeBytes = os.path.getsize(destino)

                interrumpido = self._motivoDeRechazo(originalName, usadoBytes + sizeBytes)
                if interrumpido:
                    borrarDeDisco(self.uploadDir, storedName)
                    escritos.pop()
                    break
                usadoBytes += sizeBytes
                self._registrar(originalName, storedName, uploaderId, visibility,
                                uploadedAt, sizeBytes, compartirCon)
            self.repositorio.confirmar()
        except BaseException:
            self.repositorio.deshacer()
            for storedName in escritos:
                borrarDeDisco(self.uploadDir, storedName)
            raise
        return ResultadoSubida(len(escritos), interrumpido)

    def _motivoDeRechazo(self, originalName: str, usadoBytes: int) -> str | None:
        """El tamaño real solo se conoce cuando el fichero ya está escrito
        (el navegador no lo anuncia de forma fiable), así que la cuota y
        la reserva de disco se comprueban aquí y se deshace lo escrito si
        se han pasado. Deshacerlo es lo que evita que un rechazo deje
        basura ocupando sitio."""
        if not self._hayDiscoLibre():
            return f"«{originalName}» no cabe: el servidor debe mantener {self.reserva} MB libres."
        if self.cuota > 0 and usadoBytes / MB > self.cuota:
            return (f"«{originalName}» supera tu cuota de {self.cuota} MB. "
                    "Borra algún archivo antes de subir más.")
        return None

    def _registrar(self, originalName: str, storedName: str, uploaderId: int,
                   visibility: str, uploadedAt: str, sizeBytes: int,
                   compartirCon: list[int]) -> None:
        # Never trust the client-supplied Content-Type for the stored mime_type:
        # it drives what gets rendered inline in the browser (see is_previewable),
        # so it must be derived server-side from the filename instead.
        mimeType = mimetypes.guess_type(originalName)[0] or MIME_POR_DEFECTO
        fileId = self.repositorio.insertar(originalName, storedName, uploaderId,
                                           visibility, uploadedAt, sizeBytes, mimeType)
        if visibility == accesos.PRIVADO and compartirCon:
            self.repositorio.anadirCompartidos(fileId, compartirCon)

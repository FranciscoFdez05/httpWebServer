"""Operaciones sobre el directorio de subidas y utilidades de presentación."""

from __future__ import annotations

import logging
import os
import shutil
import time

log = logging.getLogger("httpWebServer")

MB = 1024 * 1024

# El prefijo con punto distingue un temporal de subida de un fichero subido de
# verdad (nada del código lista este directorio, pero un punto delante lo deja
# claro para quien mire el volumen).
PREFIJO_TEMPORAL = ".subiendo-"
PREFIJO_LIMPIEZA = ".limpiando_"

# Una hora de margen: con varios workers, otro proceso puede estar
# recibiendo ahora mismo una subida larga en su propio temporal.
EDAD_MINIMA_HUERFANO_S = 3600

# Explicit allowlist of MIME types that are safe to render inline (never
# includes text/html, xml, or svg, which could execute script if previewed
# same-origin). The client-supplied upload Content-Type is never trusted for
# this decision — mime_type is always derived server-side from the filename.
SAFE_PREVIEW_MIME_TYPES = frozenset({
    "application/pdf",
    "image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp",
    "image/tiff", "image/x-icon",
    "audio/mpeg", "audio/ogg", "audio/wav", "audio/webm", "audio/aac", "audio/flac",
    "video/mp4", "video/webm", "video/ogg", "video/quicktime",
    "text/plain",
})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif"})
MIME_PDF = "application/pdf"

_UNIDADES = ("B", "KB", "MB", "GB", "TB")


def espacioLibreMb(uploadDir: str) -> int | None:
    """MB libres en el volumen de subidas, o None si no se puede saber."""
    try:
        return shutil.disk_usage(uploadDir).free // MB
    except OSError:
        return None


def borrarDeDisco(uploadDir: str, storedName: str) -> bool:
    """Borra un fichero subido sin reventar si ya no está.

    Que falte no es un error: puede haberse borrado a mano, o haber fallado una
    subida a medias. Lo que sí importa es que un fallo aquí no deje la petición
    a medio hacer cuando la fila ya se ha borrado de la base de datos.

    Returns:
        True si se borró el fichero.
    """
    ruta = os.path.join(uploadDir, storedName)
    try:
        os.remove(ruta)
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        log.warning("No se pudo borrar %s: %s", ruta, exc)
        return False


def limpiarTemporalesHuerfanos(uploadDir: str, ahoraS: float | None = None) -> int:
    """Barrido de arranque: si el proceso murió a media subida, el temporal se
    quedó ahí ocupando sitio y ya no lo va a reclamar nadie.

    Args:
        uploadDir: Directorio de subidas.
        ahoraS: Hora actual en segundos de época; inyectable para tests.

    Returns:
        Cuántos temporales se borraron.
    """
    ahoraS = time.time() if ahoraS is None else ahoraS
    borrados = 0
    try:
        entradas = os.scandir(uploadDir)
    except OSError:
        return 0
    # scandir y no listdir + getmtime: la fecha sale de la misma llamada al
    # sistema que lista el directorio, sin un stat extra por fichero.
    with entradas:
        for entrada in entradas:
            if not entrada.name.startswith((PREFIJO_TEMPORAL, PREFIJO_LIMPIEZA)):
                continue
            try:
                if ahoraS - entrada.stat().st_mtime < EDAD_MINIMA_HUERFANO_S:
                    continue
                os.remove(entrada.path)
                borrados += 1
                log.info("Temporal de subida huérfano borrado: %s", entrada.name)
            except OSError as exc:
                log.debug("No se pudo revisar el temporal %s: %s", entrada.name, exc)
    return borrados


def humanSize(numBytes: int | float) -> str:
    """Tamaño legible: 512 B, 1.5 KB, 3.2 GB…

    Example:
        >>> humanSize(1536)
        '1.5 KB'
    """
    tamano = float(numBytes)
    for unidad in _UNIDADES:
        if tamano < 1024 or unidad == _UNIDADES[-1]:
            return f"{tamano:.0f} {unidad}" if unidad == "B" else f"{tamano:.1f} {unidad}"
        tamano /= 1024
    raise AssertionError("inalcanzable")


def isPreviewable(mimeType: str) -> bool:
    """Si el tipo se puede mostrar en el navegador sin riesgo."""
    return mimeType in SAFE_PREVIEW_MIME_TYPES


def supportsMetadataRemoval(originalName: str, mimeType: str) -> bool:
    """Si se le pueden quitar los metadatos (imágenes y PDF)."""
    extension = os.path.splitext(originalName)[1].lower()
    return extension in IMAGE_EXTENSIONS or mimeType == MIME_PDF

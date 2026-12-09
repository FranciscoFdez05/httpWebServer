"""Eliminación de metadatos de imágenes y PDF.

Patrón Strategy: cada tipo de fichero tiene su función de limpieza con la
misma firma (origen, destino) y `limpiarMetadatos` elige cuál aplicar. Añadir
un tipo nuevo es añadir una función y una entrada en `_estrategiaPara`, sin
tocar la parte delicada (temporal + sustitución atómica).
"""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Callable

from PIL import Image
from pypdf import PdfReader, PdfWriter

from servidor.errores import ErrorMetadatos, TipoNoSoportado
from servidor.servicios.almacenamiento import IMAGE_EXTENSIONS, MIME_PDF, PREFIJO_LIMPIEZA

log = logging.getLogger("httpWebServer")

Limpiador = Callable[[str, str], None]

# Pillow y pypdf procesan aquí ficheros subidos por usuarios, y con uno dañado
# a propósito pueden lanzar casi cualquier cosa (KeyError, TypeError o
# IndexError desde el interior del parser, no solo sus errores propios). Se
# captura Exception a conciencia: el fallo se registra con su causa y el
# original queda intacto, que es lo único que importa en este punto.
ERRORES_DE_LIMPIEZA = (Exception,)


def limpiarImagen(origen: str, destino: str) -> None:
    """Reescribe la imagen solo con sus píxeles (y la paleta, si la tiene).

    `tobytes`/`frombytes` copian el búfer de píxeles tal cual. La versión
    anterior pasaba por `list(image.getdata())`, que crea una tupla de Python
    por píxel: una foto de 24 megapíxeles ocupaba varios GB de RAM y tardaba
    segundos solo en convertirse.
    """
    with Image.open(origen) as imagen:
        formato = imagen.format
        limpia = Image.frombytes(imagen.mode, imagen.size, imagen.tobytes())
        if imagen.mode == "P":
            limpia.putpalette(imagen.getpalette())
        # Sin format explícito, Pillow lo deduce de la extensión del
        # destino, y el temporal no tiene ninguna.
        limpia.save(destino, format=formato)


def limpiarPdf(origen: str, destino: str) -> None:
    """Copia las páginas del PDF a uno nuevo sin el diccionario de información."""
    lector = PdfReader(origen)
    escritor = PdfWriter()
    for pagina in lector.pages:
        escritor.add_page(pagina)
    escritor.add_metadata({})
    with open(destino, "wb") as salida:
        escritor.write(salida)


def _estrategiaPara(originalName: str, mimeType: str) -> Limpiador:
    """Elige el limpiador según la extensión y el tipo MIME.

    Raises:
        TipoNoSoportado: Si el fichero no es una imagen ni un PDF.
    """
    extension = os.path.splitext(originalName)[1].lower()
    if extension in IMAGE_EXTENSIONS:
        return limpiarImagen
    if mimeType == MIME_PDF:
        return limpiarPdf
    raise TipoNoSoportado("Este tipo de archivo no soporta eliminación de metadatos.")


def limpiarMetadatos(rutaFichero: str, originalName: str, mimeType: str) -> int:
    """Quita los metadatos del fichero sin arriesgar el original.

    Se escribe en un temporal del MISMO directorio y solo al final se sustituye
    el original con os.replace, que es atómico. Antes se reescribía el fichero
    en el sitio: si Pillow o pypdf fallaban a media escritura —un JPEG con el
    final truncado, un PDF cifrado—, el archivo del usuario quedaba destruido
    y el mensaje de error llegaba cuando ya no había nada que salvar.
    Mismo directorio porque os.replace solo es atómico dentro de un sistema de
    ficheros, y /tmp puede estar en otro.

    Args:
        rutaFichero: Ruta del fichero en disco.
        originalName: Nombre original, para decidir por la extensión.
        mimeType: Tipo MIME guardado.

    Returns:
        El tamaño en bytes del fichero ya limpio.

    Raises:
        TipoNoSoportado: Si el tipo no admite limpieza.
        ErrorMetadatos: Si la limpieza falla; el original queda intacto.
    """
    limpiador = _estrategiaPara(originalName, mimeType)
    descriptor, rutaTemporal = tempfile.mkstemp(
        dir=os.path.dirname(rutaFichero), prefix=PREFIJO_LIMPIEZA
    )
    os.close(descriptor)
    try:
        limpiador(rutaFichero, rutaTemporal)
        os.replace(rutaTemporal, rutaFichero)
    except ERRORES_DE_LIMPIEZA as exc:
        log.warning("Fallo al limpiar metadatos de %s: %s", os.path.basename(rutaFichero), exc)
        _borrarSinFallar(rutaTemporal)
        raise ErrorMetadatos(
            "No se pudieron eliminar los metadatos de este archivo. "
            "El original no se ha modificado."
        ) from exc
    return os.path.getsize(rutaFichero)


def _borrarSinFallar(ruta: str) -> None:
    try:
        os.remove(ruta)
    except OSError as exc:
        # El barrido de arranque recoge los .limpiando_ que se queden.
        log.debug("No se pudo borrar el temporal %s: %s", ruta, exc)

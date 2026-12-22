"""Gestión de archivos ya subidos: renombrar, editar texto, reemplazar y lotes.

Lógica sin Flask: app.py comprueba permisos, lee el formulario y traduce las
excepciones a mensajes; aquí solo se decide qué es válido y se escribe en el
disco. Así los casos límite (nombres peligrosos, saltos de línea, cuota) se
prueban sin levantar la aplicación.
"""

from __future__ import annotations

import mimetypes
import os
import tempfile
from collections.abc import Callable, Iterable
from typing import Protocol

from werkzeug.utils import secure_filename

MB = 1024 * 1024
MIME_POR_DEFECTO = "application/octet-stream"

# Límite de sistemas de ficheros habituales (ext4, NTFS) para un nombre. El
# nombre original no va al disco tal cual, pero sí en Content-Disposition y en
# la URL de wget, y un nombre de varios KB no aporta nada.
LONGITUD_MAXIMA_NOMBRE = 255

# Cuántos archivos se aceptan en una acción en lote. Muy por encima de lo que
# se selecciona a mano, y lejos del límite de parámetros de SQLite.
MAX_IDS_LOTE = 1000

ACCION_BORRAR = "delete"
ACCION_PUBLICO = "public"
ACCION_PRIVADO = "private"
ACCION_MOVER = "move"
ACCIONES_LOTE = frozenset({ACCION_BORRAR, ACCION_PUBLICO, ACCION_PRIVADO, ACCION_MOVER})

# mimetypes depende de la tabla del sistema operativo: en Windows ".md" o
# ".yaml" no tienen tipo y en Linux sí. Por eso, además de text/*, se aceptan
# tipos y extensiones concretos que son texto aunque no lo digan.
TIPOS_TEXTO = frozenset({
    "application/json", "application/xml", "application/javascript",
    "application/x-javascript", "application/x-sh", "application/x-csh",
    "application/x-yaml", "application/yaml", "application/toml",
    "application/sql", "application/x-sql", "application/x-httpd-php",
    "application/x-python-code",
})
EXTENSIONES_TEXTO = frozenset({
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".log", ".json",
    ".xml", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf", ".properties",
    ".env", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".py", ".js",
    ".mjs", ".ts", ".tsx", ".jsx", ".vue", ".css", ".scss", ".html", ".htm",
    ".sql", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".kt", ".go", ".rs",
    ".rb", ".php", ".pl", ".lua", ".r", ".swift", ".dockerfile", ".gitignore",
    ".srt", ".vtt",
})


class ErrorGestion(Exception):
    """Operación sobre un archivo que no se puede hacer.

    Args:
        mensaje: Texto listo para mostrar al usuario.
    """

    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


def mimeDeNombre(nombre: str) -> str:
    """Tipo MIME deducido del nombre, nunca del cliente.

    El tipo guardado decide qué se previsualiza en línea, así que se calcula
    siempre en el servidor, igual que en la subida.
    """
    return mimetypes.guess_type(nombre)[0] or MIME_POR_DEFECTO


def extension(nombre: str) -> str:
    """Extensión en minúsculas, con el punto ('' si no tiene)."""
    return os.path.splitext(nombre)[1].lower()


def nombreValido(propuesto: str) -> str:
    """Sanea un nombre nuevo para un archivo.

    Args:
        propuesto: Lo que escribió el usuario.

    Returns:
        El nombre saneado con las mismas reglas que la subida.

    Raises:
        ErrorGestion: Si queda vacío o es demasiado largo.

    Example:
        >>> nombreValido("../../etc/informe final.pdf")
        'etc_informe_final.pdf'
    """
    nombre = secure_filename((propuesto or "").strip())
    if not nombre:
        raise ErrorGestion("El nombre no es válido. Usa letras, números, puntos o guiones.")
    if len(nombre) > LONGITUD_MAXIMA_NOMBRE:
        raise ErrorGestion(f"El nombre no puede superar {LONGITUD_MAXIMA_NOMBRE} caracteres.")
    return nombre


def esTipoTexto(nombre: str, mimeType: str) -> bool:
    """Si por su tipo o su extensión el archivo es texto editable."""
    return (
        mimeType.startswith("text/")
        or mimeType in TIPOS_TEXTO
        or extension(nombre) in EXTENSIONES_TEXTO
    )


def motivoNoEditable(nombre: str, mimeType: str, sizeBytes: int, maxBytes: int) -> str | None:
    """Por qué no se puede abrir en el editor, o None si se puede.

    Solo mira lo que ya se sabe sin leer el archivo; la codificación se
    comprueba al leerlo con `leerTexto`.
    """
    if not esTipoTexto(nombre, mimeType):
        return "Este tipo de archivo no se puede editar como texto."
    if sizeBytes > maxBytes:
        return f"El archivo supera el máximo editable en el navegador ({maxBytes // 1024} KB)."
    return None


def decodificarTexto(datos: bytes) -> str:
    """Convierte el contenido del archivo en texto para el editor.

    Se usa "utf-8" y no "utf-8-sig": si el archivo tiene BOM, el BOM viaja con
    el texto y vuelve a escribirse igual al guardar.

    Raises:
        ErrorGestion: Si es binario o no está en UTF-8. Guardarlo desde el
            editor lo corrompería.
    """
    if b"\x00" in datos:
        raise ErrorGestion("El archivo parece binario: no se puede editar como texto.")
    try:
        return datos.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ErrorGestion(
            "El archivo no está en UTF-8: editarlo aquí cambiaría su codificación."
        ) from exc


class Legible(Protocol):
    """Lo que `leerTexto` usa de un fichero: un archivo abierto o el lector
    que descifra al vuelo."""

    def read(self, tamano: int = -1) -> bytes: ...


def leerTexto(flujo: Legible, maxBytes: int) -> tuple[str, bytes]:
    """Lee un archivo para el editor, con tope de tamaño.

    El tamaño se comprueba leyendo y no solo con la base de datos: el archivo
    pudo cambiar en disco sin pasar por la aplicación. Se lee un byte de más
    para saber si se pasa sin cargarlo entero.

    Args:
        flujo: Archivo abierto en binario, o un lector que descifra.
        maxBytes: Tope del editor.

    Returns:
        El texto y los bytes originales (para conservar sus saltos de línea).

    Raises:
        ErrorGestion: Si supera el tope o no es texto UTF-8.
    """
    datos = flujo.read(maxBytes + 1)
    if len(datos) > maxBytes:
        raise ErrorGestion(f"El archivo supera el máximo editable en el navegador ({maxBytes // 1024} KB).")
    return decodificarTexto(datos), datos


def textoParaGuardar(texto: str, original: bytes) -> bytes:
    """Bytes a escribir a partir del texto del editor.

    Los navegadores envían el contenido de un <textarea> con saltos CRLF sea
    cual sea el original. Sin normalizar, guardar un script de Linux le metería
    un \\r en cada línea y dejaría de ejecutarse. Se usa el estilo del
    original: CRLF si ya lo tenía, LF en cualquier otro caso.
    """
    normalizado = texto.replace("\r\n", "\n").replace("\r", "\n")
    if b"\r\n" in original:
        normalizado = normalizado.replace("\n", "\r\n")
    return normalizado.encode("utf-8")


def comprobarEspacio(*, anteriorBytes: int, nuevoBytes: int, usadoBytes: int,
                     cuotaMb: int, libreFinalMb: int | float | None,
                     reservaMb: int) -> None:
    """Valida que un cambio de tamaño cabe en la cuota y en el disco.

    Un cambio que no hace crecer el archivo se acepta siempre: alguien por
    encima de la cuota tiene que poder recortar sus archivos para volver a
    estar dentro.

    Args:
        anteriorBytes: Tamaño actual del archivo.
        nuevoBytes: Tamaño tras el cambio.
        usadoBytes: Lo que ocupan todos los archivos del autor, este incluido.
        cuotaMb: Cuota del autor; 0 es sin cuota.
        libreFinalMb: MB libres que quedarían tras el cambio, o None si no se
            puede saber.
        reservaMb: MB que siempre deben quedar libres.

    Raises:
        ErrorGestion: Si no cabe.
    """
    if nuevoBytes <= anteriorBytes:
        return
    if libreFinalMb is not None and libreFinalMb <= reservaMb:
        raise ErrorGestion(f"No cabe: el servidor debe mantener {reservaMb} MB libres.")
    if cuotaMb > 0 and usadoBytes - anteriorBytes + nuevoBytes > cuotaMb * MB:
        raise ErrorGestion(f"El cambio supera la cuota de {cuotaMb} MB del autor del archivo.")


def escribirAtomico(directorio: str, storedName: str, datos: bytes, prefijo: str,
                    preparar: Callable[[str], None] | None = None) -> int:
    """Sustituye el contenido de un archivo sin dejarlo nunca a medias.

    Se escribe en un temporal del MISMO directorio (os.replace solo es atómico
    dentro de un sistema de ficheros) y se cambia por el original al final. Si
    algo falla, el original sigue intacto y el temporal se borra.

    Args:
        directorio: Directorio de subidas.
        storedName: Nombre del archivo en disco.
        datos: Contenido nuevo, en claro.
        prefijo: Prefijo de los temporales, uno de los que recoge el barrido
            de arranque si el proceso muere a mitad.
        preparar: Transformación del temporal antes de sustituir al original
            (cifrarlo, si el archivo es privado). Va antes del replace para
            que el contenido nunca quede en claro con el nombre definitivo.

    Returns:
        El tamaño del contenido en claro, que es el que cuenta para la cuota.

    Raises:
        OSError: Si no se pudo escribir; el original no se toca.
    """
    descriptor, rutaTemporal = tempfile.mkstemp(dir=directorio, prefix=prefijo)
    try:
        with os.fdopen(descriptor, "wb") as fichero:
            fichero.write(datos)
        if preparar is not None:
            preparar(rutaTemporal)
        # mkstemp crea con 600; el resto de archivos subidos están en 644.
        os.chmod(rutaTemporal, 0o644)
        os.replace(rutaTemporal, os.path.join(directorio, storedName))
    except BaseException:
        try:
            os.remove(rutaTemporal)
        except OSError:
            pass  # el barrido de arranque lo recogerá
        raise
    return len(datos)


def idsDeFormulario(valores: Iterable[str]) -> list[int]:
    """Ids de archivo de un formulario de lote, sin duplicados ni basura.

    Raises:
        ErrorGestion: Si no hay ninguno válido o hay demasiados.
    """
    # isascii además de isdigit: "²" es un dígito para Python pero int()
    # revienta con él.
    ids = sorted({int(valor) for valor in valores if valor.isascii() and valor.isdigit()})
    if not ids:
        raise ErrorGestion("No has seleccionado ningún archivo.")
    if len(ids) > MAX_IDS_LOTE:
        raise ErrorGestion(f"Como máximo se pueden procesar {MAX_IDS_LOTE} archivos a la vez.")
    return ids


def accionDeLote(valor: str) -> str:
    """Valida la acción pedida en un lote.

    Raises:
        ErrorGestion: Si no es una de las conocidas.
    """
    if valor not in ACCIONES_LOTE:
        raise ErrorGestion("Acción no válida.")
    return valor

"""Lectura de metadatos de ficheros con ExifTool.

Lógica sin Flask: lanza exiftool sobre un fichero y devuelve sus etiquetas ya
filtradas y agrupadas. La ruta de app.py solo comprueba permisos y traduce el
resultado (o la excepción) a JSON, y los tests pueden probar esto inyectando
un ejecutor falso en vez de necesitar exiftool instalado.
"""

import json
import logging
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

log = logging.getLogger("httpWebServer")

EJECUTABLE_POR_DEFECTO = "exiftool"

# Un vídeo de varios GB se lee en uno o dos segundos (exiftool solo recorre
# las cabeceras), así que 20 s solo se alcanzan con un fichero patológico. El
# tope existe para que ese fichero no deje un worker colgado.
TIMEOUT_SEGUNDOS = 20

# Tope de etiquetas devueltas: un PDF o un RAW pueden traer miles, y la tabla
# del modal deja de ser legible mucho antes. Se avisa al cliente si se corta.
MAX_ETIQUETAS = 500

# Grupos que no se enseñan:
# - System: ruta en disco, nombre interno (UUID), permisos y fechas del
#   sistema de ficheros del SERVIDOR. No son metadatos del archivo y revelan
#   la estructura interna del almacenamiento.
# - ExifTool: versión de exiftool y avisos internos; ruido para el usuario.
GRUPOS_OCULTOS = frozenset({"System", "ExifTool"})

# Argumentos fijos. -G1 da el grupo específico (EXIF, XMP-dc, QuickTime...),
# -s el nombre corto de la etiqueta, -j salida JSON. -charset filename=utf8
# evita que en Windows se interprete mal una ruta con acentos. "--" corta las
# opciones: la ruta nunca se podrá leer como un argumento de exiftool.
ARGUMENTOS = ("-j", "-G1", "-s", "-charset", "filename=utf8", "--")

Ejecutor = Callable[[Sequence[str], float], subprocess.CompletedProcess]


class ErrorMetadatosExif(Exception):
    """Error base al leer metadatos, con un mensaje listo para el usuario.

    Args:
        mensaje: Texto que se puede mostrar tal cual en la interfaz.
    """

    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


class ExiftoolNoDisponible(ErrorMetadatosExif):
    """exiftool no está instalado o no se encuentra en el PATH."""


class LecturaFallida(ErrorMetadatosExif):
    """exiftool se ejecutó pero no pudo leer el fichero."""


@dataclass(frozen=True)
class Etiqueta:
    """Una etiqueta de metadatos.

    Attributes:
        grupo: Grupo de exiftool (EXIF, XMP-dc, QuickTime, File...).
        nombre: Nombre corto de la etiqueta (Make, CreateDate...).
        valor: Valor ya convertido a texto.
    """

    grupo: str
    nombre: str
    valor: str


@dataclass(frozen=True)
class ResultadoMetadatos:
    """Etiquetas leídas de un fichero.

    Attributes:
        etiquetas: Etiquetas visibles, en el orden en que las da exiftool.
        recortado: True si había más de MAX_ETIQUETAS y se han descartado.
    """

    etiquetas: tuple[Etiqueta, ...]
    recortado: bool


def ejecutorSubprocess(argumentos: Sequence[str], timeout: float) -> subprocess.CompletedProcess:
    """Ejecuta exiftool como proceso hijo, sin shell.

    Args:
        argumentos: Línea de órdenes completa, ejecutable incluido.
        timeout: Segundos máximos de ejecución.

    Returns:
        El proceso terminado, con stdout y stderr en bytes.

    Raises:
        FileNotFoundError: Si el ejecutable no existe.
        subprocess.TimeoutExpired: Si se supera el timeout.
    """
    return subprocess.run(
        list(argumentos), capture_output=True, timeout=timeout, check=False
    )


def disponible(ejecutable: str = EJECUTABLE_POR_DEFECTO) -> bool:
    """Indica si exiftool se puede ejecutar en esta máquina.

    Args:
        ejecutable: Nombre o ruta del ejecutable.

    Returns:
        True si se encuentra en el PATH (o la ruta existe y es ejecutable).
    """
    return shutil.which(ejecutable) is not None


def _aTexto(valor: object) -> str:
    """Convierte un valor del JSON de exiftool en texto legible.

    Las listas (palabras clave, autores) se unen con comas; el resto se pasa
    a str. Los binarios exiftool ya los sustituye por "(Binary data ...)".
    """
    if isinstance(valor, list):
        return ", ".join(_aTexto(v) for v in valor)
    return str(valor)


def interpretarSalida(salida: bytes, maxEtiquetas: int = MAX_ETIQUETAS) -> ResultadoMetadatos:
    """Convierte la salida JSON de exiftool en etiquetas filtradas.

    Args:
        salida: stdout de exiftool con -j -G1.
        maxEtiquetas: Número máximo de etiquetas a devolver.

    Returns:
        Las etiquetas visibles y si se ha recortado la lista.

    Raises:
        LecturaFallida: Si la salida no es el JSON esperado.
    """
    try:
        datos = json.loads(salida.decode("utf-8", errors="replace"))
        registro = datos[0]
        if not isinstance(registro, dict):
            raise TypeError("registro no es un objeto")
    except (ValueError, IndexError, KeyError, TypeError) as exc:
        raise LecturaFallida("exiftool devolvió una respuesta que no se entiende.") from exc

    etiquetas = []
    recortado = False
    for clave, valor in registro.items():
        # SourceFile es la ruta en disco que se le pasó: no es una etiqueta y
        # revelaría el nombre interno del fichero.
        if clave == "SourceFile" or ":" not in clave:
            continue
        grupo, nombre = clave.split(":", 1)
        if grupo in GRUPOS_OCULTOS:
            continue
        if len(etiquetas) >= maxEtiquetas:
            recortado = True
            break
        etiquetas.append(Etiqueta(grupo=grupo, nombre=nombre, valor=_aTexto(valor)))
    return ResultadoMetadatos(etiquetas=tuple(etiquetas), recortado=recortado)


def leerMetadatos(
    ruta: str,
    ejecutable: str = EJECUTABLE_POR_DEFECTO,
    timeout: float = TIMEOUT_SEGUNDOS,
    ejecutor: Ejecutor = ejecutorSubprocess,
) -> ResultadoMetadatos:
    """Lee los metadatos de un fichero con exiftool.

    Args:
        ruta: Ruta del fichero en disco.
        ejecutable: Nombre o ruta de exiftool.
        timeout: Segundos máximos que puede tardar exiftool.
        ejecutor: Función que lanza el proceso; se inyecta en los tests.

    Returns:
        Las etiquetas visibles del fichero.

    Raises:
        ExiftoolNoDisponible: Si exiftool no está instalado.
        LecturaFallida: Si exiftool falla, tarda demasiado o no devuelve nada.

    Example:
        >>> resultado = leerMetadatos("/data/uploads/abc123")
        >>> [(e.grupo, e.nombre) for e in resultado.etiquetas][:2]
        [('File', 'FileType'), ('File', 'MIMEType')]
    """
    try:
        proceso = ejecutor([ejecutable, *ARGUMENTOS, ruta], timeout)
    except FileNotFoundError as exc:
        raise ExiftoolNoDisponible(
            "exiftool no está instalado en el servidor."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        log.warning("exiftool superó %s s con %s", timeout, ruta)
        raise LecturaFallida("exiftool tardó demasiado en leer el archivo.") from exc

    # exiftool sale con 1 cuando el fichero no tiene un formato reconocible,
    # pero aun así suele devolver el JSON con los datos básicos. Solo es un
    # fallo real si no hay salida que interpretar.
    if not proceso.stdout.strip():
        detalle = proceso.stderr.decode("utf-8", errors="replace").strip()
        log.warning("exiftool falló con %s (código %s): %s", ruta, proceso.returncode, detalle)
        raise LecturaFallida("No se pudieron leer los metadatos de este archivo.")
    return interpretarSalida(proceso.stdout)

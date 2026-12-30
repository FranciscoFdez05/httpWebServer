"""ZIP de varios archivos, generado mientras se descarga.

Nada se escribe en el disco ni se carga entero en memoria: bajar una carpeta de
varios GB no necesita sitio libre. A cambio no se conoce el tamaño de antemano,
así que el navegador no enseña porcentaje.

Sin comprimir: lo que más ocupa (vídeo, fotos, PDF) ya viene comprimido, y
hacerlo otra vez solo gastaría procesador.
"""

from __future__ import annotations

import os
import zipfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO

BYTES_LECTURA = 1024 * 1024
# A partir de aquí la entrada usa ZIP64. Por debajo no, porque algunos
# descompresores antiguos no lo entienden.
LIMITE_ZIP32 = 2 ** 31 - 1


@dataclass(frozen=True)
class Entrada:
    """Un archivo del ZIP.

    Attributes:
        nombre: Nombre dentro del ZIP.
        tamano: Bytes en claro.
        fecha: Fecha que llevará la entrada.
        abrir: Devuelve el contenido en claro. Se llama al llegarle el turno,
            para no tener cientos de archivos abiertos a la vez.
    """

    nombre: str
    tamano: int
    fecha: datetime
    abrir: Callable[[], BinaryIO]


def nombresUnicos(nombres: Iterable[str]) -> list[str]:
    """Numera los repetidos, sin distinguir mayúsculas (Windows no lo hace).

    Example:
        >>> nombresUnicos(["a.txt", "A.txt", "b"])
        ['a.txt', 'A (2).txt', 'b']
    """
    usados: set[str] = set()
    resultado = []
    for nombre in nombres:
        # Una barra crearía carpetas, o se saldría de la de destino.
        limpio = nombre.replace("/", "_").replace("\\", "_") or "archivo"
        base, extension = os.path.splitext(limpio)
        candidato, n = limpio, 1
        while candidato.lower() in usados:
            n += 1
            candidato = f"{base} ({n}){extension}"
        usados.add(candidato.lower())
        resultado.append(candidato)
    return resultado


class _Sumidero:
    """Destino de zipfile que solo acumula hasta que se recoge.

    Sin seek ni tell a propósito: así zipfile escribe los tamaños detrás de cada
    entrada en vez de volver atrás a rellenarlos.
    """

    def __init__(self) -> None:
        self._partes: list[bytes] = []

    def write(self, datos: bytes) -> int:
        self._partes.append(bytes(datos))
        return len(datos)

    def flush(self) -> None:
        """zipfile lo llama; aquí no hay nada que vaciar."""

    def recoger(self) -> bytes:
        datos = b"".join(self._partes)
        self._partes.clear()
        return datos


def generarZip(entradas: Iterable[Entrada]) -> Iterator[bytes]:
    """Contenido del ZIP, a trozos.

    Un error al leer un archivo se propaga y corta la descarga: un ZIP
    incompleto que pareciera correcto sería peor.
    """
    sumidero = _Sumidero()
    with zipfile.ZipFile(sumidero, "w", zipfile.ZIP_STORED) as paquete:
        for entrada in entradas:
            # El formato no admite fechas anteriores a 1980.
            fecha = max(entrada.fecha.timetuple()[:6], (1980, 1, 1, 0, 0, 0))
            info = zipfile.ZipInfo(entrada.nombre, fecha)
            info.external_attr = 0o644 << 16
            with entrada.abrir() as origen, paquete.open(
                    info, "w", force_zip64=entrada.tamano >= LIMITE_ZIP32) as destino:
                while datos := origen.read(BYTES_LECTURA):
                    destino.write(datos)
                    yield sumidero.recoger()
            yield sumidero.recoger()
    yield sumidero.recoger()

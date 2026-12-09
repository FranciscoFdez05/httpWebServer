"""Datos de estado del servidor y prueba de velocidad para la barra del pie.

Lógica sin Flask: genera el flujo de la prueba de descarga, consume el de la
prueba de subida y formatea el tiempo en marcha. Las rutas de app.py solo
traducen esto a peticiones y respuestas, y los tests pueden probarlo sin
levantar la aplicación.
"""

import os
import time
from typing import BinaryIO, Iterator

# Tope de cada PETICIÓN de la prueba. La prueba dura un tiempo fijo y encadena
# peticiones de ~1 s cada una (ver app.js); este tope solo acota cuánto mueve
# cada una. A gigabit 64 MB son ~0,5 s, así que el coste de abrir cada petición
# pesa poco en la medida; y acotado para que nadie con sesión pueda pedir
# gigas de una vez con el endpoint.
MAX_BYTES_PRUEBA = 64 * 1024 * 1024
BYTES_PRUEBA_POR_DEFECTO = 8 * 1024 * 1024

# Un bloque aleatorio que se repite. Aleatorio para que ningún proxy intermedio
# pueda comprimirlo y falsear la medida; fijo para no gastar CPU generando
# entropía en cada petición (os.urandom de 25 MB por prueba se notaría).
TAMANO_BLOQUE = 256 * 1024
_BLOQUE = os.urandom(TAMANO_BLOQUE)

# Momento en que se importó el módulo, que en la práctica es el arranque del
# worker. Con varios workers cada uno tiene el suyo, pero arrancan juntos.
ARRANQUE = time.time()


def acotarBytes(pedido: int | None) -> int:
    """Ajusta el tamaño pedido de una prueba al rango permitido.

    Args:
        pedido: Bytes que pide el cliente, o None para el valor por defecto.

    Returns:
        Un tamaño entre 1 y MAX_BYTES_PRUEBA.
    """
    if pedido is None:
        return BYTES_PRUEBA_POR_DEFECTO
    return max(1, min(int(pedido), MAX_BYTES_PRUEBA))


def flujoDescarga(totalBytes: int) -> Iterator[bytes]:
    """Genera exactamente `totalBytes` bytes en trozos de TAMANO_BLOQUE.

    Args:
        totalBytes: Bytes a emitir; se espera ya acotado con acotarBytes.

    Yields:
        Trozos del bloque aleatorio; el último puede ser más corto.
    """
    restantes = totalBytes
    while restantes > 0:
        trozo = min(restantes, TAMANO_BLOQUE)
        yield _BLOQUE if trozo == TAMANO_BLOQUE else _BLOQUE[:trozo]
        restantes -= trozo


def consumirSubida(flujo: BinaryIO, limite: int = MAX_BYTES_PRUEBA) -> int:
    """Lee y descarta el cuerpo de la prueba de subida sin guardarlo.

    Args:
        flujo: El flujo de entrada de la petición.
        limite: Bytes máximos a leer; lo que venga detrás se ignora.

    Returns:
        Bytes leídos.
    """
    leidos = 0
    while leidos < limite:
        trozo = flujo.read(min(TAMANO_BLOQUE, limite - leidos))
        if not trozo:
            break
        leidos += len(trozo)
    return leidos


def segundosEnMarcha(ahora: float | None = None) -> int:
    """Segundos transcurridos desde el arranque del proceso.

    Args:
        ahora: Marca de tiempo actual; se inyecta en los tests.

    Returns:
        Segundos enteros, nunca negativos.
    """
    instante = time.time() if ahora is None else ahora
    return max(0, int(instante - ARRANQUE))


def formatearDuracion(segundos: int) -> str:
    """Convierte segundos en un texto corto tipo "3 d 4 h" o "12 min".

    Args:
        segundos: Duración en segundos.

    Returns:
        Las dos unidades más significativas, o "<1 min".

    Example:
        >>> formatearDuracion(93784)
        '1 d 2 h'
    """
    dias, resto = divmod(max(0, segundos), 86400)
    horas, resto = divmod(resto, 3600)
    minutos = resto // 60
    if dias:
        return f"{dias} d {horas} h"
    if horas:
        return f"{horas} h {minutos} min"
    if minutos:
        return f"{minutos} min"
    return "<1 min"

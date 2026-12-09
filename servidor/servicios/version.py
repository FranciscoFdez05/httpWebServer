"""Consulta de la última versión publicada en GitHub, con caché."""

from __future__ import annotations

import logging
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable

log = logging.getLogger("httpWebServer")

URL_VERSION_PUBLICADA = (
    "https://raw.githubusercontent.com/FranciscoFdez05/httpWebServer/main/app.py"
)
PATRON_VERSION = re.compile(r'^__version__ = "([^"]+)"', re.M)
TIMEOUT_S = 5
BYTES_MAXIMOS = 200_000
CACHE_ACIERTO_S = 600
CACHE_FALLO_S = 30


def tuplaVersion(version: str) -> tuple[int, ...]:
    """Convierte "2.10.1" en (2, 10, 1) para compararlas como números.

    Example:
        >>> tuplaVersion("2.10.0") > tuplaVersion("2.9.9")
        True
    """
    return tuple(int(parte) if parte.isdigit() else 0 for parte in version.split("."))


def _descargarVersion(url: str) -> str | None:
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as respuesta:
        texto = respuesta.read(BYTES_MAXIMOS).decode("utf-8", "replace")
    coincidencia = PATRON_VERSION.search(texto)
    return coincidencia.group(1) if coincidencia else None


class ComprobadorVersion:
    """Última versión en la rama principal del repositorio, o None si no se
    pudo consultar. Se lee el `__version__` de app.py publicado (no hay
    releases ni etiquetas fiables) y se guarda 10 minutos para no pegarle a
    GitHub en cada clic.

    Es seguro entre hilos: waitress atiende con 16, y sin el cerrojo varios
    clics a la vez lanzaban varias descargas y podían leer la caché a medio
    actualizar.

    Args:
        url: Dirección del app.py publicado.
        descargar: Función que obtiene la versión de una URL; inyectable.
        reloj: Fuente del tiempo en segundos; inyectable.
    """

    def __init__(self, url: str = URL_VERSION_PUBLICADA,
                 descargar: Callable[[str], str | None] = _descargarVersion,
                 reloj: Callable[[], float] = time.monotonic) -> None:
        self.url = url
        self.descargar = descargar
        self.reloj = reloj
        self._cerrojo = threading.Lock()
        self._hasta = 0.0
        self._valor: str | None = None

    def ultima(self, forzar: bool = False) -> str | None:
        """Última versión publicada.

        Args:
            forzar: Ignora la caché y vuelve a preguntar.

        Returns:
            La versión, o None si no se pudo consultar.
        """
        with self._cerrojo:
            instante = self.reloj()
            if not forzar and instante < self._hasta:
                return self._valor
            valor = None
            try:
                valor = self.descargar(self.url)
            except (urllib.error.URLError, OSError, ValueError) as exc:
                log.warning("No se pudo consultar la versión publicada: %s", exc)
            # Un fallo se recuerda poco tiempo: lo normal es que sea pasajero.
            self._hasta = instante + (CACHE_ACIERTO_S if valor else CACHE_FALLO_S)
            self._valor = valor
            return valor

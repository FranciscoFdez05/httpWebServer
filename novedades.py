"""Qué trae una versión nueva, sacado del CHANGELOG publicado en GitHub.

La ventana de actualización enseña los cambios antes de confirmar. Salen del
CHANGELOG.md de la misma rama de la que se lee la versión publicada: el que
viaja con el código instalado no sabe nada de las versiones siguientes.

Son un añadido informativo. Si no se pueden leer, la lista queda vacía y la
actualización se ofrece igual: no saber qué trae no cambia que haya versión
nueva.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.request
from collections.abc import Callable

log = logging.getLogger("httpWebServer")

URL_CHANGELOG_PUBLICADO = (
    "https://raw.githubusercontent.com/FranciscoFdez05/httpWebServer/main/CHANGELOG.md"
)
TIMEOUT_S = 5
# El fichero crece con cada versión, pero lo reciente va arriba: con el
# principio basta.
BYTES_MAXIMOS = 128 * 1024
MAX_VERSIONES = 8
MAX_CARACTERES_VERSION = 8000
CACHE_ACIERTO_S = 600
CACHE_FALLO_S = 30

# Cualquier título de nivel 2 cierra la sección anterior, también los que no
# son de una versión («Sin publicar»).
PATRON_TITULO = re.compile(r"^## .*$", re.M)
PATRON_VERSION = re.compile(r"^## \[(\d+\.\d+\.\d+)\](?:\s*[-–—]\s*(\S+))?\s*$")


def _tuplaVersion(version: str) -> tuple[int, ...]:
    return tuple(int(parte) if parte.isdigit() else 0 for parte in version.split("."))


def _recortar(texto: str) -> str:
    if len(texto) <= MAX_CARACTERES_VERSION:
        return texto
    return texto[:MAX_CARACTERES_VERSION].rsplit("\n", 1)[0] + "\n\n…"


def extraerNovedades(texto: str, instalada: str,
                     cortado: bool = False) -> list[dict[str, str | None]]:
    """Secciones del CHANGELOG posteriores a la versión instalada.

    Args:
        texto: CHANGELOG en formato Keep a Changelog, de más nueva a más vieja.
        instalada: Versión en marcha; ella y las anteriores no se incluyen.
        cortado: Si el texto se descargó a medias. La última sección puede
            estar entonces incompleta y se descarta.

    Returns:
        Una lista de ``{"version", "fecha", "texto"}`` en el orden del fichero,
        con el texto en Markdown y la fecha a None si el título no la lleva.

    Example:
        >>> extraerNovedades("## [2.0.0] - 2026-01-02\\n- Algo.\\n", "1.0.0")
        [{'version': '2.0.0', 'fecha': '2026-01-02', 'texto': '- Algo.'}]
    """
    texto = texto.replace("\r\n", "\n")
    titulos = list(PATRON_TITULO.finditer(texto))
    finales = [titulo.start() for titulo in titulos[1:]] + [len(texto)]
    if cortado:
        titulos = titulos[:-1]

    base = _tuplaVersion(instalada)
    novedades: list[dict[str, str | None]] = []
    for titulo, final in zip(titulos, finales):
        coincidencia = PATRON_VERSION.match(titulo.group())
        if not coincidencia or _tuplaVersion(coincidencia.group(1)) <= base:
            continue
        novedades.append({
            "version": coincidencia.group(1),
            "fecha": coincidencia.group(2),
            "texto": _recortar(texto[titulo.end():final].strip()),
        })
        if len(novedades) == MAX_VERSIONES:
            break
    return novedades


def _descargarChangelog(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as respuesta:
        # Un byte de más delata que el fichero seguía.
        return respuesta.read(BYTES_MAXIMOS + 1)


class ConsultaNovedades:
    """Novedades entre la versión instalada y la publicada, con caché.

    Args:
        instalada: Versión en marcha.
        url: Dirección del CHANGELOG publicado.
        descargar: Función que obtiene el contenido de una URL; inyectable.
        reloj: Fuente del tiempo en segundos; inyectable.
    """

    def __init__(self, instalada: str, url: str = URL_CHANGELOG_PUBLICADO,
                 descargar: Callable[[str], bytes] = _descargarChangelog,
                 reloj: Callable[[], float] = time.monotonic) -> None:
        self.instalada = instalada
        self.url = url
        self.descargar = descargar
        self.reloj = reloj
        # Una sola tupla (publicada, caduca, novedades) que se sustituye
        # entera: otro hilo nunca ve la caché a medio actualizar.
        self._cache: tuple[str, float, list[dict[str, str | None]]] | None = None

    def hasta(self, publicada: str, forzar: bool = False) -> list[dict[str, str | None]]:
        """Novedades hasta la versión publicada.

        Args:
            publicada: Última versión publicada. Si cambia, la caché no vale.
            forzar: Ignora la caché y vuelve a preguntar.

        Returns:
            Lo mismo que `extraerNovedades`; vacía si no se pudo consultar.
        """
        instante = self.reloj()
        cache = self._cache
        if not forzar and cache and cache[0] == publicada and instante < cache[1]:
            return cache[2]

        novedades: list[dict[str, str | None]] = []
        duracionS = CACHE_FALLO_S
        try:
            crudo = self.descargar(self.url)
            novedades = extraerNovedades(
                crudo[:BYTES_MAXIMOS].decode("utf-8", "replace"),
                self.instalada,
                cortado=len(crudo) > BYTES_MAXIMOS,
            )
            duracionS = CACHE_ACIERTO_S
        except Exception as exc:
            # Amplio a propósito: además de OSError, urllib deja escapar
            # HTTPException, y nada de esto puede tumbar la comprobación.
            log.warning("No se pudieron leer las novedades publicadas: %s", exc)
        self._cache = (publicada, instante + duracionS, novedades)
        return novedades

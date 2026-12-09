"""Pedir una actualización desde la web, sin que la web pueda hacerla.

`docker-update.sh` hace `git pull`, reconstruye la imagen, levanta el
contenedor nuevo, espera a que `/api/health` responda y, si no, vuelve solo a la
imagen anterior. Esta aplicación no puede lanzarlo, y no es un descuido:

* Dentro del contenedor no hay Docker ni el repositorio.
* Aunque los hubiera, el script para y recrea el contenedor que lo estaría
  ejecutando: moriría a mitad, justo antes de la comprobación de arranque y de
  la vuelta atrás.

Así que aquí solo se deja una petición en el volumen de datos. La recoge
`tools/actualizador/vigilante.sh`, que corre en el host cada minuto, y ejecuta
el script desde fuera. Los ficheros del canal, en ``DATA_DIR/actualizacion``:

* ``solicitud.json`` lo escribe esta aplicación al pulsar «Actualizar».
* ``latido``         lo toca el vigilante en cada pasada; su antigüedad dice si
  está instalado y vivo.
* ``estado.json``    lo escribe el vigilante: ``en_marcha``, ``ok`` o ``fallo``.
* ``fase.json``      lo escribe `docker-update.sh` en cada paso: el progreso.

Sin latido reciente la petición se rechaza en vez de dejarla ahí: un botón que
se queda girando para siempre es peor que uno que dice qué falta.

Quien pueda escribir la petición puede provocar una reconstrucción y un
reinicio, así que las rutas que llaman a esto son solo para administradores.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

log = logging.getLogger("httpWebServer")

NOMBRE_DIRECTORIO = "actualizacion"
ARCHIVO_SOLICITUD = "solicitud.json"
ARCHIVO_ESTADO = "estado.json"
ARCHIVO_FASE = "fase.json"
ARCHIVO_LATIDO = "latido"

ESTADO_EN_MARCHA = "en_marcha"

# Tope al leer los ficheros del canal. Los escriben scripts propios y ocupan
# unos cientos de bytes; el tope solo evita que un fichero raro se cargue
# entero en memoria en cada consulta del panel.
BYTES_MAXIMOS = 64 * 1024


class ErrorActualizacion(Exception):
    """Base de los motivos por los que no se admite una petición."""


class ActualizacionEnCurso(ErrorActualizacion):
    """Ya hay una actualización pedida o en marcha."""


class VigilanteAusente(ErrorActualizacion):
    """El vigilante del host no da señales: nadie recogería la petición."""


@dataclass(frozen=True)
class Plazos:
    """Plazos del canal, en segundos.

    Attributes:
        esperaMaximaS: Cuánto se sigue creyendo una petición pendiente o un
            «en marcha» sin noticias. Una actualización reconstruye la imagen
            entera y puede tardar varios minutos; pasado el plazo lo probable
            es que el vigilante muriera a mitad (reinicio del host), y se
            vuelve a admitir otra petición para que el botón no quede muerto.
        latidoMaximoS: Antigüedad del latido a partir de la que el vigilante
            se da por ausente. Corre cada minuto, así que unos pocos minutos
            dan margen a una pasada lenta.
    """

    esperaMaximaS: int = 30 * 60
    latidoMaximoS: int = 5 * 60


class CanalActualizacion:
    """Lee y escribe los ficheros que comparten la web y el vigilante.

    Args:
        directorio: Carpeta del canal dentro del volumen de datos.
        plazos: Plazos de espera y de latido.
        reloj: Fuente del tiempo en segundos epoch; inyectable para los tests.

    Example:
        >>> canal = CanalActualizacion("/data/actualizacion")
        >>> canal.estado()["vigilanteActivo"]
        False
    """

    def __init__(self, directorio: str, plazos: Plazos | None = None,
                 reloj: Callable[[], float] = time.time) -> None:
        self.directorio = directorio
        self.plazos = plazos or Plazos()
        self.reloj = reloj

    def estado(self) -> dict[str, Any]:
        """Estado del canal para pintar el panel.

        Returns:
            Un diccionario con:
            ``vigilanteActivo`` y ``latidoHaceS``: si el vigilante da señales.
            ``solicitud`` y ``pendiente``: la petición sin recoger, si la hay.
            ``ultimo`` y ``enMarcha``: el último resultado del vigilante.
            ``fase``: el paso en curso de `docker-update.sh`, o None.
        """
        latidoHaceS = self._edadLatido()
        solicitud = self._leerJson(ARCHIVO_SOLICITUD)
        ultimo = self._leerJson(ARCHIVO_ESTADO)
        solicitudHaceS = self._segundosDesde((solicitud or {}).get("momento"))

        return {
            "vigilanteActivo": latidoHaceS is not None
                               and latidoHaceS <= self.plazos.latidoMaximoS,
            "latidoHaceS": None if latidoHaceS is None else int(latidoHaceS),
            "solicitud": solicitud,
            "pendiente": self._dentroDePlazo(solicitudHaceS),
            "ultimo": ultimo,
            "enMarcha": self._enMarcha(ultimo),
            "fase": self._leerJson(ARCHIVO_FASE),
        }

    def solicitar(self, version: str, usuario: str) -> dict[str, Any]:
        """Deja la petición para el vigilante.

        Args:
            version: Versión en marcha, para el registro del vigilante.
            usuario: Quién la pide, para el registro.

        Returns:
            El estado del canal ya con la petición puesta.

        Raises:
            ActualizacionEnCurso: Si ya hay una pedida o en marcha.
            VigilanteAusente: Si el vigilante no da señales.
            OSError: Si no se puede escribir en el volumen.
        """
        actual = self.estado()
        if actual["enMarcha"] or actual["pendiente"]:
            raise ActualizacionEnCurso("Ya hay una actualización pedida o en marcha.")
        if not actual["vigilanteActivo"]:
            raise VigilanteAusente(
                "El vigilante de actualizaciones del servidor no da señales."
            )

        os.makedirs(self.directorio, exist_ok=True)
        self._escribirJson(ARCHIVO_SOLICITUD, {
            "momento": self._momento(),
            "version": version,
            "usuario": usuario,
        })
        log.info("Actualización pedida desde la web por %s (versión en marcha: %s)",
                 usuario, version)
        return self.estado()

    # ── Ficheros ─────────────────────────────────────────────────────────────

    def _ruta(self, nombre: str) -> str:
        return os.path.join(self.directorio, nombre)

    def _leerJson(self, nombre: str) -> dict[str, Any] | None:
        """Lee un fichero del canal; None si falta o no es un objeto JSON.

        Los escribe el host: uno a medias o con basura no puede tumbar el panel.
        """
        try:
            with open(self._ruta(nombre), "rb") as fichero:
                crudo = fichero.read(BYTES_MAXIMOS)
        except FileNotFoundError:
            return None
        except OSError as exc:
            log.warning("No se pudo leer %s: %s", nombre, exc)
            return None
        try:
            # strict=False: un carácter de control suelto en el detalle no debe
            # hacer que el panel crea que no hay resultado.
            datos = json.loads(crudo.decode("utf-8", "replace"), strict=False)
        except ValueError as exc:
            log.warning("%s no es JSON válido: %s", nombre, exc)
            return None
        return datos if isinstance(datos, dict) else None

    def _escribirJson(self, nombre: str, datos: dict[str, Any]) -> None:
        """Escritura atómica: temporal en la misma carpeta y renombrado, para
        que el vigilante no recoja nunca un fichero a medias."""
        descriptor, temporal = tempfile.mkstemp(
            dir=self.directorio, prefix=f".{nombre}.", suffix=".tmp"
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                json.dump(datos, fichero, ensure_ascii=False)
            os.replace(temporal, self._ruta(nombre))
        except OSError:
            try:
                os.unlink(temporal)
            except OSError:
                pass  # ya no existe: lo que importa es el error original
            raise

    def _edadLatido(self) -> float | None:
        try:
            return max(0.0, self.reloj() - os.path.getmtime(self._ruta(ARCHIVO_LATIDO)))
        except OSError:
            return None

    # ── Tiempo ───────────────────────────────────────────────────────────────

    def _momento(self) -> str:
        return datetime.fromtimestamp(self.reloj()).astimezone().isoformat(timespec="seconds")

    def _segundosDesde(self, marca: Any) -> float | None:
        """Segundos desde una fecha ISO 8601 (con o sin zona), o None."""
        try:
            momento = datetime.fromisoformat(str(marca))
        except (TypeError, ValueError):
            return None
        if momento.tzinfo is None:
            momento = momento.astimezone()
        return max(0.0, self.reloj() - momento.timestamp())

    def _dentroDePlazo(self, segundos: float | None) -> bool:
        return segundos is not None and segundos < self.plazos.esperaMaximaS

    def _enMarcha(self, ultimo: dict[str, Any] | None) -> bool:
        """Si el vigilante dijo que empezaba y aún está dentro de plazo.

        Sin una fecha legible no se da por en marcha: un fichero estropeado no
        puede bloquear el botón para siempre.
        """
        if not ultimo or ultimo.get("estado") != ESTADO_EN_MARCHA:
            return False
        return self._dentroDePlazo(self._segundosDesde(ultimo.get("momento")))

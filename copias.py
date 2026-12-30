"""Copias de seguridad completas: base de datos, archivos y ajustes.

Cada copia es una carpeta que se puede restaurar sola:

    copia-20261230-030000/
        manifiesto.json   qué lleva, con el SHA-256 de cada archivo
        app.db
        ajustes.json
        uploads/

Un archivo que no ha cambiado desde la copia anterior no se vuelve a copiar: se
enlaza (hard link) con el de aquella, así que diez copias ocupan poco más que
una. Si el disco no admite enlaces (exFAT, algunos NAS), se copia entero.

La clave maestra NO va en la copia, a propósito: junto a los archivos cifrados
los dejaría en claro para quien se lleve el disco. Sin ella los privados no se
recuperan, así que hay que guardarla aparte. El manifiesto lleva su huella para
avisar antes de restaurar con otra.

Desde el servidor:

    docker compose exec httpwebserver python copias.py listar
    docker compose exec httpwebserver python copias.py verificar NOMBRE
    docker compose stop httpwebserver
    docker compose run --rm httpwebserver python copias.py restaurar NOMBRE
    docker compose start httpwebserver
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import sys
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import cifrado

log = logging.getLogger("httpWebServer")

VERSION_MANIFIESTO = 1
MANIFIESTO = "manifiesto.json"
BASE_DATOS = "app.db"
AJUSTES = "ajustes.json"
SUBIDAS = "uploads"
PREFIJO_EN_CURSO = ".en-curso-"
PREFIJO_ANTERIOR = "antes-de-restaurar-"
PREFIJO_RESTAURANDO = ".restaurando-"
_PATRON_NOMBRE = re.compile(r"copia-\d{8}-\d{6}")

# En el directorio de datos y no con las copias: si el disco de estas falla o
# no está montado, es justo cuando hay que poder contarlo.
FICHERO_ESTADO = "copias-estado.json"
FICHERO_PETICION = "copia-pedida"

BYTES_LECTURA = 1024 * 1024
MB = 1024 * 1024
SEGUNDOS_ENTRE_AVISOS = 2
# Tras un fallo se vuelve a intentar, pero no en cada vuelta.
REINTENTO_TRAS_FALLO = timedelta(hours=1)
TIMEOUT_DB_S = 30


class ErrorCopia(Exception):
    """Copia o restauración que no se puede hacer; el mensaje es para mostrar."""


@dataclass(frozen=True)
class Copia:
    """Una copia terminada."""

    nombre: str
    creada: str
    archivos: int
    bytes: int
    faltan: int


def directorioDeCopias(dataDir: str) -> str:
    """Dónde se guardan: BACKUP_DIR, o `copias` dentro de los datos."""
    return os.environ.get("BACKUP_DIR", "").strip() or os.path.join(dataDir, "copias")


def mismoDisco(dataDir: str, destino: str) -> bool:
    """Si las copias comparten disco con los datos: no protegerían de su avería."""
    try:
        return os.stat(dataDir).st_dev == os.stat(destino).st_dev
    except OSError:
        return False


# ── Estado, compartido entre la web y el proceso de mantenimiento ─────────────

def _escribirJson(ruta: str, datos: dict) -> None:
    temporal = f"{ruta}.tmp"
    with open(temporal, "w", encoding="utf-8") as salida:
        json.dump(datos, salida, ensure_ascii=False)
    os.replace(temporal, ruta)


def _leerJson(ruta: str) -> dict:
    try:
        with open(ruta, encoding="utf-8") as entrada:
            datos = json.load(entrada)
    except (OSError, ValueError):
        return {}
    return datos if isinstance(datos, dict) else {}


def leerEstado(dataDir: str) -> dict:
    """Última copia, último error y progreso de la que esté en marcha."""
    return _leerJson(os.path.join(dataDir, FICHERO_ESTADO))


def _guardarEstado(dataDir: str, **cambios) -> None:
    _escribirJson(os.path.join(dataDir, FICHERO_ESTADO), {**leerEstado(dataDir), **cambios})


def pedir(dataDir: str) -> None:
    """Pide una copia ya. La hace el proceso de mantenimiento en su próxima vuelta."""
    with open(os.path.join(dataDir, FICHERO_PETICION), "w", encoding="utf-8"):
        pass


def pedida(dataDir: str) -> bool:
    return os.path.exists(os.path.join(dataDir, FICHERO_PETICION))


def toca(estado: dict, cadaHoras: int, ahora: datetime) -> bool:
    """Si ya corresponde hacer la copia automática (0 horas = desactivadas)."""
    if cadaHoras <= 0:
        return False

    def hace(clave: str) -> timedelta:
        try:
            return ahora - datetime.fromisoformat(estado[clave])
        except (KeyError, TypeError, ValueError):
            return timedelta.max

    return hace("ultima_ok") >= timedelta(hours=cadaHoras) and hace("ultimo_fallo") >= REINTENTO_TRAS_FALLO


# ── Crear ─────────────────────────────────────────────────────────────────────

def listar(destino: str) -> list[Copia]:
    """Copias terminadas, la más reciente primero."""
    try:
        nombres = sorted((n for n in os.listdir(destino) if _PATRON_NOMBRE.fullmatch(n)), reverse=True)
    except OSError:
        return []
    copias = []
    for nombre in nombres:
        datos = _leerJson(os.path.join(destino, nombre, MANIFIESTO))
        if datos:
            archivos = datos.get("archivos", {})
            copias.append(Copia(nombre, datos.get("creada", ""), len(archivos),
                                sum(a["bytes"] for a in archivos.values()), len(datos.get("faltan", []))))
    return copias


def _copiarBaseDatos(origen: str, destino: str) -> None:
    # La API backup y no copiar el fichero: con escrituras en curso, una copia
    # directa sale rota.
    with closing(sqlite3.connect(origen, timeout=TIMEOUT_DB_S)) as entrada, \
            closing(sqlite3.connect(destino)) as salida:
        entrada.backup(salida)
        # Sin WAL la copia es un único fichero, sin otros que puedan faltar.
        salida.execute("PRAGMA journal_mode = DELETE")
        if salida.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ErrorCopia("La base de datos copiada no pasa la comprobación de integridad.")


def _archivosDe(rutaDb: str) -> list[str]:
    with closing(sqlite3.connect(rutaDb)) as db:
        tablas = {f[0] for f in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        nombres = [f[0] for f in db.execute("SELECT stored_name FROM files")]
        if "trash" in tablas:
            nombres += [f[0] for f in db.execute("SELECT stored_name FROM trash")]
    return nombres


def _copiarConHuella(origen: str, destino: str, alAvanzar: Callable[[int], None]) -> str:
    resumen = hashlib.sha256()
    with open(origen, "rb") as entrada, open(destino, "wb") as salida:
        while datos := entrada.read(BYTES_LECTURA):
            salida.write(datos)
            resumen.update(datos)
            alAvanzar(len(datos))
        salida.flush()
        os.fsync(salida.fileno())
    return resumen.hexdigest()


def _enlazar(origen: str, destino: str) -> bool:
    try:
        os.link(origen, destino)
        return True
    except OSError:
        return False


def crear(dataDir: str, destino: str, conservar: int, reservaMb: int,
          claveMaestra: bytes | None) -> Copia:
    """Hace una copia completa, borra las que sobran y deja el estado al día.

    Args:
        dataDir: Directorio de datos.
        destino: Directorio de copias.
        conservar: Cuántas se guardan; las más antiguas se borran.
        reservaMb: MB que tienen que quedar libres en el disco de las copias.
        claveMaestra: Solo para apuntar su huella.

    Raises:
        ErrorCopia: Si no se puede hacer. Las copias anteriores no se tocan.
    """
    inicio = datetime.now(timezone.utc)
    _guardarEstado(dataDir, en_curso={"hecho": 0, "total": 0, "visto": inicio.isoformat()})
    try:
        copia = _crear(dataDir, destino, inicio, reservaMb, claveMaestra)
        _retirarAntiguas(destino, max(1, conservar))
    except (OSError, sqlite3.Error, ErrorCopia) as exc:
        mensaje = str(exc)
        if isinstance(exc, PermissionError):
            mensaje = (f"No se puede escribir en {destino}. Si es una carpeta del servidor, "
                       "tiene que ser del usuario 1000: sudo chown 1000:1000 <carpeta>")
        _guardarEstado(dataDir, en_curso=None, error=mensaje,
                       ultimo_fallo=datetime.now(timezone.utc).isoformat())
        raise ErrorCopia(mensaje) from exc
    _guardarEstado(dataDir, en_curso=None, error=None, ultimo_fallo=None,
                   ultima_ok=inicio.isoformat())
    return copia


def _crear(dataDir: str, destino: str, inicio: datetime, reservaMb: int,
           claveMaestra: bytes | None) -> Copia:
    os.makedirs(destino, exist_ok=True)
    for resto in os.listdir(destino):
        if resto.startswith(PREFIJO_EN_CURSO):
            shutil.rmtree(os.path.join(destino, resto))
    nombre = f"copia-{inicio:%Y%m%d-%H%M%S}"
    trabajo = os.path.join(destino, PREFIJO_EN_CURSO + nombre)
    os.mkdir(trabajo, 0o700)
    try:
        os.mkdir(os.path.join(trabajo, SUBIDAS))
        # La base de datos primero: un archivo subido después no está en ella y
        # no hace falta; al revés, la copia mencionaría archivos que no lleva.
        rutaDb = os.path.join(trabajo, BASE_DATOS)
        _copiarBaseDatos(os.path.join(dataDir, BASE_DATOS), rutaDb)
        if os.path.exists(os.path.join(dataDir, AJUSTES)):
            shutil.copyfile(os.path.join(dataDir, AJUSTES), os.path.join(trabajo, AJUSTES))

        anteriores = listar(destino)
        dirAnterior = os.path.join(destino, anteriores[0].nombre) if anteriores else ""
        previos = _leerJson(os.path.join(dirAnterior, MANIFIESTO)).get("archivos", {}) if anteriores else {}

        archivos: dict[str, dict] = {}
        faltan: list[str] = []
        porCopiar: list[tuple[str, os.stat_result]] = []
        for guardado in _archivosDe(rutaDb):
            try:
                datos = os.stat(os.path.join(dataDir, SUBIDAS, guardado))
            except FileNotFoundError:
                faltan.append(guardado)
                continue
            previo = previos.get(guardado)
            if (previo and previo["bytes"] == datos.st_size and previo["mtime_ns"] == datos.st_mtime_ns
                    and _enlazar(os.path.join(dirAnterior, SUBIDAS, guardado),
                                 os.path.join(trabajo, SUBIDAS, guardado))):
                archivos[guardado] = previo
            else:
                porCopiar.append((guardado, datos))

        total = sum(datos.st_size for _, datos in porCopiar)
        libre = shutil.disk_usage(destino).free
        if libre - total < reservaMb * MB:
            raise ErrorCopia(f"No cabe: hacen falta {total // MB} MB y hay {libre // MB} MB libres "
                             f"({reservaMb} MB se reservan).")

        hecho = 0
        aviso = 0.0

        def avanzar(cuantos: int) -> None:
            nonlocal hecho, aviso
            hecho += cuantos
            if time.monotonic() - aviso >= SEGUNDOS_ENTRE_AVISOS:
                aviso = time.monotonic()
                _guardarEstado(dataDir, en_curso={
                    "hecho": hecho, "total": total,
                    "visto": datetime.now(timezone.utc).isoformat()})

        for guardado, datos in porCopiar:
            rutaCopia = os.path.join(trabajo, SUBIDAS, guardado)
            try:
                huella = _copiarConHuella(os.path.join(dataDir, SUBIDAS, guardado), rutaCopia, avanzar)
            except FileNotFoundError:
                # Lo eliminaron del todo mientras se copiaban los demás.
                faltan.append(guardado)
                continue
            # El tamaño es el de lo copiado. La fecha, la de antes de empezar: si
            # lo cambiaron entretanto no coincidirá y la próxima copia lo repite.
            archivos[guardado] = {"bytes": os.path.getsize(rutaCopia),
                                  "mtime_ns": datos.st_mtime_ns, "sha256": huella}

        _escribirJson(os.path.join(trabajo, MANIFIESTO), {
            "version": VERSION_MANIFIESTO,
            "creada": inicio.isoformat(),
            "huella_clave": cifrado.huellaClave(claveMaestra) if claveMaestra else None,
            "archivos": archivos,
            "faltan": faltan,
        })
        # El nombre definitivo, al final: una copia a medias nunca parece buena.
        os.rename(trabajo, os.path.join(destino, nombre))
    except BaseException:
        shutil.rmtree(trabajo, ignore_errors=True)
        raise
    return Copia(nombre, inicio.isoformat(), len(archivos),
                 sum(a["bytes"] for a in archivos.values()), len(faltan))


def _retirarAntiguas(destino: str, conservar: int) -> None:
    for vieja in listar(destino)[conservar:]:
        try:
            shutil.rmtree(os.path.join(destino, vieja.nombre))
            log.info("Copia de seguridad antigua borrada: %s", vieja.nombre)
        except OSError as exc:
            # La copia nueva ya está hecha: no poder borrar una vieja no la invalida.
            log.warning("No se pudo borrar la copia %s: %s", vieja.nombre, exc)


# ── Verificar y restaurar ─────────────────────────────────────────────────────

def _rutaDeCopia(destino: str, nombre: str) -> str:
    if not _PATRON_NOMBRE.fullmatch(nombre):
        raise ErrorCopia("El nombre de la copia no es válido. Usa «listar» para verlas.")
    ruta = os.path.join(destino, nombre)
    if not os.path.isfile(os.path.join(ruta, MANIFIESTO)):
        raise ErrorCopia(f"No existe la copia {nombre} en {destino}.")
    return ruta


def _huella(ruta: str) -> str:
    with open(ruta, "rb") as entrada:
        return hashlib.file_digest(entrada, "sha256").hexdigest()


def verificar(destino: str, nombre: str) -> list[str]:
    """Relee la copia entera y devuelve los problemas (vacío si está bien)."""
    ruta = _rutaDeCopia(destino, nombre)
    problemas = []
    try:
        with closing(sqlite3.connect(os.path.join(ruta, BASE_DATOS))) as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                problemas.append("La base de datos está dañada.")
    except sqlite3.Error as exc:
        problemas.append(f"La base de datos no se puede leer: {exc}")
    for guardado, datos in _leerJson(os.path.join(ruta, MANIFIESTO)).get("archivos", {}).items():
        if os.path.basename(guardado) != guardado:
            problemas.append(f"Nombre no válido en el manifiesto: {guardado}")
            continue
        try:
            if _huella(os.path.join(ruta, SUBIDAS, guardado)) != datos["sha256"]:
                problemas.append(f"Dañado: {guardado}")
        except OSError as exc:
            problemas.append(f"No se puede leer {guardado}: {exc.strerror}")
    return problemas


def restaurar(dataDir: str, destino: str, nombre: str, claveMaestra: bytes | None,
              sinClave: bool = False) -> str:
    """Sustituye los datos por los de una copia. La aplicación tiene que estar parada.

    Lo que había se aparta en `antes-de-restaurar-…` dentro de los datos, no se
    borra.

    Returns:
        Dónde ha quedado lo anterior.

    Raises:
        ErrorCopia: Si la copia está dañada, es de otra clave maestra o no cabe.
            En esos casos los datos actuales no se han tocado.
    """
    ruta = _rutaDeCopia(destino, nombre)
    manifiesto = _leerJson(os.path.join(ruta, MANIFIESTO))
    huellaCopia = manifiesto.get("huella_clave")
    huellaActual = cifrado.huellaClave(claveMaestra) if claveMaestra else None
    if huellaCopia and huellaCopia != huellaActual and not sinClave:
        raise ErrorCopia(
            f"La copia se hizo con otra clave maestra (huella {huellaCopia}; la de aquí es "
            f"{huellaActual or 'ninguna'}). Pon la original en MASTER_KEY o en {dataDir}/master_key. "
            "Con --sin-clave se restaura igualmente, pero los archivos privados no se podrán abrir.")
    problemas = verificar(destino, nombre)
    if problemas:
        raise ErrorCopia("La copia no está bien y no se ha restaurado nada:\n  " + "\n  ".join(problemas))

    necesarios = sum(a["bytes"] for a in manifiesto["archivos"].values())
    if shutil.disk_usage(dataDir).free < necesarios + os.path.getsize(os.path.join(ruta, BASE_DATOS)):
        raise ErrorCopia(f"No hay sitio en {dataDir}: hacen falta {necesarios // MB} MB.")

    sello = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}"
    preparado = os.path.join(dataDir, PREFIJO_RESTAURANDO + sello)
    anterior = os.path.join(dataDir, PREFIJO_ANTERIOR + sello)
    os.mkdir(preparado, 0o700)
    try:
        os.mkdir(os.path.join(preparado, SUBIDAS))
        shutil.copyfile(os.path.join(ruta, BASE_DATOS), os.path.join(preparado, BASE_DATOS))
        if os.path.exists(os.path.join(ruta, AJUSTES)):
            shutil.copyfile(os.path.join(ruta, AJUSTES), os.path.join(preparado, AJUSTES))
        for guardado in manifiesto["archivos"]:
            # copy2 conserva la fecha: la siguiente copia los reconoce como iguales.
            shutil.copy2(os.path.join(ruta, SUBIDAS, guardado), os.path.join(preparado, SUBIDAS, guardado))
    except BaseException:
        shutil.rmtree(preparado, ignore_errors=True)
        raise

    # Todo está copiado: lo que queda son cambios de nombre en el mismo disco.
    os.mkdir(anterior, 0o700)
    # -wal y -shm pertenecen a la base de datos anterior; con la nueva la romperían.
    for pieza in (BASE_DATOS, f"{BASE_DATOS}-wal", f"{BASE_DATOS}-shm", AJUSTES, SUBIDAS):
        if os.path.exists(os.path.join(dataDir, pieza)):
            os.rename(os.path.join(dataDir, pieza), os.path.join(anterior, pieza))
    for pieza in os.listdir(preparado):
        os.rename(os.path.join(preparado, pieza), os.path.join(dataDir, pieza))
    os.rmdir(preparado)
    return anterior


def _aplicacionEnMarcha() -> bool:
    puerto = int(os.environ.get("PORT") or 7080)
    for equipo in {"127.0.0.1", os.environ.get("CADDY_UPSTREAM_HOST") or "127.0.0.1"}:
        try:
            with socket.create_connection((equipo, puerto), timeout=2):
                return True
        except OSError:
            continue
    return False


def main(argumentos: list[str] | None = None) -> int:
    """Línea de comandos para ver, comprobar y restaurar copias."""
    lector = argparse.ArgumentParser(description="Copias de seguridad de httpWebServer.")
    acciones = lector.add_subparsers(dest="accion", required=True)
    acciones.add_parser("listar", help="ver las copias")
    acciones.add_parser("verificar", help="releer una copia entera").add_argument("nombre")
    restauracion = acciones.add_parser("restaurar", help="sustituir los datos por los de una copia")
    restauracion.add_argument("nombre")
    restauracion.add_argument("--sin-clave", action="store_true",
                              help="restaurar aunque la clave maestra no sea la de la copia")
    opciones = lector.parse_args(argumentos)

    dataDir = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    destino = directorioDeCopias(dataDir)
    try:
        if opciones.accion == "listar":
            for copia in listar(destino):
                print(f"{copia.nombre}  {copia.archivos} archivos, {copia.bytes // MB} MB")
            return 0
        if opciones.accion == "verificar":
            problemas = verificar(destino, opciones.nombre)
            print("\n".join(problemas) or "La copia está bien.")
            return 1 if problemas else 0
        if _aplicacionEnMarcha():
            raise ErrorCopia("La aplicación está en marcha. Párala antes: docker compose stop httpwebserver")
        clave = cifrado.leerClaveMaestra(dataDir, os.environ.get("MASTER_KEY"))
        anterior = restaurar(dataDir, destino, opciones.nombre, clave, opciones.sin_clave)
        print(f"Restaurada {opciones.nombre}. Lo que había está en {anterior}: "
              "bórralo cuando compruebes que todo va bien.")
        return 0
    except (ErrorCopia, cifrado.ErrorCifrado, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""Tareas periódicas: copias de seguridad, papelera y subidas abandonadas.

En Docker corre como proceso aparte (docker-entrypoint.sh) y no como un hilo de
la aplicación: gunicorn se divide en varios procesos, y cada uno lanzaría el
suyo. Sin Docker lo arranca app.py en un hilo, porque ahí hay un solo proceso.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timezone

import ajustes
import cifrado
import copias
import papelera
import subidas

log = logging.getLogger("httpWebServer")

SEGUNDOS_ENTRE_VUELTAS = 20
SEGUNDOS_ENTRE_LIMPIEZAS = 3600
TIMEOUT_DB_S = 30


def limpiar(dataDir: str) -> None:
    """Purga la papelera y las subidas abandonadas."""
    dirSubidas = os.path.join(dataDir, copias.SUBIDAS)
    ahora = datetime.now(timezone.utc)
    with closing(sqlite3.connect(os.path.join(dataDir, copias.BASE_DATOS), timeout=TIMEOUT_DB_S)) as db:
        db.row_factory = sqlite3.Row
        # SQLite las trae desactivadas en cada conexión.
        db.execute("PRAGMA foreign_keys = ON")
        # También con la papelera desactivada (0 días): vacía lo que quedara.
        caducados = papelera.RepositorioPapelera(db).purgar(ajustes.valor("trash_days", dataDir), ahora)
        # Del disco solo después de confirmar: si fallara la base de datos, el
        # archivo seguiría entero y con su fila.
        db.commit()
        for nombre in caducados:
            try:
                os.remove(os.path.join(dirSubidas, nombre))
            except FileNotFoundError:
                continue
            except OSError as exc:
                log.warning("Papelera: no se pudo borrar %s: %s", nombre, exc)
        if caducados:
            log.info("Papelera: %d archivo(s) caducados borrados", len(caducados))
        parciales = subidas.RepositorioSubidas(db).purgar(dirSubidas, ahora)
        if parciales:
            log.info("%d subida(s) abandonadas borradas", parciales)


def copiarSiToca(dataDir: str) -> None:
    """Hace la copia si se ha pedido desde la web o si ya corresponde."""
    pedida = copias.pedida(dataDir)
    cada = ajustes.valor("backup_every_hours", dataDir)
    if not pedida and not copias.toca(copias.leerEstado(dataDir), cada, datetime.now(timezone.utc)):
        return
    if pedida:
        # Antes de empezar: otra petición durante la copia pide una nueva.
        os.remove(os.path.join(dataDir, copias.FICHERO_PETICION))
    log.info("Copia de seguridad: empieza")
    copia = copias.crear(
        dataDir, copias.directorioDeCopias(dataDir), ajustes.valor("backup_keep", dataDir),
        ajustes.valor("min_free_disk_mb", dataDir),
        cifrado.leerClaveMaestra(dataDir, os.environ.get("MASTER_KEY")))
    log.info("Copia de seguridad %s: %d archivos", copia.nombre, copia.archivos)
    if copia.faltan:
        log.warning("Copia de seguridad: %d archivo(s) no están en el disco", copia.faltan)


def bucle(dataDir: str) -> None:
    """Repite las tareas para siempre. Un fallo se registra y no para las demás."""
    proximaLimpieza = 0.0
    while True:
        # Primero esperar: al actualizar, la aplicación arranca a la vez y es
        # ella quien crea las tablas nuevas.
        time.sleep(SEGUNDOS_ENTRE_VUELTAS)
        if os.path.exists(os.path.join(dataDir, copias.BASE_DATOS)):
            try:
                if time.monotonic() >= proximaLimpieza:
                    proximaLimpieza = time.monotonic() + SEGUNDOS_ENTRE_LIMPIEZAS
                    limpiar(dataDir)
            except (OSError, sqlite3.Error):
                log.exception("Mantenimiento: falló la limpieza")
            try:
                copiarSiToca(dataDir)
            except copias.ErrorCopia as exc:
                log.error("Copia de seguridad fallida: %s", exc)
            except (OSError, sqlite3.Error, cifrado.ErrorCifrado):
                log.exception("Mantenimiento: falló la copia de seguridad")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, datefmt="%Y-%m-%d %H:%M:%S",
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    bucle(os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))

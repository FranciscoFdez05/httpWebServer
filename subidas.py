"""Subidas por trozos que se pueden reanudar tras un corte.

El navegador declara el archivo, envía trozos indicando desde qué byte y, al
acabar, pide cerrarlo. Lo recibido es siempre el tamaño del archivo parcial en
el disco: no hay un contador aparte que pueda contradecirlo.

Un trozo repetido sobrescribe los mismos bytes con los mismos datos, así que
reintentar siempre es seguro.

Lógica sin Flask: app.py comprueba permisos, cuota y espacio.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import BinaryIO

PREFIJO_PARCIAL = ".parcial-"

# Tope de cada petición. Grande para que en una LAN rápida no se note el coste
# de abrir cada una, y acotado para que un corte pierda poco.
BYTES_TROZO = 32 * 1024 * 1024
BYTES_LECTURA = 1024 * 1024

# Sin actividad durante este tiempo, la subida se da por abandonada. Corto a
# propósito: lo parcial está sin cifrar, porque no se cifra hasta tenerlo entero.
HORAS_CADUCIDAD = 24

LONGITUD_MAXIMA_HUELLA = 400

ABIERTA = "abierta"
CERRANDO = "cerrando"
HECHA = "hecha"

_PATRON_ID = re.compile(r"[0-9a-f]{32}")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS upload_sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    visibility TEXT NOT NULL,
    shared_users TEXT NOT NULL DEFAULT '[]',
    folder_id INTEGER,
    status TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_upload_sessions_user ON upload_sessions (user_id, status);
"""


class ErrorSubida(Exception):
    """Trozo o subida que no se puede aceptar.

    Attributes:
        mensaje: Texto listo para mostrar.
        codigo: Código HTTP que corresponde.
    """

    def __init__(self, mensaje: str, codigo: int = 400) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.codigo = codigo


def rutaParcial(directorio: str, subidaId: str) -> str:
    """Ruta del archivo parcial. El id se valida: acaba en una ruta de disco."""
    if not _PATRON_ID.fullmatch(subidaId):
        raise ErrorSubida("Subida no válida.", 404)
    return os.path.join(directorio, PREFIJO_PARCIAL + subidaId)


def recibido(ruta: str) -> int:
    """Bytes ya guardados (0 si aún no hay archivo)."""
    try:
        return os.path.getsize(ruta)
    except FileNotFoundError:
        return 0


def escribirTrozo(ruta: str, flujo: BinaryIO, desde: int, longitud: int, total: int) -> int:
    """Escribe un trozo a partir del byte `desde`.

    Va al disco según llega: si la conexión se corta, lo ya escrito cuenta y se
    continúa desde ahí.

    Returns:
        Bytes que hay ahora en el archivo.

    Raises:
        ErrorSubida: 409 si dejaría un hueco, 400 si se sale del tamaño
            declarado o no trae datos.
    """
    if longitud <= 0 or longitud > BYTES_TROZO or desde < 0 or desde + longitud > total:
        raise ErrorSubida("El trozo no cuadra con el tamaño del archivo.")
    with open(ruta, "r+b") as salida:
        if desde > os.fstat(salida.fileno()).st_size:
            raise ErrorSubida("Falta una parte anterior del archivo.", 409)
        salida.seek(desde)
        pendiente = longitud
        while pendiente > 0:
            datos = flujo.read(min(BYTES_LECTURA, pendiente))
            if not datos:
                break
            salida.write(datos)
            pendiente -= len(datos)
    return recibido(ruta)


class RepositorioSubidas:
    """Acceso a `upload_sessions`. Quien llama confirma la transacción."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db

    def abrir(self, userId: int, nombre: str, tamano: int, huella: str, visibilidad: str,
              compartidos: list[int], carpetaId: int | None, ahora: datetime) -> str:
        """Id de la subida: la que quedó a medias de ese mismo archivo, o una nueva.

        Args:
            huella: Identifica el archivo en el equipo de quien sube (nombre,
                tamaño y fecha), para reconocerlo al volver a elegirlo.
        """
        previa = self._db.execute(
            "SELECT id FROM upload_sessions WHERE user_id = ? AND fingerprint = ? "
            "AND name = ? AND size_bytes = ? AND status = ?",
            (userId, huella, nombre, tamano, ABIERTA),
        ).fetchone()
        if previa:
            self._db.execute(
                "UPDATE upload_sessions SET visibility = ?, shared_users = ?, folder_id = ?, "
                "updated_at = ? WHERE id = ?",
                (visibilidad, json.dumps(compartidos), carpetaId, ahora.isoformat(), previa["id"]),
            )
            return previa["id"]
        subidaId = secrets.token_hex(16)
        self._db.execute(
            "INSERT INTO upload_sessions (id, user_id, name, size_bytes, fingerprint, visibility, "
            "shared_users, folder_id, status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (subidaId, userId, nombre, tamano, huella, visibilidad, json.dumps(compartidos),
             carpetaId, ABIERTA, ahora.isoformat()),
        )
        return subidaId

    def obtener(self, subidaId: str, userId: int) -> sqlite3.Row | None:
        """La subida, solo si es de ese usuario."""
        return self._db.execute(
            "SELECT * FROM upload_sessions WHERE id = ? AND user_id = ?", (subidaId, userId)
        ).fetchone()

    def tocar(self, subidaId: str, ahora: datetime) -> None:
        """Apunta actividad, para que no caduque a mitad."""
        self._db.execute("UPDATE upload_sessions SET updated_at = ? WHERE id = ?",
                         (ahora.isoformat(), subidaId))

    def pasarA(self, subidaId: str, antes: str, despues: str) -> bool:
        """Cambia de estado si está en `antes`. Es lo que impide cerrarla dos veces."""
        return self._db.execute(
            "UPDATE upload_sessions SET status = ? WHERE id = ? AND status = ?",
            (despues, subidaId, antes),
        ).rowcount > 0

    def borrar(self, subidaId: str) -> None:
        self._db.execute("DELETE FROM upload_sessions WHERE id = ?", (subidaId,))

    def bytesPendientes(self, userId: int, excepto: str) -> int:
        """Bytes declarados por las otras subidas abiertas del usuario."""
        return self._db.execute(
            "SELECT COALESCE(SUM(size_bytes), 0) FROM upload_sessions "
            "WHERE user_id = ? AND status = ? AND id != ?", (userId, ABIERTA, excepto)
        ).fetchone()[0]

    def purgar(self, directorio: str, ahora: datetime) -> int:
        """Quita las abandonadas y los parciales sin subida. Confirma.

        Returns:
            Archivos parciales borrados.
        """
        limite = ahora - timedelta(hours=HORAS_CADUCIDAD)
        self._db.execute("DELETE FROM upload_sessions WHERE updated_at <= ?", (limite.isoformat(),))
        self._db.commit()
        vivas = {f["id"] for f in self._db.execute("SELECT id FROM upload_sessions")}
        borrados = 0
        for nombre in os.listdir(directorio):
            if not nombre.startswith(PREFIJO_PARCIAL) or nombre[len(PREFIJO_PARCIAL):] in vivas:
                continue
            ruta = os.path.join(directorio, nombre)
            try:
                # El margen protege una subida abierta después de leer `vivas`.
                if os.path.getmtime(ruta) <= limite.timestamp():
                    os.remove(ruta)
                    borrados += 1
            except OSError:
                continue
        return borrados

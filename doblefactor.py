"""Segundo factor con aplicación de códigos (TOTP, RFC 6238).

SHA-1, 6 dígitos y 30 segundos: son los únicos parámetros que entienden todas
las aplicaciones (Google Authenticator ignora los demás sin avisar).

El secreto se guarda cifrado con la clave maestra, así que una copia de app.db
no basta para generar códigos. Los códigos de recuperación, como hash.

Salida de emergencia si se pierde el móvil y los códigos. En el servidor:

    docker exec httpWebServer python doblefactor.py desactivar ana
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import struct
import sys
from contextlib import closing
from datetime import datetime, timedelta
from urllib.parse import quote

import cifrado

SEGUNDOS_PASO = 30
DIGITOS = 6
BYTES_SECRETO = 20
# Pasos de margen a cada lado, por si el reloj del móvil va algo desviado.
MARGEN_PASOS = 1

CODIGOS_RECUPERACION = 10
# 80 bits por código: con esa entropía basta un SHA-256 sin sal.
BYTES_CODIGO = 10

CONTEXTO_CIFRADO = b"httpWebServer/totp/v1"
TIMEOUT_DB_S = 10

ESQUEMA = """
CREATE TABLE IF NOT EXISTS totp_recovery (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    PRIMARY KEY (user_id, code_hash)
);
-- Aparte de login_attempts, que cuenta por IP: quien ya tiene la contraseña
-- podría repartir los intentos entre muchas direcciones.
CREATE TABLE IF NOT EXISTS totp_attempts (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    attempted_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_totp_attempts ON totp_attempts (user_id, attempted_at);
"""


def migrar(db: sqlite3.Connection) -> None:
    """Crea las tablas y añade las columnas a `users` si faltan."""
    db.executescript(ESQUEMA)
    columnas = {f["name"] for f in db.execute("PRAGMA table_info(users)")}
    for columna, tipo in (("totp_secret", "TEXT"), ("totp_pending", "TEXT"),
                          ("totp_last_step", "INTEGER NOT NULL DEFAULT 0")):
        if columna not in columnas:
            db.execute(f"ALTER TABLE users ADD COLUMN {columna} {tipo}")


def generarSecreto() -> str:
    """Secreto nuevo en base32, como lo piden las aplicaciones."""
    return base64.b32encode(secrets.token_bytes(BYTES_SECRETO)).decode("ascii")


def codigoEn(secreto: str, paso: int) -> str:
    """Código de un paso concreto (instante Unix dividido entre 30)."""
    resumen = hmac.new(base64.b32decode(secreto), struct.pack(">Q", paso), hashlib.sha1).digest()
    inicio = resumen[-1] & 0x0F
    numero = struct.unpack(">I", resumen[inicio:inicio + 4])[0] & 0x7FFFFFFF
    return str(numero % 10 ** DIGITOS).zfill(DIGITOS)


def pasoValido(secreto: str, codigo: str, instante: float, ultimoPaso: int) -> int | None:
    """Paso al que corresponde el código, o None si no vale.

    Args:
        ultimoPaso: Último paso ya usado; ese código y los anteriores se
            rechazan, para que uno visto o interceptado no sirva otra vez.
    """
    limpio = "".join(codigo.split())
    if len(limpio) != DIGITOS or not (limpio.isascii() and limpio.isdigit()):
        return None
    actual = int(instante) // SEGUNDOS_PASO
    for paso in range(actual - MARGEN_PASOS, actual + MARGEN_PASOS + 1):
        if paso > ultimoPaso and hmac.compare_digest(codigoEn(secreto, paso), limpio):
            return paso
    return None


def uriDeAlta(secreto: str, usuario: str, servidor: str) -> str:
    """Dirección otpauth:// que va en el QR."""
    emisor = quote(f"httpWebServer ({servidor})", safe="")
    return f"otpauth://totp/{emisor}:{quote(usuario, safe='')}?secret={secreto}&issuer={emisor}"


def _hashCodigo(codigo: str) -> str:
    normal = "".join(c for c in codigo.upper() if c.isalnum())
    return hashlib.sha256(normal.encode("utf-8")).hexdigest()


def _codigoNuevo() -> str:
    crudo = base64.b32encode(secrets.token_bytes(BYTES_CODIGO)).decode("ascii")
    return "-".join(crudo[i:i + 4] for i in range(0, len(crudo), 4))


class SegundoFactor:
    """Estado del segundo factor de los usuarios. Quien llama confirma.

    Args:
        db: Conexión SQLite con `row_factory = sqlite3.Row`.
        claveMaestra: Con la que se cifran los secretos.
    """

    def __init__(self, db: sqlite3.Connection, claveMaestra: bytes) -> None:
        self._db = db
        self._clave = claveMaestra

    def _contexto(self, userId: int) -> bytes:
        # Ligado al usuario: copiar el secreto cifrado a otra fila no sirve.
        return CONTEXTO_CIFRADO + b"|" + str(userId).encode("ascii")

    def prepararAlta(self, userId: int) -> str:
        """Secreto pendiente de confirmar. No activa nada todavía."""
        secreto = generarSecreto()
        self._db.execute(
            "UPDATE users SET totp_pending = ? WHERE id = ?",
            (cifrado.cifrarTexto(secreto, self._clave, self._contexto(userId)), userId))
        return secreto

    def secretoPendiente(self, userId: int) -> str | None:
        guardado = self._db.execute(
            "SELECT totp_pending FROM users WHERE id = ?", (userId,)).fetchone()["totp_pending"]
        return cifrado.descifrarTexto(guardado, self._clave, self._contexto(userId)) if guardado else None

    def activar(self, userId: int, codigo: str, instante: float) -> list[str] | None:
        """Activa el alta pendiente si el código demuestra que la aplicación funciona.

        Returns:
            Los códigos de recuperación, que solo se ven esta vez; None si el
            código no vale.
        """
        secreto = self.secretoPendiente(userId)
        paso = pasoValido(secreto, codigo, instante, 0) if secreto else None
        if paso is None:
            return None
        self._db.execute(
            "UPDATE users SET totp_secret = totp_pending, totp_pending = NULL, totp_last_step = ? "
            "WHERE id = ?", (paso, userId))
        codigos = [_codigoNuevo() for _ in range(CODIGOS_RECUPERACION)]
        self._db.execute("DELETE FROM totp_recovery WHERE user_id = ?", (userId,))
        self._db.executemany("INSERT INTO totp_recovery (user_id, code_hash) VALUES (?, ?)",
                             [(userId, _hashCodigo(c)) for c in codigos])
        return codigos

    def verificar(self, userId: int, codigo: str, instante: float) -> bool:
        """Comprueba un código de la aplicación o de recuperación, y lo gasta.

        Raises:
            cifrado.ErrorCifrado: Si el secreto se cifró con otra clave maestra.
        """
        # El de recuperación primero: no depende de poder descifrar el secreto.
        if self._db.execute("DELETE FROM totp_recovery WHERE user_id = ? AND code_hash = ?",
                            (userId, _hashCodigo(codigo))).rowcount:
            return True
        fila = self._db.execute(
            "SELECT totp_secret, totp_last_step FROM users WHERE id = ?", (userId,)).fetchone()
        if fila is None or not fila["totp_secret"]:
            return False
        secreto = cifrado.descifrarTexto(fila["totp_secret"], self._clave, self._contexto(userId))
        paso = pasoValido(secreto, codigo, instante, fila["totp_last_step"])
        # La condición del UPDATE evita que dos peticiones a la vez gasten el mismo.
        return paso is not None and self._db.execute(
            "UPDATE users SET totp_last_step = ? WHERE id = ? AND totp_last_step < ?",
            (paso, userId, paso)).rowcount > 0

    def desactivar(self, userId: int) -> None:
        desactivarUsuario(self._db, userId)

    def codigosRestantes(self, userId: int) -> int:
        return self._db.execute(
            "SELECT COUNT(*) FROM totp_recovery WHERE user_id = ?", (userId,)).fetchone()[0]

    def apuntarFallo(self, userId: int, ahora: datetime) -> None:
        self._db.execute("INSERT INTO totp_attempts (user_id, attempted_at) VALUES (?, ?)",
                         (userId, ahora.isoformat()))

    def limpiarFallos(self, userId: int) -> None:
        self._db.execute("DELETE FROM totp_attempts WHERE user_id = ?", (userId,))

    def bloqueado(self, userId: int, maximo: int, minutos: int, ahora: datetime) -> bool:
        """Si la cuenta ha agotado los intentos de la ventana, desde cualquier IP."""
        limite = (ahora - timedelta(minutes=minutos)).isoformat()
        return self._db.execute(
            "SELECT COUNT(*) FROM totp_attempts WHERE user_id = ? AND attempted_at > ?",
            (userId, limite)).fetchone()[0] >= maximo


def desactivarUsuario(db: sqlite3.Connection, userId: int) -> None:
    """Quita el segundo factor. No necesita la clave maestra."""
    db.execute("UPDATE users SET totp_secret = NULL, totp_pending = NULL, totp_last_step = 0 "
               "WHERE id = ?", (userId,))
    db.execute("DELETE FROM totp_recovery WHERE user_id = ?", (userId,))
    db.execute("DELETE FROM totp_attempts WHERE user_id = ?", (userId,))


def main(argumentos: list[str] | None = None) -> int:
    """Quita el segundo factor de un usuario desde el servidor."""
    lector = argparse.ArgumentParser(description="Segundo factor de httpWebServer.")
    lector.add_argument("accion", choices=["desactivar"])
    lector.add_argument("usuario")
    opciones = lector.parse_args(argumentos)
    datos = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    ruta = os.path.join(datos, "app.db")
    if not os.path.exists(ruta):
        print(f"No hay base de datos en {ruta}.", file=sys.stderr)
        return 1
    with closing(sqlite3.connect(ruta, timeout=TIMEOUT_DB_S)) as db:
        db.row_factory = sqlite3.Row
        fila = db.execute("SELECT id FROM users WHERE username = ?", (opciones.usuario,)).fetchone()
        if fila is None:
            print(f"No existe el usuario «{opciones.usuario}».", file=sys.stderr)
            return 1
        desactivarUsuario(db, fila["id"])
        db.commit()
    print(f"Segundo factor de «{opciones.usuario}» desactivado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

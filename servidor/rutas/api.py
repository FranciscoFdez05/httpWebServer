"""API JSON: salud, versión y barra de conexión del pie."""

from __future__ import annotations

import logging
import os
import sqlite3

from flask import Blueprint, Response, jsonify, request
from flask_login import login_required

import estado
from servidor.contexto import contexto
from servidor.db import obtenerDb
from servidor.rutas.comun import soloAdmin
from servidor.servicios.almacenamiento import MB, espacioLibreMb, humanSize
from servidor.servicios.version import tuplaVersion

log = logging.getLogger("httpWebServer")

bp = Blueprint("api", __name__)


def _comprobarBaseDeDatos() -> str:
    try:
        obtenerDb().execute("SELECT COUNT(*) FROM users").fetchone()
        return "ok"
    except sqlite3.Error as exc:
        log.error("Health: la base de datos no responde: %s", exc)
        return f"error: {exc.__class__.__name__}"


def _comprobarSubidas(uploadDir: str) -> str:
    # El fallo clásico tras actualizar: el volumen existe pero el proceso ya no
    # puede escribir en él, y no se nota hasta que alguien intenta subir algo.
    if os.path.isdir(uploadDir) and os.access(uploadDir, os.W_OK):
        return "ok"
    log.error("Health: no se puede escribir en %s", uploadDir)
    return "error: no se puede escribir"


@bp.route("/api/health")
def health():
    """Comprobación de despliegue: "el contenedor está arriba" no es lo mismo
    que "la aplicación funciona". Por eso consulta de verdad la base de datos y
    el directorio de subidas, que es lo que se rompe al actualizar (volumen mal
    montado, permisos del volumen a nombre de otro usuario, esquema a medias).
    Devuelve 503 si algo falla, para que docker-update.sh pueda distinguirlo.
    """
    ctx = contexto()
    checks = {
        "database": _comprobarBaseDeDatos(),
        "uploads": _comprobarSubidas(ctx.config.uploadDir),
    }
    ok = all(valor == "ok" for valor in checks.values())
    payload = {
        "status": "ok" if ok else "error",
        "version": ctx.version,
        # Si el puerto HTTPS de Caddy sirve la aplicación. El HTTP sigue
        # siempre en claro, así que las sondas no dependen de esto.
        "https": ctx.tls.httpsActivo(),
        "checks": checks,
    }
    return jsonify(payload), (200 if ok else 503)


@bp.route("/api/version")
@soloAdmin
def api_version():
    """Versión instalada frente a la última publicada."""
    ctx = contexto()
    ultima = ctx.comprobadorVersion.ultima(forzar=request.args.get("forzar") == "1")
    return jsonify({
        "instalada": ctx.version,
        "ultima": ultima,
        "al_dia": None if ultima is None
                  else tuplaVersion(ultima) <= tuplaVersion(ctx.version),
    })


# ── Barra de conexión del pie ─────────────────────────────────────────────────
# Latencia, velocidad de descarga y de subida entre ESTE navegador y el
# servidor, más unos pocos datos del servidor. La medición la hace app.js; aquí
# solo están los extremos que la hacen posible. Todo menos el ping pide sesión:
# la prueba de velocidad mueve megas y el estado dice cuánto disco queda.

@bp.route("/api/ping")
def api_ping() -> Response:
    """Respuesta vacía para medir la latencia de ida y vuelta.

    Returns:
        Un 204 sin cuerpo y sin caché.
    """
    return Response(status=204, headers={"Cache-Control": "no-store"})


@bp.route("/api/estado")
@login_required
def api_estado() -> Response:
    """Datos del servidor que pinta la barra del pie.

    Returns:
        JSON con el tiempo en marcha, el disco libre, si el HTTPS está activo
        y el tamaño máximo que admite la prueba de subida desde este cliente.
    """
    ctx = contexto()
    libreMb = espacioLibreMb(ctx.config.uploadDir)
    enMarcha = estado.segundosEnMarcha()
    # Lo fija el before_request para ESTA petición según el ajuste y la
    # IP de origen: la prueba de subida no puede pasarse de ahí o recibiría un
    # 413 (y con él un aviso de "archivo demasiado grande" sin sentido).
    limiteSubida = request.max_content_length
    maxSubida = estado.MAX_BYTES_PRUEBA if not limiteSubida else min(
        estado.MAX_BYTES_PRUEBA, limiteSubida // 2
    )
    return jsonify({
        "enMarchaSegundos": enMarcha,
        "enMarcha": estado.formatearDuracion(enMarcha),
        "discoLibre": None if libreMb is None else humanSize(libreMb * MB),
        "https": ctx.tls.httpsActivo(),
        "maxSubidaBytes": maxSubida,
        "maxDescargaBytes": estado.MAX_BYTES_PRUEBA,
    })


@bp.route("/api/velocidad/descarga")
@login_required
def api_velocidad_descarga() -> Response:
    """Emite bytes de relleno para medir la velocidad de descarga.

    Query args:
        bytes: Tamaño pedido; se acota a estado.MAX_BYTES_PRUEBA.

    Returns:
        Un flujo application/octet-stream con Content-Length exacto.
    """
    totalBytes = estado.acotarBytes(request.args.get("bytes", type=int))
    return Response(
        estado.flujoDescarga(totalBytes),
        mimetype="application/octet-stream",
        headers={"Content-Length": str(totalBytes), "Cache-Control": "no-store"},
    )


@bp.route("/api/velocidad/subida", methods=["POST"])
@login_required
def api_velocidad_subida() -> Response:
    """Recibe y descarta bytes para medir la velocidad de subida.

    El cuerpo no toca el disco: se lee del socket y se tira. Pasa por el CSRF
    como cualquier POST (app.js manda el token en la cabecera X-CSRFToken).

    Returns:
        JSON con los bytes recibidos.
    """
    recibidos = estado.consumirSubida(request.stream)
    return jsonify({"bytes": recibidos})

"""Ganchos de petición: límite de subida, configuración inicial, cabeceras,
log de acceso, errores y ayudas para las plantillas."""

from __future__ import annotations

import logging
import time

from flask import Flask, Response, flash, g, redirect, request, session, url_for
from flask_login import current_user

from servidor.contexto import contexto
from servidor.peticion import borrarTemporalesDeSubida
from servidor.red import esDeLaLan
from servidor.seguridad import aplicarCabeceras, sinCacheHtml
from servidor.servicios.almacenamiento import (
    MB,
    humanSize,
    isPreviewable,
    supportsMetadataRemoval,
)

log = logging.getLogger("httpWebServer")

# Lo que se puede pedir sin que exista aún la cuenta de administración.
ENDPOINTS_SIN_SETUP = frozenset({"auth.setup", "static", "api.health", "https.descargar_ca"})

# El ping de la barra del pie llega cada minuto desde cada pestaña abierta:
# registrarlo enterraría las peticiones que sí interesan.
RUTAS_SIN_LOG = frozenset({"/api/ping"})


def prepararPeticion() -> None:
    """Sesión permanente, cronómetro del log y límite de subida de la petición."""
    session.permanent = True
    g.request_started_at = time.monotonic()
    # Se calcula aquí y no al arrancar porque el límite se cambia desde la
    # web: Werkzeug lo consulta al parsear el cuerpo de la petición, que ocurre
    # después de este gancho, así que cambiarlo ahora ya cuenta para esta misma
    # subida y para todos los workers por igual.
    ajustes = contexto().ajustes
    limiteMb = ajustes.limiteSubidaMb()
    # El límite existe para cuando el servidor está expuesto a internet. Desde
    # la propia red no hay nada de lo que protegerse —quien está dentro ya
    # podría llenar el disco de otras formas— y sí algo que perder: cortar a
    # mitad una subida de varios GB por un tope pensado para otra cosa.
    if limiteMb > 0 and ajustes.lanSinLimite() and esDeLaLan(request.remote_addr):
        limiteMb = 0
    request.fijarLimite(limiteMb * MB if limiteMb > 0 else None)


def exigirConfiguracionInicial():
    """Manda a /setup mientras no exista la cuenta de administración."""
    if request.endpoint in ENDPOINTS_SIN_SETUP:
        return None
    if not contexto().hayAdmin():
        return redirect(url_for("auth.setup"))
    return None


def registrarAcceso(respuesta: Response) -> Response:
    """Log de acceso tipo servidor web: ni waitress ni gunicorn (sin
    --access-logfile) registran las peticiones por su cuenta."""
    if request.path.startswith("/static/") or request.path in RUTAS_SIN_LOG:
        return respuesta
    inicio = g.pop("request_started_at", None)
    duracionMs = (time.monotonic() - inicio) * 1000 if inicio else 0
    usuario = current_user.username if current_user.is_authenticated else "anon"
    log.info(
        "%s %s %s -> %s (%s, %.0f ms)",
        request.remote_addr,
        request.method,
        request.full_path.rstrip("?"),
        respuesta.status_code,
        usuario,
        duracionMs,
    )
    return respuesta


def subidaDemasiadoGrande(error):
    """Sin este manejador, pasarse del límite devuelve la página de error cruda
    de Werkzeug a mitad de subida y el usuario no llega a saber por qué."""
    flash(
        f"El archivo supera el límite de subida "
        f"({contexto().ajustes.limiteSubidaMb()} MB por petición).",
        "error",
    )
    destino = "ficheros.upload" if current_user.is_authenticated else "ficheros.index"
    return redirect(url_for(destino)), 413


def ayudasPlantillas() -> dict:
    """Funciones y valores disponibles en todas las plantillas."""
    ctx = contexto()
    return {
        "human_size": humanSize,
        "is_previewable": isPreviewable,
        "supports_metadata_removal": supportsMetadataRemoval,
        "min_password_length": ctx.ajustes.longitudMinimaPassword(),
        # Se pinta en el pie de todas las páginas. Saber a simple vista qué
        # versión está sirviendo evita la duda de si una actualización llegó a
        # aplicarse, sin tener que entrar al servidor a mirarlo.
        "version": ctx.version,
    }


def registrar(app: Flask, hsts: bool) -> None:
    """Engancha todos los ganchos en la aplicación.

    El orden importa: Flask ejecuta los after_request al revés de como se
    registran, así que el log de acceso ve la respuesta final con su código.

    Args:
        app: Aplicación.
        hsts: Si se envía Strict-Transport-Security.
    """
    app.before_request(prepararPeticion)
    app.before_request(exigirConfiguracionInicial)
    app.teardown_request(borrarTemporalesDeSubida)
    app.after_request(sinCacheHtml)
    app.after_request(lambda respuesta: aplicarCabeceras(respuesta, hsts))
    app.after_request(registrarAcceso)
    app.register_error_handler(413, subidaDemasiadoGrande)
    app.context_processor(ayudasPlantillas)

"""Cabeceras de seguridad, política de cookies por esquema y clave de sesión."""

from __future__ import annotations

import logging
import os
import secrets
import tempfile

from flask import Config as ConfigBase
from flask import Flask, Response, has_request_context, request

log = logging.getLogger("httpWebServer")

# Las plantillas no llevan ni un solo <script> en línea ni un onclick: todo el
# JavaScript vive en static/app.js. Eso permite prohibir el script en línea sin
# 'unsafe-inline', que es lo único que convierte a la CSP en una defensa real
# contra XSS en vez de en un adorno.
CSP_PAGINAS = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "media-src 'self'; "
    "object-src 'self'; "      # el <embed> del visor de PDF
    "frame-src 'self'; "       # el <iframe> de la vista previa de texto
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'self'"
)

# Los ficheros que sirven /download y /preview son contenido subido por
# usuarios. Aquí la respuesta ES el fichero, así que se le prohíbe cargar
# absolutamente nada: si algún día se cuela un tipo previsualizable capaz de
# ejecutar algo, no tendrá con qué llamar a casa.
CSP_FICHEROS = (
    "default-src 'none'; "
    "img-src 'self'; "
    "media-src 'self'; "
    "style-src 'unsafe-inline'; "
    "frame-ancestors 'self'"
)

SUFIJO_COOKIE_HTTPS = "_https"
NOMBRE_FICHERO_CLAVE = "secret_key"
BYTES_CLAVE = 32


class ConfigSegunEsquema(ConfigBase):
    """app.config que responde las claves de las cookies según el esquema de la petición.

    Flask (la cookie de sesión) y Flask-Login (la de «recuérdame») leen estas
    claves de app.config cada vez que emiten o leen la cookie. Cambiarlas por
    petición reasignando app.config no vale: con varios hilos, una petición
    https le cambiaría la política a otra http que se atiende a la vez. Aquí
    no se escribe nada; la respuesta depende de la petición en curso.
    """

    CLAVES = frozenset({
        "SESSION_COOKIE_NAME", "SESSION_COOKIE_SECURE",
        "REMEMBER_COOKIE_NAME", "REMEMBER_COOKIE_SECURE",
    })
    porEsquema = False

    def _segunEsquema(self, clave, valor):
        if (not self.porEsquema or clave not in self.CLAVES
                or not has_request_context() or not request.is_secure):
            return valor
        return True if clave.endswith("_SECURE") else f"{valor}{SUFIJO_COOKIE_HTTPS}"

    def __getitem__(self, clave):
        return self._segunEsquema(clave, super().__getitem__(clave))

    def get(self, clave, defecto=None):
        # dict.get no pasa por __getitem__: sin esto Flask-Login, que usa
        # config.get(), se saltaría la política.
        return self[clave] if clave in self else defecto


class AppConCookiesPorEsquema(Flask):
    """Flask con `ConfigSegunEsquema` como clase de configuración."""

    config_class = ConfigSegunEsquema


def cargarSecretKey(dataDir: str, desdeEntorno: str | None) -> str:
    """Clave de sesión: la del entorno o una generada y persistida en disco.

    Persist a generated key to disk so sessions (and "remember me" logins)
    survive process restarts instead of being invalidated every time.

    La creación es atómica: se escribe en un temporal con permisos 600 y se
    enlaza con el nombre final, operación que falla si otro worker de
    gunicorn se adelantó. Antes los dos workers podían generar cada uno la
    suya en el primer arranque y las sesiones de uno no valían en el otro.

    Args:
        dataDir: Directorio de datos.
        desdeEntorno: SECRET_KEY del entorno, si la hay.

    Returns:
        La clave a usar.
    """
    if desdeEntorno:
        return desdeEntorno
    ruta = os.path.join(dataDir, NOMBRE_FICHERO_CLAVE)
    existente = _leerClave(ruta)
    if existente:
        return existente
    nueva = secrets.token_hex(BYTES_CLAVE)
    descriptor, temporal = tempfile.mkstemp(dir=dataDir, prefix=".secret_key-")
    try:
        with os.fdopen(descriptor, "w") as salida:
            salida.write(nueva)
        try:
            os.link(temporal, ruta)
        except FileExistsError:
            return _leerClave(ruta) or nueva
        except OSError:
            # Sistema de ficheros sin enlaces duros: se sustituye sin más. En
            # el peor caso dos workers escriben y gana el último, como antes.
            os.replace(temporal, ruta)
            return nueva
    finally:
        if os.path.exists(temporal):
            os.remove(temporal)
    return nueva


def _leerClave(ruta: str) -> str | None:
    try:
        with open(ruta, encoding="utf-8") as entrada:
            return entrada.read().strip() or None
    except FileNotFoundError:
        return None


def aplicarCabeceras(respuesta: Response, hsts: bool) -> Response:
    """Añade las cabeceras de seguridad sin pisar las que ya traiga la respuesta.

    Args:
        respuesta: Respuesta saliente.
        hsts: Si se envía Strict-Transport-Security.
    """
    cabeceras = respuesta.headers
    cabeceras.setdefault("Content-Security-Policy", CSP_PAGINAS)
    cabeceras.setdefault("X-Content-Type-Options", "nosniff")
    # El servidor no se embebe en sitios de terceros; frame-ancestors ya lo dice
    # para navegadores modernos y X-Frame-Options cubre a los que no.
    cabeceras.setdefault("X-Frame-Options", "SAMEORIGIN")
    # Sin esto, al pinchar el enlace del pie se filtraría la URL interna del
    # servidor (y con ella el nombre del fichero) al sitio de destino.
    cabeceras.setdefault("Referrer-Policy", "same-origin")
    cabeceras.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=(), interest-cohort=()"
    )
    # HSTS solo cuando TODO va cifrado (proxy ajeno con TLS). Con el Caddy
    # propio no: la cabecera vale para el host entero sin mirar el puerto, y el
    # navegador convertiría en https:// el puerto en claro, que es justo el
    # acceso de rescate si el certificado deja de valer.
    if hsts:
        cabeceras.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return respuesta


def sinCacheHtml(respuesta: Response) -> Response:
    """Prohíbe cachear las páginas HTML.

    Sin esto el navegador guarda el HTML (y su bfcache) y el botón "atrás"
    desde el menú principal vuelve a pintar el login ya usado. Solo afecta a
    las páginas; descargas y vistas previas siguen siendo cacheables.
    """
    if respuesta.mimetype == "text/html":
        respuesta.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        respuesta.headers["Pragma"] = "no-cache"
        respuesta.headers["Expires"] = "0"
    return respuesta

"""Servidor de archivos para la red local.

Punto de entrada: `crearApp`, una Application Factory. Construye una
aplicación Flask completa a partir de una configuración, así que los tests
pueden crear tantas como quieran, cada una con sus ajustes, sin depender de
variables globales.

Example:
    >>> from servidor import crearApp
    >>> app = crearApp(version="2.1.0")  # doctest: +SKIP
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta

from flask_login import LoginManager
from flask_wtf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

import tls
from servidor import db, ganchos, rutas
from servidor.config import RAIZ_PROYECTO, AjustesDinamicos, ConfigServidor
from servidor.contexto import CLAVE_EXTENSION, ContextoServidor, repoUsuarios
from servidor.peticion import PeticionConSubidaDirecta
from servidor.seguridad import AppConCookiesPorEsquema, cargarSecretKey
from servidor.servicios.almacenamiento import limpiarTemporalesHuerfanos
from servidor.servicios.version import ComprobadorVersion
from servidor.usuario import User

log = logging.getLogger("httpWebServer")

DURACION_SESION = timedelta(days=30)


def crearApp(config: ConfigServidor | None = None, version: str = "0.0.0",
             servicioTls: tls.ServicioTls | None = None,
             comprobadorVersion: ComprobadorVersion | None = None,
             arrancarTareas: bool = True) -> AppConCookiesPorEsquema:
    """Crea y configura la aplicación.

    Args:
        config: Configuración; por defecto se lee del entorno y config.ini.
        version: Versión del código, que se muestra en el pie y en /api/health.
        servicioTls: Servicio del HTTPS; por defecto uno según la config.
        comprobadorVersion: Consulta de la versión publicada; inyectable.
        arrancarTareas: Si se ejecutan las tareas de arranque (migración del
            esquema, barrido de temporales y convergencia de Caddy).

    Returns:
        La aplicación lista para servir.
    """
    config = config or ConfigServidor.desdeEntorno()
    os.makedirs(config.uploadDir, exist_ok=True)
    servicioTls = servicioTls or tls.ServicioTls(
        tls.ConfigTls.desdeEntorno(config.dataDir, config.serverPort, config.httpsPort)
    )

    app = AppConCookiesPorEsquema(
        "servidor",
        root_path=RAIZ_PROYECTO,
        template_folder="templates",
        static_folder="static",
    )
    app.extensions[CLAVE_EXTENSION] = ContextoServidor(
        config=config,
        ajustes=AjustesDinamicos(config.dataDir),
        tls=servicioTls,
        version=version,
        comprobadorVersion=comprobadorVersion or ComprobadorVersion(),
    )
    app.request_class = PeticionConSubidaDirecta
    app.secret_key = cargarSecretKey(config.dataDir, config.secretKey)
    _configurarProxy(app, config, servicioTls)
    _configurarCookies(app, config)
    _configurarLogin(app)
    CSRFProtect(app)
    db.registrar(app)
    ganchos.registrar(app, hsts=config.secureCookies)
    rutas.registrar(app)

    if not config.secureCookies and not servicioTls.httpsActivo():
        log.warning(
            "Sin HTTPS: la sesión y la contraseña viajan en claro. Correcto solo en "
            "una LAN de confianza. Para cifrarlo: activa el HTTPS desde "
            "Administración → HTTPS (certificado propio de la red local), o pon un "
            "proxy con TLS delante y BEHIND_PROXY=true en .env."
        )
    if arrancarTareas:
        _tareasDeArranque(config, servicioTls)
    return app


def _configurarProxy(app: AppConCookiesPorEsquema, config: ConfigServidor,
                     servicioTls: tls.ServicioTls) -> None:
    # Detrás de un proxy con TLS, sin esto request.remote_addr sería siempre la IP
    # del proxy: el log de acceso no distinguiría a nadie y el bloqueo por intentos
    # fallidos contaría todos los intentos del mundo en el mismo cubo, con lo que o
    # no bloquea nunca o bloquea a todos a la vez. x_for=1 porque se confía en UN
    # salto: el proxy propio, que reescribe la cabecera.
    #
    # Con el Caddy propio (CADDY_ADMIN_URL) también: es un proxy, la app no
    # publica su puerto y solo se llega a ella a través de él, y Caddy fija él
    # mismo X-Forwarded-For y X-Forwarded-Proto sin dejar pasar los del cliente.
    # x_proto es lo que hace que request.is_secure sepa si la petición original
    # llegó por el puerto HTTPS.
    if config.behindProxy or servicioTls.gestionado():
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)


def _configurarCookies(app: AppConCookiesPorEsquema, config: ConfigServidor) -> None:
    app.config.porEsquema = config.cookiesPorEsquema
    app.config["PERMANENT_SESSION_LIFETIME"] = DURACION_SESION
    app.config["REMEMBER_COOKIE_DURATION"] = DURACION_SESION
    # La cookie de sesión y la de "recuérdame" no las necesita nunca JavaScript, y
    # SameSite=Lax evita que un sitio de terceros dispare peticiones autenticadas.
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["REMEMBER_COOKIE_HTTPONLY"] = True
    app.config["REMEMBER_COOKIE_SAMESITE"] = "Lax"
    # Explícito porque Flask-Login lo lee con un valor por defecto propio si falta,
    # y entonces ConfigSegunEsquema no tendría nombre al que añadir el sufijo.
    app.config["REMEMBER_COOKIE_NAME"] = "remember_token"
    # Secure impide que el navegador mande la cookie por HTTP en claro. Solo se
    # puede activar si hay TLS delante: sobre HTTP pelado el navegador nunca
    # devolvería la cookie y el login quedaría en un bucle sin explicación. Con
    # "auto", ConfigSegunEsquema lo activa en cada petición que llega por HTTPS.
    app.config["SESSION_COOKIE_SECURE"] = config.secureCookies
    app.config["REMEMBER_COOKIE_SECURE"] = config.secureCookies


def _configurarLogin(app: AppConCookiesPorEsquema) -> None:
    gestor = LoginManager(app)
    gestor.login_view = "auth.login"
    # "basic" (por defecto) y no "strong": en LAN la IP del cliente cambia al
    # saltar de wifi a cable y "strong" cerraría la sesión en cada cambio.
    gestor.session_protection = "basic"
    gestor.login_message = "Debes iniciar sesión para acceder a esta página."
    gestor.login_message_category = "error"

    @gestor.user_loader
    def cargarUsuario(userId: str) -> User | None:
        fila = repoUsuarios().porId(userId)
        return User(fila) if fila else None


def _tareasDeArranque(config: ConfigServidor, servicioTls: tls.ServicioTls) -> None:
    db.inicializarEsquema(config.dbPath, config.uploadDir, config.dbTimeoutS)
    limpiarTemporalesHuerfanos(config.uploadDir)
    log.info("Datos en %s (base de datos: %s)", config.dataDir, config.dbPath)
    # Reaplica en Caddy el HTTPS guardado (solo con Docker); en un hilo para no
    # retrasar el arranque ni depender de que el proxy ya esté escuchando.
    servicioTls.convergerEnSegundoPlano()


__all__ = ["crearApp", "ConfigServidor"]

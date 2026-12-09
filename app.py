import configparser
import io
import ipaddress
import logging
import math
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

from flask import (
    Config as ConfigBase, Flask, Request as PeticionBase, request, redirect,
    url_for, render_template, send_from_directory, send_file, abort, flash, g,
    jsonify, session, has_request_context, Response
)
from flask_login import (
    LoginManager, UserMixin, login_user, logout_user,
    login_required, current_user
)
from flask_wtf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

from PIL import Image
from pypdf import PdfReader, PdfWriter

import accesos
import actualizacion
import ajustes
import estado
import metadatos
import tls

# Versión del código. Es la única fuente: docker-update.sh la lee de aquí
# para etiquetar la imagen que construye (porfolio de imágenes etiquetadas =
# poder volver atrás en segundos) y /api/health la devuelve para saber qué
# versión está realmente en marcha, no cuál crees que desplegaste.
__version__ = "2.0.0"

# Explicit allowlist of MIME types that are safe to render inline (never
# includes text/html, xml, or svg, which could execute script if previewed
# same-origin). The client-supplied upload Content-Type is never trusted for
# this decision — mime_type is always derived server-side from the filename.
SAFE_PREVIEW_MIME_TYPES = {
    "application/pdf",
    "image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp",
    "image/tiff", "image/x-icon",
    "audio/mpeg", "audio/ogg", "audio/wav", "audio/webm", "audio/aac", "audio/flac",
    "video/mp4", "video/webm", "video/ogg", "video/quicktime",
    "text/plain",
}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif"}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA_DIR = os.path.join(BASE_DIR, "data")
DATA_DIR = os.environ.get("DATA_DIR", DEFAULT_DATA_DIR)
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "app.db")

# La consola de Windows usa cp1252 por defecto, y ahí cualquier mensaje con un
# acento o una flecha hace que logging escupa un UnicodeEncodeError con su
# traza en mitad del arranque. En el contenedor no pasa (todo es UTF-8), pero
# ejecutando "python app.py" en Windows sí, y el error asusta más que el propio
# mensaje que intentaba imprimirse. errors="replace" además garantiza que un
# nombre de fichero raro en el log de acceso nunca tumbe una petición.
for _flujo in (sys.stdout, sys.stderr):
    try:
        _flujo.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass  # no siempre es un flujo de texto reconfigurable

# Sin esto no se ve absolutamente nada por consola: waitress anuncia el
# "Serving on ..." con logging.info, y sin handlers configurados Python solo
# deja pasar WARNING o superior. Va a stdout para que "docker logs" lo recoja
# igual que cuando se ejecuta a mano con "python app.py".
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("httpWebServer")

# config.ini son los valores de fábrica: viaja con el código y se actualiza con
# él, así que editarlo en el servidor choca con cada git pull. El entorno (.env,
# que no se versiona) manda sobre él, y es ahí donde se configura una
# instalación concreta. Todos los ajustes de abajo siguen esa misma regla.
CONFIG_PATH = os.path.join(BASE_DIR, "config.ini")
_config = configparser.ConfigParser()
_config.read(CONFIG_PATH)


def ajuste(seccion, clave, env, defecto):
    valor = os.environ.get(env, "").strip()
    if valor:
        return valor
    return _config.get(seccion, clave, fallback=str(defecto))


def ajuste_int(seccion, clave, env, defecto):
    valor = ajuste(seccion, clave, env, defecto)
    try:
        return int(str(valor).strip())
    except (TypeError, ValueError):
        log.warning("Valor no numérico para %s (%s); se usa %s", env, valor, defecto)
        return defecto


def ajuste_bool(seccion, clave, env, defecto):
    valor = str(ajuste(seccion, clave, env, defecto)).strip().lower()
    if valor in ("1", "true", "yes", "on", "si", "sí"):
        return True
    if valor in ("0", "false", "no", "off"):
        return False
    return bool(defecto)


SERVER_PORT = ajuste_int("server", "port", "PORT", tls.PUERTO_HTTP_POR_DEFECTO)
HTTPS_PORT = ajuste_int("server", "https_port", "HTTPS_PORT", tls.PUERTO_HTTPS_POR_DEFECTO)

# Ruta de exiftool para "Ver metadatos". Se resuelve una vez al arrancar: si no
# está instalado, el botón no se pinta en vez de fallar al pulsarlo.
EXIFTOOL_PATH = ajuste("metadata", "exiftool", "EXIFTOOL_PATH", metadatos.EJECUTABLE_POR_DEFECTO)
EXIFTOOL_DISPONIBLE = metadatos.disponible(EXIFTOOL_PATH)

# ── Ajustes que se cambian desde la web ───────────────────────────────────────
# Límites de subida y política de acceso viven en ajustes.py y se leen en cada
# petición, no aquí: son los que el administrador puede cambiar desde
# Administración → Ajustes, y un valor capturado al arrancar dejaría a cada
# worker de gunicorn con una copia distinta según cuándo se guardó el cambio.
def limite_subida_mb():
    return ajustes.valor("max_upload_mb", DATA_DIR)


def lan_sin_limite():
    return ajustes.valor("lan_sin_limite", DATA_DIR)


def cuota_usuario_mb():
    return ajustes.valor("user_quota_mb", DATA_DIR)


def disco_reservado_mb():
    return ajustes.valor("min_free_disk_mb", DATA_DIR)


def longitud_minima_password():
    return ajustes.valor("min_password_length", DATA_DIR)


def intentos_maximos_login():
    return ajustes.valor("login_max_attempts", DATA_DIR)


def ventana_login_minutos():
    return ajustes.valor("login_window_minutes", DATA_DIR)


# ── Red local ─────────────────────────────────────────────────────────────────
# Las redes que cuentan como "de casa", escritas una a una a propósito. La
# alternativa cómoda —ipaddress.is_private— mete dentro cosas que no son una
# LAN (los rangos de documentación como 203.0.113.0/24, por ejemplo), y aquí de
# esta lista depende a quién se le aplica el límite de subida.
REDES_LAN = tuple(ipaddress.ip_network(red) for red in (
    "10.0.0.0/8",        # RFC 1918
    "172.16.0.0/12",     # RFC 1918 (incluye el puente de Docker, 172.17.x)
    "192.168.0.0/16",    # RFC 1918
    "127.0.0.0/8",       # la propia máquina
    "169.254.0.0/16",    # enlace local, sin DHCP
    "::1/128",           # la propia máquina, IPv6
    "fc00::/7",          # direcciones únicas locales, IPv6
    "fe80::/10",         # enlace local, IPv6
))


def es_de_la_lan(ip):
    """Si la petición viene de la propia red (o de la propia máquina).

    Se mira la IP de origen tal cual la ve la aplicación. Detrás de un proxy
    inverso eso es la IP del proxy —privada— salvo que BEHIND_PROXY esté a true
    y ProxyFix esté leyendo X-Forwarded-For; de ahí el aviso en la pantalla de
    Ajustes, porque con un proxy mal configurado todo el mundo parecería estar
    dentro de la LAN.
    """
    if not ip:
        return False
    try:
        direccion = ipaddress.ip_address(ip)
    except ValueError:
        return False
    # Un cliente IPv4 sobre un socket IPv6 llega como ::ffff:192.168.1.7, y
    # sobre esa forma is_private no responde por la IPv4 que lleva dentro.
    direccion = getattr(direccion, "ipv4_mapped", None) or direccion
    return any(direccion in red for red in REDES_LAN if red.version == direccion.version)


# ── Subidas: del socket al disco una sola vez ─────────────────────────────────
# Werkzeug, por su cuenta, escribe cada fichero que llega en un temporal del
# sistema y luego lo copia al destino en trozos de 16 KB. Son dos escrituras
# completas del fichero (y una lectura entera de más) para algo que puede
# ocupar varios GB: en una LAN rápida el cuello de botella pasa a ser el disco,
# no la red, y la subida va a la mitad de lo que podría.
#
# Aquí el temporal se crea YA en el directorio de subidas, así que está en el
# mismo sistema de ficheros que el destino final y guardar es un rename: cero
# bytes copiados. El prefijo con punto lo distingue de un fichero subido de
# verdad (nada del código lista este directorio, pero un punto delante lo deja
# claro para quien mire el volumen).
PREFIJO_TEMPORAL = ".subiendo-"


class PeticionConSubidaDirecta(PeticionBase):
    def _get_file_stream(self, total_content_length, content_type,
                         filename=None, content_length=None):
        if not filename:
            # Un campo normal del formulario (visibility, csrf_token…): sigue
            # yendo en memoria como siempre.
            return super()._get_file_stream(
                total_content_length, content_type, filename, content_length
            )
        descriptor, ruta_temporal = tempfile.mkstemp(
            dir=UPLOAD_DIR, prefix=PREFIJO_TEMPORAL
        )
        # Se cierra el descriptor y se vuelve a abrir por ruta: un fichero
        # abierto con os.fdopen tiene como .name el número del descriptor, y
        # es por .name por donde guardar_subida averigua que puede renombrar
        # en vez de copiar.
        os.close(descriptor)
        flujo = open(ruta_temporal, "rb+")
        # Si la subida se corta a la mitad (el navegador cancela, la red se
        # cae, el límite de tamaño la rechaza) nadie llegará a renombrar este
        # fichero: se apunta para cerrarlo y borrarlo al terminar la petición.
        g.setdefault("temporales_de_subida", []).append(flujo)
        return flujo


def guardar_subida(archivo, destino):
    """Deja en `destino` el fichero recibido, sin copiarlo si se puede evitar."""
    flujo = archivo.stream
    origen = getattr(flujo, "name", None)
    if isinstance(origen, str) and os.path.dirname(origen) == UPLOAD_DIR:
        # Cerrar antes de renombrar no es opcional: en Windows, mover o borrar
        # un fichero con un descriptor abierto encima falla.
        flujo.close()
        os.replace(origen, destino)
        # mkstemp crea con 600; los ficheros que escribía save() quedaban en
        # 644. Se iguala para no dejar el volumen con dos permisos distintos
        # según la versión con la que se subió cada cosa.
        os.chmod(destino, 0o644)
        pendientes = g.get("temporales_de_subida")
        if pendientes and flujo in pendientes:
            pendientes.remove(flujo)      # ya no hay nada que limpiar al final
        return

    # Camino de reserva: si algún día Werkzeug deja de usar este gancho, o la
    # parte venía en memoria por ser diminuta, se copia como siempre. El búfer
    # de 1 MB en vez de los 16 KB de la biblioteca ahorra la mayor parte de las
    # llamadas al sistema en un fichero grande.
    archivo.save(destino, buffer_size=1024 * 1024)


def limpiar_temporales_huerfanos():
    """Barrido de arranque: si el proceso murió a media subida, el temporal se
    quedó ahí ocupando sitio y ya no lo va a reclamar nadie."""
    try:
        nombres = os.listdir(UPLOAD_DIR)
    except OSError:
        return
    for nombre in nombres:
        if not nombre.startswith(PREFIJO_TEMPORAL):
            continue
        camino = os.path.join(UPLOAD_DIR, nombre)
        try:
            # Una hora de margen: con varios workers, otro proceso puede estar
            # recibiendo ahora mismo una subida larga en su propio temporal.
            if time.time() - os.path.getmtime(camino) < 3600:
                continue
            os.remove(camino)
            log.info("Temporal de subida huérfano borrado: %s", nombre)
        except OSError:
            pass


# ── Seguridad ─────────────────────────────────────────────────────────────────
# behind_proxy activa dos cosas que solo son correctas detrás de un proxy con
# TLS: leer las cabeceras X-Forwarded-* (si no, el log y el bloqueo por intentos
# verían siempre la IP del proxy, y el bloqueo sería inútil) y marcar las
# cookies como Secure. Ponerlo a true sin proxy rompe el login; dejarlo a false
# detrás de uno deja las cookies viajando sin la marca Secure.
BEHIND_PROXY = ajuste_bool("security", "behind_proxy", "BEHIND_PROXY", False)

# HTTPS de la red local: lo termina el Caddy propio de este proyecto (ver
# tls.py) y se gobierna desde Administración → HTTPS. La app siempre habla en
# claro con Caddy; el estado vive en el volumen de datos, porque ni config.ini
# ni .env se pueden escribir desde dentro del contenedor.
TLS = tls.ServicioTls(tls.ConfigTls.desdeEntorno(DATA_DIR, SERVER_PORT, HTTPS_PORT))

# Con el Caddy propio, HTTP y HTTPS conviven en dos puertos del mismo host, y
# la política de las cookies tiene que ser POR PETICIÓN, no una para todo:
#
#   · Por https llevan Secure y un nombre propio (sufijo _https). Las cookies
#     no distinguen puertos, y Chromium no deja que un origen en claro
#     sobrescriba una cookie Secure del mismo nombre: con un nombre compartido,
#     quien hubiera entrado antes por HTTPS ya no podría iniciar sesión por HTTP.
#   · Por http, sin Secure (el navegador la descartaría y el login entraría en
#     bucle) y con el nombre de siempre, para no cerrar las sesiones abiertas.
#
# BEHIND_PROXY=true significa lo contrario: un proxy ajeno con TLS para todo,
# sin puerto en claro. Ahí Secure va siempre, como antes.
_secure_cookies = str(ajuste("security", "secure_cookies", "SECURE_COOKIES", "auto")).lower()
if _secure_cookies == "auto":
    SECURE_COOKIES = BEHIND_PROXY
    COOKIES_POR_ESQUEMA = not BEHIND_PROXY
else:
    SECURE_COOKIES = _secure_cookies in ("1", "true", "yes", "on", "si", "sí")
    COOKIES_POR_ESQUEMA = False

SUFIJO_COOKIE_HTTPS = "_https"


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
    config_class = ConfigSegunEsquema


# Segundos que una petición espera a que se libere la base de datos antes de
# rendirse. Con subidas grandes y varios workers, 5 s (el valor por defecto de
# sqlite3) se queda corto.
DB_TIMEOUT_S = ajuste_int("server", "db_timeout_seconds", "DB_TIMEOUT_SECONDS", 30)

os.makedirs(UPLOAD_DIR, exist_ok=True)

app = AppConCookiesPorEsquema(__name__)
app.config.porEsquema = COOKIES_POR_ESQUEMA
app.request_class = PeticionConSubidaDirecta
_secret_key = os.environ.get("SECRET_KEY")
if not _secret_key:
    # Persist a generated key to disk so sessions (and "remember me" logins)
    # survive process restarts instead of being invalidated every time.
    _secret_key_path = os.path.join(DATA_DIR, "secret_key")
    if os.path.exists(_secret_key_path):
        with open(_secret_key_path, "r") as f:
            _secret_key = f.read().strip()
    if not _secret_key:
        _secret_key = secrets.token_hex(32)
        with open(_secret_key_path, "w") as f:
            f.write(_secret_key)
app.secret_key = _secret_key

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
if BEHIND_PROXY or TLS.gestionado():
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
app.config["REMEMBER_COOKIE_DURATION"] = timedelta(days=30)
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
app.config["SESSION_COOKIE_SECURE"] = SECURE_COOKIES
app.config["REMEMBER_COOKIE_SECURE"] = SECURE_COOKIES

if not SECURE_COOKIES and not TLS.httpsActivo():
    log.warning(
        "Sin HTTPS: la sesión y la contraseña viajan en claro. Correcto solo en "
        "una LAN de confianza. Para cifrarlo: activa el HTTPS desde "
        "Administración → HTTPS (certificado propio de la red local), o pon un "
        "proxy con TLS delante y BEHIND_PROXY=true en .env."
    )


# Se registra antes que CSRFProtect a propósito: su gancho lee el formulario, y
# a una dirección bloqueada no se le acepta ni el cuerpo de una subida.
@app.before_request
def rechazarDireccionBloqueada() -> Response | None:
    """Corta con un 403 las peticiones de las direcciones bloqueadas.

    /api/health queda fuera: lo consultan Docker y docker-update.sh, y bloquear
    sin querer la red interna de Docker haría pasar por caído un servidor sano.

    Returns:
        La respuesta 403, o None para seguir con la petición.
    """
    if request.endpoint == "health":
        return None
    if not accesos.estaBloqueada(request.remote_addr, accesos.RepositorioBloqueos(get_db()).redes()):
        return None
    return Response("Acceso bloqueado por el administrador.\n", status=403, mimetype="text/plain")


login_manager = LoginManager(app)
login_manager.login_view = "login"
# "basic" (por defecto) y no "strong": en LAN la IP del cliente cambia al
# saltar de wifi a cable y "strong" cerraría la sesión en cada cambio.
login_manager.session_protection = "basic"
login_manager.login_message = "Debes iniciar sesión para acceder a esta página."
login_manager.login_message_category = "error"
csrf = CSRFProtect(app)


@app.before_request
def make_session_permanent():
    session.permanent = True
    g.request_started_at = time.monotonic()
    # Se sincroniza aquí y no al arrancar porque el límite se cambia desde la
    # web: Werkzeug lo consulta al parsear el cuerpo de la petición, que ocurre
    # después de este gancho, así que cambiarlo ahora ya cuenta para esta misma
    # subida y para todos los workers por igual.
    mb = limite_subida_mb()
    # El límite existe para cuando el servidor está expuesto a internet. Desde
    # la propia red no hay nada de lo que protegerse —quien está dentro ya
    # podría llenar el disco de otras formas— y sí algo que perder: cortar a
    # mitad una subida de varios GB por un tope pensado para otra cosa.
    if mb > 0 and lan_sin_limite() and es_de_la_lan(request.remote_addr):
        mb = 0
    app.config["MAX_CONTENT_LENGTH"] = mb * 1024 * 1024 if mb > 0 else None


@app.teardown_request
def borrar_temporales_de_subida(exc=None):
    """Cierra la petición sin dejar basura.

    Una subida que termina bien renombra su temporal y no deja nada que
    borrar; una que se corta (cancelada, red caída, rechazada por tamaño) sí,
    y esos bytes ya escritos ocupan disco hasta que alguien los encuentre.
    """
    for flujo in g.pop("temporales_de_subida", []):
        try:
            flujo.close()
        except OSError:
            pass
        try:
            os.remove(flujo.name)
        except OSError:
            # En Windows también salta aquí si algo mantiene el fichero
            # abierto. El barrido de arranque lo recogerá más adelante.
            pass


@app.after_request
def no_store_html(response):
    # Sin esto el navegador guarda el HTML (y su bfcache) y el botón "atrás"
    # desde el menú principal vuelve a pintar el login ya usado. Solo afecta a
    # las páginas; descargas y vistas previas siguen siendo cacheables.
    if response.mimetype == "text/html":
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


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


@app.after_request
def security_headers(response):
    response.headers.setdefault("Content-Security-Policy", CSP_PAGINAS)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    # El servidor no se embebe en sitios de terceros; frame-ancestors ya lo dice
    # para navegadores modernos y X-Frame-Options cubre a los que no.
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    # Sin esto, al pinchar el enlace del pie se filtraría la URL interna del
    # servidor (y con ella el nombre del fichero) al sitio de destino.
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=(), interest-cohort=()"
    )
    # HSTS solo cuando TODO va cifrado (proxy ajeno con TLS). Con el Caddy
    # propio no: la cabecera vale para el host entero sin mirar el puerto, y el
    # navegador convertiría en https:// el puerto en claro, que es justo el
    # acceso de rescate si el certificado deja de valer.
    if SECURE_COOKIES:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


@app.errorhandler(413)
def upload_demasiado_grande(error):
    # Sin este manejador, pasarse del límite devuelve la página de error cruda
    # de Werkzeug a mitad de subida y el usuario no llega a saber por qué.
    flash(
        f"El archivo supera el límite de subida ({limite_subida_mb()} MB por petición).",
        "error",
    )
    return redirect(url_for("upload" if current_user.is_authenticated else "index")), 413


@app.after_request
def log_request(response):
    # Log de acceso tipo servidor web: ni waitress ni gunicorn (sin
    # --access-logfile) registran las peticiones por su cuenta.
    # El ping de la barra del pie llega cada minuto desde cada pestaña abierta:
    # registrarlo enterraría las peticiones que sí interesan.
    if request.path.startswith("/static/") or request.path == "/api/ping":
        return response
    # Igual con la prueba de velocidad: encadena decenas de peticiones en
    # 20 s. Solo se registran las fallidas, que son las que dicen algo.
    if request.path.startswith("/api/velocidad/") and response.status_code < 400:
        return response
    started = g.pop("request_started_at", None)
    took_ms = (time.monotonic() - started) * 1000 if started else 0
    user = current_user.username if current_user.is_authenticated else "anon"
    log.info(
        "%s %s %s -> %s (%s, %.0f ms)",
        request.remote_addr,
        request.method,
        request.full_path.rstrip("?"),
        response.status_code,
        user,
        took_ms,
    )
    guardarEnRegistro(response, took_ms)
    return response


def guardarEnRegistro(response: Response, duracionMs: float) -> None:
    """Apunta la petición en el registro que se ve en Ajustes.

    Un fallo aquí no puede estropear una respuesta que ya está hecha, así que
    el error de base de datos se queda en el log.

    Args:
        response: Respuesta ya construida.
        duracionMs: Tiempo de proceso en milisegundos.
    """
    if request.path in accesos.RUTAS_SIN_REGISTRO:
        return
    peticion = accesos.Peticion(
        ip=ip_cliente(),
        usuario=current_user.username if current_user.is_authenticated else "",
        metodo=request.method,
        ruta=request.path,
        codigo=response.status_code,
        duracionMs=round(duracionMs),
    )
    try:
        db = get_db()
        # La conexión es la de la petición: si la vista falló a mitad de una
        # escritura, el commit del registro confirmaría ese trabajo a medias.
        if db.in_transaction:
            db.rollback()
        accesos.RepositorioPeticiones(db).registrar(peticion, ahora())
    except sqlite3.Error:
        log.warning("No se pudo guardar la petición en el registro", exc_info=True)


def conectar(ruta):
    """Conexión con los PRAGMA que hacen falta para servir con varios workers.

    En modo journal clásico un escritor bloquea a TODOS los lectores, así que
    con los 2 workers de gunicorn bastaba una subida en curso para que otra
    petición muriera con «database is locked». WAL deja que lectores y escritor
    convivan, y busy_timeout convierte el choque entre dos escritores en una
    espera corta en vez de un error inmediato.
    """
    conn = sqlite3.connect(ruta, timeout=DB_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = %d" % (DB_TIMEOUT_S * 1000))
    return conn


def get_db():
    if "db" not in g:
        g.db = conectar(DB_PATH)
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = conectar(DB_PATH)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            is_admin INTEGER NOT NULL DEFAULT 0,
            must_change_password INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_name TEXT NOT NULL,
            stored_name TEXT NOT NULL UNIQUE,
            uploader_id INTEGER NOT NULL,
            visibility TEXT NOT NULL DEFAULT 'private', -- 'public' or 'private'
            uploaded_at TEXT NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
            FOREIGN KEY (uploader_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS file_shares (
            file_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            PRIMARY KEY (file_id, user_id),
            FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        -- Intentos de login fallidos, para poder frenar la fuerza bruta. Va en
        -- la base de datos y no en memoria a propósito: con varios workers de
        -- gunicorn, un contador en memoria cuenta por proceso y el atacante solo
        -- tiene que repartir los intentos para no llegar nunca al límite.
        CREATE TABLE IF NOT EXISTS login_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ip TEXT NOT NULL,
            username TEXT NOT NULL DEFAULT '',
            attempted_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_login_attempts
            ON login_attempts (ip, attempted_at);
        """
    )
    db.executescript(accesos.ESQUEMA)
    existing_columns = {row["name"] for row in db.execute("PRAGMA table_info(files)")}
    added_metadata_columns = False
    if "size_bytes" not in existing_columns:
        db.execute("ALTER TABLE files ADD COLUMN size_bytes INTEGER NOT NULL DEFAULT 0")
        added_metadata_columns = True
    if "mime_type" not in existing_columns:
        db.execute("ALTER TABLE files ADD COLUMN mime_type TEXT NOT NULL DEFAULT 'application/octet-stream'")
        added_metadata_columns = True
    if added_metadata_columns:
        for row in db.execute("SELECT id, original_name, stored_name FROM files"):
            file_path = os.path.join(UPLOAD_DIR, row["stored_name"])
            if os.path.exists(file_path):
                size_bytes = os.path.getsize(file_path)
                mime_type = mimetypes.guess_type(row["original_name"])[0] or "application/octet-stream"
                db.execute(
                    "UPDATE files SET size_bytes = ?, mime_type = ? WHERE id = ?",
                    (size_bytes, mime_type, row["id"]),
                )
    db.commit()
    db.close()


def ahora():
    """Instante actual con zona horaria.

    `datetime.utcnow()` está deprecado en 3.12 y además devolvía un datetime
    "ingenuo": la cadena guardada no decía en qué huso estaba, así que no había
    forma de interpretarla sin saberlo de memoria.
    """
    return datetime.now(timezone.utc)


# No pretende ser una lista exhaustiva —para eso hace falta un diccionario de
# millones de entradas—, solo cortar lo que aparece en el primer intento de
# cualquier ataque automatizado.
CONTRASENAS_COMUNES = {
    "123456", "123456789", "12345678", "1234567890", "12345", "1234567",
    "password", "password1", "password123", "qwerty", "qwerty123", "abc123",
    "111111", "000000", "iloveyou", "admin", "administrador", "administrator",
    "letmein", "welcome", "monkey", "dragon", "sunshine", "princess",
    "contrasena", "contraseña", "contrasena1", "1q2w3e4r", "qwertyuiop",
    "servidor", "usuario", "root", "toor", "test", "invitado", "guest",
    "asdasd", "asdfgh", "zxcvbnm", "666666", "654321", "123123", "888888",
    "barcelona", "realmadrid", "cambiame", "changeme",
}


def validar_password(password, username=""):
    """Devuelve el motivo del rechazo, o None si la contraseña es aceptable."""
    minimo = longitud_minima_password()
    if len(password) < minimo:
        return f"La contraseña debe tener al menos {minimo} caracteres."
    if password.lower() in CONTRASENAS_COMUNES:
        return "Esa contraseña es de las primeras que prueba cualquier ataque. Elige otra."
    if username and password.lower() == username.lower():
        return "La contraseña no puede ser igual al nombre de usuario."
    if len(set(password)) < 5:
        return "La contraseña repite demasiado los mismos caracteres."
    return None


def ip_cliente():
    return request.remote_addr or "desconocida"


def segundos_de_bloqueo(ip):
    """Segundos que faltan para que esta IP pueda volver a intentarlo, o 0.

    Se cuenta por IP y no por usuario a propósito: bloquear por nombre de
    usuario deja que cualquiera deje fuera a otra persona sin más que fallar su
    contraseña unas cuantas veces.
    """
    db = get_db()
    ventana = ventana_login_minutos()
    limite = (ahora() - timedelta(minutes=ventana)).isoformat()
    # Los intentos fuera de la ventana ya no cuentan para nada: se borran aquí
    # y así la tabla no crece sin fin sin necesidad de una tarea aparte.
    db.execute("DELETE FROM login_attempts WHERE attempted_at < ?", (limite,))
    db.commit()
    filas = db.execute(
        "SELECT attempted_at FROM login_attempts WHERE ip = ? ORDER BY attempted_at",
        (ip,),
    ).fetchall()
    if len(filas) < intentos_maximos_login():
        return 0
    # El bloqueo se levanta cuando el intento más antiguo salga de la ventana.
    try:
        mas_antiguo = datetime.fromisoformat(filas[0]["attempted_at"])
    except ValueError:
        return 0
    libre_en = mas_antiguo + timedelta(minutes=ventana)
    return max(0, int((libre_en - ahora()).total_seconds()))


def registrar_intento_fallido(ip, username):
    db = get_db()
    db.execute(
        "INSERT INTO login_attempts (ip, username, attempted_at) VALUES (?, ?, ?)",
        (ip, username[:150], ahora().isoformat()),
    )
    db.commit()


def limpiar_intentos(ip):
    db = get_db()
    db.execute("DELETE FROM login_attempts WHERE ip = ?", (ip,))
    db.commit()


def espacio_libre_mb():
    """MB libres en el volumen de subidas, o None si no se puede saber."""
    try:
        return shutil.disk_usage(UPLOAD_DIR).free // (1024 * 1024)
    except OSError:
        return None


def uso_del_usuario_mb(user_id):
    fila = get_db().execute(
        "SELECT COALESCE(SUM(size_bytes), 0) AS total FROM files WHERE uploader_id = ?",
        (user_id,),
    ).fetchone()
    return fila["total"] / (1024 * 1024)


def borrar_de_disco(stored_name):
    """Borra un fichero subido sin reventar si ya no está.

    Que falte no es un error: puede haberse borrado a mano, o haber fallado una
    subida a medias. Lo que sí importa es que un fallo aquí no deje la petición
    a medio hacer cuando la fila ya se ha borrado de la base de datos.
    """
    ruta = os.path.join(UPLOAD_DIR, stored_name)
    try:
        os.remove(ruta)
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        log.warning("No se pudo borrar %s: %s", ruta, exc)
        return False


def human_size(num_bytes):
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


def is_previewable(mime_type):
    return mime_type in SAFE_PREVIEW_MIME_TYPES


def supports_metadata_removal(original_name, mime_type):
    ext = os.path.splitext(original_name)[1].lower()
    return ext in IMAGE_EXTENSIONS or mime_type == "application/pdf"


def admin_exists():
    db = get_db()
    row = db.execute("SELECT 1 FROM users WHERE is_admin = 1 LIMIT 1").fetchone()
    return row is not None


@app.before_request
def require_initial_setup():
    if request.endpoint in ("setup", "static", "health", "descargar_ca"):
        return
    if not admin_exists():
        return redirect(url_for("setup"))


@app.route("/setup", methods=["GET", "POST"])
def setup():
    if admin_exists():
        return redirect(url_for("index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        motivo = validar_password(password, username)
        if not username:
            flash("Debes indicar un nombre de usuario.", "error")
        elif motivo:
            flash(motivo, "error")
        elif password != confirm_password:
            flash("Las contraseñas no coinciden.", "error")
        else:
            db = get_db()
            cur = db.execute(
                "INSERT INTO users (username, password_hash, is_admin, must_change_password) "
                "VALUES (?, ?, 1, 0)",
                (username, generate_password_hash(password)),
            )
            db.commit()
            # Quien acaba de teclear la contraseña no tiene por qué volver a
            # escribirla: se entra directamente con la cuenta recién creada.
            row = db.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
            login_user(User(row), remember=True)
            flash("Cuenta de administrador creada. Sesión iniciada.", "success")
            return redirect(url_for("index"))
    return render_template("setup.html")


class User(UserMixin):
    def __init__(self, row):
        self.id = row["id"]
        self.username = row["username"]
        self.is_admin = bool(row["is_admin"])
        self.must_change_password = bool(row["must_change_password"])


@login_manager.user_loader
def load_user(user_id):
    db = get_db()
    row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return User(row) if row else None


def visible_files_for_current_user():
    db = get_db()
    if current_user.is_authenticated:
        if current_user.is_admin:
            rows = db.execute(
                """
                SELECT f.*, u.username AS uploader_name
                FROM files f JOIN users u ON f.uploader_id = u.id
                ORDER BY f.uploaded_at DESC
                """
            ).fetchall()
        else:
            rows = db.execute(
                """
                SELECT DISTINCT f.*, u.username AS uploader_name
                FROM files f
                JOIN users u ON f.uploader_id = u.id
                LEFT JOIN file_shares s ON s.file_id = f.id
                WHERE f.visibility = 'public'
                   OR f.uploader_id = ?
                   OR s.user_id = ?
                ORDER BY f.uploaded_at DESC
                """,
                (current_user.id, current_user.id),
            ).fetchall()
    else:
        rows = db.execute(
            """
            SELECT f.*, u.username AS uploader_name
            FROM files f JOIN users u ON f.uploader_id = u.id
            WHERE f.visibility = 'public'
            ORDER BY f.uploaded_at DESC
            """
        ).fetchall()
    return rows


def can_access_file(file_row):
    if file_row["visibility"] == "public":
        return True
    if not current_user.is_authenticated:
        return False
    if current_user.is_admin or current_user.id == file_row["uploader_id"]:
        return True
    db = get_db()
    shared = db.execute(
        "SELECT 1 FROM file_shares WHERE file_id = ? AND user_id = ?",
        (file_row["id"], current_user.id),
    ).fetchone()
    return shared is not None


@app.context_processor
def template_helpers():
    return dict(
        human_size=human_size,
        is_previewable=is_previewable,
        supports_metadata_removal=supports_metadata_removal,
        exiftool_disponible=EXIFTOOL_DISPONIBLE,
        min_password_length=longitud_minima_password(),
        # Se pinta en el pie de todas las páginas. Saber a simple vista qué
        # versión está sirviendo evita la duda de si una actualización llegó a
        # aplicarse, sin tener que entrar al servidor a mirarlo.
        version=__version__,
    )


@app.route("/")
def index():
    files = visible_files_for_current_user()
    return render_template("index.html", files=files)


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        # Volver al login con una sesión abierta (típicamente con el botón
        # "atrás") no debe mostrar el formulario otra vez.
        return redirect(url_for("index"))
    ip = ip_cliente()
    if request.method == "POST":
        # El bloqueo se comprueba antes de tocar la base de datos de usuarios:
        # así un ataque por fuerza bruta ni siquiera llega a gastar el tiempo de
        # comprobar el hash, que es la parte cara.
        espera = segundos_de_bloqueo(ip)
        if espera > 0:
            log.warning("Login bloqueado para %s (%d s restantes)", ip, espera)
            flash(
                f"Demasiados intentos fallidos. Vuelve a intentarlo en "
                f"{max(1, espera // 60)} minuto(s).",
                "error",
            )
            return render_template("login.html"), 429

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if row and check_password_hash(row["password_hash"], password):
            limpiar_intentos(ip)
            login_user(User(row), remember=True)
            if row["must_change_password"]:
                return redirect(url_for("change_password"))
            return redirect(url_for("index"))
        registrar_intento_fallido(ip, username)
        # El mismo mensaje tanto si el usuario no existe como si la contraseña
        # falla: distinguirlos le diría a un atacante qué nombres son válidos.
        flash("Usuario o contraseña incorrectos.", "error")
    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("index"))


@app.route("/change_password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")
        db = get_db()
        row = db.execute("SELECT * FROM users WHERE id = ?", (current_user.id,)).fetchone()
        motivo = validar_password(new_password, current_user.username)
        if not check_password_hash(row["password_hash"], current_password):
            flash("La contraseña actual no es correcta.", "error")
        elif motivo:
            flash(motivo, "error")
        elif new_password != confirm_password:
            flash("Las contraseñas nuevas no coinciden.", "error")
        elif new_password == current_password:
            flash("La nueva contraseña debe ser distinta de la actual.", "error")
        else:
            db.execute(
                "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
                (generate_password_hash(new_password), current_user.id),
            )
            db.commit()
            flash("Contraseña actualizada correctamente.", "success")
            return redirect(url_for("index"))
    return render_template("change_password.html")


@app.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    db = get_db()
    if request.method == "POST":
        uploaded_files = [f for f in request.files.getlist("files") if f and f.filename]
        visibility_choice = request.form.get("visibility", "private_me")
        selected_users = request.form.getlist("shared_users")

        if not uploaded_files:
            flash("Debes seleccionar al menos un archivo.", "error")
            return redirect(url_for("upload"))

        # Antes de aceptar nada: si el disco ya está al límite, mejor decirlo
        # que empezar a escribir y dejar el volumen sin sitio ni para que la
        # base de datos pueda registrar lo que acaba de pasar.
        libre = espacio_libre_mb()
        reserva = disco_reservado_mb()
        if libre is not None and libre <= reserva:
            log.error("Subida rechazada: solo quedan %s MB libres", libre)
            flash(
                "No hay espacio suficiente en el servidor. Avisa al administrador.",
                "error",
            )
            return redirect(url_for("upload"))

        visibility = "public" if visibility_choice == "public" else "private"
        uploaded_at = ahora().isoformat()
        count = 0
        interrumpido = None

        for uploaded_file in uploaded_files:
            original_name = secure_filename(uploaded_file.filename)
            if not original_name:
                continue
            stored_name = f"{uuid.uuid4().hex}_{original_name}"
            dest_path = os.path.join(UPLOAD_DIR, stored_name)
            guardar_subida(uploaded_file, dest_path)
            size_bytes = os.path.getsize(dest_path)

            # El tamaño real solo se conoce cuando el fichero ya está escrito
            # (el navegador no lo anuncia de forma fiable), así que la cuota y
            # la reserva de disco se comprueban aquí y se deshace lo escrito si
            # se han pasado. Deshacerlo es lo que evita que un rechazo deje
            # basura ocupando sitio.
            libre = espacio_libre_mb()
            if libre is not None and libre <= reserva:
                borrar_de_disco(stored_name)
                interrumpido = (
                    f"«{original_name}» no cabe: el servidor debe mantener "
                    f"{reserva} MB libres."
                )
                break

            cuota = cuota_usuario_mb()
            if cuota > 0:
                usado = uso_del_usuario_mb(current_user.id) + size_bytes / (1024 * 1024)
                if usado > cuota:
                    borrar_de_disco(stored_name)
                    interrumpido = (
                        f"«{original_name}» supera tu cuota de {cuota} MB. "
                        "Borra algún archivo antes de subir más."
                    )
                    break
            # Never trust the client-supplied Content-Type for the stored mime_type:
            # it drives what gets rendered inline in the browser (see is_previewable),
            # so it must be derived server-side from the filename instead.
            mime_type = mimetypes.guess_type(original_name)[0] or "application/octet-stream"

            cur = db.execute(
                "INSERT INTO files (original_name, stored_name, uploader_id, visibility, uploaded_at, size_bytes, mime_type) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (original_name, stored_name, current_user.id, visibility, uploaded_at, size_bytes, mime_type),
            )
            file_id = cur.lastrowid
            count += 1

            if visibility == "private" and visibility_choice == "private_select":
                for uid in selected_users:
                    if uid.isdigit() and int(uid) != current_user.id:
                        db.execute(
                            "INSERT OR IGNORE INTO file_shares (file_id, user_id) VALUES (?, ?)",
                            (file_id, int(uid)),
                        )
        db.commit()
        if interrumpido:
            # Lo ya guardado se queda: rehacer una subida entera porque el
            # último fichero no cabía sería peor que decir exactamente dónde se
            # cortó.
            if count:
                flash(f"Se subieron {count} archivo(s). {interrumpido}", "error")
            else:
                flash(interrumpido, "error")
            return redirect(url_for("index"))
        if count:
            flash(f"{count} archivo(s) subido(s) correctamente.", "success")
        else:
            flash("No se pudo subir ningún archivo.", "error")
        return redirect(url_for("index"))

    users = db.execute(
        "SELECT id, username FROM users WHERE id != ? ORDER BY username", (current_user.id,)
    ).fetchall()
    return render_template("upload.html", users=users)


# La segunda ruta existe para wget/curl: sin --content-disposition guardan el
# fichero con el último tramo de la URL, así que el nombre real va ahí. El
# servidor lo ignora; manda el id.
@app.route("/download/<int:file_id>")
@app.route("/download/<int:file_id>/<path:nombre>")
def download(file_id, nombre=None):
    db = get_db()
    row = db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        abort(404)
    if not can_access_file(row):
        abort(403)
    response = send_from_directory(
        UPLOAD_DIR, row["stored_name"], as_attachment=True, download_name=row["original_name"]
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = CSP_FICHEROS
    return response


@app.route("/preview/<int:file_id>")
def preview(file_id):
    db = get_db()
    row = db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        abort(404)
    if not can_access_file(row):
        abort(403)
    if not is_previewable(row["mime_type"]):
        abort(415)
    response = send_from_directory(
        UPLOAD_DIR, row["stored_name"], as_attachment=False, mimetype=row["mime_type"]
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    # La CSP de las páginas dejaría que este contenido —subido por un usuario—
    # cargara recursos del propio origen. Aquí la respuesta ES el fichero, así
    # que no necesita cargar nada.
    response.headers["Content-Security-Policy"] = CSP_FICHEROS
    return response


def _can_manage_file(row):
    return current_user.is_authenticated and (
        current_user.is_admin or current_user.id == row["uploader_id"]
    )


@app.route("/permissions/<int:file_id>", methods=["GET", "POST"])
@login_required
def file_permissions(file_id):
    db = get_db()
    row = db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        abort(404)
    if not _can_manage_file(row):
        abort(403)

    if request.method == "POST":
        visibility_choice = request.form.get("visibility", "private_me")
        selected_users = request.form.getlist("shared_users")
        visibility = "public" if visibility_choice == "public" else "private"

        db.execute("UPDATE files SET visibility = ? WHERE id = ?", (visibility, file_id))
        # Los permisos individuales se reescriben por completo en cada guardado:
        # así desmarcar a alguien le retira el acceso.
        db.execute("DELETE FROM file_shares WHERE file_id = ?", (file_id,))
        if visibility == "private" and visibility_choice == "private_select":
            for uid in selected_users:
                if uid.isdigit() and int(uid) != row["uploader_id"]:
                    db.execute(
                        "INSERT OR IGNORE INTO file_shares (file_id, user_id) VALUES (?, ?)",
                        (file_id, int(uid)),
                    )
        db.commit()
        flash("Permisos actualizados correctamente.", "success")
        return redirect(url_for("index"))

    users = db.execute(
        "SELECT id, username FROM users WHERE id != ? ORDER BY username", (row["uploader_id"],)
    ).fetchall()
    shared_ids = {
        r["user_id"]
        for r in db.execute("SELECT user_id FROM file_shares WHERE file_id = ?", (file_id,))
    }
    if row["visibility"] == "public":
        current_choice = "public"
    elif shared_ids:
        current_choice = "private_select"
    else:
        current_choice = "private_me"
    return render_template(
        "file_permissions.html",
        file=row,
        users=users,
        shared_ids=shared_ids,
        current_choice=current_choice,
    )


@app.route("/strip_metadata/<int:file_id>", methods=["POST"])
@login_required
def strip_metadata(file_id):
    db = get_db()
    row = db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        abort(404)
    if not _can_manage_file(row):
        abort(403)

    file_path = os.path.join(UPLOAD_DIR, row["stored_name"])
    ext = os.path.splitext(row["original_name"])[1].lower()

    if ext not in IMAGE_EXTENSIONS and row["mime_type"] != "application/pdf":
        flash("Este tipo de archivo no soporta eliminación de metadatos.", "error")
        return redirect(url_for("index"))

    # Se escribe en un temporal del MISMO directorio y solo al final se sustituye
    # el original con os.replace, que es atómico. Antes se reescribía el fichero
    # en el sitio: si Pillow o pypdf fallaban a media escritura —un JPEG con el
    # final truncado, un PDF cifrado—, el archivo del usuario quedaba destruido
    # y el mensaje de error llegaba cuando ya no había nada que salvar.
    # Mismo directorio porque os.replace solo es atómico dentro de un sistema de
    # ficheros, y /tmp puede estar en otro.
    tmp_fd, tmp_path = tempfile.mkstemp(dir=UPLOAD_DIR, prefix=".limpiando_")
    os.close(tmp_fd)
    try:
        if ext in IMAGE_EXTENSIONS:
            with Image.open(file_path) as image:
                formato = image.format
                data = list(image.getdata())
                clean_image = Image.new(image.mode, image.size)
                if image.mode == "P":
                    clean_image.putpalette(image.getpalette())
                clean_image.putdata(data)
                # Sin format explícito, Pillow lo deduce de la extensión del
                # destino, y el temporal no tiene ninguna.
                clean_image.save(tmp_path, format=formato)
        else:
            reader = PdfReader(file_path)
            writer = PdfWriter()
            for page in reader.pages:
                writer.add_page(page)
            writer.add_metadata({})
            with open(tmp_path, "wb") as f:
                writer.write(f)
        os.replace(tmp_path, file_path)
    except Exception as exc:
        log.warning("Fallo al limpiar metadatos de %s: %s", row["stored_name"], exc)
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        flash(
            "No se pudieron eliminar los metadatos de este archivo. "
            "El original no se ha modificado.",
            "error",
        )
        return redirect(url_for("index"))

    new_size = os.path.getsize(file_path)
    db.execute("UPDATE files SET size_bytes = ? WHERE id = ?", (new_size, file_id))
    db.commit()
    flash("Metadatos eliminados correctamente.", "success")
    return redirect(url_for("index"))


@app.route("/metadata/<int:file_id>")
def ver_metadatos(file_id: int) -> tuple[Response, int] | Response:
    """Devuelve en JSON los metadatos de un fichero leídos con exiftool.

    Lo puede ver quien puede descargar el fichero: con el archivo en la mano
    podría sacar lo mismo con exiftool, así que no se expone nada nuevo.

    Args:
        file_id: Id del fichero.

    Returns:
        JSON con "etiquetas" (lista de {grupo, nombre, valor}) y "recortado";
        o {"error": ...} con 503 si falta exiftool y 422 si no se pudo leer.
    """
    db = get_db()
    row = db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        abort(404)
    if not can_access_file(row):
        abort(403)
    ruta = os.path.join(UPLOAD_DIR, row["stored_name"])
    try:
        resultado = metadatos.leerMetadatos(ruta, ejecutable=EXIFTOOL_PATH)
    except metadatos.ExiftoolNoDisponible as exc:
        return jsonify(error=exc.mensaje), 503
    except metadatos.LecturaFallida as exc:
        return jsonify(error=exc.mensaje), 422
    return jsonify(
        etiquetas=[
            {"grupo": e.grupo, "nombre": e.nombre, "valor": e.valor}
            for e in resultado.etiquetas
        ],
        recortado=resultado.recortado,
    )


@app.route("/delete/<int:file_id>", methods=["POST"])
@login_required
def delete_file(file_id):
    if not current_user.is_admin:
        abort(403)
    db = get_db()
    row = db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        abort(404)
    db.execute("DELETE FROM files WHERE id = ?", (file_id,))
    db.commit()
    borrar_de_disco(row["stored_name"])
    flash("Archivo eliminado.", "success")
    return redirect(url_for("index"))


@app.route("/admin", methods=["GET", "POST"])
@login_required
def admin():
    if not current_user.is_admin:
        abort(403)
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "create_user":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            motivo = validar_password(password, username)
            if not username:
                flash("Debes indicar un nombre de usuario.", "error")
            elif motivo:
                flash(motivo, "error")
            else:
                try:
                    db.execute(
                        "INSERT INTO users (username, password_hash, is_admin, must_change_password) "
                        "VALUES (?, ?, 0, 1)",
                        (username, generate_password_hash(password)),
                    )
                    db.commit()
                    flash(f"Usuario '{username}' creado. Deberá cambiar la contraseña al iniciar sesión.", "success")
                except sqlite3.IntegrityError:
                    flash("Ese nombre de usuario ya existe.", "error")
        elif action == "reset_password":
            user_id = request.form.get("user_id", "")
            new_password = request.form.get("new_password", "")
            target = None
            if user_id.isdigit():
                target = db.execute(
                    "SELECT * FROM users WHERE id = ?", (int(user_id),)
                ).fetchone()
            motivo = validar_password(new_password, target["username"] if target else "")
            if not target:
                flash("Usuario no encontrado.", "error")
            elif target["id"] == current_user.id:
                flash("Para cambiar tu propia contraseña usa 'Cambiar contraseña'.", "error")
            elif motivo:
                flash(motivo, "error")
            else:
                db.execute(
                    "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?",
                    (generate_password_hash(new_password), target["id"]),
                )
                db.commit()
                flash(
                    f"Contraseña de '{target['username']}' actualizada. "
                    "Deberá cambiarla en su próximo inicio de sesión.",
                    "success",
                )
        elif action == "delete_user":
            # `int(user_id)` a pelo daba un 500 con cualquier valor no numérico;
            # el resto de acciones ya usaban isdigit().
            user_id = request.form.get("user_id", "")
            if not user_id.isdigit():
                flash("Usuario no encontrado.", "error")
            elif int(user_id) == current_user.id:
                flash("No puedes eliminar tu propia cuenta.", "error")
            else:
                # Los ficheros del usuario se borran del disco a mano: el ON
                # DELETE CASCADE se lleva las filas de `files`, pero deja los
                # archivos en /data/uploads ocupando sitio para siempre y sin
                # ninguna fila que los mencione, así que nadie los encuentra ya.
                # Se leen ANTES de borrar, que es cuando todavía se sabe cuáles
                # son.
                huerfanos = [
                    r["stored_name"]
                    for r in db.execute(
                        "SELECT stored_name FROM files WHERE uploader_id = ?",
                        (int(user_id),),
                    )
                ]
                cur = db.execute(
                    "DELETE FROM users WHERE id = ? AND is_admin = 0", (int(user_id),)
                )
                db.commit()
                if cur.rowcount:
                    borrados = sum(1 for n in huerfanos if borrar_de_disco(n))
                    log.info(
                        "Usuario %s eliminado; %d de %d archivos borrados del disco",
                        user_id, borrados, len(huerfanos),
                    )
                    flash(
                        f"Usuario eliminado junto con {len(huerfanos)} archivo(s).",
                        "success",
                    )
                else:
                    flash("No se puede eliminar a un administrador.", "error")
        return redirect(url_for("admin"))

    users = db.execute("SELECT * FROM users ORDER BY is_admin DESC, username").fetchall()
    return render_template("admin.html", users=users)


@app.route("/api/health")
def health():
    """Comprobación de despliegue: "el contenedor está arriba" no es lo mismo
    que "la aplicación funciona". Por eso consulta de verdad la base de datos y
    el directorio de subidas, que es lo que se rompe al actualizar (volumen mal
    montado, permisos del volumen a nombre de otro usuario, esquema a medias).
    Devuelve 503 si algo falla, para que docker-update.sh pueda distinguirlo.
    """
    checks = {}
    ok = True

    try:
        get_db().execute("SELECT COUNT(*) FROM users").fetchone()
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {exc.__class__.__name__}"
        ok = False

    # El fallo clásico tras actualizar: el volumen existe pero el proceso ya no
    # puede escribir en él, y no se nota hasta que alguien intenta subir algo.
    if os.path.isdir(UPLOAD_DIR) and os.access(UPLOAD_DIR, os.W_OK):
        checks["uploads"] = "ok"
    else:
        checks["uploads"] = "error: no se puede escribir"
        ok = False

    payload = {
        "status": "ok" if ok else "error",
        "version": __version__,
        # Si el puerto HTTPS de Caddy sirve la aplicación. El HTTP sigue
        # siempre en claro, así que las sondas no dependen de esto.
        "https": TLS.httpsActivo(),
        "checks": checks,
    }
    return jsonify(payload), (200 if ok else 503)


URL_VERSION_PUBLICADA = (
    "https://raw.githubusercontent.com/FranciscoFdez05/httpWebServer/main/app.py"
)
_cache_version = {"hasta": 0.0, "valor": None}


def version_publicada(forzar=False):
    """Última versión en la rama principal del repositorio, o None si no se
    pudo consultar. Se lee el `__version__` de app.py publicado (no hay
    releases ni etiquetas fiables) y se guarda 10 minutos para no pegarle a
    GitHub en cada clic."""
    ahora = time.time()
    if not forzar and ahora < _cache_version["hasta"]:
        return _cache_version["valor"]
    valor = None
    try:
        with urllib.request.urlopen(URL_VERSION_PUBLICADA, timeout=5) as r:
            texto = r.read(200_000).decode("utf-8", "replace")
        m = re.search(r'^__version__ = "([^"]+)"', texto, re.M)
        valor = m.group(1) if m else None
    except Exception as exc:
        log.warning("No se pudo consultar la versión publicada: %s", exc)
    _cache_version.update(hasta=ahora + (600 if valor else 30), valor=valor)
    return valor


def _tupla_version(v):
    return tuple(int(x) if x.isdigit() else 0 for x in v.split("."))


@app.route("/api/version")
@login_required
def api_version():
    if not current_user.is_admin:
        abort(403)
    ultima = version_publicada(forzar=request.args.get("forzar") == "1")
    return jsonify({
        "instalada": __version__,
        "ultima": ultima,
        "al_dia": None if ultima is None
                  else _tupla_version(ultima) <= _tupla_version(__version__),
    })


# ── Actualizar desde la web ───────────────────────────────────────────────────
# La web solo deja una petición en el volumen; quien actualiza es el vigilante
# del host (tools/actualizador/), que ejecuta docker-update.sh. Por qué no lo
# hace la propia aplicación está en actualizacion.py.
ACTUALIZACION = actualizacion.CanalActualizacion(
    os.path.join(DATA_DIR, actualizacion.NOMBRE_DIRECTORIO),
    actualizacion.Plazos(
        esperaMaximaS=60 * ajuste_int(
            "actualizacion", "espera_maxima_minutos", "ACTUALIZACION_ESPERA_MINUTOS", 30),
        latidoMaximoS=60 * ajuste_int(
            "actualizacion", "latido_maximo_minutos", "ACTUALIZACION_LATIDO_MINUTOS", 5),
    ),
)


@app.route("/api/actualizacion", methods=["GET"])
@login_required
def apiActualizacion() -> Response:
    """Estado de la actualización para el desplegable de versión (solo admin)."""
    if not current_user.is_admin:
        abort(403)
    return jsonify({"instalada": __version__, **ACTUALIZACION.estado()})


@app.route("/api/actualizacion", methods=["POST"])
@login_required
def apiActualizacionSolicitar() -> tuple[Response, int] | Response:
    """Pide al vigilante del host que actualice a la última versión publicada.

    Solo si GitHub tiene de verdad una versión más nueva: así un clic no
    reconstruye ni reinicia el servidor para quedarse igual.
    """
    if not current_user.is_admin:
        abort(403)

    ultima = version_publicada(forzar=True)
    if ultima is None:
        return jsonify(ok=False, error="No se pudo consultar la versión publicada en GitHub. "
                                       "Prueba de nuevo en un momento."), 503
    if _tupla_version(ultima) <= _tupla_version(__version__):
        return jsonify(ok=False, error=f"Ya estás en la última versión ({__version__})."), 409

    try:
        estadoCanal = ACTUALIZACION.solicitar(__version__, current_user.username)
    except actualizacion.ActualizacionEnCurso as exc:
        return jsonify(ok=False, error=str(exc), **ACTUALIZACION.estado()), 409
    except actualizacion.VigilanteAusente as exc:
        return jsonify(ok=False, error=f"{exc} Instálalo en el servidor con "
                                       "«sh tools/actualizador/instalar.sh»."), 503
    except OSError:
        log.exception("No se pudo dejar la petición de actualización")
        return jsonify(ok=False, error="No se pudo guardar la petición en el volumen de datos."), 500

    return jsonify(ok=True, instalada=__version__, destino=ultima, **estadoCanal)


# ── Barra de conexión del pie ─────────────────────────────────────────────────
# Latencia, velocidad de descarga y de subida entre ESTE navegador y el
# servidor, más unos pocos datos del servidor. La medición la hace app.js; aquí
# solo están los extremos que la hacen posible. Todo menos el ping pide sesión:
# la prueba de velocidad mueve megas y el estado dice cuánto disco queda.

@app.route("/api/ping")
def api_ping() -> Response:
    """Respuesta vacía para medir la latencia de ida y vuelta.

    Returns:
        Un 204 sin cuerpo y sin caché.
    """
    return Response(status=204, headers={"Cache-Control": "no-store"})


@app.route("/api/estado")
@login_required
def api_estado() -> Response:
    """Datos del servidor que pinta la barra del pie.

    Returns:
        JSON con el tiempo en marcha, el disco libre, si el HTTPS está activo
        y el tamaño máximo que admite la prueba de subida desde este cliente.
    """
    libreMb = espacio_libre_mb()
    enMarcha = estado.segundosEnMarcha()
    # Lo fija make_session_permanent para ESTA petición según el ajuste y la
    # IP de origen: la prueba de subida no puede pasarse de ahí o recibiría un
    # 413 (y con él un aviso de "archivo demasiado grande" sin sentido).
    limiteSubida = app.config.get("MAX_CONTENT_LENGTH")
    maxSubida = estado.MAX_BYTES_PRUEBA if not limiteSubida else min(
        estado.MAX_BYTES_PRUEBA, limiteSubida // 2
    )
    return jsonify({
        "enMarchaSegundos": enMarcha,
        "enMarcha": estado.formatearDuracion(enMarcha),
        "discoLibre": None if libreMb is None else human_size(libreMb * 1024 * 1024),
        "https": TLS.httpsActivo(),
        "maxSubidaBytes": maxSubida,
        "maxDescargaBytes": estado.MAX_BYTES_PRUEBA,
    })


@app.route("/api/velocidad/descarga")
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


@app.route("/api/velocidad/subida", methods=["POST"])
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


@app.route("/ca.crt")
def descargar_ca():
    """El certificado raíz de la CA interna de Caddy, para instalarlo en cada aparato.

    Es público a propósito, sin sesión: es la única forma de que un aparato
    nuevo pueda confiar en el servidor. Es la parte pública de la CA (viaja en
    cada handshake TLS); la clave privada se queda en el volumen de Caddy, que
    esta aplicación ni siquiera monta.
    """
    try:
        raiz = TLS.raizCa()
    except tls.ErrorTls:
        abort(404)
    respuesta = app.response_class(
        raiz,
        # Este tipo MIME es lo que hace que Android ofrezca instalarlo como
        # certificado y que Safari lo trate como perfil de configuración. Con
        # application/octet-stream se descarga como un fichero cualquiera y el
        # usuario se queda sin saber qué hacer con él.
        mimetype="application/x-x509-ca-cert",
    )
    # inline y no attachment: attachment hace que Safari lo guarde en Archivos
    # en vez de ofrecer la instalación del perfil.
    respuesta.headers["Content-Disposition"] = 'inline; filename="servidor-archivos-ca.crt"'
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


@app.route("/admin/ajustes", methods=["GET", "POST"])
@login_required
def admin_ajustes():
    """Los ajustes que se pueden cambiar sin entrar al servidor.

    Lo que se guarda va al volumen de datos, no a config.ini ni a .env: el
    primero se monta en solo lectura y el segundo ni siquiera está dentro del
    contenedor, así que son los dos únicos sitios donde la aplicación NO puede
    escribir. El HTTPS tiene su propio panel en /admin/https.
    """
    if not current_user.is_admin:
        abort(403)

    if request.method == "POST":
        accion = request.form.get("accion", "guardar")

        if accion == "restablecer":
            ajustes.restablecer(DATA_DIR)
            flash("Ajustes restablecidos a los valores de fábrica.", "success")
            return redirect(url_for("admin_ajustes"))

        # Guardar los valores numéricos. Se validan TODOS antes de escribir
        # nada: guardar la mitad dejaría una configuración a medias y el
        # usuario no sabría cuál se aplicó y cuál no.
        cambios = {}
        errores = []
        for clave, definicion in ajustes.DEFINICIONES.items():
            if ajustes.fijado_en_entorno(clave):
                continue      # el campo va bloqueado; ni se mira lo que llegue
            if clave not in request.form:
                continue
            # getlist y el último, no request.form[clave], que devuelve el
            # primero: una casilla viaja como dos campos con el mismo nombre
            # (el oculto con "0" y, si está marcada, la casilla con "1"), y
            # quedarse con el primero la dejaría siempre desmarcada.
            valor_nuevo, error = ajustes.validar(clave, request.form.getlist(clave)[-1])
            if error:
                errores.append(error)
            else:
                cambios[clave] = valor_nuevo

        if errores:
            for error in errores:
                flash(error, "error")
        elif cambios:
            ajustes.guardar(DATA_DIR, cambios)
            log.info("Ajustes actualizados: %s", cambios)
            flash("Ajustes guardados. Se aplican al momento.", "success")
        return redirect(url_for("admin_ajustes"))

    campos = []
    for clave, definicion in ajustes.DEFINICIONES.items():
        campos.append({
            "clave": clave,
            "valor": ajustes.valor(clave, DATA_DIR),
            "origen": ajustes.origen(clave, DATA_DIR),
            "bloqueado": ajustes.fijado_en_entorno(clave),
            **definicion,
        })

    return render_template(
        "ajustes.html",
        grupos=ajustes.GRUPOS,
        campos=campos,
        https_activo=TLS.httpsActivo(),
        https_en_uso=request.is_secure,
    )


# ── Registro de peticiones y bloqueos ─────────────────────────────────────────

@app.route("/admin/registro")
@login_required
def admin_registro() -> str:
    """Qué peticiones hace cada dirección, con filtro por IP y paginación."""
    if not current_user.is_admin:
        abort(403)
    repositorio = accesos.RepositorioPeticiones(get_db())
    redesBloqueadas = accesos.RepositorioBloqueos(get_db()).redes()
    ip = accesos.normalizarIp(request.args.get("ip", ""))
    total = repositorio.contar(ip)
    paginas = max(1, math.ceil(total / accesos.PETICIONES_POR_PAGINA))
    pagina = min(max(1, request.args.get("pagina", 1, type=int)), paginas)
    ipPropia = accesos.normalizarIp(ip_cliente())
    direcciones = [
        {
            **dict(fila),
            "esPropia": fila["ip"] == ipPropia,
            "bloqueada": accesos.estaBloqueada(fila["ip"], redesBloqueadas),
        }
        for fila in repositorio.resumenPorIp()
    ]
    return render_template(
        "registro.html",
        direcciones=direcciones,
        peticiones=repositorio.listar(ip, pagina),
        ip=ip,
        total=total,
        pagina=pagina,
        paginas=paginas,
        dias_historial=accesos.DIAS_HISTORIAL,
    )


def _accionBloqueo(accion: str, red: str, motivo: str) -> str:
    """Ejecuta una acción del formulario de bloqueos.

    Args:
        accion: "bloquear" o "desbloquear".
        red: IP o red tal como llega del formulario.
        motivo: Nota del administrador; solo se usa al bloquear.

    Returns:
        El mensaje de éxito.

    Raises:
        accesos.ErrorBloqueo: si la acción se rechaza, con su explicación.
    """
    repositorio = accesos.RepositorioBloqueos(get_db())
    if accion == "bloquear":
        validada = accesos.validarRed(red, ip_cliente())
        texto = accesos.mostrarRed(str(validada))
        if not repositorio.bloquear(validada, motivo, ahora()):
            raise accesos.ErrorBloqueo(f"{texto} ya estaba bloqueada.")
        log.warning("%s ha bloqueado %s", current_user.username, texto)
        return f"{texto} bloqueada."
    if accion == "desbloquear":
        if not repositorio.desbloquear(red):
            raise accesos.ErrorBloqueo("Esa dirección ya no estaba bloqueada.")
        log.warning("%s ha desbloqueado %s", current_user.username, red)
        return f"{red} desbloqueada."
    raise accesos.ErrorBloqueo("Acción no reconocida.")


@app.route("/admin/bloqueos", methods=["GET", "POST"])
@login_required
def admin_bloqueos() -> str | Response:
    """Direcciones bloqueadas, y el formulario para añadir o quitar."""
    if not current_user.is_admin:
        abort(403)
    red = request.values.get("red", "").strip()
    motivo = request.form.get("motivo", "")
    if request.method == "POST":
        try:
            flash(_accionBloqueo(request.form.get("accion", ""), red, motivo), "success")
            return redirect(url_for("admin_bloqueos"))
        except accesos.ErrorBloqueo as error:
            # Sin redirección: así el formulario conserva lo que se escribió.
            flash(str(error), "error")
    bloqueos = [
        {"red": accesos.mostrarRed(fila["network"]), "motivo": fila["reason"],
         "desde": fila["blocked_at"]}
        for fila in accesos.RepositorioBloqueos(get_db()).listar()
    ]
    return render_template(
        "bloqueos.html",
        bloqueos=bloqueos,
        red=red,
        motivo=motivo,
        longitud_motivo=accesos.LONGITUD_MAXIMA_MOTIVO,
    )


# ── Panel de HTTPS ────────────────────────────────────────────────────────────
# Solo para la cuenta de administración (la que se crea en /setup: los
# usuarios que se dan de alta después nunca son administradores). Toda la
# lógica vive en tls.ServicioTls; aquí solo se traduce formulario ↔ servicio.

def _host_actual():
    """Dirección por la que ha llegado la petición, sin puerto.

    Con Caddy delante, ProxyFix la toma de X-Forwarded-Host, que Caddy fija
    con el Host original: es lo que el administrador tiene en la barra.
    """
    return tls.hostSinPuerto(request.host)


def _origen_https(host, puerto):
    """Origen https://host:puerto, con corchetes si el host es una IPv6."""
    return f"https://[{host}]:{puerto}" if ":" in host else f"https://{host}:{puerto}"


def _accion_https(accion, host):
    """Ejecuta una acción del formulario del panel y devuelve el mensaje de éxito.

    Raises:
        tls.ErrorTls: lo que el servicio rechace, con su explicación.
        ValueError: acción desconocida.
    """
    if accion == "emitir":
        nombres = TLS.emitirCertificado(TLS.nombresSugeridos(host), host)
        if TLS.httpsActivo():
            return ("Certificado reemitido para " + ", ".join(nombres) +
                    " con la misma CA: no hay que reinstalar nada en los aparatos.")
        return ("Certificado emitido para " + ", ".join(nombres) + ". Descarga la CA, "
                "instálala y comprueba cada aparato antes de activar el HTTPS.")
    if accion == "activar":
        TLS.activar(host)
        return (f"HTTPS activo en {_origen_https(host, TLS.config.puertoHttps)}. "
                f"El puerto {TLS.config.puertoHttp} sigue en claro como acceso de rescate.")
    if accion == "desactivar":
        TLS.desactivar()
        return "HTTPS desactivado. La CA se conserva: al reactivarlo no hay que reinstalarla."
    if accion == "puertos":
        estado = TLS.elegirPuertos(request.form.get("puerto_http"), request.form.get("puerto_https"))
        if TLS.puertosPendientes():
            return (f"Puertos guardados (HTTP {estado['puertoHttp']}, HTTPS {estado['puertoHttps']}). "
                    "Se aplican al ejecutar ./docker-up.sh en el servidor.")
        return "Puertos guardados: son los que ya están publicados."
    if accion == "comprobar":
        TLS.levantarComprobacion()
        return None
    raise ValueError(accion)


@app.route("/admin/https", methods=["GET", "POST"])
@login_required
def admin_https():
    if not current_user.is_admin:
        abort(403)
    host = _host_actual()

    if request.method == "POST":
        accion = request.form.get("accion", "")
        destino = url_for("admin_https")
        try:
            mensaje = _accion_https(accion, host)
            if mensaje:
                flash(mensaje, "success")
            if accion == "comprobar":
                destino = url_for("admin_https", comprobar=1, _anchor="comprobar")
        except tls.ErrorTls as error:
            # Errores esperables (validación, conflicto, proxy caído): el
            # mensaje ya está escrito para el administrador.
            log.warning("[tls] %s rechazado: %s", accion, error.mensaje)
            flash(error.mensaje, "error")
        except ValueError:
            flash("Acción no reconocida.", "error")
        return redirect(destino)

    estado = TLS.estadoPublico(host)
    diagnostico = TLS.diagnosticar(host) if request.args.get("diagnostico") == "1" else None
    # El origen acaba en la cabecera CSP, y el Host lo escribe el cliente: un
    # ";" colaría directivas. Solo se usa si es un nombre o una IP válidos.
    nombre_valido = tls.normalizarNombres([host])
    origen_prueba = _origen_https(nombre_valido[0] if nombre_valido else "localhost",
                                  TLS.config.puertoHttps)
    respuesta = app.make_response(render_template(
        "https.html",
        estado=estado,
        diagnostico=diagnostico,
        comprobar=request.args.get("comprobar") == "1",
        origen_prueba=origen_prueba,
        https_en_uso=request.is_secure,
    ))
    # La comprobación «en este aparato» hace un fetch al puerto HTTPS, que es
    # otro origen: la CSP general (default-src 'self') lo bloquearía. Se abre
    # solo ese origen y solo en esta página.
    respuesta.headers["Content-Security-Policy"] = (
        CSP_PAGINAS + f"; connect-src 'self' {origen_prueba}"
    )
    return respuesta


def lan_ip():
    """IP de esta máquina en la LAN, para imprimir una URL utilizable."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # No envía nada: solo hace que el SO elija la interfaz de salida.
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


init_db()
limpiar_temporales_huerfanos()
log.info("Datos en %s (base de datos: %s)", DATA_DIR, DB_PATH)
# Reaplica en Caddy el HTTPS guardado (solo con Docker); en un hilo para no
# retrasar el arranque ni depender de que el proxy ya esté escuchando.
TLS.convergerEnSegundoPlano()

if __name__ == "__main__":
    # El servidor de desarrollo de Flask es de un solo hilo y limita el
    # rendimiento en subidas grandes por LAN. waitress maneja varias
    # conexiones en paralelo con hilos, sin capar el ancho de banda.
    from waitress import serve

    log.info("Servidor escuchando en http://0.0.0.0:%s", SERVER_PORT)
    log.info("  local: http://127.0.0.1:%s", SERVER_PORT)
    log.info("  LAN:   http://%s:%s", lan_ip(), SERVER_PORT)
    log.info("Pulsa Ctrl+C para parar.")
    try:
        serve(
            app,
            host="0.0.0.0",
            port=SERVER_PORT,
            threads=16,
            max_request_body_size=1024 ** 5,  # 1 PB, en la práctica sin límite
            # Sin esto, waitress cierra la conexión tras 120 s sin actividad.
            # Una subida activa no llega a los 120 s de silencio, pero una red
            # con un bache sí, y se ve como "error de red" al 80 % de un
            # fichero grande. Un día de margen es, en la práctica, sin límite.
            channel_timeout=86400,
            # Lee del socket en trozos de 64 KB en vez de 8 KB: a velocidad de
            # LAN son ocho veces menos llamadas al sistema por cada MB.
            recv_bytes=65536,
        )
    except KeyboardInterrupt:
        log.info("Servidor detenido.")

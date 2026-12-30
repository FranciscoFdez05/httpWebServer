import configparser
import io
import ipaddress
import json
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
import threading
import time
import urllib.request
import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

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
import carpetas
import cifrado
import copias
import doblefactor
import empaquetado
import enlaces
import estado
import gestion
import mantenimiento
import metadatos
import novedades
import papelera
import qr
import subidas
import tls

# Versión del código. Es la única fuente: docker-update.sh la lee de aquí
# para etiquetar la imagen que construye (porfolio de imágenes etiquetadas =
# poder volver atrás en segundos) y /api/health la devuelve para saber qué
# versión está realmente en marcha, no cuál crees que desplegaste.
__version__ = "2.4.0"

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

# Tamaño máximo, en KB, de un archivo que se puede editar como texto desde el
# navegador. El contenido viaja entero en el formulario y se pinta en un
# <textarea>: por encima de un par de MB el navegador se arrastra.
EDIT_MAX_KB_POR_DEFECTO = 1024
EDIT_MAX_KB = ajuste_int("server", "edit_max_kb", "EDIT_MAX_KB", EDIT_MAX_KB_POR_DEFECTO)
if EDIT_MAX_KB <= 0:
    log.warning("EDIT_MAX_KB debe ser mayor que 0; se usa %s", EDIT_MAX_KB_POR_DEFECTO)
    EDIT_MAX_KB = EDIT_MAX_KB_POR_DEFECTO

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


def enlaces_qr_activos() -> bool:
    """Si están permitidos los enlaces temporales de descarga (Ajustes)."""
    return ajustes.valor("share_links_enabled", DATA_DIR)


def dias_papelera() -> int:
    """Días que se guarda lo eliminado; 0 = sin papelera."""
    return ajustes.valor("trash_days", DATA_DIR)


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
# Copias en claro de un archivo cifrado, solo mientras exiftool, Pillow o
# pypdf las necesitan. Se borran al terminar; si el proceso muere antes, las
# recoge el barrido de arranque igual que a los temporales de subida.
PREFIJO_DESCIFRADO = ".descifrado-"
# Temporal de la limpieza de metadatos. Con el cifrado puede contener un
# archivo privado en claro, así que también entra en el barrido.
PREFIJO_LIMPIEZA = ".limpiando_"
PREFIJOS_HUERFANOS = (
    PREFIJO_TEMPORAL, PREFIJO_DESCIFRADO, PREFIJO_LIMPIEZA, cifrado.PREFIJO_TEMPORAL,
)


class PeticionConSubidaDirecta(PeticionBase):
    @property
    def max_content_length(self) -> int | None:
        """Límite del cuerpo de ESTA petición, en bytes; None si no hay.

        Se calcula aquí y no se guarda en app.config porque depende de quién
        pide: con varios hilos, una petición de la LAN le quitaría el límite a
        otra de fuera que se atendiera a la vez.
        """
        mb = limite_subida_mb()
        # El límite existe para cuando el servidor está expuesto a internet. Desde
        # la propia red no hay nada de lo que protegerse —quien está dentro ya
        # podría llenar el disco de otras formas— y sí algo que perder: cortar a
        # mitad una subida de varios GB por un tope pensado para otra cosa.
        if mb <= 0 or (lan_sin_limite() and es_de_la_lan(self.remote_addr)):
            return None
        return mb * 1024 * 1024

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
        if not nombre.startswith(PREFIJOS_HUERFANOS):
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

# Clave maestra del cifrado de archivos privados (ver cifrado.py). Se carga al
# importar, antes del fork de gunicorn (--preload), así que todos los workers
# comparten la misma. Si es inválida, el arranque falla a propósito: seguir
# con otra dejaría ilegible todo lo ya cifrado.
CLAVE_MAESTRA = cifrado.cargarClaveMaestra(DATA_DIR, os.environ.get("MASTER_KEY"))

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
# El token CSRF dura lo que la sesión, a la que va ligado. Flask-WTF lo caduca
# por defecto a la hora: con la página abierta más tiempo, todo lo que envía
# algo (subir, actualizar…) fallaba con un 400.
app.config["WTF_CSRF_TIME_LIMIT"] = None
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
    if request.path.startswith(RUTA_SUBIDAS):
        return jsonify(error="El archivo supera el límite de subida del servidor."), 413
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
    # Y con los trozos de una subida: un archivo grande son cientos.
    if request.method == "PATCH" and response.status_code < 400:
        return response
    started = g.pop("request_started_at", None)
    took_ms = (time.monotonic() - started) * 1000 if started else 0
    user = current_user.username if current_user.is_authenticated else "anon"
    log.info(
        "%s %s %s -> %s (%s, %.0f ms)",
        request.remote_addr,
        request.method,
        enlaces.rutaSinToken(request.full_path.rstrip("?")),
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
        ruta=enlaces.rutaSinToken(request.path),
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


def apuntarArchivos(accion: str, archivos: list[tuple[str, int]]) -> None:
    """Apunta en el registro qué archivos sube o descarga esta petición.

    Hay que llamarla con el trabajo de la vista ya confirmado. Un fallo aquí se
    queda en el log: el archivo ya está guardado o listo para enviarse.

    Args:
        accion: Una de las constantes ACCION_* de `accesos`.
        archivos: Nombre y tamaño en bytes de cada archivo.
    """
    if not archivos:
        return
    usuario = current_user.username if current_user.is_authenticated else ""
    movimientos = [
        accesos.Movimiento(ip_cliente(), usuario, accion, nombre, tamano)
        for nombre, tamano in archivos
    ]
    db = get_db()
    try:
        accesos.RepositorioArchivos(db).registrar(movimientos, ahora())
    except sqlite3.Error:
        db.rollback()
        log.warning("No se pudo guardar el movimiento de archivos en el registro", exc_info=True)


def apuntarDescarga(response: Response, row: sqlite3.Row, accion: str) -> None:
    """Apunta una descarga si la respuesta entrega el principio del archivo.

    Los gestores de descargas piden el archivo por trozos y reanudan los
    cortes: contar cada respuesta multiplicaría una sola descarga. Tampoco
    cuentan un HEAD ni un 304, que no llevan contenido.

    Args:
        response: Respuesta ya construida con el archivo.
        row: Fila de `files`.
        accion: Descarga normal o por enlace.
    """
    if entregaElPrincipio(response):
        apuntarArchivos(accion, [(row["original_name"], row["size_bytes"])])


def entregaElPrincipio(response: Response) -> bool:
    """Si la respuesta lleva el principio del archivo: eso es una descarga."""
    return request.method == "GET" and (
        response.status_code == 200
        or (response.status_code == 206 and response.content_range.start == 0)
    )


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
    if "encrypted" not in existing_columns:
        # Los archivos anteriores están en claro: 0 es cierto para todos. Los
        # privados se cifran después desde Administración, cuando se decida.
        db.execute("ALTER TABLE files ADD COLUMN encrypted INTEGER NOT NULL DEFAULT 0")
    # Fecha del último cambio de contenido (editar o reemplazar). NULL en los
    # archivos que nunca se han modificado: no hay una fecha real que poner.
    if "modified_at" not in existing_columns:
        db.execute("ALTER TABLE files ADD COLUMN modified_at TEXT")
    carpetas.migrar(db)
    enlaces.migrar(db)
    db.executescript(papelera.ESQUEMA)
    db.executescript(subidas.ESQUEMA)
    doblefactor.migrar(db)
    if "session_version" not in {row["name"] for row in db.execute("PRAGMA table_info(users)")}:
        db.execute("ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0")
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
    return bytesDeUsuario(user_id) / (1024 * 1024)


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


# ── Cifrado en disco ──────────────────────────────────────────────────────────
# Regla: un archivo privado (solo yo o compartido con usuarios concretos) está
# cifrado en disco; uno público, en claro. La columna `encrypted` dice cómo
# está y es la que consultan la descarga y la vista previa.

def debe_cifrarse(visibility: str) -> bool:
    """Si un archivo con esa visibilidad debe estar cifrado en disco."""
    return visibility == "private"


def poner_cifrado_en_disco(stored_name: str, cifrar: bool) -> bool:
    """Deja el archivo en disco cifrado o en claro, mirando cómo está DE VERDAD.

    No se fía de la columna `encrypted`: si el proceso murió entre sustituir
    el archivo y confirmar la fila, las dos no coinciden, y la cabecera
    autenticada es la única fuente fiable. Por eso también sirve para
    reparar ese desajuste.

    Args:
        stored_name: Nombre del archivo en el directorio de subidas.
        cifrar: True para cifrarlo, False para dejarlo en claro.

    Returns:
        True si hubo que transformar el archivo.

    Raises:
        cifrado.ArchivoCorrupto: Si parece cifrado pero no con esta clave
            maestra; no se toca, porque cifrarlo otra vez lo enterraría y
            descifrarlo es imposible.
        OSError: Si falla la escritura; el original queda intacto.
    """
    ruta = os.path.join(UPLOAD_DIR, stored_name)
    if not os.path.exists(ruta):
        # Sin archivo no hay nada que transformar; la descarga ya da 404.
        return False
    yaCifrado = cifrado.esCifradoValido(ruta, CLAVE_MAESTRA)
    if not yaCifrado and cifrado.tieneCabecera(ruta):
        raise cifrado.ArchivoCorrupto(
            "El archivo está cifrado con otra clave maestra o está dañado."
        )
    if yaCifrado == cifrar:
        return False
    if cifrar:
        cifrado.cifrarEnSitio(ruta, CLAVE_MAESTRA)
    else:
        cifrado.descifrarEnSitio(ruta, CLAVE_MAESTRA)
    return True


@contextmanager
def copia_en_claro(row):
    """Ruta legible en claro del archivo, para herramientas que leen de disco.

    Si el archivo no está cifrado es su propia ruta. Si lo está, una copia
    descifrada temporal en el directorio de subidas (no en /tmp, que puede
    ser otro disco y sobrevivir a la petición) que se borra al salir. Lleva
    la extensión original porque exiftool la usa para reconocer algunos
    formatos.
    """
    ruta = os.path.join(UPLOAD_DIR, row["stored_name"])
    if not row["encrypted"]:
        yield ruta
        return
    extension = os.path.splitext(row["original_name"])[1]
    descriptor, temporal = tempfile.mkstemp(
        dir=UPLOAD_DIR, prefix=PREFIJO_DESCIFRADO, suffix=extension
    )
    os.close(descriptor)
    try:
        cifrado.descifrarArchivo(ruta, temporal, CLAVE_MAESTRA)
        yield temporal
    finally:
        try:
            os.remove(temporal)
        except OSError as exc:
            # El barrido de arranque la recoge; se avisa porque es contenido
            # privado en claro.
            log.warning("No se pudo borrar la copia en claro %s: %s", temporal, exc)


def enviar_descifrado(row, as_attachment: bool, mimetype: str | None = None) -> Response:
    """Respuesta con el contenido descifrado, con soporte de rangos.

    send_file con un objeto fichero no conoce su tamaño y no atendería Range
    (los vídeos no se podrían adelantar), así que el tamaño se fija a mano y
    luego se aplica make_conditional, que con un lector con seek solo
    descifra los bloques del rango pedido.

    Args:
        row: Fila de `files`.
        as_attachment: Descarga (True) o vista en línea (False).
        mimetype: Tipo a enviar; None lo deduce del nombre original.
    """
    ruta = os.path.join(UPLOAD_DIR, row["stored_name"])
    try:
        lector = cifrado.LectorDescifrado(ruta, CLAVE_MAESTRA)
    except FileNotFoundError:
        abort(404)
    except cifrado.ArchivoCorrupto as exc:
        log.error("No se puede descifrar %s: %s", row["stored_name"], exc.mensaje)
        abort(500)
    try:
        response = send_file(
            lector,
            mimetype=mimetype,
            as_attachment=as_attachment,
            download_name=row["original_name"] if as_attachment else None,
            conditional=False,
            etag=False,
            last_modified=os.path.getmtime(ruta),
        )
        response.content_length = lector.tamano
        # make_conditional solo pone Accept-Ranges en las respuestas 206; sin
        # él en la 200 completa, el reproductor no sabe que puede adelantar.
        response.headers["Accept-Ranges"] = "bytes"
        return response.make_conditional(
            request, accept_ranges=True, complete_length=lector.tamano
        )
    except BaseException:
        lector.close()
        raise


def sincronizar_cifrado(db) -> dict[str, int]:
    """Pone cada archivo en disco como dice su visibilidad y repara la columna.

    Es la acción de Administración para cifrar los archivos privados subidos
    antes de que existiera el cifrado, y también arregla cualquier desajuste
    que haya dejado una caída a media operación. Confirma archivo a archivo:
    si se corta a la mitad, lo hecho se conserva y repetirla continúa.

    Returns:
        Recuento: cifrados, descifrados, corregidos (solo la columna),
        faltan (sin archivo en disco) y fallidos.
    """
    resultado = {"cifrados": 0, "descifrados": 0, "corregidos": 0, "faltan": 0, "fallidos": 0}
    filas = db.execute("SELECT id, stored_name, visibility, encrypted FROM files").fetchall()
    for row in filas:
        if not os.path.exists(os.path.join(UPLOAD_DIR, row["stored_name"])):
            resultado["faltan"] += 1
            continue
        cifrar = debe_cifrarse(row["visibility"])
        try:
            transformado = poner_cifrado_en_disco(row["stored_name"], cifrar)
        except (cifrado.ErrorCifrado, OSError) as exc:
            log.error("Sincronizar cifrado: %s: %s", row["stored_name"], exc)
            resultado["fallidos"] += 1
            continue
        if transformado:
            resultado["cifrados" if cifrar else "descifrados"] += 1
        elif bool(row["encrypted"]) != cifrar:
            resultado["corregidos"] += 1
        if bool(row["encrypted"]) != cifrar:
            db.execute(
                "UPDATE files SET encrypted = ? WHERE id = ?", (int(cifrar), row["id"])
            )
            db.commit()
    log.info("Sincronización del cifrado: %s", resultado)
    return resultado


def estado_cifrado(db) -> dict[str, int]:
    """Cuántos archivos hay cifrados y cuántos quedan en claro."""
    fila = db.execute(
        """
        SELECT
            COALESCE(SUM(encrypted = 1), 0) AS cifrados,
            COALESCE(SUM(visibility = 'private' AND encrypted = 0), 0) AS pendientes,
            COALESCE(SUM(visibility != 'private' AND encrypted = 0), 0) AS publicos,
            COALESCE(SUM(visibility != 'private' AND encrypted = 1), 0) AS sobrantes
        FROM files
        """
    ).fetchone()
    return dict(fila)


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
        # Un doble clic envía el alta dos veces y el navegador solo atiende la
        # segunda respuesta, perdiendo la sesión que abrió la primera. Se trata
        # como un login normal, con su contraseña y su límite de intentos.
        if request.method == "POST":
            return login()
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
            try:
                cur = db.execute(
                    "INSERT INTO users (username, password_hash, is_admin, must_change_password) "
                    "VALUES (?, ?, 1, 0)",
                    (username, generate_password_hash(password)),
                )
            except sqlite3.IntegrityError:
                # El otro worker creó la cuenta mientras aquí se calculaba el hash.
                db.rollback()
                return login()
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
        self.session_version = row["session_version"]
        self.tiene_segundo_factor = bool(row["totp_secret"])

    def get_id(self) -> str:
        """Lo que se guarda en la cookie: el id y la versión de sesión."""
        return f"{self.id}.{self.session_version}"


@login_manager.user_loader
def load_user(user_id):
    """Usuario de una cookie, si su versión de sesión sigue siendo la actual."""
    # Las cookies anteriores a la 2.4.0 llevan solo el id: valen como versión 0,
    # así que actualizar no cierra la sesión a nadie.
    identificador, _, version = str(user_id).partition(".")
    if not identificador.isdigit():
        return None
    row = get_db().execute("SELECT * FROM users WHERE id = ?", (int(identificador),)).fetchone()
    if row is None or str(row["session_version"]) != (version or "0"):
        return None
    return User(row)


def cerrarSesiones(userId: int) -> None:
    """Invalida todas las sesiones abiertas de un usuario, SIN confirmar."""
    get_db().execute(
        "UPDATE users SET session_version = session_version + 1 WHERE id = ?", (userId,))


def reabrirSesion() -> None:
    """Mantiene dentro a quien acaba de cerrar todas sus sesiones, solo en este aparato."""
    row = get_db().execute("SELECT * FROM users WHERE id = ?", (current_user.id,)).fetchone()
    login_user(User(row), remember=True)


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
        url_de_carpeta=urlDeCarpeta,
        exiftool_disponible=EXIFTOOL_DISPONIBLE,
        enlaces_qr_activos=enlaces_qr_activos(),
        dias_papelera=dias_papelera(),
        min_password_length=longitud_minima_password(),
        # Se pinta en el pie de todas las páginas. Saber a simple vista qué
        # versión está sirviendo evita la duda de si una actualización llegó a
        # aplicarse, sin tener que entrar al servidor a mirarlo.
        version=__version__,
    )


@app.route("/")
def index():
    return _paginaArchivos(None)


# ── Carpetas ──────────────────────────────────────────────────────────────────
# Cada usuario mete SUS archivos en SUS carpetas; la administración, cualquier
# archivo en cualquier carpeta. Una carpeta no da acceso a lo que contiene:
# cada archivo conserva sus permisos.

def urlDeCarpeta(carpetaId: int | None) -> str:
    """Listado de la carpeta, o la portada si no hay carpeta."""
    if carpetaId is None:
        return url_for("index")
    return url_for("verCarpeta", folder_id=carpetaId)


# Valor de «origen» en los formularios enviados desde la vista «Ver todos».
ORIGEN_TODOS = "todos"


def volverAlListado(carpetaId: int | None) -> Response:
    """Vuelve a la carpeta tras un cambio, o a la portada si ya no se ve.

    Si el formulario se envió desde «Ver todos», vuelve a esa vista.

    Lo de no verse pasa al sacar el último archivo propio de una carpeta ajena (la
    administración pudo meterlo ahí): deja de verse y daría un 404.
    """
    if request.form.get("origen") == ORIGEN_TODOS:
        return redirect(url_for("verTodos"))
    if carpetaId is not None:
        carpeta = carpetas.RepositorioCarpetas(get_db()).obtener(carpetaId)
        if carpeta is None or not (
            _puedeGestionarCarpeta(carpeta)
            or any(f["folder_id"] == carpetaId for f in visible_files_for_current_user())
        ):
            carpetaId = None
    return redirect(urlDeCarpeta(carpetaId))


def _puedeGestionarCarpeta(carpeta: sqlite3.Row) -> bool:
    return current_user.is_authenticated and (
        current_user.is_admin or current_user.id == carpeta["owner_id"]
    )


def carpetasGestionables() -> list[sqlite3.Row]:
    """Carpetas en las que el usuario actual puede meter archivos."""
    if not current_user.is_authenticated:
        return []
    repositorio = carpetas.RepositorioCarpetas(get_db())
    return repositorio.todas() if current_user.is_admin else repositorio.deUsuario(current_user.id)


def carpetaGestionable(folderId: int) -> sqlite3.Row:
    """Carpeta si quien pide puede gestionarla.

    Raises:
        NotFound: 404 si no existe o es de otro. No se distingue para no
            revelar qué carpetas privadas hay.
    """
    carpeta = carpetas.RepositorioCarpetas(get_db()).obtener(folderId)
    if carpeta is None or not _puedeGestionarCarpeta(carpeta):
        abort(404)
    return carpeta


def carpetaDeFormulario(valor: str) -> int | None:
    """Carpeta de destino elegida en un formulario; vacío es sin carpeta.

    Raises:
        carpetas.ErrorCarpeta: Si no existe o no es del usuario.
    """
    if not valor:
        return None
    # Como mucho 18 cifras: SQLite no admite enteros de más de 64 bits.
    if valor.isascii() and valor.isdigit() and len(valor) <= 18:
        carpeta = carpetas.RepositorioCarpetas(get_db()).obtener(int(valor))
        if carpeta is not None and _puedeGestionarCarpeta(carpeta):
            return carpeta["id"]
    raise carpetas.ErrorCarpeta("La carpeta elegida no existe o no es tuya.")


def _paginaArchivos(folderId: int | None, todos: bool = False) -> str:
    """Portada (folderId None), contenido de una carpeta o todo junto (todos).

    Una carpeta se ve si es propia, si se es administración o si contiene algún
    archivo al que se tiene acceso.
    """
    visibles = visible_files_for_current_user()
    cuantos = Counter(f["folder_id"] for f in visibles if f["folder_id"] is not None)
    listado = [
        c for c in carpetas.RepositorioCarpetas(get_db()).todas()
        if c["id"] in cuantos or _puedeGestionarCarpeta(c)
    ]
    actual = None
    if folderId is not None:
        actual = next((c for c in listado if c["id"] == folderId), None)
        if actual is None:
            abort(404)
        visibles = [f for f in visibles if f["folder_id"] == folderId]
    return render_template(
        "index.html",
        # En la portada van también los que están en carpetas: app.js los
        # enseña al buscar, y sin búsqueda la plantilla los deja ocultos.
        files=visibles,
        ver_todos=todos,
        origen=ORIGEN_TODOS if todos else folderId or "",
        carpeta=actual,
        carpetas=listado,
        nombres_carpeta={c["id"]: c["name"] for c in listado},
        archivos_por_carpeta=cuantos,
        carpetas_destino=[c for c in listado if _puedeGestionarCarpeta(c)],
        gestiona_carpeta=actual is not None and _puedeGestionarCarpeta(actual),
        enlaces_carpeta=len(enlaces.RepositorioEnlacesCarpeta(get_db()).vigentesDeCarpeta(
            actual["id"], ahora())) if actual is not None and enlaces_qr_activos() else 0,
        max_nombre_carpeta=carpetas.LONGITUD_MAXIMA_NOMBRE,
    )


@app.route("/all")
def verTodos() -> str:
    """Todos los archivos accesibles, estén o no en una carpeta."""
    return _paginaArchivos(None, todos=True)


@app.route("/folder/<int:folder_id>")
def verCarpeta(folder_id: int) -> str:
    return _paginaArchivos(folder_id)


@app.route("/folders", methods=["POST"])
@login_required
def crearCarpeta() -> Response:
    db = get_db()
    try:
        nombre = carpetas.nombreValido(request.form.get("nombre", ""))
        folderId = carpetas.RepositorioCarpetas(db).crear(
            nombre, current_user.id, ahora().isoformat())
    except carpetas.ErrorCarpeta as error:
        db.rollback()
        flash(error.mensaje, "error")
        return redirect(url_for("index"))
    db.commit()
    log.info("Carpeta %s creada por %s", folderId, current_user.username)
    flash(f"Carpeta «{nombre}» creada.", "success")
    return redirect(url_for("index"))


@app.route("/folder/<int:folder_id>/rename", methods=["POST"])
@login_required
def renombrarCarpeta(folder_id: int) -> Response:
    carpetaGestionable(folder_id)
    db = get_db()
    try:
        nombre = carpetas.nombreValido(request.form.get("nombre", ""))
        carpetas.RepositorioCarpetas(db).renombrar(folder_id, nombre)
    except carpetas.ErrorCarpeta as error:
        db.rollback()
        flash(error.mensaje, "error")
        return redirect(urlDeCarpeta(folder_id))
    db.commit()
    log.info("Carpeta %s renombrada por %s", folder_id, current_user.username)
    flash(f"La carpeta se llama ahora «{nombre}».", "success")
    return redirect(urlDeCarpeta(folder_id))


@app.route("/folder/<int:folder_id>/delete", methods=["POST"])
@login_required
def borrarCarpeta(folder_id: int) -> Response:
    """Borra la carpeta; los archivos vuelven a la portada.

    Hay que escribir su nombre. Se comprueba aquí y no solo en app.js: también
    protege si la renombraron mientras el diálogo estaba abierto.
    """
    carpeta = carpetaGestionable(folder_id)
    if not carpetas.confirmaNombre(carpeta["name"], request.form.get("confirmacion", "")):
        flash("El nombre escrito no coincide: la carpeta no se ha eliminado.", "error")
        return redirect(urlDeCarpeta(folder_id))
    db = get_db()
    carpetas.RepositorioCarpetas(db).borrar(folder_id)
    db.commit()
    log.info("Carpeta %s borrada por %s", folder_id, current_user.username)
    flash(f"Carpeta «{carpeta['name']}» eliminada. Sus archivos siguen en la portada.", "success")
    return redirect(url_for("index"))


def _aviso_conexion() -> dict | None:
    """Aviso del login sobre el cifrado de la conexión.

    Returns:
        {"tipo": "https", "url": ...} si el HTTPS está activo y se ha entrado
        por el puerto en claro; {"tipo": "claro"} si no hay HTTPS; None si la
        conexión ya va cifrada.
    """
    if request.is_secure:
        return None
    # origenHttps solo usa el Host si es un nombre o una IP válidos: el
    # cliente lo escribe y acaba en un enlace de la página.
    origenHttps = TLS.origenHttps(tls.hostSinPuerto(request.host))
    if origenHttps:
        return {"tipo": "https", "url": origenHttps + url_for("login")}
    return {"tipo": "claro"}


def _pagina_login() -> str:
    """El formulario de login con el aviso de conexión que corresponda."""
    return render_template("login.html", aviso_conexion=_aviso_conexion())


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
            return _pagina_login(), 429

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if row and check_password_hash(row["password_hash"], password):
            if row["totp_secret"]:
                # Los intentos fallidos no se limpian todavía: falta el código.
                session[CLAVE_SEGUNDO_FACTOR] = [row["id"], row["session_version"], int(time.time())]
                return redirect(url_for("loginSegundoFactor"))
            return completarLogin(row)
        registrar_intento_fallido(ip, username)
        # El mismo mensaje tanto si el usuario no existe como si la contraseña
        # falla: distinguirlos le diría a un atacante qué nombres son válidos.
        flash("Usuario o contraseña incorrectos.", "error")
    return _pagina_login()


# Quien ha acertado la contraseña y le falta el código: [id, versión, instante].
CLAVE_SEGUNDO_FACTOR = "segundo_factor"
SEGUNDOS_PARA_EL_CODIGO = 300


def completarLogin(row: sqlite3.Row) -> Response:
    """Abre la sesión, ya con todo comprobado."""
    limpiar_intentos(ip_cliente())
    login_user(User(row), remember=True)
    return redirect(url_for("change_password" if row["must_change_password"] else "index"))


@app.route("/login/codigo", methods=["GET", "POST"])
def loginSegundoFactor() -> Response | str | tuple[str, int]:
    """Segundo paso del login: el código de la aplicación o uno de recuperación."""
    pendiente = session.get(CLAVE_SEGUNDO_FACTOR)
    row = None
    if pendiente and 0 <= time.time() - pendiente[2] <= SEGUNDOS_PARA_EL_CODIGO:
        row = get_db().execute(
            "SELECT * FROM users WHERE id = ? AND session_version = ? AND totp_secret IS NOT NULL",
            (pendiente[0], pendiente[1])).fetchone()
    if row is None:
        session.pop(CLAVE_SEGUNDO_FACTOR, None)
        return redirect(url_for("login"))
    if request.method == "GET":
        return render_template("login_codigo.html")

    db = get_db()
    factor = doblefactor.SegundoFactor(db, CLAVE_MAESTRA)
    ip = ip_cliente()
    if segundos_de_bloqueo(ip) > 0 or factor.bloqueado(
            row["id"], intentos_maximos_login(), ventana_login_minutos(), ahora()):
        log.warning("Segundo factor bloqueado para %s desde %s", row["username"], ip)
        flash("Demasiados intentos fallidos. Vuelve a intentarlo más tarde.", "error")
        return render_template("login_codigo.html"), 429
    try:
        correcto = factor.verificar(row["id"], request.form.get("codigo", ""), time.time())
    except cifrado.ErrorCifrado as exc:
        log.error("Segundo factor de %s: %s", row["username"], exc.mensaje)
        flash("No se puede comprobar el código: la clave maestra del servidor ha cambiado. "
              "Usa un código de recuperación o avisa al administrador.", "error")
        return render_template("login_codigo.html")
    if not correcto:
        factor.apuntarFallo(row["id"], ahora())
        registrar_intento_fallido(ip, row["username"])
        flash("El código no es correcto o ya se ha usado.", "error")
        return render_template("login_codigo.html")
    factor.limpiarFallos(row["id"])
    db.commit()
    session.pop(CLAVE_SEGUNDO_FACTOR, None)
    return completarLogin(row)


def contrasenaConfirmada() -> bool:
    """Comprueba la contraseña actual en un cambio delicado de la cuenta.

    Con el mismo límite de intentos que el login: si no, una sesión robada
    serviría para adivinarla. Deja el aviso preparado si no vale.
    """
    ip = ip_cliente()
    if segundos_de_bloqueo(ip) > 0:
        flash("Demasiados intentos fallidos. Vuelve a intentarlo más tarde.", "error")
        return False
    row = get_db().execute(
        "SELECT password_hash FROM users WHERE id = ?", (current_user.id,)).fetchone()
    if check_password_hash(row["password_hash"], request.form.get("current_password", "")):
        return True
    registrar_intento_fallido(ip, current_user.username)
    flash("La contraseña actual no es correcta.", "error")
    return False


@app.route("/cuenta/segundo-factor", methods=["GET", "POST"])
@login_required
def segundoFactor() -> Response | str:
    """Activar o quitar el segundo factor de la propia cuenta."""
    db = get_db()
    factor = doblefactor.SegundoFactor(db, CLAVE_MAESTRA)
    codigos = None
    if request.method == "POST":
        accion = request.form.get("accion")
        if accion == "preparar" and not current_user.tiene_segundo_factor:
            if contrasenaConfirmada():
                factor.prepararAlta(current_user.id)
                db.commit()
        elif accion == "activar" and not current_user.tiene_segundo_factor:
            codigos = factor.activar(current_user.id, request.form.get("codigo", ""), time.time())
            if codigos is None:
                flash("El código no es correcto. Comprueba que la hora del móvil sea automática.", "error")
            else:
                cerrarSesiones(current_user.id)
                db.commit()
                reabrirSesion()
                log.info("Segundo factor activado por %s", current_user.username)
        elif accion == "desactivar" and contrasenaConfirmada():
            factor.desactivar(current_user.id)
            db.commit()
            log.info("Segundo factor desactivado por %s", current_user.username)
            flash("Verificación en dos pasos desactivada.", "success")
        # Los códigos solo existen en esta respuesta: se pintan sin redirigir.
        if codigos is None:
            return redirect(url_for("segundoFactor"))

    try:
        secreto = None if codigos else factor.secretoPendiente(current_user.id)
    except cifrado.ErrorCifrado:
        secreto = None      # se preparó con otra clave maestra: se empieza de nuevo
    alta = None
    if secreto:
        alta = {"secreto": secreto,
                "qr": qr.qrDataUri(doblefactor.uriDeAlta(
                    secreto, current_user.username, tls.hostSinPuerto(request.host)))}
    return render_template(
        "segundo_factor.html", codigos=codigos, alta=alta,
        restantes=factor.codigosRestantes(current_user.id))


@app.route("/cuenta/cerrar-sesiones", methods=["POST"])
@login_required
def cerrarOtrasSesiones() -> Response:
    """Cierra la sesión en todos los aparatos menos en este."""
    cerrarSesiones(current_user.id)
    get_db().commit()
    reabrirSesion()
    log.info("Sesiones de %s cerradas en los demás aparatos", current_user.username)
    flash("Sesión cerrada en todos los demás aparatos.", "success")
    return redirect(url_for("change_password"))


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
            # Quien tuviera una sesión robada no puede seguir dentro.
            cerrarSesiones(current_user.id)
            db.commit()
            reabrirSesion()
            flash("Contraseña actualizada. Se ha cerrado la sesión en los demás aparatos.", "success")
            return redirect(url_for("index"))
    return render_template("change_password.html")


def darDeAlta(originalName: str, storedName: str, autorId: int, visibility: str,
              compartidos: list[int], folderId: int | None) -> int:
    """Convierte un archivo ya guardado en el disco en uno de la lista.

    Es el final común de las tres formas de subir: el formulario, por trozos y
    por enlace. No confirma la transacción.

    Returns:
        Tamaño en bytes, en claro.

    Raises:
        gestion.ErrorGestion: Si no cabe o no se puede cifrar. El archivo ya se
            ha borrado del disco.
    """
    dest_path = os.path.join(UPLOAD_DIR, storedName)
    size_bytes = os.path.getsize(dest_path)
    # El tamaño real solo se conoce cuando el fichero ya está escrito (el
    # navegador no lo anuncia de forma fiable), así que la cuota y la reserva de
    # disco se comprueban aquí y se deshace lo escrito si se han pasado.
    # Deshacerlo es lo que evita que un rechazo deje basura ocupando sitio.
    libre = espacio_libre_mb()
    reserva = disco_reservado_mb()
    if libre is not None and libre <= reserva:
        borrar_de_disco(storedName)
        raise gestion.ErrorGestion(
            f"«{originalName}» no cabe: el servidor debe mantener {reserva} MB libres.")
    cuota = cuota_usuario_mb()
    if cuota > 0 and uso_del_usuario_mb(autorId) + size_bytes / gestion.MB > cuota:
        borrar_de_disco(storedName)
        raise gestion.ErrorGestion(
            f"«{originalName}» supera la cuota de {cuota} MB. "
            "Elimina archivos y vacía la papelera antes de subir más.")

    # Se cifra después de las comprobaciones (un rechazo no gasta el trabajo) y
    # size_bytes sigue siendo el tamaño en claro: es el que ve el usuario y el
    # que cuenta para su cuota.
    encrypted = debe_cifrarse(visibility)
    if encrypted:
        try:
            cifrado.cifrarEnSitio(dest_path, CLAVE_MAESTRA)
        except OSError as exc:
            log.error("No se pudo cifrar %s: %s", storedName, exc)
            borrar_de_disco(storedName)
            raise gestion.ErrorGestion(
                f"«{originalName}» no se pudo cifrar en el servidor.") from exc
    db = get_db()
    # Never trust the client-supplied Content-Type for the stored mime_type:
    # it drives what gets rendered inline in the browser (see is_previewable),
    # so it must be derived server-side from the filename instead.
    fileId = db.execute(
        "INSERT INTO files (original_name, stored_name, uploader_id, visibility, uploaded_at, size_bytes, mime_type, encrypted, folder_id) "
        # La subconsulta deja NULL si borraron la carpeta mientras se escribía el
        # archivo, en vez de fallar por la clave ajena.
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, (SELECT id FROM folders WHERE id = ?))",
        (originalName, storedName, autorId, visibility, ahora().isoformat(), size_bytes,
         gestion.mimeDeNombre(originalName), int(encrypted), folderId),
    ).lastrowid
    # El SELECT descarta los usuarios que ya no existan: una subida por trozos
    # puede durar horas.
    db.executemany(
        "INSERT OR IGNORE INTO file_shares (file_id, user_id) "
        "SELECT ?, id FROM users WHERE id = ? AND id != ?",
        [(fileId, uid, autorId) for uid in compartidos] if visibility == "private" else [],
    )
    return size_bytes


def nombreEnDisco(originalName: str) -> str:
    """Nombre único e imposible de adivinar con el que se guarda un archivo."""
    return f"{uuid.uuid4().hex}_{originalName}"


@app.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    db = get_db()
    if request.method == "POST":
        uploaded_files = [f for f in request.files.getlist("files") if f and f.filename]
        visibility_choice = request.form.get("visibility", "private_me")
        selected_users = request.form.getlist("shared_users")

        try:
            folder_id = carpetaDeFormulario(request.form.get("carpeta", ""))
        except carpetas.ErrorCarpeta as error:
            flash(error.mensaje, "error")
            return redirect(url_for("upload"))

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
        compartidos = [
            int(uid) for uid in selected_users if uid.isdigit()
        ] if visibility_choice == "private_select" else []
        count = 0
        subidos = []
        interrumpido = None

        for uploaded_file in uploaded_files:
            original_name = secure_filename(uploaded_file.filename)
            if not original_name:
                continue
            stored_name = nombreEnDisco(original_name)
            dest_path = os.path.join(UPLOAD_DIR, stored_name)
            guardar_subida(uploaded_file, dest_path)
            try:
                size_bytes = darDeAlta(original_name, stored_name, current_user.id,
                                       visibility, compartidos, folder_id)
            except gestion.ErrorGestion as error:
                interrumpido = error.mensaje
                break
            # Archivo a archivo: con la transacción abierta, cifrar el siguiente
            # dejaría a todos los demás sin poder escribir en la base de datos.
            db.commit()
            count += 1
            subidos.append((original_name, size_bytes))
        apuntarArchivos(accesos.ACCION_SUBIDA, subidos)
        if interrumpido:
            # Lo ya guardado se queda: rehacer una subida entera porque el
            # último fichero no cabía sería peor que decir exactamente dónde se
            # cortó.
            if count:
                flash(f"Se subieron {count} archivo(s). {interrumpido}", "error")
            else:
                flash(interrumpido, "error")
            return redirect(urlDeCarpeta(folder_id))
        if count:
            flash(f"{count} archivo(s) subido(s) correctamente.", "success")
        else:
            flash("No se pudo subir ningún archivo.", "error")
        return redirect(urlDeCarpeta(folder_id))

    users = db.execute(
        "SELECT id, username FROM users WHERE id != ? ORDER BY username", (current_user.id,)
    ).fetchall()
    return render_template(
        "upload.html",
        users=users,
        carpetas_destino=carpetasGestionables(),
        carpeta_elegida=request.args.get("carpeta", type=int),
    )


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
    if row["encrypted"]:
        response = enviar_descifrado(row, as_attachment=True)
    else:
        response = send_from_directory(
            UPLOAD_DIR, row["stored_name"], as_attachment=True, download_name=row["original_name"]
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = CSP_FICHEROS
    apuntarDescarga(response, row, accesos.ACCION_DESCARGA)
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
    if row["encrypted"]:
        response = enviar_descifrado(row, as_attachment=False, mimetype=row["mime_type"])
    else:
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

        # Primero el disco y después la base de datos: si cifrar o descifrar
        # falla, el archivo queda como estaba (sustitución atómica) y los
        # permisos no se tocan, así que nunca hay un público cifrado ni, sobre
        # todo, un privado en claro.
        encrypted = debe_cifrarse(visibility)
        try:
            poner_cifrado_en_disco(row["stored_name"], encrypted)
        except (cifrado.ErrorCifrado, OSError) as exc:
            log.error("Cambio de permisos de %s: %s", row["stored_name"], exc)
            flash("No se pudieron cambiar los permisos: fallo al cifrar o descifrar el archivo.", "error")
            return redirect(urlDeCarpeta(row["folder_id"]))
        compartidosAntes = {
            r["user_id"]
            for r in db.execute("SELECT user_id FROM file_shares WHERE file_id = ?", (file_id,))
        }
        compartidosDespues = {
            int(uid) for uid in selected_users
            if uid.isdigit() and int(uid) != row["uploader_id"]
        } if visibility == "private" and visibility_choice == "private_select" else set()
        db.execute(
            "UPDATE files SET visibility = ?, encrypted = ? WHERE id = ?",
            (visibility, int(encrypted), file_id),
        )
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
        # En la misma transacción que los permisos: o se cierra el acceso y
        # caen los enlaces, o no cambia ninguna de las dos cosas.
        revocados = 0
        if enlaces.seRestringeAcceso(row["visibility"], compartidosAntes,
                                     visibility, compartidosDespues):
            revocados = (enlaces.RepositorioEnlaces(db).revocarDeFichero(file_id)
                         + enlaces.RepositorioEnlacesCarpeta(db).revocarDescargas(row["folder_id"]))
        db.commit()
        flash("Permisos actualizados correctamente.", "success")
        if revocados:
            flash(f"Se han revocado {revocados} enlace(s) QR: el acceso al archivo "
                  "se ha restringido.", "success")
        return redirect(urlDeCarpeta(row["folder_id"]))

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


# ── Enlaces temporales de descarga (QR) ───────────────────────────────────────
# Quien puede cambiar los permisos de un archivo crea un enlace que lo descarga
# sin sesión hasta que caduca. La lógica y la seguridad del token están en
# enlaces.py; aquí solo se comprueban permisos y se pintan las páginas.

def _fila_para_enlaces(file_id: int) -> sqlite3.Row:
    """Archivo cuyos enlaces va a gestionar el usuario actual.

    Raises:
        NotFound: Función desactivada en Ajustes o archivo inexistente.
        Forbidden: El usuario no puede gestionar el archivo.
    """
    if not enlaces_qr_activos():
        abort(404)
    row = get_db().execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        abort(404)
    if not _can_manage_file(row):
        abort(403)
    return row


def _origenes_para_qr() -> list[str]:
    """Orígenes con los que otro aparato puede llegar al servidor.

    El de la petición (si su Host es válido: lo escribe el cliente), los
    nombres del certificado si el HTTPS está activo, y las IPs de la LAN que
    calculan los scripts del host. enlaces.opcionesDeOrigen quita los de
    loopback, que en el móvil apuntarían al propio móvil.
    """
    validos = tls.normalizarNombres([_host_actual()])
    origenActual = None
    if validos:
        try:
            puerto = urlsplit(request.host_url).port
        except ValueError:
            puerto = None
        puerto = puerto or (443 if request.scheme == "https" else 80)
        origenActual = tls.origen(request.scheme, validos[0], puerto)
    otros = []
    if TLS.httpsActivo():
        otros.extend(
            tls.origen("https", nombre, TLS.config.puertoHttps)
            for nombre in TLS.almacen.leer()["nombres"] if not nombre.startswith("*.")
        )
    otros.extend(tls.origen("http", ip, TLS.config.puertoHttp) for ip in TLS.config.lanIps)
    return enlaces.opcionesDeOrigen(origenActual, otros)


def _pagina_compartir(row: sqlite3.Row, nuevo: dict | None = None) -> str:
    """Página de gestión de los enlaces de un archivo."""
    vigentes = enlaces.RepositorioEnlaces(get_db()).vigentesDeFichero(row["id"], ahora())
    return render_template(
        "share.html",
        file=row,
        vigentes=vigentes,
        nuevo=nuevo,
        caducidades=enlaces.ETIQUETAS_CADUCIDAD,
        caducidad_por_defecto=enlaces.CADUCIDAD_POR_DEFECTO,
        clave_minima=enlaces.LONGITUD_MINIMA_CLAVE,
        usos_maximos=enlaces.USOS_MAXIMOS,
    )


def _enlaceConQr(ruta: str, creado: enlaces.EnlaceCreado) -> dict:
    """Datos para enseñar un enlace recién creado, con un QR por dirección posible."""
    return {"expira": creado.expiraEn.isoformat(), "opciones": [
        {"origen": origen, "url": origen + ruta, "qr": qr.qrDataUri(origen + ruta)}
        for origen in _origenes_para_qr()
    ]}


@app.route("/share/<int:file_id>", methods=["GET", "POST"])
@login_required
def compartirFichero(file_id: int) -> str | Response:
    """Lista los enlaces vigentes de un archivo y crea uno nuevo con su QR.

    El POST pinta la página directamente, sin redirigir: el token en claro solo
    existe en esta respuesta, y llevarlo a la siguiente petición obligaría a
    guardarlo en la sesión, que viaja en una cookie firmada pero legible.
    """
    row = _fila_para_enlaces(file_id)
    if request.method == "GET":
        return _pagina_compartir(row)

    try:
        creado = enlaces.RepositorioEnlaces(get_db()).crear(
            file_id, current_user.id, request.form.get("caducidad", ""), ahora(),
            enlaces.leerOpciones(request.form.get("clave", ""), request.form.get("maximo", "")),
        )
    except enlaces.OpcionNoValida as error:
        flash(str(error), "error")
        return redirect(url_for("compartirFichero", file_id=file_id))
    except enlaces.CaducidadNoValida:
        flash("Elige una de las caducidades de la lista.", "error")
        return redirect(url_for("compartirFichero", file_id=file_id))
    log.info("Enlace temporal %s del archivo %s creado por %s; caduca %s",
             creado.id, file_id, current_user.username, creado.expiraEn.isoformat())

    return _pagina_compartir(row, _enlaceConQr(url_for("enlacePublico", token=creado.token), creado))


@app.route("/share/<int:file_id>/revoke/<int:link_id>", methods=["POST"])
@login_required
def revocarEnlace(file_id: int, link_id: int) -> Response:
    """Revoca un enlace de un archivo antes de que caduque."""
    _fila_para_enlaces(file_id)
    if enlaces.RepositorioEnlaces(get_db()).revocar(link_id, file_id):
        log.info("Enlace temporal %s del archivo %s revocado por %s",
                 link_id, file_id, current_user.username)
        flash("Enlace revocado: ya no se puede usar.", "success")
    else:
        flash("Ese enlace ya no existía o había caducado.", "error")
    return redirect(url_for("compartirFichero", file_id=file_id))


def _fila_de_enlace(token: str) -> sqlite3.Row:
    """Archivo al que da acceso un enlace vigente.

    Todo lo que no es un enlace utilizable da el mismo 404, sea un token
    inventado, caducado, revocado o con la función desactivada: distinguirlos
    solo le diría algo a quien está probando enlaces.

    Si el archivo ya no está en el disco se revocan sus enlaces, que no
    volverán a servir.

    Raises:
        NotFound: En cualquiera de esos casos.
    """
    if not enlaces_qr_activos():
        abort(404)
    db = get_db()
    repositorio = enlaces.RepositorioEnlaces(db)
    fila = repositorio.vigentePorToken(token, ahora())
    if fila is None:
        abort(404)
    if not os.path.exists(os.path.join(UPLOAD_DIR, fila["stored_name"])):
        revocados = repositorio.revocarDeFichero(fila["id"])
        db.commit()
        log.warning("El archivo %s (%s) no está en el disco; %s enlace(s) revocado(s)",
                    fila["id"], fila["stored_name"], revocados)
        abort(404)
    return fila


def _filaDescargable(token: str) -> sqlite3.Row:
    """Como _fila_de_enlace, exigiendo además que se haya escrito su contraseña."""
    fila = _fila_de_enlace(token)
    if not _enlaceAbierto("s", fila["link_id"], fila["link_password_hash"]):
        abort(404)
    return fila


def _enviar_fichero(row: sqlite3.Row, as_attachment: bool,
                    mimetype: str | None = None) -> Response:
    """Respuesta con el contenido del archivo, descifrándolo si hace falta.

    Mismas cabeceras que /download y /preview: la respuesta ES contenido subido
    por un usuario y no debe poder cargar nada.
    """
    if row["encrypted"]:
        response = enviar_descifrado(row, as_attachment=as_attachment, mimetype=mimetype)
    else:
        response = send_from_directory(
            UPLOAD_DIR, row["stored_name"], as_attachment=as_attachment,
            download_name=row["original_name"] if as_attachment else None,
            mimetype=mimetype,
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = CSP_FICHEROS
    return response


@app.route("/s/<token>")
def enlacePublico(token: str) -> Response:
    """Página intermedia del enlace: qué es, cuánto ocupa y cuándo caduca.

    No descarga sola: así se ve qué se va a bajar, y los previsualizadores de
    enlaces de las apps de mensajería no se traen el archivo entero.
    """
    fila = _fila_de_enlace(token)
    if not _enlaceAbierto("s", fila["link_id"], fila["link_password_hash"]):
        # Ni el nombre del archivo se enseña antes de la contraseña.
        return _paginaDeEnlace("enlace_clave.html", destino=url_for("enlaceClave", token=token))
    return _paginaDeEnlace("enlace.html", file=fila, token=token)


@app.route("/s/<token>/descargar")
def enlaceDescargar(token: str) -> Response:
    """Descarga del archivo de un enlace vigente."""
    fila = _filaDescargable(token)
    if fila["link_max_uses"] is not None:
        _sinCondiciones()
    response = _enviar_fichero(fila, as_attachment=True)
    if entregaElPrincipio(response) and not enlaces.RepositorioEnlaces(get_db()).gastar(fila["link_id"]):
        # Otra descarga simultánea se ha llevado el último uso.
        response.close()
        abort(404)
    apuntarDescarga(response, fila, accesos.ACCION_DESCARGA_ENLACE)
    return response


@app.route("/s/<token>/ver")
def enlaceVer(token: str) -> Response:
    """Vista previa en línea, solo para tipos de la lista segura."""
    fila = _filaDescargable(token)
    if fila["link_max_uses"] is not None:
        # Verlo también es llevárselo, y un reproductor hace varias peticiones:
        # no hay una cuenta de usos que tenga sentido.
        abort(404)
    if not is_previewable(fila["mime_type"]):
        abort(415)
    return _enviar_fichero(fila, as_attachment=False, mimetype=fila["mime_type"])


def _sinCondiciones() -> None:
    """Hace que la descarga en curso sea entera, ignorando Range y las cachés.

    Con un máximo de usos cada petición cuenta. Sin esto, pedir el archivo desde
    el segundo byte lo bajaría sin gastar ninguno.
    """
    for cabecera in ("HTTP_RANGE", "HTTP_IF_RANGE", "HTTP_IF_NONE_MATCH", "HTTP_IF_MODIFIED_SINCE"):
        request.environ.pop(cabecera, None)


def _enlaceAbierto(tipo: str, linkId: int, claveHash: str | None) -> bool:
    """Si el enlace no lleva contraseña o ya se ha escrito en este navegador."""
    return not claveHash or f"{tipo}{linkId}" in session.get("enlaces_abiertos", [])


def _comprobarClave(tipo: str, linkId: int, claveHash: str | None, destino: str) -> Response:
    """Atiende el formulario de contraseña de un enlace y vuelve a su página."""
    ip = ip_cliente()
    if segundos_de_bloqueo(ip) > 0:
        flash("Demasiados intentos fallidos. Vuelve a intentarlo más tarde.", "error")
    elif claveHash and enlaces.claveCorrecta(claveHash, request.form.get("clave", "")):
        # Solo los últimos: la sesión viaja en una cookie de tamaño limitado.
        session["enlaces_abiertos"] = [*session.get("enlaces_abiertos", []), f"{tipo}{linkId}"][-20:]
    else:
        registrar_intento_fallido(ip, "")
        flash("La contraseña del enlace no es correcta.", "error")
    return redirect(destino)


def _paginaDeEnlace(plantilla: str, **datos) -> Response:
    respuesta = app.make_response(render_template(plantilla, **datos))
    respuesta.headers["X-Robots-Tag"] = "noindex, nofollow"
    return respuesta


@app.route("/s/<token>/clave", methods=["POST"])
def enlaceClave(token: str) -> Response:
    fila = _fila_de_enlace(token)
    return _comprobarClave("s", fila["link_id"], fila["link_password_hash"],
                           url_for("enlacePublico", token=token))


# ── Enlaces de carpeta ────────────────────────────────────────────────────────

def _carpetaParaEnlaces(folderId: int) -> sqlite3.Row:
    if not enlaces_qr_activos():
        abort(404)
    return carpetaGestionable(folderId)


@app.route("/folder/<int:folder_id>/enlaces", methods=["GET", "POST"])
@login_required
def enlacesDeCarpeta(folder_id: int) -> str | Response:
    """Enlaces de una carpeta: para descargarla o para que otros suban a ella.

    El POST pinta la página sin redirigir por lo mismo que compartirFichero.
    """
    carpeta = _carpetaParaEnlaces(folder_id)
    repositorio = enlaces.RepositorioEnlacesCarpeta(get_db())
    nuevo = None
    if request.method == "POST":
        try:
            creado = repositorio.crear(
                folder_id, request.form.get("tipo", ""), current_user.id,
                request.form.get("caducidad", ""), ahora(),
                enlaces.leerOpciones(request.form.get("clave", ""), request.form.get("maximo", "")))
        except enlaces.CaducidadNoValida:
            flash("Elige una de las caducidades de la lista.", "error")
            return redirect(url_for("enlacesDeCarpeta", folder_id=folder_id))
        except enlaces.OpcionNoValida as error:
            flash(str(error), "error")
            return redirect(url_for("enlacesDeCarpeta", folder_id=folder_id))
        log.info("Enlace %s de la carpeta %s creado por %s; caduca %s",
                 creado.id, folder_id, current_user.username, creado.expiraEn.isoformat())
        nuevo = _enlaceConQr(url_for("enlaceCarpeta", token=creado.token), creado)
    return render_template(
        "enlaces_carpeta.html", carpeta=carpeta, nuevo=nuevo,
        vigentes=repositorio.vigentesDeCarpeta(folder_id, ahora()),
        caducidades=enlaces.ETIQUETAS_CADUCIDAD, caducidad_por_defecto="24h",
        clave_minima=enlaces.LONGITUD_MINIMA_CLAVE, usos_maximos=enlaces.USOS_MAXIMOS)


@app.route("/folder/<int:folder_id>/enlaces/<int:link_id>/revocar", methods=["POST"])
@login_required
def revocarEnlaceCarpeta(folder_id: int, link_id: int) -> Response:
    _carpetaParaEnlaces(folder_id)
    if enlaces.RepositorioEnlacesCarpeta(get_db()).revocar(link_id, folder_id):
        log.info("Enlace %s de la carpeta %s revocado por %s", link_id, folder_id, current_user.username)
        flash("Enlace revocado: ya no se puede usar.", "success")
    else:
        flash("Ese enlace ya no existía o había caducado.", "error")
    return redirect(url_for("enlacesDeCarpeta", folder_id=folder_id))


def _enlaceDeCarpeta(token: str, tipo: str | None = None, abierto: bool = True) -> sqlite3.Row:
    """Enlace de carpeta vigente; cualquier otra cosa da el mismo 404.

    Args:
        tipo: Exige que sea de descarga o de subida.
        abierto: Exige que ya se haya escrito su contraseña, si lleva.
    """
    enlace = enlaces.RepositorioEnlacesCarpeta(get_db()).vigentePorToken(
        token, ahora()) if enlaces_qr_activos() else None
    if enlace is None or (tipo and enlace["kind"] != tipo) or (
            abierto and not _enlaceAbierto("c", enlace["id"], enlace["password_hash"])):
        abort(404)
    return enlace


@app.route("/c/<token>")
def enlaceCarpeta(token: str) -> Response:
    """Página pública de un enlace de carpeta: su contenido, o un formulario para subir."""
    enlace = _enlaceDeCarpeta(token, abierto=False)
    if not _enlaceAbierto("c", enlace["id"], enlace["password_hash"]):
        return _paginaDeEnlace("enlace_clave.html", destino=url_for("enlaceCarpetaClave", token=token))
    archivos = [] if enlace["kind"] == enlaces.TIPO_SUBIDA else (
        enlaces.RepositorioEnlacesCarpeta(get_db()).archivosDe(enlace))
    return _paginaDeEnlace("enlace_carpeta.html", enlace=enlace, archivos=archivos, token=token)


@app.route("/c/<token>/clave", methods=["POST"])
def enlaceCarpetaClave(token: str) -> Response:
    enlace = _enlaceDeCarpeta(token, abierto=False)
    return _comprobarClave("c", enlace["id"], enlace["password_hash"],
                           url_for("enlaceCarpeta", token=token))


@app.route("/c/<token>/zip")
def enlaceCarpetaZip(token: str) -> Response:
    """Todo lo que enseña el enlace, en un ZIP. Cuenta como un uso."""
    enlace = _enlaceDeCarpeta(token, enlaces.TIPO_DESCARGA)
    repositorio = enlaces.RepositorioEnlacesCarpeta(get_db())
    filas = repositorio.archivosDe(enlace)
    response = respuestaZip(filas, enlace["folder_name"])
    if response is None:
        abort(404)
    if request.method == "GET":
        if not repositorio.gastar(enlace["id"]):
            abort(404)
        apuntarArchivos(accesos.ACCION_DESCARGA_ENLACE,
                        [(f["original_name"], f["size_bytes"]) for f in filas])
    return response


@app.route("/c/<token>/archivo/<int:file_id>")
def enlaceCarpetaArchivo(token: str, file_id: int) -> Response:
    """Un archivo suelto del enlace. Con un máximo de usos solo se ofrece el ZIP."""
    enlace = _enlaceDeCarpeta(token, enlaces.TIPO_DESCARGA)
    repositorio = enlaces.RepositorioEnlacesCarpeta(get_db())
    fila = next((f for f in repositorio.archivosDe(enlace) if f["id"] == file_id), None)
    if fila is None or enlace["max_uses"] is not None:
        abort(404)
    response = _enviar_fichero(fila, as_attachment=True)
    if entregaElPrincipio(response):
        repositorio.gastar(enlace["id"])
    apuntarDescarga(response, fila, accesos.ACCION_DESCARGA_ENLACE)
    return response


@app.route("/c/<token>/subir", methods=["POST"])
def enlaceCarpetaSubir(token: str) -> Response:
    """Recibe archivos de alguien sin cuenta y lleva a la página con el resultado.

    A app.js se le contesta con la dirección en vez de redirigir: XMLHttpRequest
    seguiría la redirección por su cuenta y se quedaría él con el aviso.
    """
    destino = _recibirPorEnlace(token)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify(url=destino)
    return redirect(destino)


def _recibirPorEnlace(token: str) -> str:
    """Guarda lo enviado, privado y del dueño de la carpeta, y deja el aviso.

    Returns:
        Página a la que ir después.
    """
    enlace = _enlaceDeCarpeta(token, enlaces.TIPO_SUBIDA)
    destino = url_for("enlaceCarpeta", token=token)
    recibidos = [(f, secure_filename(f.filename)) for f in request.files.getlist("files") if f.filename]
    recibidos = [(f, nombre) for f, nombre in recibidos if nombre]
    if not recibidos:
        flash("Debes seleccionar al menos un archivo.", "error")
        return destino
    repositorio = enlaces.RepositorioEnlacesCarpeta(get_db())
    # Se cuentan antes de guardarlos: dos envíos a la vez no pueden pasarse.
    if not repositorio.gastar(enlace["id"], len(recibidos)):
        flash(f"El enlace solo admite {enlace['max_uses'] - enlace['uses']} archivo(s) más.", "error")
        return destino
    subidos: list[tuple[str, int]] = []
    fallo = None
    for archivo, nombre in recibidos:
        guardado = nombreEnDisco(nombre)
        guardar_subida(archivo, os.path.join(UPLOAD_DIR, guardado))
        try:
            subidos.append((nombre, darDeAlta(
                nombre, guardado, enlace["owner_id"], "private", [], enlace["folder_id"])))
            get_db().commit()
        except gestion.ErrorGestion as error:
            # El motivo exacto (cuota, disco) es del dueño, no de quien visita.
            log.warning("Subida por el enlace %s rechazada: %s", enlace["id"], error.mensaje)
            fallo = f"«{nombre}» no se ha podido guardar. Avisa a quien te pasó el enlace."
            break
    if len(subidos) < len(recibidos):
        repositorio.gastar(enlace["id"], len(subidos) - len(recibidos))
    apuntarArchivos(accesos.ACCION_SUBIDA_ENLACE, subidos)
    if subidos:
        flash(f"{len(subidos)} archivo(s) enviado(s). ¡Gracias!", "success")
    if fallo:
        flash(fallo, "error")
    # Si era el último uso, la página del enlace ya no existe.
    if repositorio.vigentePorToken(token, ahora()) is None:
        return url_for("index")
    return destino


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
        return volverAlListado(row["folder_id"])

    # Se escribe en un temporal del MISMO directorio y solo al final se sustituye
    # el original con os.replace, que es atómico. Antes se reescribía el fichero
    # en el sitio: si Pillow o pypdf fallaban a media escritura —un JPEG con el
    # final truncado, un PDF cifrado—, el archivo del usuario quedaba destruido
    # y el mensaje de error llegaba cuando ya no había nada que salvar.
    # Mismo directorio porque os.replace solo es atómico dentro de un sistema de
    # ficheros, y /tmp puede estar en otro.
    tmp_fd, tmp_path = tempfile.mkstemp(dir=UPLOAD_DIR, prefix=PREFIJO_LIMPIEZA)
    os.close(tmp_fd)
    # Si el archivo está cifrado, Pillow y pypdf trabajan sobre una copia en
    # claro que se borra al terminar, y el resultado se vuelve a cifrar antes
    # de sustituir al original.
    copias = ExitStack()
    try:
        origen = copias.enter_context(copia_en_claro(row))
        if ext in IMAGE_EXTENSIONS:
            with Image.open(origen) as image:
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
            reader = PdfReader(origen)
            writer = PdfWriter()
            for page in reader.pages:
                writer.add_page(page)
            writer.add_metadata({})
            with open(tmp_path, "wb") as f:
                writer.write(f)
        new_size = os.path.getsize(tmp_path)
        if row["encrypted"]:
            cifrado.cifrarEnSitio(tmp_path, CLAVE_MAESTRA)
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
        return volverAlListado(row["folder_id"])
    finally:
        copias.close()

    db.execute("UPDATE files SET size_bytes = ? WHERE id = ?", (new_size, file_id))
    db.commit()
    flash("Metadatos eliminados correctamente.", "success")
    return volverAlListado(row["folder_id"])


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
    try:
        with copia_en_claro(row) as ruta:
            resultado = metadatos.leerMetadatos(ruta, ejecutable=EXIFTOOL_PATH)
    except cifrado.ErrorCifrado as exc:
        log.error("Metadatos de %s: %s", row["stored_name"], exc.mensaje)
        return jsonify(error=exc.mensaje), 422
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
    # Autor o administración, como el resto de acciones sobre un archivo.
    row = ficheroGestionable(file_id)
    enPapelera = eliminarFicheros([row])
    log.info("Archivo %s eliminado por %s", file_id, current_user.username)
    flash("Archivo eliminado. Puedes recuperarlo en la papelera." if enPapelera
          else "Archivo eliminado.", "success")
    return volverAlListado(row["folder_id"])


# ── Papelera ──────────────────────────────────────────────────────────────────

def eliminarFicheros(filas: list[sqlite3.Row]) -> bool:
    """Elimina archivos: a la papelera, o del disco si está desactivada. Confirma.

    Returns:
        True si se pueden recuperar.
    """
    db = get_db()
    if dias_papelera() > 0:
        repositorio = papelera.RepositorioPapelera(db)
        cuando = ahora()
        for fila in filas:
            repositorio.tirar(fila["id"], current_user.username, cuando)
        db.commit()
        return True
    db.executemany("DELETE FROM files WHERE id = ?", [(fila["id"],) for fila in filas])
    db.commit()
    # Del disco solo después del commit: si la base de datos fallara, los
    # archivos seguirían enteros y con su fila.
    for fila in filas:
        borrar_de_disco(fila["stored_name"])
    return False


def _filaDePapelera(fileId: int) -> sqlite3.Row:
    """Archivo de la papelera, si quien pide es su autor o la administración.

    Raises:
        NotFound: Si no existe o es de otro.
    """
    fila = papelera.RepositorioPapelera(get_db()).obtener(fileId)
    if fila is None or not _can_manage_file(fila):
        abort(404)
    return fila


@app.route("/papelera")
@login_required
def verPapelera() -> str:
    """Lo eliminado por recuperar: lo propio, o lo de todos si se es administración."""
    dias = dias_papelera()
    filas = papelera.RepositorioPapelera(get_db()).listar(
        None if current_user.is_admin else current_user.id)
    return render_template("papelera.html", files=[
        {**dict(f), "caduca": (datetime.fromisoformat(f["deleted_at"]) + timedelta(days=dias)).isoformat()}
        for f in filas])


@app.route("/papelera/<int:file_id>/restaurar", methods=["POST"])
@login_required
def restaurarFichero(file_id: int) -> Response:
    fila = _filaDePapelera(file_id)
    if not os.path.exists(os.path.join(UPLOAD_DIR, fila["stored_name"])):
        flash("No se puede restaurar: el archivo ya no está en el disco.", "error")
        return redirect(url_for("verPapelera"))
    db = get_db()
    restaurado = papelera.RepositorioPapelera(db).restaurar(file_id, current_user.id)
    db.commit()
    if restaurado:
        log.info("Archivo %s restaurado por %s", file_id, current_user.username)
        flash(f"«{fila['original_name']}» restaurado con sus permisos.", "success")
    else:
        flash("Ese archivo ya no estaba en la papelera.", "error")
    return redirect(url_for("verPapelera"))


@app.route("/papelera/<int:file_id>/borrar", methods=["POST"])
@login_required
def borrarDePapelera(file_id: int) -> Response:
    _filaDePapelera(file_id)
    _borrarDefinitivo([file_id])
    flash("Archivo borrado definitivamente.", "success")
    return redirect(url_for("verPapelera"))


@app.route("/papelera/vaciar", methods=["POST"])
@login_required
def vaciarPapelera() -> Response:
    """Borra del todo lo que la página enseña a quien lo pide."""
    filas = papelera.RepositorioPapelera(get_db()).listar(
        None if current_user.is_admin else current_user.id)
    _borrarDefinitivo([f["id"] for f in filas])
    flash(f"{len(filas)} archivo(s) borrado(s) definitivamente.", "success")
    return redirect(url_for("verPapelera"))


def _borrarDefinitivo(fileIds: list[int]) -> None:
    db = get_db()
    repositorio = papelera.RepositorioPapelera(db)
    nombres = [repositorio.borrar(fileId) for fileId in fileIds]
    db.commit()
    for nombre in nombres:
        if nombre:
            borrar_de_disco(nombre)
    log.info("Archivos %s borrados de la papelera por %s", fileIds, current_user.username)


# ── Descargar varios en un ZIP ────────────────────────────────────────────────

def abrirEnClaro(row: sqlite3.Row):
    """Contenido en claro de un archivo, descifrándolo según se lee si hace falta."""
    ruta = os.path.join(UPLOAD_DIR, row["stored_name"])
    return cifrado.LectorDescifrado(ruta, CLAVE_MAESTRA) if row["encrypted"] else open(ruta, "rb")


def respuestaZip(filas: list[sqlite3.Row], nombre: str) -> Response | None:
    """ZIP con esos archivos, generado según se descarga.

    Returns:
        La respuesta, o None si ninguno está en el disco.
    """
    presentes = [f for f in filas if os.path.exists(os.path.join(UPLOAD_DIR, f["stored_name"]))]
    if not presentes:
        return None
    nombres = empaquetado.nombresUnicos(f["original_name"] for f in presentes)
    entradas = [
        empaquetado.Entrada(
            nombre=dentro, tamano=fila["size_bytes"],
            fecha=datetime.fromisoformat(fila["modified_at"] or fila["uploaded_at"]),
            abrir=lambda fila=fila: abrirEnClaro(fila))
        for dentro, fila in zip(nombres, presentes)
    ]

    def generar() -> Iterator[bytes]:
        try:
            yield from empaquetado.generarZip(entradas)
        except (OSError, cifrado.ErrorCifrado) as exc:
            # La respuesta ya ha empezado: solo queda cortarla. El navegador la
            # da por fallida en vez de dejar un ZIP incompleto que parezca bueno.
            log.error("ZIP «%s» interrumpido: %s", nombre, exc)
            raise

    response = Response(generar(), mimetype="application/zip")
    response.headers.set("Content-Disposition", "attachment",
                         filename=f"{secure_filename(nombre) or 'archivos'}.zip")
    return response


@app.route("/folder/<int:folder_id>/zip")
def descargarCarpeta(folder_id: int) -> Response:
    """La carpeta en un ZIP, con los archivos a los que tiene acceso quien pide."""
    filas = [f for f in visible_files_for_current_user() if f["folder_id"] == folder_id]
    carpeta = carpetas.RepositorioCarpetas(get_db()).obtener(folder_id)
    response = respuestaZip(filas, carpeta["name"]) if carpeta and filas else None
    if response is None:
        abort(404)
    if request.method == "GET":
        apuntarArchivos(accesos.ACCION_DESCARGA, [(f["original_name"], f["size_bytes"]) for f in filas])
    return response


@app.route("/zip", methods=["POST"])
def descargarSeleccion() -> Response:
    """Los archivos marcados en la lista, en un ZIP. También sin sesión, si son públicos."""
    origen = request.form.get("origen", type=int)
    try:
        ids = gestion.idsDeFormulario(request.form.getlist("file_ids"))
    except gestion.ErrorGestion as error:
        flash(error.mensaje, "error")
        return volverAlListado(origen)
    filas = get_db().execute(
        f"SELECT * FROM files WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
    filas = [f for f in filas if can_access_file(f)]
    response = respuestaZip(filas, f"archivos-{ahora():%Y%m%d-%H%M}")
    if response is None:
        flash("Ninguno de los archivos seleccionados está disponible.", "error")
        return volverAlListado(origen)
    apuntarArchivos(accesos.ACCION_DESCARGA, [(f["original_name"], f["size_bytes"]) for f in filas])
    return response


# ── Subidas por trozos ────────────────────────────────────────────────────────
# Las usa app.js; sin JavaScript queda el formulario de /upload. El protocolo y
# por qué reintentar es seguro están en subidas.py.
RUTA_SUBIDAS = "/api/subidas"


@app.errorhandler(subidas.ErrorSubida)
def subidaRechazada(error: subidas.ErrorSubida) -> tuple[Response, int]:
    return jsonify(error=error.mensaje), error.codigo


def _subidaPropia(subidaId: str) -> sqlite3.Row:
    fila = subidas.RepositorioSubidas(get_db()).obtener(subidaId, current_user.id)
    if fila is None:
        raise subidas.ErrorSubida("La subida ya no existe. Vuelve a empezarla.", 404)
    return fila


@app.route(RUTA_SUBIDAS, methods=["POST"])
@login_required
def abrirSubida() -> Response:
    """Empieza una subida, o recupera la que quedó a medias de ese archivo."""
    datos = request.get_json(silent=True)
    datos = datos if isinstance(datos, dict) else {}
    nombre = secure_filename(str(datos.get("nombre", "")))
    tamano = datos.get("tamano")
    if not nombre or type(tamano) is not int or tamano < 0:
        raise subidas.ErrorSubida("El nombre o el tamaño del archivo no son válidos.")
    limite = request.max_content_length
    if limite is not None and tamano > limite:
        raise subidas.ErrorSubida(
            f"«{nombre}» supera el límite de subida ({limite_subida_mb()} MB).", 413)
    try:
        folderId = carpetaDeFormulario(str(datos.get("carpeta") or ""))
    except carpetas.ErrorCarpeta as error:
        raise subidas.ErrorSubida(error.mensaje) from error
    eleccion = datos.get("visibilidad")
    pedidos = datos.get("compartidos")
    compartidos = [
        int(uid) for uid in pedidos if str(uid).isascii() and str(uid).isdigit() and len(str(uid)) <= 18
    ] if eleccion == "private_select" and isinstance(pedidos, list) else []

    db = get_db()
    repositorio = subidas.RepositorioSubidas(db)
    subidaId = repositorio.abrir(
        current_user.id, nombre, tamano, str(datos.get("huella", ""))[:subidas.LONGITUD_MAXIMA_HUELLA],
        "public" if eleccion == "public" else "private", compartidos, folderId, ahora())
    ruta = subidas.rutaParcial(UPLOAD_DIR, subidaId)
    recibido = subidas.recibido(ruta)
    # Antes de recibir nada: descubrir al final que 20 GB no caben sale caro.
    # Se vuelve a comprobar al cerrar.
    libre = espacio_libre_mb()
    if libre is not None and libre - (tamano - recibido) / gestion.MB <= disco_reservado_mb():
        db.rollback()
        raise subidas.ErrorSubida(f"«{nombre}» no cabe en el disco del servidor.", 507)
    cuota = cuota_usuario_mb()
    ocupado = bytesDeUsuario(current_user.id) + repositorio.bytesPendientes(current_user.id, subidaId)
    if cuota > 0 and ocupado + tamano > cuota * gestion.MB:
        db.rollback()
        raise subidas.ErrorSubida(
            f"«{nombre}» supera tu cuota de {cuota} MB. Elimina archivos y vacía la papelera.", 413)
    db.commit()
    # "ab" lo crea si falta y no toca lo ya recibido.
    with open(ruta, "ab"):
        pass
    return jsonify(id=subidaId, recibido=recibido,
                   trozo=min(subidas.BYTES_TROZO, limite or subidas.BYTES_TROZO))


@app.route(f"{RUTA_SUBIDAS}/<subida_id>", methods=["GET"])
@login_required
def consultarSubida(subida_id: str) -> Response:
    """Por dónde va una subida: es lo que se pregunta tras un corte."""
    fila = _subidaPropia(subida_id)
    return jsonify(estado=fila["status"],
                   recibido=subidas.recibido(subidas.rutaParcial(UPLOAD_DIR, fila["id"])))


@app.route(f"{RUTA_SUBIDAS}/<subida_id>", methods=["PATCH"])
@login_required
def recibirTrozo(subida_id: str) -> Response:
    """Recibe un trozo, en crudo, a partir del byte `desde`."""
    fila = _subidaPropia(subida_id)
    if fila["status"] != subidas.ABIERTA:
        raise subidas.ErrorSubida("Esa subida ya está cerrada.", 409)
    libre = espacio_libre_mb()
    if libre is not None and libre <= disco_reservado_mb():
        raise subidas.ErrorSubida("El servidor se ha quedado sin espacio.", 507)
    recibido = subidas.escribirTrozo(
        subidas.rutaParcial(UPLOAD_DIR, fila["id"]), request.stream,
        request.args.get("desde", -1, type=int), request.content_length or 0, fila["size_bytes"])
    db = get_db()
    subidas.RepositorioSubidas(db).tocar(fila["id"], ahora())
    db.commit()
    return jsonify(recibido=recibido)


@app.route(f"{RUTA_SUBIDAS}/<subida_id>/terminar", methods=["POST"])
@login_required
def terminarSubida(subida_id: str) -> Response:
    """Cierra una subida completa: la cifra si es privada y la pone en la lista.

    Repetirla es seguro: si la respuesta se perdió por el camino, la segunda vez
    contesta que ya está hecha en vez de duplicar el archivo.
    """
    db = get_db()
    repositorio = subidas.RepositorioSubidas(db)
    fila = _subidaPropia(subida_id)
    if fila["status"] != subidas.HECHA:
        ruta = subidas.rutaParcial(UPLOAD_DIR, fila["id"])
        if fila["status"] == subidas.ABIERTA and subidas.recibido(ruta) != fila["size_bytes"]:
            raise subidas.ErrorSubida("Al archivo le falta una parte.", 409)
        if not repositorio.pasarA(fila["id"], subidas.ABIERTA, subidas.CERRANDO):
            db.rollback()
            return jsonify(estado=subidas.CERRANDO), 202
        db.commit()
        guardado = nombreEnDisco(fila["name"])
        try:
            os.replace(ruta, os.path.join(UPLOAD_DIR, guardado))
            os.chmod(os.path.join(UPLOAD_DIR, guardado), 0o644)
            tamano = darDeAlta(fila["name"], guardado, current_user.id, fila["visibility"],
                               json.loads(fila["shared_users"]), fila["folder_id"])
        except (gestion.ErrorGestion, OSError) as exc:
            db.rollback()
            repositorio.borrar(fila["id"])
            db.commit()
            if isinstance(exc, gestion.ErrorGestion):
                raise subidas.ErrorSubida(exc.mensaje, 413) from exc
            log.error("No se pudo cerrar la subida %s: %s", fila["id"], exc)
            raise subidas.ErrorSubida("El servidor no pudo guardar el archivo.", 500) from exc
        repositorio.pasarA(fila["id"], subidas.CERRANDO, subidas.HECHA)
        db.commit()
        apuntarArchivos(accesos.ACCION_SUBIDA, [(fila["name"], tamano)])
    # El último de la tanda deja preparado el aviso de la página siguiente.
    total = request.args.get("total", 0, type=int)
    if total > 0:
        flash(f"{total} archivo(s) subido(s) correctamente.", "success")
    return jsonify(estado=subidas.HECHA, url=urlDeCarpeta(fila["folder_id"]))


# ── Gestión de archivos: renombrar, editar, reemplazar y lotes ────────────────
# Todo lo puede hacer el autor del archivo o la administración, con el mismo
# criterio que los permisos y la limpieza de metadatos (_can_manage_file).
# size_bytes es siempre el tamaño en claro, como en la subida: es el que ve el
# usuario y el que cuenta para su cuota.

def ficheroGestionable(fileId: int) -> sqlite3.Row:
    """Fila del archivo si quien pide puede gestionarlo.

    Args:
        fileId: Id del archivo.

    Returns:
        La fila de `files`.

    Raises:
        NotFound: 404 si no existe.
        Forbidden: 403 si no es del usuario y no es administración.
    """
    row = get_db().execute("SELECT * FROM files WHERE id = ?", (fileId,)).fetchone()
    if not row:
        abort(404)
    if not _can_manage_file(row):
        abort(403)
    return row


def bytesDeUsuario(userId: int) -> int:
    """Bytes (en claro) que ocupan los archivos de un usuario.

    Con los de la papelera: siguen en el disco, y no contarlos dejaría saltarse
    la cuota eliminando y volviendo a subir.
    """
    return get_db().execute(
        "SELECT (SELECT COALESCE(SUM(size_bytes), 0) FROM files WHERE uploader_id = :id) + "
        "(SELECT COALESCE(SUM(size_bytes), 0) FROM trash WHERE uploader_id = :id) AS total",
        {"id": userId},
    ).fetchone()["total"]


def comprobarEspacioDe(row: sqlite3.Row, nuevoBytes: int, libreFinalMb: float | None) -> None:
    """Aplica la cuota del AUTOR y la reserva de disco a un cambio de tamaño.

    La cuota es la del autor y no la de quien edita: si la administración
    amplía un archivo ajeno, ese espacio lo sigue ocupando el autor.

    Raises:
        gestion.ErrorGestion: Si el cambio no cabe.
    """
    cuota = cuota_usuario_mb()
    gestion.comprobarEspacio(
        anteriorBytes=row["size_bytes"],
        nuevoBytes=nuevoBytes,
        usadoBytes=bytesDeUsuario(row["uploader_id"]) if cuota > 0 else 0,
        cuotaMb=cuota,
        libreFinalMb=libreFinalMb,
        reservaMb=disco_reservado_mb(),
    )


def maxBytesEditables() -> int:
    """Tope en bytes del editor de texto."""
    return EDIT_MAX_KB * 1024


def leerTextoDe(row: sqlite3.Row) -> tuple[str, bytes]:
    """Contenido en claro de un archivo para el editor, descifrándolo si hace falta.

    Se descifra en memoria con el lector por bloques y no con copia_en_claro:
    así el texto privado nunca toca el disco sin cifrar.

    Raises:
        gestion.ErrorGestion: Si falta, está dañado o no es texto editable.
    """
    ruta = os.path.join(UPLOAD_DIR, row["stored_name"])
    try:
        abrir = (cifrado.LectorDescifrado(ruta, CLAVE_MAESTRA) if row["encrypted"]
                 else open(ruta, "rb"))
        with abrir as flujo:
            return gestion.leerTexto(flujo, maxBytesEditables())
    except FileNotFoundError as exc:
        raise gestion.ErrorGestion("El archivo no está en el disco del servidor.") from exc
    except cifrado.ErrorCifrado as exc:
        log.error("No se puede descifrar %s para editarlo: %s", row["stored_name"], exc.mensaje)
        raise gestion.ErrorGestion(exc.mensaje) from exc


def cifradorSiHaceFalta(row: sqlite3.Row):
    """Paso que cifra un temporal antes de sustituir al original, si el
    archivo está cifrado; None si va en claro."""
    if not row["encrypted"]:
        return None
    return lambda ruta: cifrado.cifrarEnSitio(ruta, CLAVE_MAESTRA)


def marcarModificado(fileId: int, sizeBytes: int) -> None:
    """Registra el nuevo tamaño y la fecha de modificación, y confirma."""
    db = get_db()
    db.execute(
        "UPDATE files SET size_bytes = ?, modified_at = ? WHERE id = ?",
        (sizeBytes, ahora().isoformat(), fileId),
    )
    db.commit()


@app.route("/edit/<int:file_id>", methods=["GET"])
@login_required
def editarFichero(file_id: int):
    """Página de edición: renombrar, editor de texto y reemplazar contenido."""
    row = ficheroGestionable(file_id)
    contenido = None
    motivo = gestion.motivoNoEditable(
        row["original_name"], row["mime_type"], row["size_bytes"], maxBytesEditables()
    )
    if motivo is None:
        try:
            contenido, _ = leerTextoDe(row)
        except gestion.ErrorGestion as error:
            motivo = error.mensaje
    return render_template(
        "editar.html",
        file=row,
        contenido=contenido,
        motivo_no_editable=motivo,
        edit_max_kb=EDIT_MAX_KB,
        extension=gestion.extension(row["original_name"]),
        carpetas_destino=carpetasGestionables(),
    )


@app.route("/rename/<int:file_id>", methods=["POST"])
@login_required
def renombrarFichero(file_id: int):
    """Cambia el nombre visible y, con él, el tipo MIME.

    El nombre en disco no cambia: es un identificador interno y renombrarlo
    abriría una ventana en la que una descarga en curso no lo encontraría.
    """
    row = ficheroGestionable(file_id)
    destino = url_for("editarFichero", file_id=file_id)
    propuesto = request.form.get("nombre", "").strip()
    try:
        nuevoNombre = gestion.nombreValido(propuesto)
    except gestion.ErrorGestion as error:
        flash(error.mensaje, "error")
        return redirect(destino)
    if nuevoNombre == row["original_name"]:
        flash("El nombre no ha cambiado.", "success")
        return redirect(destino)

    db = get_db()
    db.execute(
        "UPDATE files SET original_name = ?, mime_type = ? WHERE id = ?",
        (nuevoNombre, gestion.mimeDeNombre(nuevoNombre), file_id),
    )
    db.commit()
    log.info("Archivo %s renombrado por %s: %r -> %r", file_id,
             current_user.username, row["original_name"], nuevoNombre)
    if nuevoNombre != propuesto:
        flash(f"Nombre cambiado a «{nuevoNombre}» (se han sustituido caracteres no permitidos).", "success")
    else:
        flash("Nombre cambiado correctamente.", "success")
    return redirect(destino)


@app.route("/edit/<int:file_id>", methods=["POST"])
@login_required
def guardarTexto(file_id: int):
    """Guarda el contenido del editor de texto, cifrado si el archivo lo está."""
    row = ficheroGestionable(file_id)
    destino = url_for("editarFichero", file_id=file_id)
    try:
        motivo = gestion.motivoNoEditable(
            row["original_name"], row["mime_type"], row["size_bytes"], maxBytesEditables()
        )
        if motivo:
            raise gestion.ErrorGestion(motivo)
        # Se relee el original: hace falta para conservar sus saltos de línea,
        # y de paso confirma que sigue siendo texto editable.
        _, original = leerTextoDe(row)
        datos = gestion.textoParaGuardar(request.form.get("contenido", ""), original)
        if datos == original:
            flash("No había cambios que guardar.", "success")
            return redirect(destino)
        if len(datos) > maxBytesEditables():
            raise gestion.ErrorGestion(f"El texto supera el máximo editable ({EDIT_MAX_KB} KB).")
        libre = espacio_libre_mb()
        delta = len(datos) - row["size_bytes"]
        comprobarEspacioDe(row, len(datos), None if libre is None else libre - delta / gestion.MB)
    except gestion.ErrorGestion as error:
        flash(error.mensaje, "error")
        return redirect(destino)

    try:
        # PREFIJO_LIMPIEZA y no el de subida: el temporal tiene el texto en
        # claro hasta que se cifra, y ese prefijo es uno de los que recoge el
        # barrido de arranque si el proceso muere a mitad.
        nuevoTamano = gestion.escribirAtomico(
            UPLOAD_DIR, row["stored_name"], datos, PREFIJO_LIMPIEZA, cifradorSiHaceFalta(row)
        )
    except (OSError, cifrado.ErrorCifrado) as exc:
        log.error("No se pudo guardar el archivo %s: %s", file_id, exc)
        flash("No se pudo guardar el archivo. El original no se ha modificado.", "error")
        return redirect(destino)
    marcarModificado(file_id, nuevoTamano)
    log.info("Archivo %s editado por %s (%s bytes)", file_id, current_user.username, nuevoTamano)
    flash("Cambios guardados.", "success")
    return redirect(destino)


@app.route("/replace/<int:file_id>", methods=["POST"])
@login_required
def reemplazarFichero(file_id: int):
    """Sustituye el contenido por un archivo subido, conservando id, nombre,
    permisos, cifrado y enlaces.

    Se exige la misma extensión: el nombre (y con él el tipo MIME que decide la
    vista previa) se conserva, y un PNG guardado como «informe.pdf» rompería
    la vista previa y confundiría a quien lo descargue.
    """
    row = ficheroGestionable(file_id)
    destino = url_for("editarFichero", file_id=file_id)
    archivo = request.files.get("file")
    if not archivo or not archivo.filename:
        flash("Debes seleccionar un archivo.", "error")
        return redirect(destino)
    esperada = gestion.extension(row["original_name"])
    if gestion.extension(secure_filename(archivo.filename)) != esperada:
        flash("El archivo nuevo debe tener la misma extensión que el actual: "
              f"{esperada or '(sin extensión)'}", "error")
        return redirect(destino)

    rutaTemporal = os.path.join(UPLOAD_DIR, f"{PREFIJO_TEMPORAL}{uuid.uuid4().hex}")
    try:
        guardar_subida(archivo, rutaTemporal)
        nuevoTamano = os.path.getsize(rutaTemporal)
        # El temporal ya ocupa su sitio en el disco medido; al sustituir al
        # original se libera lo que ocupaba este.
        libre = espacio_libre_mb()
        comprobarEspacioDe(
            row, nuevoTamano,
            None if libre is None else libre + row["size_bytes"] / gestion.MB,
        )
        # Se cifra ANTES de ocupar el nombre definitivo: un archivo privado
        # no puede quedar en claro ni un instante con su nombre real.
        if row["encrypted"]:
            cifrado.cifrarEnSitio(rutaTemporal, CLAVE_MAESTRA)
        os.replace(rutaTemporal, os.path.join(UPLOAD_DIR, row["stored_name"]))
    except gestion.ErrorGestion as error:
        _borrarTemporal(rutaTemporal)
        flash(error.mensaje, "error")
        return redirect(destino)
    except (OSError, cifrado.ErrorCifrado) as exc:
        _borrarTemporal(rutaTemporal)
        log.error("No se pudo reemplazar el archivo %s: %s", file_id, exc)
        flash("No se pudo reemplazar el archivo. El original no se ha modificado.", "error")
        return redirect(destino)
    marcarModificado(file_id, nuevoTamano)
    apuntarArchivos(accesos.ACCION_REEMPLAZO, [(row["original_name"], nuevoTamano)])
    log.info("Archivo %s reemplazado por %s (%s bytes)", file_id, current_user.username, nuevoTamano)
    flash("Contenido reemplazado correctamente.", "success")
    return redirect(destino)


def _borrarTemporal(ruta: str) -> None:
    try:
        os.remove(ruta)
    except FileNotFoundError:
        pass
    except OSError as exc:
        # El barrido de arranque lo recogerá: lleva un prefijo de temporal.
        log.warning("No se pudo borrar el temporal %s: %s", ruta, exc)


def _cambiarVisibilidadEnLote(db, filas: list[sqlite3.Row], visibility: str) -> tuple[int, int]:
    """Cambia la visibilidad archivo a archivo: disco primero, fila después.

    Mismo orden que la pantalla de permisos: si cifrar o descifrar falla, ese
    archivo se queda como estaba y se cuenta como fallido, sin parar el resto.
    Los usuarios con acceso individual no se tocan.

    Returns:
        Cambiados y fallidos.
    """
    encrypted = debe_cifrarse(visibility)
    repositorio = enlaces.RepositorioEnlaces(db)
    cambiados = fallidos = 0
    for fila in filas:
        try:
            poner_cifrado_en_disco(fila["stored_name"], encrypted)
        except (cifrado.ErrorCifrado, OSError) as exc:
            log.error("Lote: no se pudo cambiar la visibilidad de %s: %s", fila["stored_name"], exc)
            fallidos += 1
            continue
        db.execute(
            "UPDATE files SET visibility = ?, encrypted = ? WHERE id = ?",
            (visibility, int(encrypted), fila["id"]),
        )
        # Los compartidos no cambian, así que solo se restringe el acceso al
        # pasar de público a privado; entonces caen sus enlaces QR.
        if enlaces.seRestringeAcceso(fila["visibility"], (), visibility, ()):
            repositorio.revocarDeFichero(fila["id"])
            enlaces.RepositorioEnlacesCarpeta(db).revocarDescargas(fila["folder_id"])
        # Confirmado archivo a archivo: el disco ya cambió, y una caída a
        # mitad del lote no debe dejar las filas anteriores sin reflejarlo.
        db.commit()
        cambiados += 1
    return cambiados, fallidos


@app.route("/bulk", methods=["POST"])
@login_required
def accionLote():
    """Borra, mueve o cambia la visibilidad de varios archivos a la vez.

    Los archivos que el usuario no puede gestionar (o que ya no existen) se
    saltan y se cuentan, en vez de rechazar el lote entero: la selección se
    hace sobre una lista que pudo cambiar desde que se pintó.
    """
    # Carpeta desde la que se envió el formulario, para volver a ella.
    origen = request.form.get("origen", type=int)
    folderId = None
    try:
        accion = gestion.accionDeLote(request.form.get("accion", ""))
        ids = gestion.idsDeFormulario(request.form.getlist("file_ids"))
        if accion == gestion.ACCION_MOVER:
            folderId = carpetaDeFormulario(request.form.get("carpeta", ""))
    except (gestion.ErrorGestion, carpetas.ErrorCarpeta) as error:
        flash(error.mensaje, "error")
        return volverAlListado(origen)

    db = get_db()
    marcas = ",".join("?" * len(ids))
    # Una consulta para todos en vez de una por id.
    filas = db.execute(f"SELECT * FROM files WHERE id IN ({marcas})", ids).fetchall()
    gestionables = [fila for fila in filas if _can_manage_file(fila)]
    omitidos = len(ids) - len(gestionables)
    if not gestionables:
        flash("No tienes permiso sobre ninguno de los archivos seleccionados.", "error")
        return volverAlListado(origen)

    fallidos = 0
    if accion == gestion.ACCION_BORRAR:
        enPapelera = eliminarFicheros(gestionables)
        mensaje = f"{len(gestionables)} archivo(s) eliminado(s)."
        if enPapelera:
            mensaje += " Puedes recuperarlos en la papelera."
    elif accion == gestion.ACCION_MOVER:
        repositorio = carpetas.RepositorioCarpetas(db)
        repositorio.mover([fila["id"] for fila in gestionables], folderId)
        db.commit()
        destino = "fuera de las carpetas" if folderId is None else "en la carpeta elegida"
        mensaje = f"{len(gestionables)} archivo(s) ahora {destino}."
    else:
        cambiados, fallidos = _cambiarVisibilidadEnLote(db, gestionables, accion)
        texto = "públicos" if accion == gestion.ACCION_PUBLICO else "privados"
        mensaje = f"{cambiados} archivo(s) ahora {texto}."
    log.info("Lote %s de %s sobre %s", accion, current_user.username,
             [fila["id"] for fila in gestionables])
    if omitidos:
        mensaje += f" Se omitieron {omitidos} sin permiso o inexistentes."
    if fallidos:
        mensaje += f" {fallidos} no se pudieron cambiar (fallo al cifrar o descifrar)."
    flash(mensaje, "error" if fallidos else "success")
    return volverAlListado(origen)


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
                cerrarSesiones(target["id"])
                db.commit()
                flash(
                    f"Contraseña de '{target['username']}' actualizada. "
                    "Deberá cambiarla en su próximo inicio de sesión.",
                    "success",
                )
        elif action == "reset_totp":
            user_id = request.form.get("user_id", "")
            target = db.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)
                                ).fetchone() if user_id.isdigit() else None
            if not target:
                flash("Usuario no encontrado.", "error")
            else:
                doblefactor.desactivarUsuario(db, target["id"])
                db.commit()
                log.info("Segundo factor de %s quitado por %s", target["username"], current_user.username)
                flash(f"'{target['username']}' ya puede entrar solo con su contraseña.", "success")
        elif action == "delete_user":
            # `int(user_id)` a pelo daba un 500 con cualquier valor no numérico;
            # el resto de acciones ya usaban isdigit().
            user_id = request.form.get("user_id", "")
            if not user_id.isdigit():
                flash("Usuario no encontrado.", "error")
            elif int(user_id) == current_user.id:
                flash("No puedes eliminar tu propia cuenta.", "error")
            elif not db.execute("SELECT 1 FROM users WHERE id = ? AND is_admin = 0",
                                (int(user_id),)).fetchone():
                flash("No se puede eliminar a un administrador.", "error")
            else:
                # Los archivos se eliminan antes y aparte: el ON DELETE CASCADE
                # se llevaría sus filas y dejaría el contenido en el disco, sin
                # nada que lo mencione. En la papelera quedan sin dueño, a la
                # vista solo de la administración.
                filas = db.execute(
                    "SELECT * FROM files WHERE uploader_id = ?", (int(user_id),)).fetchall()
                enPapelera = eliminarFicheros(filas)
                db.execute("DELETE FROM users WHERE id = ? AND is_admin = 0", (int(user_id),))
                db.commit()
                log.info("Usuario %s eliminado con %d archivos", user_id, len(filas))
                flash(f"Usuario eliminado. Sus {len(filas)} archivo(s) están en la papelera."
                      if enPapelera else f"Usuario eliminado junto con {len(filas)} archivo(s).",
                      "success")
        return redirect(url_for("admin"))

    users = db.execute("SELECT * FROM users ORDER BY is_admin DESC, username").fetchall()
    return render_template("admin.html", users=users)


@app.route("/admin/cifrado", methods=["GET", "POST"])
@login_required
def adminCifrado() -> Response | str:
    """Estado del cifrado en disco y de la clave maestra; el POST sincroniza."""
    if not current_user.is_admin:
        abort(403)
    db = get_db()
    if request.method == "POST":
        r = sincronizar_cifrado(db)
        partes = [f"{r['cifrados']} cifrado(s)", f"{r['descifrados']} descifrado(s)"]
        if r["corregidos"]:
            partes.append(f"{r['corregidos']} corregido(s)")
        if r["faltan"]:
            partes.append(f"{r['faltan']} sin archivo en disco")
        if r["fallidos"]:
            partes.append(f"{r['fallidos']} con error (ver el registro)")
        flash("Cifrado sincronizado: " + ", ".join(partes) + ".",
              "error" if r["fallidos"] else "success")
        return redirect(url_for("adminCifrado"))

    return render_template(
        "cifrado.html",
        archivos=estado_cifrado(db),
        clave=cifrado.estadoClave(DATA_DIR, os.environ.get("MASTER_KEY"), CLAVE_MAESTRA),
    )


# Sin noticias durante este tiempo, una copia «en marcha» es de un proceso que murió.
MINUTOS_COPIA_SIN_NOTICIAS = 5


@app.route("/admin/copias", methods=["GET", "POST"])
@login_required
def adminCopias() -> Response | str:
    """Copias de seguridad: estado, lista y pedir una ahora.

    La web solo deja la petición: copiar cientos de GB no cabe en una petición
    HTTP. La hace mantenimiento.py.
    """
    if not current_user.is_admin:
        abort(403)
    if request.method == "POST":
        copias.pedir(DATA_DIR)
        log.info("Copia de seguridad pedida por %s", current_user.username)
        flash("Copia pedida: empieza en menos de un minuto.", "success")
        return redirect(url_for("adminCopias"))
    situacion = copias.leerEstado(DATA_DIR)
    enCurso = situacion.get("en_curso")
    if enCurso and ahora() - datetime.fromisoformat(enCurso["visto"]) > timedelta(
            minutes=MINUTOS_COPIA_SIN_NOTICIAS):
        enCurso = None
    destino = copias.directorioDeCopias(DATA_DIR)
    return render_template(
        "copias.html", estado=situacion, en_curso=enCurso, pedida=copias.pedida(DATA_DIR),
        copias=copias.listar(destino), destino=destino,
        mismo_disco=copias.mismoDisco(DATA_DIR, destino),
        cada=ajustes.valor("backup_every_hours", DATA_DIR),
        conservar=ajustes.valor("backup_keep", DATA_DIR))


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


NOVEDADES = novedades.ConsultaNovedades(__version__)


@app.route("/api/version")
@login_required
def api_version():
    if not current_user.is_admin:
        abort(403)
    forzar = request.args.get("forzar") == "1"
    ultima = version_publicada(forzar=forzar)
    alDia = None if ultima is None else _tupla_version(ultima) <= _tupla_version(__version__)
    return jsonify({
        "instalada": __version__,
        "ultima": ultima,
        "al_dia": alDia,
        "novedades": NOVEDADES.hasta(ultima, forzar=forzar) if alDia is False else [],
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
    limiteSubida = request.max_content_length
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

def _paginaPedida(parametro: str, total: int, porPagina: int) -> tuple[int, int]:
    """Página pedida en la URL, ajustada a las que existen.

    Args:
        parametro: Nombre del parámetro de la URL.
        total: Filas que hay que repartir.
        porPagina: Filas por página.

    Returns:
        Página actual y número de páginas, ambos desde 1.
    """
    paginas = max(1, math.ceil(total / porPagina))
    return min(max(1, request.args.get(parametro, 1, type=int)), paginas), paginas


@app.route("/admin/registro")
@login_required
def admin_registro() -> str:
    """Qué peticiones y qué archivos mueve cada dirección, con filtro por IP."""
    if not current_user.is_admin:
        abort(403)
    repositorio = accesos.RepositorioPeticiones(get_db())
    redesBloqueadas = accesos.RepositorioBloqueos(get_db()).redes()
    ip = accesos.normalizarIp(request.args.get("ip", ""))
    total = repositorio.contar(ip)
    pagina, paginas = _paginaPedida("pagina", total, accesos.PETICIONES_POR_PAGINA)
    repositorioArchivos = accesos.RepositorioArchivos(get_db())
    totalArchivos = repositorioArchivos.contar(ip)
    paginaArchivos, paginasArchivos = _paginaPedida(
        "pagina_archivos", totalArchivos, accesos.MOVIMIENTOS_POR_PAGINA)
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
        movimientos=repositorioArchivos.listar(ip, paginaArchivos),
        total_archivos=totalArchivos,
        pagina_archivos=paginaArchivos,
        paginas_archivos=paginasArchivos,
        dias_historial_archivos=accesos.DIAS_HISTORIAL_ARCHIVOS,
        etiquetas_accion=accesos.ETIQUETAS_ACCION,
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


def _enlaces_movil(host: str, estado: dict) -> dict:
    """URLs y QR del panel de HTTPS para abrir la CA y el HTTPS desde el móvil.

    Cada una solo existe cuando tiene sentido: la de la CA si hay CA, la del
    HTTPS si está activo.

    Args:
        host: dirección por la que ha llegado la petición, sin puerto.
        estado: lo que devuelve TLS.estadoPublico(host).

    Returns:
        Variables para la plantilla: url_ca, qr_ca, url_https, qr_https y huella_pares.
    """
    urlCa = TLS.urlCaParaAparatos(host) if estado["caDisponible"] else None
    origenHttps = TLS.origenHttps(host, otroAparato=True)
    urlHttps = origenHttps + "/" if origenHttps else None
    return {
        "url_ca": urlCa,
        "qr_ca": qr.qrDataUri(urlCa) if urlCa else None,
        "url_https": urlHttps,
        "qr_https": qr.qrDataUri(urlHttps) if urlHttps else None,
        "huella_pares": tls.huellaEnPares(estado["huellaCa"]) if estado["huellaCa"] else None,
    }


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
        **_enlaces_movil(host, estado),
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
# La huella permite comprobar tras una restauración o una migración que se
# está usando la misma clave maestra, sin escribir la clave en el registro.
log.info("Cifrado de archivos privados activo (huella de la clave: %s)",
         cifrado.huellaClave(CLAVE_MAESTRA))

if __name__ == "__main__":
    # Reaplica en Caddy el HTTPS guardado; en un hilo para no retrasar el
    # arranque ni depender de que el proxy ya esté escuchando. En Docker lo
    # lanza gunicorn.conf.py: aquí arriba no puede ir (ver ese fichero).
    TLS.convergerEnSegundoPlano()
    # El servidor de desarrollo de Flask es de un solo hilo y limita el
    # rendimiento en subidas grandes por LAN. waitress maneja varias
    # conexiones en paralelo con hilos, sin capar el ancho de banda.
    from waitress import serve

    # En Docker es un proceso aparte (docker-entrypoint.sh).
    threading.Thread(target=mantenimiento.bucle, args=(DATA_DIR,), daemon=True).start()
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

"""Panel de HTTPS y descarga de la CA.

Solo para la cuenta de administración (la que se crea en /setup: los
usuarios que se dan de alta después nunca son administradores). Toda la
lógica vive en tls.ServicioTls; aquí solo se traduce formulario ↔ servicio.
"""

from __future__ import annotations

import logging

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

import tls
from servidor.contexto import contexto
from servidor.rutas.comun import soloAdmin
from servidor.seguridad import CSP_PAGINAS

log = logging.getLogger("httpWebServer")

bp = Blueprint("https", __name__)

NOMBRE_DESCARGA_CA = "servidor-archivos-ca.crt"


def _hostActual() -> str:
    """Dirección por la que ha llegado la petición, sin puerto.

    Con Caddy delante, ProxyFix la toma de X-Forwarded-Host, que Caddy fija
    con el Host original: es lo que el administrador tiene en la barra.
    """
    return tls.hostSinPuerto(request.host)


def _origenHttps(host: str, puerto: int) -> str:
    """Origen https://host:puerto, con corchetes si el host es una IPv6."""
    return f"https://[{host}]:{puerto}" if ":" in host else f"https://{host}:{puerto}"


def _emitir(servicio: tls.ServicioTls, host: str) -> str:
    nombres = servicio.emitirCertificado(" ".join(request.form.getlist("nombres")), host)
    if servicio.httpsActivo():
        return ("Certificado reemitido para " + ", ".join(nombres) +
                " con la misma CA: no hay que reinstalar nada en los aparatos.")
    return ("Certificado emitido para " + ", ".join(nombres) + ". Descarga la CA, "
            "instálala y comprueba cada aparato antes de activar el HTTPS.")


def _activar(servicio: tls.ServicioTls, host: str) -> str:
    servicio.activar(host)
    return (f"HTTPS activo en {_origenHttps(host, servicio.config.puertoHttps)}. "
            f"El puerto {servicio.config.puertoHttp} sigue en claro como acceso de rescate.")


def _desactivar(servicio: tls.ServicioTls, host: str) -> str:
    servicio.desactivar()
    return "HTTPS desactivado. La CA se conserva: al reactivarlo no hay que reinstalarla."


def _puertos(servicio: tls.ServicioTls, host: str) -> str:
    estado = servicio.elegirPuertos(request.form.get("puerto_http"),
                                    request.form.get("puerto_https"))
    if servicio.puertosPendientes():
        return (f"Puertos guardados (HTTP {estado['puertoHttp']}, HTTPS {estado['puertoHttps']}). "
                "Se aplican al ejecutar ./docker-up.sh en el servidor.")
    return "Puertos guardados: son los que ya están publicados."


def _comprobar(servicio: tls.ServicioTls, host: str) -> None:
    servicio.levantarComprobacion()
    return None


# Cada acción del formulario devuelve el mensaje de éxito (o None) y deja
# que tls.ErrorTls suba con su explicación para el administrador.
ACCIONES_HTTPS = {
    "emitir": _emitir,
    "activar": _activar,
    "desactivar": _desactivar,
    "puertos": _puertos,
    "comprobar": _comprobar,
}


@bp.route("/ca.crt")
def descargar_ca():
    """El certificado raíz de la CA interna de Caddy, para instalarlo en cada aparato.

    Es público a propósito, sin sesión: es la única forma de que un aparato
    nuevo pueda confiar en el servidor. Es la parte pública de la CA (viaja en
    cada handshake TLS); la clave privada se queda en el volumen de Caddy, que
    esta aplicación ni siquiera monta.
    """
    try:
        raiz = contexto().tls.raizCa()
    except tls.ErrorTls:
        abort(404)
    respuesta = current_app.response_class(
        raiz,
        # Este tipo MIME es lo que hace que Android ofrezca instalarlo como
        # certificado y que Safari lo trate como perfil de configuración. Con
        # application/octet-stream se descarga como un fichero cualquiera y el
        # usuario se queda sin saber qué hacer con él.
        mimetype="application/x-x509-ca-cert",
    )
    # inline y no attachment: attachment hace que Safari lo guarde en Archivos
    # en vez de ofrecer la instalación del perfil.
    respuesta.headers["Content-Disposition"] = f'inline; filename="{NOMBRE_DESCARGA_CA}"'
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


def _ejecutarAccion(host: str):
    accion = request.form.get("accion", "")
    destino = url_for("https.admin_https")
    ejecutar = ACCIONES_HTTPS.get(accion)
    if ejecutar is None:
        flash("Acción no reconocida.", "error")
        return redirect(destino)
    try:
        mensaje = ejecutar(contexto().tls, host)
        if mensaje:
            flash(mensaje, "success")
        if accion == "comprobar":
            destino = url_for("https.admin_https", comprobar=1, _anchor="comprobar")
    except tls.ErrorTls as error:
        # Errores esperables (validación, conflicto, proxy caído): el
        # mensaje ya está escrito para el administrador.
        log.warning("[tls] %s rechazado: %s", accion, error.mensaje)
        flash(error.mensaje, "error")
    return redirect(destino)


@bp.route("/admin/https", methods=["GET", "POST"])
@soloAdmin
def admin_https():
    """Panel de estado, emisión y activación del HTTPS."""
    host = _hostActual()
    if request.method == "POST":
        return _ejecutarAccion(host)

    servicio = contexto().tls
    estado = servicio.estadoPublico(host)
    diagnostico = servicio.diagnosticar(host) if request.args.get("diagnostico") == "1" else None
    # El origen acaba en la cabecera CSP, y el Host lo escribe el cliente: un
    # ";" colaría directivas. Solo se usa si es un nombre o una IP válidos.
    nombreValido = tls.normalizarNombres([host])
    origenPrueba = _origenHttps(nombreValido[0] if nombreValido else "localhost",
                                servicio.config.puertoHttps)
    respuesta = current_app.make_response(render_template(
        "https.html",
        estado=estado,
        diagnostico=diagnostico,
        comprobar=request.args.get("comprobar") == "1",
        origen_prueba=origenPrueba,
        https_en_uso=request.is_secure,
    ))
    # La comprobación «en este aparato» hace un fetch al puerto HTTPS, que es
    # otro origen: la CSP general (default-src 'self') lo bloquearía. Se abre
    # solo ese origen y solo en esta página.
    respuesta.headers["Content-Security-Policy"] = (
        CSP_PAGINAS + f"; connect-src 'self' {origenPrueba}"
    )
    return respuesta

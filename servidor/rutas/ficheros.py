"""Rutas de ficheros: listado, subida, descarga, vista previa, permisos,
limpieza de metadatos y borrado."""

from __future__ import annotations

import logging
import os

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user, login_required

from servidor.contexto import contexto, repoFicheros, repoUsuarios
from servidor.errores import ErrorMetadatos, ErrorSubida
from servidor.peticion import guardarSubida
from servidor.rutas.comun import ficheroOAbortar, soloAdmin
from servidor.seguridad import CSP_FICHEROS
from servidor.servicios import accesos
from servidor.servicios.almacenamiento import borrarDeDisco, isPreviewable
from servidor.servicios.metadatos import limpiarMetadatos
from servidor.servicios.subidas import ServicioSubidas

log = logging.getLogger("httpWebServer")

bp = Blueprint("ficheros", __name__)


def _ficheroVisibleOAbortar(fileId: int):
    fila = ficheroOAbortar(fileId)
    if not accesos.puedeVer(current_user, fila, repoFicheros()):
        abort(403)
    return fila


def _ficheroGestionableOAbortar(fileId: int):
    fila = ficheroOAbortar(fileId)
    if not accesos.puedeGestionar(current_user, fila):
        abort(403)
    return fila


def _servirFichero(fila, **opciones):
    respuesta = send_from_directory(
        contexto().config.uploadDir, fila["stored_name"], **opciones
    )
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    # La CSP de las páginas dejaría que este contenido —subido por un usuario—
    # cargara recursos del propio origen. Aquí la respuesta ES el fichero, así
    # que no necesita cargar nada.
    respuesta.headers["Content-Security-Policy"] = CSP_FICHEROS
    return respuesta


@bp.route("/")
def index():
    """Listado de los ficheros visibles para quien pregunta."""
    if current_user.is_authenticated:
        files = repoFicheros().visiblesPara(current_user.id, current_user.is_admin)
    else:
        files = repoFicheros().visiblesPara(None, esAdmin=False)
    return render_template("index.html", files=files)


@bp.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    """Formulario de subida y recepción de uno o varios ficheros."""
    if request.method == "GET":
        users = repoUsuarios().otros(current_user.id)
        return render_template("upload.html", users=users)

    archivos = [f for f in request.files.getlist("files") if f and f.filename]
    if not archivos:
        flash("Debes seleccionar al menos un archivo.", "error")
        return redirect(url_for("ficheros.upload"))

    ajustes = contexto().ajustes
    servicio = ServicioSubidas(
        repoFicheros(), contexto().config.uploadDir, guardarSubida,
        ajustes.discoReservadoMb(), ajustes.cuotaUsuarioMb(),
    )
    try:
        resultado = servicio.subir(
            archivos, current_user.id,
            request.form.get("visibility", accesos.OPCION_SOLO_YO),
            request.form.getlist("shared_users"),
        )
    except ErrorSubida as error:
        flash(error.mensaje, "error")
        return redirect(url_for("ficheros.upload"))

    if resultado.interrumpido:
        if resultado.subidos:
            flash(f"Se subieron {resultado.subidos} archivo(s). {resultado.interrumpido}", "error")
        else:
            flash(resultado.interrumpido, "error")
    elif resultado.subidos:
        flash(f"{resultado.subidos} archivo(s) subido(s) correctamente.", "success")
    else:
        flash("No se pudo subir ningún archivo.", "error")
    return redirect(url_for("ficheros.index"))


# La segunda ruta existe para wget/curl: sin --content-disposition guardan el
# fichero con el último tramo de la URL, así que el nombre real va ahí. El
# servidor lo ignora; manda el id.
@bp.route("/download/<int:file_id>")
@bp.route("/download/<int:file_id>/<path:nombre>")
def download(file_id: int, nombre: str | None = None):
    """Descarga del fichero como adjunto."""
    fila = _ficheroVisibleOAbortar(file_id)
    return _servirFichero(fila, as_attachment=True, download_name=fila["original_name"])


@bp.route("/preview/<int:file_id>")
def preview(file_id: int):
    """Vista previa en línea, solo para tipos de la lista segura."""
    fila = _ficheroVisibleOAbortar(file_id)
    if not isPreviewable(fila["mime_type"]):
        abort(415)
    return _servirFichero(fila, as_attachment=False, mimetype=fila["mime_type"])


@bp.route("/permissions/<int:file_id>", methods=["GET", "POST"])
@login_required
def file_permissions(file_id: int):
    """Cambio de visibilidad y de usuarios con acceso individual."""
    fila = _ficheroGestionableOAbortar(file_id)
    ficheros = repoFicheros()

    if request.method == "POST":
        opcion = request.form.get("visibility", accesos.OPCION_SOLO_YO)
        visibility = accesos.visibilidadDeOpcion(opcion)
        compartirCon = accesos.idsParaCompartir(
            opcion, request.form.getlist("shared_users"), fila["uploader_id"]
        )
        ficheros.fijarVisibilidad(file_id, visibility)
        ficheros.reemplazarCompartidos(
            file_id, compartirCon if visibility == accesos.PRIVADO else []
        )
        ficheros.confirmar()
        flash("Permisos actualizados correctamente.", "success")
        return redirect(url_for("ficheros.index"))

    sharedIds = ficheros.idsCompartidos(file_id)
    return render_template(
        "file_permissions.html",
        file=fila,
        users=repoUsuarios().otros(fila["uploader_id"]),
        shared_ids=sharedIds,
        current_choice=accesos.opcionActual(fila["visibility"], sharedIds),
    )


@bp.route("/strip_metadata/<int:file_id>", methods=["POST"])
@login_required
def strip_metadata(file_id: int):
    """Elimina los metadatos de una imagen o un PDF."""
    fila = _ficheroGestionableOAbortar(file_id)
    ruta = os.path.join(contexto().config.uploadDir, fila["stored_name"])
    try:
        nuevoTamano = limpiarMetadatos(ruta, fila["original_name"], fila["mime_type"])
    except ErrorMetadatos as error:
        flash(error.mensaje, "error")
        return redirect(url_for("ficheros.index"))
    repoFicheros().fijarTamano(file_id, nuevoTamano)
    flash("Metadatos eliminados correctamente.", "success")
    return redirect(url_for("ficheros.index"))


@bp.route("/delete/<int:file_id>", methods=["POST"])
@soloAdmin
def delete_file(file_id: int):
    """Borra un fichero (solo administración)."""
    fila = ficheroOAbortar(file_id)
    repoFicheros().borrar(file_id)
    borrarDeDisco(contexto().config.uploadDir, fila["stored_name"])
    flash("Archivo eliminado.", "success")
    return redirect(url_for("ficheros.index"))

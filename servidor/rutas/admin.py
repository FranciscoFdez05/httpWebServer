"""Rutas de administración: usuarios y ajustes del sistema."""

from __future__ import annotations

import logging
import sqlite3

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from werkzeug.security import generate_password_hash

import ajustes
from servidor.contexto import contexto, repoFicheros, repoUsuarios
from servidor.rutas.comun import motivoPasswordInvalida, soloAdmin
from servidor.servicios.almacenamiento import borrarDeDisco

log = logging.getLogger("httpWebServer")

bp = Blueprint("admin", __name__)


def _crearUsuario() -> None:
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    motivo = motivoPasswordInvalida(password, username)
    if not username:
        flash("Debes indicar un nombre de usuario.", "error")
        return
    if motivo:
        flash(motivo, "error")
        return
    try:
        repoUsuarios().crear(username, generate_password_hash(password),
                             esAdmin=False, debeCambiarPassword=True)
    except sqlite3.IntegrityError:
        flash("Ese nombre de usuario ya existe.", "error")
        return
    flash(f"Usuario '{username}' creado. Deberá cambiar la contraseña al iniciar sesión.",
          "success")


def _restablecerPassword() -> None:
    userId = request.form.get("user_id", "")
    newPassword = request.form.get("new_password", "")
    usuarios = repoUsuarios()
    objetivo = usuarios.porId(int(userId)) if userId.isdigit() else None
    if not objetivo:
        flash("Usuario no encontrado.", "error")
        return
    if objetivo["id"] == current_user.id:
        flash("Para cambiar tu propia contraseña usa 'Cambiar contraseña'.", "error")
        return
    motivo = motivoPasswordInvalida(newPassword, objetivo["username"])
    if motivo:
        flash(motivo, "error")
        return
    usuarios.cambiarPassword(objetivo["id"], generate_password_hash(newPassword),
                             debeCambiarPassword=True)
    flash(
        f"Contraseña de '{objetivo['username']}' actualizada. "
        "Deberá cambiarla en su próximo inicio de sesión.",
        "success",
    )


def _borrarUsuario() -> None:
    # `int(user_id)` a pelo daba un 500 con cualquier valor no numérico;
    # el resto de acciones ya usaban isdigit().
    userId = request.form.get("user_id", "")
    if not userId.isdigit():
        flash("Usuario no encontrado.", "error")
        return
    if int(userId) == current_user.id:
        flash("No puedes eliminar tu propia cuenta.", "error")
        return
    # Los ficheros del usuario se borran del disco a mano: el ON
    # DELETE CASCADE se lleva las filas de `files`, pero deja los
    # archivos en /data/uploads ocupando sitio para siempre y sin
    # ninguna fila que los mencione, así que nadie los encuentra ya.
    # Se leen ANTES de borrar, que es cuando todavía se sabe cuáles
    # son.
    huerfanos = repoFicheros().nombresGuardadosDe(int(userId))
    if not repoUsuarios().borrarNoAdmin(int(userId)):
        flash("No se puede eliminar a un administrador.", "error")
        return
    uploadDir = contexto().config.uploadDir
    borrados = sum(1 for nombre in huerfanos if borrarDeDisco(uploadDir, nombre))
    log.info("Usuario %s eliminado; %d de %d archivos borrados del disco",
             userId, borrados, len(huerfanos))
    flash(f"Usuario eliminado junto con {len(huerfanos)} archivo(s).", "success")


# Patrón Strategy en pequeño: cada acción del formulario tiene su función, y
# añadir una nueva es añadir una entrada aquí en vez de otra rama al if.
ACCIONES_USUARIOS = {
    "create_user": _crearUsuario,
    "reset_password": _restablecerPassword,
    "delete_user": _borrarUsuario,
}


@bp.route("/admin", methods=["GET", "POST"])
@soloAdmin
def admin():
    """Gestión de usuarios."""
    if request.method == "POST":
        accion = ACCIONES_USUARIOS.get(request.form.get("action", ""))
        if accion:
            accion()
        return redirect(url_for("admin.admin"))
    return render_template("admin.html", users=repoUsuarios().todos())


def _guardarAjustes(dataDir: str) -> None:
    # Guardar los valores numéricos. Se validan TODOS antes de escribir
    # nada: guardar la mitad dejaría una configuración a medias y el
    # usuario no sabría cuál se aplicó y cuál no.
    cambios = {}
    errores = []
    for clave in ajustes.DEFINICIONES:
        if ajustes.fijado_en_entorno(clave):
            continue      # el campo va bloqueado; ni se mira lo que llegue
        if clave not in request.form:
            continue
        # getlist y el último, no request.form[clave], que devuelve el
        # primero: una casilla viaja como dos campos con el mismo nombre
        # (el oculto con "0" y, si está marcada, la casilla con "1"), y
        # quedarse con el primero la dejaría siempre desmarcada.
        valorNuevo, error = ajustes.validar(clave, request.form.getlist(clave)[-1])
        if error:
            errores.append(error)
        else:
            cambios[clave] = valorNuevo

    if errores:
        for error in errores:
            flash(error, "error")
    elif cambios:
        ajustes.guardar(dataDir, cambios)
        log.info("Ajustes actualizados: %s", cambios)
        flash("Ajustes guardados. Se aplican al momento.", "success")


@bp.route("/admin/ajustes", methods=["GET", "POST"])
@soloAdmin
def admin_ajustes():
    """Los ajustes que se pueden cambiar sin entrar al servidor.

    Lo que se guarda va al volumen de datos, no a config.ini ni a .env: el
    primero se monta en solo lectura y el segundo ni siquiera está dentro del
    contenedor, así que son los dos únicos sitios donde la aplicación NO puede
    escribir. El HTTPS tiene su propio panel en /admin/https.
    """
    dataDir = contexto().config.dataDir
    if request.method == "POST":
        if request.form.get("accion", "guardar") == "restablecer":
            ajustes.restablecer(dataDir)
            flash("Ajustes restablecidos a los valores de fábrica.", "success")
        else:
            _guardarAjustes(dataDir)
        return redirect(url_for("admin.admin_ajustes"))

    campos = [
        {
            "clave": clave,
            "valor": ajustes.valor(clave, dataDir),
            "origen": ajustes.origen(clave, dataDir),
            "bloqueado": ajustes.fijado_en_entorno(clave),
            **definicion,
        }
        for clave, definicion in ajustes.DEFINICIONES.items()
    ]
    return render_template(
        "ajustes.html",
        grupos=ajustes.GRUPOS,
        campos=campos,
        https_activo=contexto().tls.httpsActivo(),
        https_en_uso=request.is_secure,
    )

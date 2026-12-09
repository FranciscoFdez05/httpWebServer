"""Rutas de cuentas: configuración inicial, login, logout y cambio de contraseña."""

from __future__ import annotations

import logging

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from servidor.contexto import contexto, ipCliente, repoIntentos, repoUsuarios
from servidor.rutas.comun import motivoPasswordInvalida
from servidor.servicios.autenticacion import ServicioBloqueoLogin
from servidor.usuario import User

log = logging.getLogger("httpWebServer")

bp = Blueprint("auth", __name__)


def _servicioBloqueo() -> ServicioBloqueoLogin:
    ajustes = contexto().ajustes
    return ServicioBloqueoLogin(
        repoIntentos(), ajustes.intentosMaximosLogin(), ajustes.ventanaLoginMinutos()
    )


@bp.route("/setup", methods=["GET", "POST"])
def setup():
    """Alta de la primera cuenta de administración."""
    if contexto().hayAdmin():
        return redirect(url_for("ficheros.index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirmPassword = request.form.get("confirm_password", "")
        motivo = motivoPasswordInvalida(password, username)
        if not username:
            flash("Debes indicar un nombre de usuario.", "error")
        elif motivo:
            flash(motivo, "error")
        elif password != confirmPassword:
            flash("Las contraseñas no coinciden.", "error")
        else:
            usuarios = repoUsuarios()
            userId = usuarios.crear(username, generate_password_hash(password),
                                    esAdmin=True, debeCambiarPassword=False)
            # Quien acaba de teclear la contraseña no tiene por qué volver a
            # escribirla: se entra directamente con la cuenta recién creada.
            login_user(User(usuarios.porId(userId)), remember=True)
            flash("Cuenta de administrador creada. Sesión iniciada.", "success")
            return redirect(url_for("ficheros.index"))
    return render_template("setup.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    """Formulario de inicio de sesión con freno a la fuerza bruta por IP."""
    if current_user.is_authenticated:
        # Volver al login con una sesión abierta (típicamente con el botón
        # "atrás") no debe mostrar el formulario otra vez.
        return redirect(url_for("ficheros.index"))
    if request.method != "POST":
        return render_template("login.html")

    ip = ipCliente()
    bloqueo = _servicioBloqueo()
    # El bloqueo se comprueba antes de tocar la base de datos de usuarios:
    # así un ataque por fuerza bruta ni siquiera llega a gastar el tiempo de
    # comprobar el hash, que es la parte cara.
    espera = bloqueo.segundosDeBloqueo(ip)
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
    fila = repoUsuarios().porNombre(username)
    if fila and check_password_hash(fila["password_hash"], password):
        bloqueo.limpiar(ip)
        login_user(User(fila), remember=True)
        if fila["must_change_password"]:
            return redirect(url_for("auth.change_password"))
        return redirect(url_for("ficheros.index"))
    bloqueo.registrarFallo(ip, username)
    # El mismo mensaje tanto si el usuario no existe como si la contraseña
    # falla: distinguirlos le diría a un atacante qué nombres son válidos.
    flash("Usuario o contraseña incorrectos.", "error")
    return render_template("login.html")


@bp.route("/logout")
@login_required
def logout():
    """Cierra la sesión."""
    logout_user()
    return redirect(url_for("ficheros.index"))


@bp.route("/change_password", methods=["GET", "POST"])
@login_required
def change_password():
    """Cambio de la contraseña propia."""
    if request.method == "POST":
        currentPassword = request.form.get("current_password", "")
        newPassword = request.form.get("new_password", "")
        confirmPassword = request.form.get("confirm_password", "")
        usuarios = repoUsuarios()
        fila = usuarios.porId(current_user.id)
        motivo = motivoPasswordInvalida(newPassword, current_user.username)
        if not check_password_hash(fila["password_hash"], currentPassword):
            flash("La contraseña actual no es correcta.", "error")
        elif motivo:
            flash(motivo, "error")
        elif newPassword != confirmPassword:
            flash("Las contraseñas nuevas no coinciden.", "error")
        elif newPassword == currentPassword:
            flash("La nueva contraseña debe ser distinta de la actual.", "error")
        else:
            usuarios.cambiarPassword(current_user.id, generate_password_hash(newPassword),
                                     debeCambiarPassword=False)
            flash("Contraseña actualizada correctamente.", "success")
            return redirect(url_for("ficheros.index"))
    return render_template("change_password.html")

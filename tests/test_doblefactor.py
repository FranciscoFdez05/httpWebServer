"""Segundo factor y cierre de sesiones."""

import re
import time

import pytest

import doblefactor
from conftest import consultar, entrar

# Vectores del RFC 6238 (SHA-1), recortados a 6 dígitos.
SECRETO_RFC = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
CLAVE = "contrasena-larga"


@pytest.mark.parametrize("instante, codigo", [
    (59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")])
def test_vectores_del_rfc(instante, codigo):
    assert doblefactor.codigoEn(SECRETO_RFC, instante // 30) == codigo


def test_paso_valido_margen_y_repeticion():
    paso = 1000
    codigo = doblefactor.codigoEn(SECRETO_RFC, paso)
    for instante, vale in ((paso * 30, True), (paso * 30 + 59, True), (paso * 30 + 61, False), (paso * 30 - 31, False)):
        assert (doblefactor.pasoValido(SECRETO_RFC, codigo, instante, 0) == paso) is vale
    assert doblefactor.pasoValido(SECRETO_RFC, codigo, paso * 30, paso) is None
    for raro in ("", "12345", "abcdef", "１２３４５６"):
        assert doblefactor.pasoValido(SECRETO_RFC, raro, paso * 30, 0) is None


def activar(cliente):
    """Activa el segundo factor. Devuelve el secreto y los códigos de recuperación."""
    cliente.post("/cuenta/segundo-factor", data={"accion": "preparar", "current_password": CLAVE})
    pagina = cliente.get("/cuenta/segundo-factor").get_data(as_text=True)
    secreto = re.search(r'clave-totp">([A-Z2-7]+)<', pagina).group(1)
    codigo = doblefactor.codigoEn(secreto, int(time.time()) // 30)
    pagina = cliente.post("/cuenta/segundo-factor", data={"accion": "activar", "codigo": codigo}).get_data(as_text=True)
    codigos = re.findall(r"<li><code>([^<]+)</code>", pagina)
    assert len(codigos) == doblefactor.CODIGOS_RECUPERACION
    return secreto, codigos


def dentro(cliente):
    return cliente.get("/upload").status_code == 200


def test_login_en_dos_pasos(modulo, personas):
    secreto, codigos = activar(personas["ana"])
    assert dentro(personas["ana"])
    fila = consultar(modulo, "SELECT * FROM users WHERE username = 'ana'")[0]
    assert secreto not in fila["totp_secret"]

    otro = modulo.app.test_client()
    assert entrar(otro, "ana", CLAVE).headers["Location"] == "/login/codigo"
    assert not dentro(otro)
    # El código con el que se activó ya está gastado; el siguiente vale una vez.
    otro.post("/login/codigo", data={"codigo": doblefactor.codigoEn(secreto, fila["totp_last_step"])})
    assert not dentro(otro)
    siguiente = doblefactor.codigoEn(secreto, fila["totp_last_step"] + 1)
    assert otro.post("/login/codigo", data={"codigo": siguiente}).headers["Location"] == "/"
    assert dentro(otro)

    for esperado in (True, False):      # el de recuperación, una sola vez
        nuevo = modulo.app.test_client()
        entrar(nuevo, "ana", CLAVE)
        nuevo.post("/login/codigo", data={"codigo": codigos[0].lower().replace("-", " ")})
        assert dentro(nuevo) is esperado


def test_sin_contrasena_no_hay_segundo_paso(modulo, personas):
    activar(personas["ana"])
    otro = modulo.app.test_client()
    assert otro.get("/login/codigo").headers["Location"] == "/login"
    entrar(otro, "ana", CLAVE)
    with otro.session_transaction() as sesion:
        sesion["segundo_factor"][2] -= modulo.SEGUNDOS_PARA_EL_CODIGO + 1
        sesion.modified = True
    assert otro.get("/login/codigo").headers["Location"] == "/login"


def test_los_intentos_se_cuentan_por_cuenta_aunque_cambie_la_ip(crear_app):
    from conftest import crear_usuario
    modulo = crear_app(LOGIN_MAX_ATTEMPTS=3)
    crear_usuario(modulo, "ana", CLAVE)
    ana = modulo.app.test_client()
    entrar(ana, "ana", CLAVE)
    _, codigos = activar(ana)
    for n in range(4):
        desde = {"environ_base": {"REMOTE_ADDR": f"192.168.1.{n + 10}"}}
        atacante = modulo.app.test_client()
        atacante.post("/login", data={"username": "ana", "password": CLAVE}, **desde)
        respuesta = atacante.post("/login/codigo", data={"codigo": "000000" if n < 3 else codigos[0]}, **desde)
        assert respuesta.status_code == (200 if n < 3 else 429)


def test_activar_y_desactivar_piden_contrasena(modulo, personas):
    ana = personas["ana"]
    ana.post("/cuenta/segundo-factor", data={"accion": "preparar", "current_password": "otra"})
    assert consultar(modulo, "SELECT totp_pending FROM users WHERE username='ana'")[0][0] is None
    activar(ana)
    ana.post("/cuenta/segundo-factor", data={"accion": "desactivar", "current_password": "otra"})
    assert consultar(modulo, "SELECT totp_secret FROM users WHERE username='ana'")[0][0]
    ana.post("/cuenta/segundo-factor", data={"accion": "desactivar", "current_password": CLAVE})
    assert entrar(modulo.app.test_client(), "ana", CLAVE).headers["Location"] == "/"


def test_rescate_desde_la_web_y_desde_el_servidor(modulo, personas, monkeypatch, capsys):
    ana = consultar(modulo, "SELECT id FROM users WHERE username='ana'")[0]["id"]
    activar(personas["ana"])
    personas["luis"].post("/admin", data={"action": "reset_totp", "user_id": str(ana)})
    assert consultar(modulo, "SELECT totp_secret FROM users WHERE id=?", ana)[0][0]
    personas["root"].post("/admin", data={"action": "reset_totp", "user_id": str(ana)})
    assert consultar(modulo, "SELECT totp_secret FROM users WHERE id=?", ana)[0][0] is None

    activar(personas["ana"])
    monkeypatch.setenv("DATA_DIR", modulo.DATA_DIR)
    assert doblefactor.main(["desactivar", "nadie"]) == 1
    assert doblefactor.main(["desactivar", "ana"]) == 0
    assert consultar(modulo, "SELECT COUNT(*) FROM totp_recovery")[0][0] == 0


# ── Sesiones ─────────────────────────────────────────────────────────────────

def test_cambiar_la_contrasena_cierra_las_demas_sesiones(modulo, personas):
    robada = modulo.app.test_client()
    entrar(robada, "ana", CLAVE)
    assert dentro(robada)
    personas["ana"].post("/change_password", data={
        "current_password": CLAVE, "new_password": "otra-contrasena", "confirm_password": "otra-contrasena"})
    assert dentro(personas["ana"])
    assert not dentro(robada)


def test_cerrar_las_demas_sesiones_y_resetear(modulo, personas):
    otra = modulo.app.test_client()
    entrar(otra, "ana", CLAVE)
    personas["ana"].post("/cuenta/cerrar-sesiones")
    assert dentro(personas["ana"]) and not dentro(otra) and dentro(personas["luis"])
    ana = consultar(modulo, "SELECT id FROM users WHERE username='ana'")[0]["id"]
    personas["root"].post("/admin", data={
        "action": "reset_password", "user_id": str(ana), "new_password": "nueva-contrasena"})
    assert not dentro(personas["ana"])


def test_una_sesion_anterior_a_la_actualizacion_sigue_valiendo(modulo, personas):
    ana = consultar(modulo, "SELECT id FROM users WHERE username='ana'")[0]["id"]
    vieja = modulo.app.test_client()
    with vieja.session_transaction() as sesion:
        sesion["_user_id"] = str(ana)
        sesion["_fresh"] = True
    assert dentro(vieja)
    personas["ana"].post("/cuenta/cerrar-sesiones")
    assert not dentro(vieja)

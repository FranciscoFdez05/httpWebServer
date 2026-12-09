"""Barra de conexión del pie: ping, estado del servidor y prueba de velocidad."""

import io

import estado
from conftest import crear_usuario, entrar


def _conSesion(modulo):
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    return cliente


# ── Lógica pura ──────────────────────────────────────────────────────────────

def test_acotar_bytes_respeta_el_rango():
    assert estado.acotarBytes(None) == estado.BYTES_PRUEBA_POR_DEFECTO
    assert estado.acotarBytes(0) == 1
    assert estado.acotarBytes(-5) == 1
    assert estado.acotarBytes(10**12) == estado.MAX_BYTES_PRUEBA
    assert estado.acotarBytes(1234) == 1234


def test_flujo_descarga_emite_exactamente_lo_pedido():
    for total in (1, estado.TAMANO_BLOQUE, estado.TAMANO_BLOQUE * 3 + 7):
        assert sum(len(t) for t in estado.flujoDescarga(total)) == total


def test_consumir_subida_cuenta_y_respeta_el_limite():
    assert estado.consumirSubida(io.BytesIO(b"x" * 1000)) == 1000
    assert estado.consumirSubida(io.BytesIO(b""), limite=10) == 0
    assert estado.consumirSubida(io.BytesIO(b"x" * 1000), limite=10) == 10


def test_formatear_duracion():
    assert estado.formatearDuracion(0) == "<1 min"
    assert estado.formatearDuracion(-3) == "<1 min"
    assert estado.formatearDuracion(125) == "2 min"
    assert estado.formatearDuracion(3 * 3600 + 60) == "3 h 1 min"
    assert estado.formatearDuracion(93784) == "1 d 2 h"


def test_segundos_en_marcha_nunca_negativo():
    assert estado.segundosEnMarcha(estado.ARRANQUE - 100) == 0
    assert estado.segundosEnMarcha(estado.ARRANQUE + 42.9) == 42


# ── Endpoints ────────────────────────────────────────────────────────────────

def test_ping_sin_sesion(cliente):
    respuesta = cliente.get("/api/ping")
    assert respuesta.status_code == 204
    assert respuesta.data == b""


def test_estado_y_velocidad_piden_sesion(cliente):
    assert cliente.get("/api/estado").status_code == 302
    assert cliente.get("/api/velocidad/descarga").status_code == 302
    assert cliente.post("/api/velocidad/subida", data=b"x").status_code == 302


def test_estado_devuelve_los_datos_de_la_barra(modulo):
    datos = _conSesion(modulo).get("/api/estado").get_json()
    assert datos["enMarcha"]
    assert datos["enMarchaSegundos"] >= 0
    assert datos["maxDescargaBytes"] == estado.MAX_BYTES_PRUEBA
    assert 0 < datos["maxSubidaBytes"] <= estado.MAX_BYTES_PRUEBA


def test_estado_ajusta_la_subida_al_limite_del_servidor(crear_app):
    """Fuera de la LAN rige el límite de subida: la prueba no puede pasarse o
    recibiría un 413."""
    modulo = crear_app(MAX_UPLOAD_MB=4)
    cliente = _conSesion(modulo)
    datos = cliente.get(
        "/api/estado", environ_base={"REMOTE_ADDR": "203.0.113.9"}
    ).get_json()
    assert datos["maxSubidaBytes"] == 2 * 1024 * 1024


def test_descarga_acota_el_tamano(modulo):
    cliente = _conSesion(modulo)
    respuesta = cliente.get("/api/velocidad/descarga?bytes=5000")
    assert respuesta.status_code == 200
    assert len(respuesta.data) == 5000
    assert respuesta.headers["Content-Length"] == "5000"
    assert respuesta.headers["Cache-Control"] == "no-store"

    grande = cliente.get(f"/api/velocidad/descarga?bytes={10**12}")
    assert grande.headers["Content-Length"] == str(estado.MAX_BYTES_PRUEBA)
    grande.close()


def test_subida_cuenta_los_bytes(modulo):
    respuesta = _conSesion(modulo).post(
        "/api/velocidad/subida", data=b"\0" * 70000,
        content_type="application/octet-stream",
    )
    assert respuesta.status_code == 200
    assert respuesta.get_json() == {"bytes": 70000}


def test_subida_exige_csrf(modulo):
    cliente = _conSesion(modulo)
    modulo.app.config["WTF_CSRF_ENABLED"] = True
    try:
        respuesta = cliente.post(
            "/api/velocidad/subida", data=b"x", content_type="application/octet-stream"
        )
        assert respuesta.status_code == 400
    finally:
        modulo.app.config["WTF_CSRF_ENABLED"] = False


def test_la_barra_se_pinta_segun_la_sesion(modulo):
    anonimo = modulo.app.test_client().get("/").data.decode()
    assert 'id="netbar"' in anonimo
    assert 'id="net-ping"' in anonimo
    assert 'id="net-medir"' not in anonimo
    assert 'name="csrf-token"' not in anonimo

    conSesion = _conSesion(modulo).get("/").data.decode()
    assert 'id="net-medir"' in conSesion
    assert 'data-subida-url="/api/velocidad/subida"' in conSesion
    assert 'name="csrf-token"' in conSesion


def test_el_modal_de_velocidad_solo_sale_con_sesion(modulo):
    anonimo = modulo.app.test_client().get("/login").data.decode()
    assert 'id="speed-overlay"' not in anonimo

    conSesion = _conSesion(modulo).get("/").data.decode()
    assert 'id="speed-overlay"' in conSesion
    assert 'id="speed-repetir"' in conSesion


def test_la_prueba_de_velocidad_no_llena_el_log(modulo, caplog):
    """Encadena decenas de peticiones por prueba: solo se registran las que
    fallan."""
    cliente = _conSesion(modulo)
    caplog.set_level("INFO", logger="httpWebServer")

    cliente.get("/api/velocidad/descarga?bytes=10")
    cliente.post("/api/velocidad/subida", data=b"x", content_type="application/octet-stream")
    assert "/api/velocidad/" not in caplog.text

    modulo.app.config["WTF_CSRF_ENABLED"] = True
    try:
        cliente.post("/api/velocidad/subida", data=b"x", content_type="application/octet-stream")
    finally:
        modulo.app.config["WTF_CSRF_ENABLED"] = False
    assert "POST /api/velocidad/subida -> 400" in caplog.text

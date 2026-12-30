"""Subidas por trozos: cortes, reanudación, límites y que nadie toque la de otro."""

import io
import os
from datetime import datetime, timedelta, timezone

import pytest

import mantenimiento
import subidas
from conftest import consultar, crear_usuario, entrar

DATOS = bytes(range(256)) * 8      # 2048 bytes


def abrir(cliente, tamano=len(DATOS), **extra):
    return cliente.post("/api/subidas", json={
        "nombre": "v.bin", "tamano": tamano, "huella": "v|1", "visibilidad": "private_me", **extra})


def trozo(cliente, subidaId, desde, datos):
    return cliente.patch(f"/api/subidas/{subidaId}?desde={desde}", data=datos,
                         content_type="application/octet-stream")


def test_se_reanuda_tras_cerrar_la_pagina_y_acaba_cifrada(modulo, personas):
    ana = personas["ana"]
    primera = abrir(ana).get_json()
    assert trozo(ana, primera["id"], 0, DATOS[:700]).get_json()["recibido"] == 700

    segunda = abrir(ana, visibilidad="public").get_json()
    assert (segunda["id"], segunda["recibido"]) == (primera["id"], 700)
    # Un trozo repetido no estorba.
    trozo(ana, primera["id"], 500, DATOS[500:900])
    abrir(ana)      # la visibilidad que cuenta es la última elegida
    trozo(ana, primera["id"], 900, DATOS[900:])
    fin = ana.post(f"/api/subidas/{primera['id']}/terminar?total=1").get_json()
    assert fin == {"estado": "hecha", "url": "/"}
    assert ana.get("/download/1").data == DATOS
    fila = consultar(modulo, "SELECT * FROM files")[0]
    assert (fila["size_bytes"], fila["encrypted"], fila["visibility"]) == (len(DATOS), 1, "private")
    assert DATOS[:64] not in open(os.path.join(modulo.UPLOAD_DIR, fila["stored_name"]), "rb").read()


def test_terminar_dos_veces_no_duplica(modulo, personas):
    subidaId = abrir(personas["ana"]).get_json()["id"]
    trozo(personas["ana"], subidaId, 0, DATOS)
    for _ in range(2):
        assert personas["ana"].post(f"/api/subidas/{subidaId}/terminar").get_json()["estado"] == "hecha"
    assert len(consultar(modulo, "SELECT * FROM files")) == 1


def test_archivo_vacio(modulo, personas):
    subidaId = abrir(personas["ana"], tamano=0).get_json()["id"]
    assert personas["ana"].post(f"/api/subidas/{subidaId}/terminar").status_code == 200
    assert personas["ana"].get("/download/1").data == b""


def test_no_se_cierra_incompleta_ni_se_dejan_huecos(modulo, personas):
    ana = personas["ana"]
    subidaId = abrir(ana).get_json()["id"]
    trozo(ana, subidaId, 0, DATOS[:100])
    assert ana.post(f"/api/subidas/{subidaId}/terminar").status_code == 409
    assert trozo(ana, subidaId, 101, b"x").status_code == 409
    assert trozo(ana, subidaId, 100, b"x" * len(DATOS)).status_code == 400
    assert trozo(ana, subidaId, -1, b"x").status_code == 400
    assert ana.get(f"/api/subidas/{subidaId}").get_json() == {"estado": "abierta", "recibido": 100}


def test_un_corte_conserva_lo_que_llego(tmp_path):
    ruta = tmp_path / "p"
    ruta.touch()

    class Cortado(io.BytesIO):
        def read(self, n=-1):
            datos = super().read(min(n, 10))
            if self.tell() >= 30:
                raise ConnectionError
            return datos

    with pytest.raises(ConnectionError):
        subidas.escribirTrozo(str(ruta), Cortado(DATOS[:100]), 0, 100, 100)
    assert ruta.read_bytes() == DATOS[:20]


def test_la_subida_de_otro_no_existe(modulo, personas):
    subidaId = abrir(personas["ana"]).get_json()["id"]
    luis = personas["luis"]
    assert luis.get(f"/api/subidas/{subidaId}").status_code == 404
    assert trozo(luis, subidaId, 0, b"x").status_code == 404
    assert luis.post(f"/api/subidas/{subidaId}/terminar").status_code == 404
    assert abrir(luis).get_json()["id"] != subidaId
    assert abrir(personas["anonimo"]).status_code == 302


@pytest.mark.parametrize("datos", [{"tamano": -1}, {"tamano": "5"}, {"tamano": True}, {"nombre": "../"},
                                   {"carpeta": "99"}])
def test_peticiones_no_validas(personas, datos):
    assert abrir(personas["ana"], **datos).status_code == 400
    assert personas["ana"].post("/api/subidas", json=[1]).status_code == 400


def test_limites_antes_de_recibir_nada(crear_app):
    modulo = crear_app(MAX_UPLOAD_MB=2, USER_QUOTA_MB=3, MIN_FREE_DISK_MB=0)
    crear_usuario(modulo, "ana", "contrasena-larga")
    ana = modulo.app.test_client()
    entrar(ana, "ana", "contrasena-larga")
    fuera = {"environ_base": {"REMOTE_ADDR": "203.0.113.9"}}
    peticion = {"nombre": "a", "tamano": 2 ** 20 * 2, "huella": "a"}
    entrar_fuera = modulo.app.test_client()
    entrar_fuera.post("/login", data={"username": "ana", "password": "contrasena-larga"}, **fuera)
    assert entrar_fuera.post("/api/subidas", json={**peticion, "tamano": 2 ** 21 + 1}, **fuera).status_code == 413
    assert entrar_fuera.post("/api/subidas", json=peticion, **fuera).get_json()["trozo"] == 2 ** 21
    # La cuota cuenta también lo que hay a medias.
    assert ana.post("/api/subidas", json={**peticion, "huella": "b"}).status_code == 413
    # Y un trozo mayor que el límite se corta con JSON, no con una redirección.
    respuesta = entrar_fuera.patch("/api/subidas/x?desde=0", data=b"x" * (2 ** 21 + 1), **fuera)
    assert respuesta.is_json


def test_las_abandonadas_se_limpian(modulo, personas):
    vieja, nueva = (abrir(personas["ana"], huella=h).get_json()["id"] for h in ("a", "b"))
    hace25 = datetime.now(timezone.utc) - timedelta(hours=25)
    consultar(modulo, "UPDATE upload_sessions SET updated_at = ? WHERE id = ?", hace25.isoformat(), vieja)
    os.utime(subidas.rutaParcial(modulo.UPLOAD_DIR, vieja), (hace25.timestamp(),) * 2)
    mantenimiento.limpiar(modulo.DATA_DIR)
    assert os.listdir(modulo.UPLOAD_DIR) == [subidas.PREFIJO_PARCIAL + nueva]


def test_con_csrf_basta_la_cabecera(modulo, personas):
    import re
    modulo.app.config["WTF_CSRF_ENABLED"] = True
    ana = personas["ana"]
    assert abrir(ana).status_code == 400
    token = re.search(r'csrf-token" content="([^"]+)"', ana.get("/upload").get_data(as_text=True)).group(1)
    cabeceras = {"X-CSRFToken": token}
    subidaId = ana.post("/api/subidas", headers=cabeceras, json={
        "nombre": "a", "tamano": 3, "huella": "a"}).get_json()["id"]
    respuesta = ana.patch(f"/api/subidas/{subidaId}?desde=0", data=b"abc", headers=cabeceras,
                          content_type="application/octet-stream")
    assert respuesta.get_json() == {"recibido": 3}

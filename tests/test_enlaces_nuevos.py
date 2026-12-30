"""Enlaces con contraseña y máximo de usos, y enlaces de carpeta."""

import io
import re
import zipfile

import pytest

import enlaces
from conftest import consultar, subir


def crear(cliente, ruta, **datos):
    """Crea un enlace y devuelve su ruta pública, o None si se rechaza."""
    pagina = cliente.post(ruta, data={"caducidad": "1h", **datos}).get_data(as_text=True)
    encontrada = re.search(r'value="https?://[^/"]+(/[sc]/[^"]+)"', pagina)
    return encontrada.group(1) if encontrada else None


def test_el_token_de_carpeta_no_sale_en_los_registros(modulo):
    assert enlaces.rutaSinToken("/c/AbC-1_x/zip") == "/c/***/zip"
    assert enlaces.rutaSinToken("/cuenta/x") == "/cuenta/x"


def test_contrasena(modulo, personas):
    subir(personas["ana"], "nombre-secreto.txt", b"hola")
    enlace = crear(personas["ana"], "/share/1", clave="abracadabra")
    anonimo = personas["anonimo"]
    pagina = anonimo.get(enlace).get_data(as_text=True)
    assert "nombre-secreto" not in pagina and "Contraseña del enlace" in pagina
    for sub in ("/descargar", "/ver"):
        assert anonimo.get(enlace + sub).status_code == 404
    anonimo.post(enlace + "/clave", data={"clave": "otra"})
    assert anonimo.get(enlace + "/descargar").status_code == 404
    anonimo.post(enlace + "/clave", data={"clave": "abracadabra"})
    assert "nombre-secreto" in anonimo.get(enlace).get_data(as_text=True)
    assert anonimo.get(enlace + "/descargar").data == b"hola"
    assert modulo.app.test_client().get(enlace + "/descargar").status_code == 404
    assert "abracadabra" not in str([tuple(f) for f in consultar(modulo, "SELECT * FROM share_links")])


def test_probar_contrasenas_bloquea(crear_app):
    from conftest import entrar
    modulo = crear_app(LOGIN_MAX_ATTEMPTS=2)
    root = modulo.app.test_client()
    entrar(root, "root", "contrasena-de-instalacion")
    subir(root, "a.txt", b"x")
    enlace = crear(root, "/share/1", clave="abracadabra")
    anonimo = modulo.app.test_client()
    for clave in ("uno", "dos", "abracadabra"):
        anonimo.post(enlace + "/clave", data={"clave": clave})
    assert anonimo.get(enlace + "/descargar").status_code == 404


def test_maximo_de_descargas_sin_atajos(modulo, personas):
    subir(personas["ana"], "a.txt", b"0123456789", visibility="public")
    enlace = crear(personas["ana"], "/share/1", maximo="2")
    anonimo = personas["anonimo"]
    assert anonimo.get(enlace + "/ver").status_code == 404
    anonimo.head(enlace + "/descargar")
    # Pedir desde el segundo byte entrega el archivo entero, y cuenta.
    respuesta = anonimo.get(enlace + "/descargar", headers={"Range": "bytes=1-"})
    assert (respuesta.status_code, respuesta.data) == (200, b"0123456789")
    assert anonimo.get(enlace + "/descargar").status_code == 200
    assert anonimo.get(enlace + "/descargar").status_code == 404
    assert anonimo.get(enlace).status_code == 404


@pytest.mark.parametrize("datos", [{"clave": "corta"}, {"maximo": "0"}, {"maximo": "-1"},
                                   {"maximo": "x"}, {"maximo": "9999999"}, {"caducidad": "1a"}])
def test_opciones_rechazadas(modulo, personas, datos):
    subir(personas["ana"], "a.txt", b"x")
    assert crear(personas["ana"], "/share/1", **datos) is None
    assert consultar(modulo, "SELECT * FROM share_links") == []


@pytest.fixture
def carpeta(personas):
    """Carpeta de ana con un archivo suyo y otro de luis, metido por root."""
    personas["ana"].post("/folders", data={"nombre": "Viaje"})
    subir(personas["ana"], "ana.txt", b"de ana")
    subir(personas["luis"], "luis.txt", b"de luis")
    personas["root"].post("/bulk", data={"accion": "move", "file_ids": ["1", "2"], "carpeta": "1"})
    return "/folder/1/enlaces"


def test_descargar_carpeta_solo_lo_que_gestiona_su_creador(personas, carpeta):
    enlace = crear(personas["ana"], carpeta, tipo="descarga")
    anonimo = personas["anonimo"]
    pagina = anonimo.get(enlace).get_data(as_text=True)
    assert "ana.txt" in pagina and "luis.txt" not in pagina
    assert anonimo.get(enlace + "/archivo/1").data == b"de ana"
    assert anonimo.get(enlace + "/archivo/2").status_code == 404
    paquete = zipfile.ZipFile(io.BytesIO(anonimo.get(enlace + "/zip").data))
    assert paquete.namelist() == ["ana.txt"]
    assert anonimo.post(enlace + "/subir", data={"files": (io.BytesIO(b"x"), "x")}).status_code == 404

    de_root = crear(personas["root"], carpeta, tipo="descarga", maximo="1")
    assert anonimo.get(de_root + "/archivo/1").status_code == 404
    assert len(zipfile.ZipFile(io.BytesIO(anonimo.get(de_root + "/zip").data)).namelist()) == 2
    assert anonimo.get(de_root + "/zip").status_code == 404


def test_solo_quien_gestiona_la_carpeta_crea_enlaces(modulo, personas, carpeta):
    assert personas["luis"].get(carpeta).status_code == 404
    assert personas["luis"].post(carpeta, data={"tipo": "descarga", "caducidad": "1h"}).status_code == 404
    assert crear(personas["ana"], carpeta, tipo="otro") is None


def test_restringir_un_archivo_revoca_la_descarga_y_no_la_subida(modulo, personas, carpeta):
    personas["ana"].post("/permissions/1", data={"visibility": "public"})
    bajar = crear(personas["ana"], carpeta, tipo="descarga")
    recibir = crear(personas["ana"], carpeta, tipo="subida")
    personas["ana"].post("/bulk", data={"accion": "private", "file_ids": ["1"]})
    assert personas["anonimo"].get(bajar).status_code == 404
    assert personas["anonimo"].get(recibir).status_code == 200


def test_recibir_archivos_de_alguien_sin_cuenta(modulo, personas, carpeta):
    enlace = crear(personas["ana"], carpeta, tipo="subida", maximo="2")
    anonimo = personas["anonimo"]
    pagina = anonimo.get(enlace).get_data(as_text=True)
    assert "ana.txt" not in pagina and anonimo.get(enlace + "/zip").status_code == 404

    tres = [(io.BytesIO(b"x"), f"{n}.txt") for n in range(3)]
    anonimo.post(enlace + "/subir", data={"files": tres})
    assert len(consultar(modulo, "SELECT * FROM files")) == 2      # se pasaba: ninguno
    anonimo.post(enlace + "/subir", data={"files": [(io.BytesIO(b"regalo"), "../r.txt")]})
    fila = consultar(modulo, "SELECT f.*, u.username FROM files f JOIN users u ON u.id = uploader_id "
                             "ORDER BY f.id DESC LIMIT 1")[0]
    assert (fila["username"], fila["visibility"], fila["encrypted"], fila["folder_id"]) == ("ana", "private", 1, 1)
    assert personas["ana"].get(f"/download/{fila['id']}").data == b"regalo"
    assert anonimo.get(f"/download/{fila['id']}").status_code == 403
    assert consultar(modulo, "SELECT action FROM file_log ORDER BY id DESC LIMIT 2")[1]["action"] == "subida_enlace"


def test_recibir_respeta_la_cuota_del_dueno_y_devuelve_el_uso(modulo, personas, carpeta, monkeypatch):
    enlace = crear(personas["ana"], carpeta, tipo="subida", maximo="1")
    monkeypatch.setenv("USER_QUOTA_MB", "1")
    texto = personas["anonimo"].post(enlace + "/subir", data={"files": [(io.BytesIO(b"x" * 2 ** 20), "g.bin")]},
                                     follow_redirects=True).get_data(as_text=True)
    assert "no se ha podido guardar" in texto and "cuota" not in texto
    assert consultar(modulo, "SELECT uses FROM folder_links")[0]["uses"] == 0


def test_desactivar_los_enlaces_apaga_tambien_los_de_carpeta(personas, carpeta, monkeypatch):
    enlace = crear(personas["ana"], carpeta, tipo="descarga")
    monkeypatch.setenv("SHARE_LINKS_ENABLED", "false")
    assert personas["anonimo"].get(enlace).status_code == 404
    assert personas["ana"].get(carpeta).status_code == 404


def test_el_aviso_llega_a_la_pagina_y_no_se_lo_queda_la_peticion(personas, carpeta):
    enlace = crear(personas["ana"], carpeta, tipo="subida")
    respuesta = personas["anonimo"].post(
        enlace + "/subir", data={"files": [(io.BytesIO(b"x"), "x.txt")]},
        headers={"X-Requested-With": "XMLHttpRequest"})
    assert respuesta.get_json() == {"url": enlace}
    assert "1 archivo(s) enviado(s)" in personas["anonimo"].get(enlace).get_data(as_text=True)

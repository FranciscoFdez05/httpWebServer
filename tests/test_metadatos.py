"""Visor de metadatos con exiftool: lógica pura y endpoint /metadata.

exiftool no tiene por qué estar instalado donde corren los tests, así que la
lógica se prueba inyectando un ejecutor falso y el endpoint sustituyendo
metadatos.leerMetadatos. Un test aparte usa el exiftool real si existe.
"""

import json
import re
import subprocess

import pytest

import metadatos
from conftest import crear_usuario, entrar, subir


def _proceso(stdout: bytes = b"", stderr: bytes = b"", codigo: int = 0):
    return subprocess.CompletedProcess(args=[], returncode=codigo, stdout=stdout, stderr=stderr)


def _json(registro: dict) -> bytes:
    return json.dumps([registro]).encode("utf-8")


# ── Lógica pura ──────────────────────────────────────────────────────────────

def test_interpretar_oculta_ruta_y_grupos_del_sistema():
    salida = _json({
        "SourceFile": "/data/uploads/abc-uuid",
        "ExifTool:ExifToolVersion": 12.57,
        "System:FileName": "abc-uuid",
        "System:Directory": "/data/uploads",
        "File:FileType": "JPEG",
        "IFD0:Make": "Canon",
    })
    resultado = metadatos.interpretarSalida(salida)
    assert [(e.grupo, e.nombre, e.valor) for e in resultado.etiquetas] == [
        ("File", "FileType", "JPEG"),
        ("IFD0", "Make", "Canon"),
    ]
    assert resultado.recortado is False
    assert "abc-uuid" not in repr(resultado)


def test_interpretar_convierte_listas_y_numeros_a_texto():
    salida = _json({"XMP-dc:Subject": ["playa", "verano"], "EXIF:ISO": 100})
    valores = {e.nombre: e.valor for e in metadatos.interpretarSalida(salida).etiquetas}
    assert valores == {"Subject": "playa, verano", "ISO": "100"}


def test_interpretar_recorta_y_lo_indica():
    salida = _json({f"EXIF:Tag{i}": i for i in range(10)})
    resultado = metadatos.interpretarSalida(salida, maxEtiquetas=3)
    assert len(resultado.etiquetas) == 3
    assert resultado.recortado is True


def test_interpretar_sin_recorte_justo_en_el_limite():
    salida = _json({f"EXIF:Tag{i}": i for i in range(3)})
    assert metadatos.interpretarSalida(salida, maxEtiquetas=3).recortado is False


@pytest.mark.parametrize("salida", [b"no es json", b"[]", b"{}", b'["texto"]'])
def test_interpretar_salida_rara_es_lectura_fallida(salida):
    with pytest.raises(metadatos.LecturaFallida):
        metadatos.interpretarSalida(salida)


def test_leer_pasa_la_ruta_tras_el_separador_de_opciones():
    recibidos = {}

    def ejecutor(argumentos, timeout):
        recibidos["argumentos"] = list(argumentos)
        recibidos["timeout"] = timeout
        return _proceso(_json({"File:FileType": "PNG"}))

    metadatos.leerMetadatos("-ruta-rara", ejecutable="exiftool", timeout=5, ejecutor=ejecutor)
    argumentos = recibidos["argumentos"]
    # La ruta va después de "--": aunque empiece por "-" nunca es una opción.
    assert argumentos[0] == "exiftool"
    assert argumentos[-2:] == ["--", "-ruta-rara"]
    assert recibidos["timeout"] == 5


def test_leer_sin_exiftool():
    def ejecutor(argumentos, timeout):
        raise FileNotFoundError("exiftool")

    with pytest.raises(metadatos.ExiftoolNoDisponible):
        metadatos.leerMetadatos("x", ejecutor=ejecutor)


def test_leer_timeout_es_lectura_fallida():
    def ejecutor(argumentos, timeout):
        raise subprocess.TimeoutExpired(argumentos, timeout)

    with pytest.raises(metadatos.LecturaFallida, match="tardó"):
        metadatos.leerMetadatos("x", ejecutor=ejecutor)


def test_leer_codigo_de_error_con_salida_sigue_valiendo():
    """exiftool sale con 1 ante formatos desconocidos pero da los básicos."""
    def ejecutor(argumentos, timeout):
        return _proceso(_json({"File:FileSize": "3 bytes"}), b"Unknown file type", 1)

    resultado = metadatos.leerMetadatos("x", ejecutor=ejecutor)
    assert resultado.etiquetas[0].nombre == "FileSize"


def test_leer_sin_salida_es_lectura_fallida():
    def ejecutor(argumentos, timeout):
        return _proceso(b"", b"Error: File not found", 1)

    with pytest.raises(metadatos.LecturaFallida):
        metadatos.leerMetadatos("x", ejecutor=ejecutor)


# ── Endpoint ─────────────────────────────────────────────────────────────────

def _falso(ruta, ejecutable=None):
    return metadatos.ResultadoMetadatos(
        etiquetas=(metadatos.Etiqueta("IFD0", "Make", "Canon"),), recortado=False
    )


def test_endpoint_devuelve_las_etiquetas(modulo, monkeypatch):
    monkeypatch.setattr(modulo.metadatos, "leerMetadatos", _falso)
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    subir(cliente, "foto.jpg")

    respuesta = cliente.get("/metadata/1")
    assert respuesta.status_code == 200
    assert respuesta.get_json() == {
        "etiquetas": [{"grupo": "IFD0", "nombre": "Make", "valor": "Canon"}],
        "recortado": False,
    }


def test_endpoint_respeta_los_permisos(modulo, monkeypatch):
    monkeypatch.setattr(modulo.metadatos, "leerMetadatos", _falso)
    crear_usuario(modulo, "ana", "contrasena-larga")
    crear_usuario(modulo, "luis", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    subir(cliente, "privado.jpg")

    otro = modulo.app.test_client()
    assert otro.get("/metadata/1").status_code == 403
    entrar(otro, "luis", "contrasena-larga")
    assert otro.get("/metadata/1").status_code == 403
    assert cliente.get("/metadata/999").status_code == 404


def test_endpoint_publico_sin_sesion(modulo, monkeypatch):
    monkeypatch.setattr(modulo.metadatos, "leerMetadatos", _falso)
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    subir(cliente, "publico.jpg", visibility="public")

    assert modulo.app.test_client().get("/metadata/1").status_code == 200


@pytest.mark.parametrize("excepcion, codigo", [
    (metadatos.ExiftoolNoDisponible("falta"), 503),
    (metadatos.LecturaFallida("roto"), 422),
])
def test_endpoint_errores(modulo, monkeypatch, excepcion, codigo):
    def falla(ruta, ejecutable=None):
        raise excepcion

    monkeypatch.setattr(modulo.metadatos, "leerMetadatos", falla)
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    subir(cliente, "foto.jpg")

    respuesta = cliente.get("/metadata/1")
    assert respuesta.status_code == codigo
    assert respuesta.get_json()["error"] == excepcion.mensaje


def test_boton_solo_si_exiftool_esta_disponible(modulo, monkeypatch):
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    subir(cliente, "foto.jpg")

    monkeypatch.setattr(modulo, "EXIFTOOL_DISPONIBLE", False)
    assert b'data-action="exif"' not in cliente.get("/").data
    monkeypatch.setattr(modulo, "EXIFTOOL_DISPONIBLE", True)
    assert b'data-action="exif"' in cliente.get("/").data


def test_propiedades_piden_metadatos_si_hay_exiftool(modulo, monkeypatch):
    """El botón Propiedades lleva el id y si exiftool está, para cargarlos ahí."""
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    subir(cliente, "foto.jpg")

    monkeypatch.setattr(modulo, "EXIFTOOL_DISPONIBLE", True)
    cuerpo = cliente.get("/").get_data(as_text=True)
    assert 'id="props-exif-body"' in cuerpo
    assert re.search(r'data-action="props"\s+data-file-id="1"\s+data-exif="1"', cuerpo)

    monkeypatch.setattr(modulo, "EXIFTOOL_DISPONIBLE", False)
    assert 'data-exif=""' in cliente.get("/").get_data(as_text=True)


# ── exiftool real ────────────────────────────────────────────────────────────

@pytest.mark.skipif(not metadatos.disponible(), reason="exiftool no instalado")
def test_exiftool_real_lee_una_imagen(tmp_path):
    from PIL import Image

    ruta = tmp_path / "foto.png"
    Image.new("RGB", (4, 3)).save(ruta)
    valores = {e.nombre: e.valor for e in metadatos.leerMetadatos(str(ruta)).etiquetas}
    assert valores["FileType"] == "PNG"
    assert valores["ImageWidth"] == "4"
    assert "Directory" not in valores and "FileName" not in valores

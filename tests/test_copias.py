"""Copias de seguridad: que se restauran de verdad, y qué pasa cuando algo falla."""

import json
import os
import shutil
from datetime import datetime, timedelta, timezone

import pytest

import ajustes
import copias
import mantenimiento
from conftest import consultar, entrar, subir


@pytest.fixture
def destino(tmp_path, monkeypatch):
    ruta = tmp_path / "copias"
    monkeypatch.setenv("BACKUP_DIR", str(ruta))
    monkeypatch.setenv("MIN_FREE_DISK_MB", "0")
    return str(ruta)


def copiar(modulo, destino, conservar=7, sello=[0]):
    """Copia con un nombre distinto cada vez: el suyo tiene resolución de segundos."""
    sello[0] += 1
    copia = copias._crear(modulo.DATA_DIR, destino,
                          datetime(2030, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=sello[0]),
                          0, modulo.CLAVE_MAESTRA)
    copias._retirarAntiguas(destino, conservar)
    return copia


def test_ida_y_vuelta_completa(modulo, personas, destino):
    ana = personas["ana"]
    subir(ana, "privado.txt", b"secreto")
    subir(ana, "tirado.txt", b"en la papelera")
    ana.post("/delete/2")
    ajustes.guardar(modulo.DATA_DIR, {"backup_keep": 3})
    copia = copiar(modulo, destino)
    assert (copia.archivos, copia.faltan) == (2, 0)
    assert copias.verificar(destino, copia.nombre) == []
    contenido = [n for _, _, nombres in os.walk(destino) for n in nombres]
    assert "master_key" not in contenido

    # Un desastre: se pierde todo menos la clave.
    subir(ana, "posterior.txt", b"x")
    ana.post("/papelera/vaciar")
    ajustes.restablecer(modulo.DATA_DIR)
    anterior = copias.restaurar(modulo.DATA_DIR, destino, copia.nombre, modulo.CLAVE_MAESTRA)

    nuevo = modulo.app.test_client()
    entrar(nuevo, "ana", "contrasena-larga")
    assert nuevo.get("/download/1").data == b"secreto"
    nuevo.post("/papelera/2/restaurar")
    assert nuevo.get("/download/2").data == b"en la papelera"
    assert ajustes.valor("backup_keep", modulo.DATA_DIR) == 3
    assert len(consultar(modulo, "SELECT * FROM files")) == 2
    # Lo de antes se aparta, no se borra.
    assert len(os.listdir(os.path.join(anterior, "uploads"))) == 2


def test_lo_que_no_cambia_se_enlaza_y_lo_editado_se_copia(modulo, personas, destino):
    ana = personas["ana"]
    subir(ana, "igual.txt", b"igual")
    subir(ana, "cambia.txt", b"antes")
    primera, = [copiar(modulo, destino)]
    ana.post("/edit/2", data={"contenido": "ahora"})
    segunda = copiar(modulo, destino)

    def ruta(copia, fileId):
        nombre = consultar(modulo, "SELECT stored_name FROM files WHERE id = ?", fileId)[0][0]
        return os.path.join(destino, copia.nombre, "uploads", nombre)

    assert os.path.samefile(ruta(primera, 1), ruta(segunda, 1))
    assert not os.path.samefile(ruta(primera, 2), ruta(segunda, 2))
    # Borrar la primera no puede dañar la segunda, que comparte archivos.
    copias._retirarAntiguas(destino, 1)
    assert [c.nombre for c in copias.listar(destino)] == [segunda.nombre]
    assert copias.verificar(destino, segunda.nombre) == []


def test_sin_enlaces_duros_se_copia_entero(modulo, personas, destino, monkeypatch):
    subir(personas["ana"], "a.txt", b"x")
    copiar(modulo, destino)
    monkeypatch.setattr(copias, "_enlazar", lambda *a: False)
    assert copias.verificar(destino, copiar(modulo, destino).nombre) == []


def test_una_copia_danada_no_se_restaura(modulo, personas, destino):
    subir(personas["ana"], "a.txt", b"x")
    copia = copiar(modulo, destino)
    dentro = os.path.join(destino, copia.nombre, "uploads")
    with open(os.path.join(dentro, os.listdir(dentro)[0]), "ab") as f:
        f.write(b"!")
    antes = sorted(os.listdir(modulo.DATA_DIR))
    with pytest.raises(copias.ErrorCopia, match="Dañado"):
        copias.restaurar(modulo.DATA_DIR, destino, copia.nombre, modulo.CLAVE_MAESTRA)
    assert sorted(os.listdir(modulo.DATA_DIR)) == antes
    assert personas["ana"].get("/download/1").data == b"x"


def test_con_otra_clave_maestra_se_niega_salvo_que_se_insista(modulo, personas, destino):
    subir(personas["ana"], "a.txt", b"x")
    nombre = copiar(modulo, destino).nombre
    for clave in (None, b"0" * 32):
        with pytest.raises(copias.ErrorCopia, match="otra clave maestra"):
            copias.restaurar(modulo.DATA_DIR, destino, nombre, clave)
    copias.restaurar(modulo.DATA_DIR, destino, nombre, None, sinClave=True)


def test_un_manifiesto_manipulado_no_escribe_fuera(modulo, personas, destino):
    subir(personas["ana"], "a.txt", b"x")
    nombre = copiar(modulo, destino).nombre
    ruta = os.path.join(destino, nombre, copias.MANIFIESTO)
    datos = json.load(open(ruta, encoding="utf-8"))
    datos["archivos"]["../../fuera"] = {"bytes": 1, "mtime_ns": 0, "sha256": ""}
    json.dump(datos, open(ruta, "w", encoding="utf-8"))
    with pytest.raises(copias.ErrorCopia, match="Nombre no válido"):
        copias.restaurar(modulo.DATA_DIR, destino, nombre, modulo.CLAVE_MAESTRA)
    with pytest.raises(copias.ErrorCopia):
        copias.verificar(destino, "../datos")


def test_si_no_cabe_falla_sin_dejar_restos(modulo, personas, destino, monkeypatch):
    subir(personas["ana"], "a.txt", b"x")
    monkeypatch.setattr(copias.shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(10, 10, 0))
    with pytest.raises(copias.ErrorCopia, match="No cabe"):
        copias.crear(modulo.DATA_DIR, destino, 7, 1, None)
    assert os.listdir(destino) == []
    estado = copias.leerEstado(modulo.DATA_DIR)
    assert "No cabe" in estado["error"] and estado["en_curso"] is None


def test_cuando_toca():
    ahora = datetime(2030, 1, 10, tzinfo=timezone.utc)
    hace = lambda horas: (ahora - timedelta(hours=horas)).isoformat()
    assert not copias.toca({}, 0, ahora)
    assert copias.toca({}, 24, ahora)
    assert not copias.toca({"ultima_ok": hace(23)}, 24, ahora)
    assert copias.toca({"ultima_ok": hace(24)}, 24, ahora)
    assert not copias.toca({"ultima_ok": hace(48), "ultimo_fallo": hace(0.5)}, 24, ahora)


def test_pedirla_desde_la_web(modulo, personas, destino):
    assert personas["ana"].get("/admin/copias").status_code == 403
    assert personas["ana"].post("/admin/copias").status_code == 403
    mantenimiento.copiarSiToca(modulo.DATA_DIR)
    assert copias.listar(destino) == []         # automáticas desactivadas de fábrica

    subir(personas["ana"], "a.txt", b"x")
    personas["root"].post("/admin/copias")
    assert "a punto de empezar" in personas["root"].get("/admin/copias").get_data(as_text=True)
    mantenimiento.copiarSiToca(modulo.DATA_DIR)
    copia, = copias.listar(destino)
    assert copia.nombre in personas["root"].get("/admin/copias").get_data(as_text=True)
    mantenimiento.copiarSiToca(modulo.DATA_DIR)
    assert len(copias.listar(destino)) == 1


def test_linea_de_comandos(modulo, personas, destino, monkeypatch, capsys):
    subir(personas["ana"], "a.txt", b"x")
    nombre = copiar(modulo, destino).nombre
    monkeypatch.setenv("DATA_DIR", modulo.DATA_DIR)
    monkeypatch.setattr(copias, "_aplicacionEnMarcha", lambda: True)
    assert copias.main(["listar"]) == 0 and nombre in capsys.readouterr().out
    assert copias.main(["verificar", nombre]) == 0
    assert copias.main(["restaurar", nombre]) == 1
    assert "en marcha" in capsys.readouterr().err
    monkeypatch.setattr(copias, "_aplicacionEnMarcha", lambda: False)
    assert copias.main(["restaurar", nombre]) == 0

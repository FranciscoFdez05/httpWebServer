"""ZIP: contenido, nombres repetidos y que solo lleva lo que se puede ver."""

import io
import zipfile

import empaquetado
from conftest import subir


def _zip(respuesta):
    assert respuesta.status_code == 200, respuesta.status
    paquete = zipfile.ZipFile(io.BytesIO(respuesta.data))
    assert paquete.testzip() is None
    return {n: paquete.read(n) for n in paquete.namelist()}


def test_nombres_unicos():
    assert empaquetado.nombresUnicos(["a.txt", "A.txt", "a (2).txt", "../x", "a.txt"]) == [
        "a.txt", "A (2).txt", "a (2) (2).txt", ".._x", "a (3).txt"]


def test_carpeta_en_zip_descifra_y_omite_lo_ajeno(modulo, personas):
    ana, luis, root = personas["ana"], personas["luis"], personas["root"]
    ana.post("/folders", data={"nombre": "Fotos de año"})
    grande = b"z" * (3 * 1024 * 1024 + 5)
    for cliente, nombre, datos in ((ana, "a.txt", b"uno"), (ana, "a.txt", grande), (luis, "l.txt", b"luis")):
        subir(cliente, nombre, datos)
    subir(ana, "p.txt", b"publico", visibility="public")
    root.post("/bulk", data={"accion": "move", "file_ids": ["1", "2", "3", "4"], "carpeta": "1"})

    respuesta = ana.get("/folder/1/zip")
    assert "Fotos_de_ano.zip" in respuesta.headers["Content-Disposition"]
    assert sorted(_zip(respuesta).values()) == sorted([b"uno", grande, b"publico"])
    assert _zip(personas["anonimo"].get("/folder/1/zip")) == {"p.txt": b"publico"}
    assert ana.get("/folder/99/zip").status_code == 404


def test_seleccion_en_zip_solo_con_acceso(personas):
    subir(personas["ana"], "privado.txt", b"no")
    subir(personas["ana"], "publico.txt", b"si", visibility="public")
    assert _zip(personas["anonimo"].post("/zip", data={"file_ids": ["1", "2"]})) == {"publico.txt": b"si"}
    assert personas["luis"].post("/zip", data={"file_ids": ["1"]}).status_code == 302
    assert personas["luis"].post("/zip", data={"file_ids": ["x"]}).status_code == 302
    assert 'id="sel-todos"' in personas["anonimo"].get("/").get_data(as_text=True)

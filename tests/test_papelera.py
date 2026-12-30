"""Papelera: recuperar lo eliminado, con sus permisos, y que nadie más lo vea."""

import os
from datetime import datetime, timedelta, timezone

import mantenimiento
from conftest import consultar, subir


def _idDe(modulo, nombre):
    return consultar(modulo, "SELECT id FROM users WHERE username = ?", nombre)[0]["id"]


def test_eliminar_y_restaurar_conserva_id_permisos_carpeta_y_contenido(modulo, personas):
    luis = _idDe(modulo, "luis")
    subir(personas["ana"], "a.txt", b"secreto", visibility="private_select", compartir=(luis,))
    personas["ana"].post("/folders", data={"nombre": "Fotos"})
    personas["ana"].post("/bulk", data={"accion": "move", "file_ids": ["1"], "carpeta": "1"})

    personas["ana"].post("/delete/1")
    for quien in personas.values():
        assert quien.get("/download/1").status_code == 404
        assert quien.get("/preview/1").status_code == 404
    assert "a.txt" in personas["ana"].get("/papelera").get_data(as_text=True)

    personas["ana"].post("/papelera/1/restaurar")
    assert personas["luis"].get("/download/1").data == b"secreto"
    assert personas["anonimo"].get("/download/1").status_code == 403
    assert consultar(modulo, "SELECT folder_id FROM files WHERE id = 1")[0]["folder_id"] == 1
    assert consultar(modulo, "SELECT * FROM trash") == []


def test_la_papelera_de_otro_no_se_ve_ni_se_toca(modulo, personas):
    subir(personas["ana"], "a.txt", b"x", visibility="public")
    personas["ana"].post("/delete/1")
    assert "a.txt" not in personas["luis"].get("/papelera").get_data(as_text=True)
    for accion in ("restaurar", "borrar"):
        assert personas["luis"].post(f"/papelera/1/{accion}").status_code == 404
        assert personas["anonimo"].post(f"/papelera/1/{accion}").status_code == 302   # al login
    personas["luis"].post("/papelera/vaciar")
    assert len(consultar(modulo, "SELECT * FROM trash")) == 1


def test_borrar_de_la_papelera_lo_quita_del_disco(modulo, personas):
    for nombre in ("a.txt", "b.txt"):
        subir(personas["ana"], nombre, b"x")
    personas["ana"].post("/bulk", data={"accion": "delete", "file_ids": ["1", "2"]})
    assert len(os.listdir(modulo.UPLOAD_DIR)) == 2
    personas["ana"].post("/papelera/1/borrar")
    assert len(os.listdir(modulo.UPLOAD_DIR)) == 1
    personas["ana"].post("/papelera/vaciar")
    assert os.listdir(modulo.UPLOAD_DIR) == []


def test_eliminar_un_usuario_deja_sus_archivos_a_la_administracion(modulo, personas):
    subir(personas["ana"], "vivo.txt", b"uno")
    subir(personas["ana"], "tirado.txt", b"dos")
    personas["ana"].post("/delete/2")
    personas["root"].post("/admin", data={"action": "delete_user", "user_id": str(_idDe(modulo, "ana"))})

    assert consultar(modulo, "SELECT * FROM users WHERE username = 'ana'") == []
    assert len(consultar(modulo, "SELECT * FROM trash WHERE uploader_id IS NULL")) == 2
    assert "vivo.txt" not in personas["luis"].get("/papelera").get_data(as_text=True)
    personas["root"].post("/papelera/1/restaurar")
    assert personas["root"].get("/download/1").data == b"uno"


def test_lo_eliminado_cuenta_para_la_cuota(crear_app):
    from conftest import crear_usuario, entrar
    modulo = crear_app(USER_QUOTA_MB=1, MIN_FREE_DISK_MB=0)
    crear_usuario(modulo, "ana", "contrasena-larga")
    ana = modulo.app.test_client()
    entrar(ana, "ana", "contrasena-larga")
    subir(ana, "a.bin", b"x" * 700_000)
    ana.post("/delete/1")
    subir(ana, "b.bin", b"x" * 700_000)
    assert consultar(modulo, "SELECT * FROM files") == []
    ana.post("/papelera/vaciar")
    subir(ana, "b.bin", b"x" * 700_000)
    assert len(consultar(modulo, "SELECT * FROM files")) == 1


def test_el_mantenimiento_borra_solo_lo_caducado(modulo, personas):
    for nombre in ("viejo.txt", "nuevo.txt"):
        subir(personas["ana"], nombre, b"x")
    personas["ana"].post("/bulk", data={"accion": "delete", "file_ids": ["1", "2"]})
    hace31 = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    consultar(modulo, "UPDATE trash SET deleted_at = ? WHERE id = 1", hace31)

    mantenimiento.limpiar(modulo.DATA_DIR)
    assert [f["id"] for f in consultar(modulo, "SELECT id FROM trash")] == [2]
    assert [n.split("_", 1)[1] for n in os.listdir(modulo.UPLOAD_DIR)] == ["nuevo.txt"]


def test_restaurar_sin_archivo_en_disco_avisa(modulo, personas):
    subir(personas["ana"], "a.txt", b"x")
    personas["ana"].post("/delete/1")
    os.remove(os.path.join(modulo.UPLOAD_DIR, os.listdir(modulo.UPLOAD_DIR)[0]))
    texto = personas["ana"].post("/papelera/1/restaurar", follow_redirects=True).get_data(as_text=True)
    assert "ya no está en el disco" in texto
    assert consultar(modulo, "SELECT * FROM files") == []

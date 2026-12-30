"""Gestión de archivos: borrar, renombrar, editar texto, reemplazar y lotes.

Dos niveles: la lógica de gestion.py por sí sola (nombres, saltos de línea,
cuota, escritura atómica) y las rutas de app.py, donde lo que más importa es
quién puede hacer cada cosa y que un archivo privado nunca quede en claro en
el disco después de editarlo o reemplazarlo.
"""

import io
import os
import sqlite3

import pytest

import gestion
from conftest import crear_usuario, entrar, subir

MB = gestion.MB


# ── Lógica pura ──────────────────────────────────────────────────────────────

def test_nombre_valido_sanea_igual_que_la_subida():
    assert gestion.nombreValido("../../etc/informe final.pdf") == "etc_informe_final.pdf"
    assert gestion.nombreValido("  notas.md  ") == "notas.md"


@pytest.mark.parametrize("nombre", ["", "   ", "../..", "///"])
def test_nombre_que_queda_vacio_se_rechaza(nombre):
    with pytest.raises(gestion.ErrorGestion):
        gestion.nombreValido(nombre)


def test_nombre_demasiado_largo_se_rechaza():
    with pytest.raises(gestion.ErrorGestion):
        gestion.nombreValido("a" * (gestion.LONGITUD_MAXIMA_NOMBRE + 1))
    assert gestion.nombreValido("a" * gestion.LONGITUD_MAXIMA_NOMBRE)


def test_mime_se_deduce_del_nombre():
    assert gestion.mimeDeNombre("foto.png") == "image/png"
    assert gestion.mimeDeNombre("sin-extension") == gestion.MIME_POR_DEFECTO


@pytest.mark.parametrize("nombre, mime, esperado", [
    ("nota.txt", "text/plain", True),
    # .md no tiene tipo en la tabla de Windows: cuenta la extensión.
    ("leeme.md", "application/octet-stream", True),
    ("datos.json", "application/json", True),
    ("foto.png", "image/png", False),
    ("paquete.zip", "application/zip", False),
])
def test_tipos_editables(nombre, mime, esperado):
    assert gestion.esTipoTexto(nombre, mime) is esperado


def test_motivo_no_editable_por_tamano_y_por_tipo():
    assert gestion.motivoNoEditable("a.txt", "text/plain", 10, 100) is None
    assert gestion.motivoNoEditable("a.txt", "text/plain", 101, 100)
    assert gestion.motivoNoEditable("a.png", "image/png", 10, 100)


def test_decodificar_rechaza_binario_y_otras_codificaciones():
    with pytest.raises(gestion.ErrorGestion):
        gestion.decodificarTexto(b"abc\x00def")
    with pytest.raises(gestion.ErrorGestion):
        gestion.decodificarTexto("canción".encode("latin-1"))


def test_decodificar_conserva_el_bom():
    texto = gestion.decodificarTexto(b"\xef\xbb\xbfhola")
    assert gestion.textoParaGuardar(texto, b"\xef\xbb\xbfhola") == b"\xef\xbb\xbfhola"


def test_leer_texto_con_tope():
    texto, crudo = gestion.leerTexto(io.BytesIO(b"hola"), 4)
    assert (texto, crudo) == ("hola", b"hola")
    with pytest.raises(gestion.ErrorGestion):
        gestion.leerTexto(io.BytesIO(b"hola!"), 4)


def test_saltos_de_linea_del_navegador_se_adaptan_al_original():
    # El navegador manda CRLF siempre.
    assert gestion.textoParaGuardar("a\r\nb\r\n", b"x\ny\n") == b"a\nb\n"
    assert gestion.textoParaGuardar("a\r\nb", b"x\r\ny") == b"a\r\nb"
    # Un original sin saltos (o vacío) se queda en LF.
    assert gestion.textoParaGuardar("a\r\nb", b"") == b"a\nb"
    # CR sueltos (Mac antiguo) también se normalizan.
    assert gestion.textoParaGuardar("a\rb", b"x\ny") == b"a\nb"


def test_espacio_reducir_siempre_se_permite_aunque_se_este_por_encima():
    gestion.comprobarEspacio(anteriorBytes=5 * MB, nuevoBytes=4 * MB, usadoBytes=50 * MB,
                             cuotaMb=1, libreFinalMb=0, reservaMb=1024)


def test_espacio_cuota_superada():
    with pytest.raises(gestion.ErrorGestion, match="cuota"):
        gestion.comprobarEspacio(anteriorBytes=MB, nuevoBytes=2 * MB, usadoBytes=MB,
                                 cuotaMb=1, libreFinalMb=None, reservaMb=0)
    # Justo en el límite cabe.
    gestion.comprobarEspacio(anteriorBytes=0, nuevoBytes=MB, usadoBytes=0,
                             cuotaMb=1, libreFinalMb=None, reservaMb=0)


def test_espacio_reserva_de_disco():
    with pytest.raises(gestion.ErrorGestion, match="libres"):
        gestion.comprobarEspacio(anteriorBytes=0, nuevoBytes=1, usadoBytes=0,
                                 cuotaMb=0, libreFinalMb=1024, reservaMb=1024)
    gestion.comprobarEspacio(anteriorBytes=0, nuevoBytes=1, usadoBytes=0,
                             cuotaMb=0, libreFinalMb=None, reservaMb=1024)


def test_escribir_atomico_sustituye_y_aplica_preparar(tmp_path):
    (tmp_path / "f").write_bytes(b"viejo")
    vistos = []

    def preparar(ruta):
        vistos.append(open(ruta, "rb").read())
        with open(ruta, "ab") as f:
            f.write(b"+preparado")

    tamano = gestion.escribirAtomico(str(tmp_path), "f", b"nuevo", ".tmp-", preparar)
    assert tamano == len(b"nuevo")
    assert vistos == [b"nuevo"]
    assert (tmp_path / "f").read_bytes() == b"nuevo+preparado"
    assert sorted(os.listdir(tmp_path)) == ["f"]


def test_escribir_atomico_si_falla_no_toca_el_original_ni_deja_temporales(tmp_path):
    (tmp_path / "f").write_bytes(b"viejo")

    def falla(ruta):
        raise OSError("disco roto")

    with pytest.raises(OSError):
        gestion.escribirAtomico(str(tmp_path), "f", b"nuevo", ".tmp-", falla)
    assert (tmp_path / "f").read_bytes() == b"viejo"
    assert os.listdir(tmp_path) == ["f"]


def test_ids_de_formulario():
    assert gestion.idsDeFormulario(["3", "1", "3", "x", "", "-2", "²"]) == [1, 3]
    with pytest.raises(gestion.ErrorGestion):
        gestion.idsDeFormulario(["x"])
    with pytest.raises(gestion.ErrorGestion):
        gestion.idsDeFormulario(str(i) for i in range(gestion.MAX_IDS_LOTE + 1))


def test_accion_de_lote():
    assert gestion.accionDeLote("delete") == "delete"
    with pytest.raises(gestion.ErrorGestion):
        gestion.accionDeLote("chmod")


# ── Aplicación ───────────────────────────────────────────────────────────────

def _fila(modulo, file_id=1):
    db = sqlite3.connect(modulo.DB_PATH)
    db.row_factory = sqlite3.Row
    try:
        return db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    finally:
        db.close()


def _contar(modulo, consulta, parametros=()):
    db = sqlite3.connect(modulo.DB_PATH)
    try:
        return db.execute(consulta, parametros).fetchone()[0]
    finally:
        db.close()


def _en_disco(modulo, file_id=1):
    with open(os.path.join(modulo.UPLOAD_DIR, _fila(modulo, file_id)["stored_name"]), "rb") as f:
        return f.read()


def _cliente(modulo, usuario):
    cliente = modulo.app.test_client()
    entrar(cliente, usuario, "contrasena-larga")
    return cliente


@pytest.fixture
def usuarios(modulo):
    """ana y bea, sin privilegios; root (admin) lo crea conftest."""
    return {
        "ana": crear_usuario(modulo, "ana", "contrasena-larga"),
        "bea": crear_usuario(modulo, "bea", "contrasena-larga"),
    }


@pytest.fixture
def ana(modulo, usuarios):
    return _cliente(modulo, "ana")


@pytest.fixture
def bea(modulo, usuarios):
    return _cliente(modulo, "bea")


@pytest.fixture
def root(modulo):
    cliente = modulo.app.test_client()
    entrar(cliente, "root", "contrasena-de-instalacion")
    return cliente


# Borrar

def test_el_autor_borra_su_archivo(modulo, ana):
    subir(ana, "x.txt", b"hola")
    ruta = os.path.join(modulo.UPLOAD_DIR, _fila(modulo)["stored_name"])

    assert ana.post("/delete/1").status_code == 302
    assert _fila(modulo) is None
    # Sigue en el disco: está en la papelera (ver test_papelera.py).
    assert os.path.exists(ruta)


def test_otro_usuario_no_borra_y_el_admin_si(modulo, ana, bea, root):
    subir(ana, "x.txt", b"hola")
    assert bea.post("/delete/1").status_code == 403
    assert _fila(modulo) is not None
    assert root.post("/delete/1").status_code == 302
    assert _fila(modulo) is None


def test_sin_sesion_no_se_borra(modulo, ana):
    subir(ana, "x.txt", b"hola", visibility="public")
    assert modulo.app.test_client().post("/delete/1").status_code == 302  # al login
    assert _fila(modulo) is not None


# Página de edición

def test_pagina_de_edicion_muestra_el_texto_descifrado(modulo, ana):
    subir(ana, "nota.txt", b"contenido <b>privado</b>")
    assert _fila(modulo)["encrypted"] == 1

    html = ana.get("/edit/1").get_data(as_text=True)
    # Escapado: el contenido es ajeno y no puede interpretarse como HTML.
    assert "contenido &lt;b&gt;privado&lt;/b&gt;" in html


def test_pagina_de_edicion_conserva_la_primera_linea_en_blanco(modulo, ana):
    subir(ana, "nota.txt", b"\nsegunda")
    html = ana.get("/edit/1").get_data(as_text=True)
    # El parser descarta el primer salto tras <textarea>: hace falta otro.
    assert '>\n\nsegunda</textarea>' in html


def test_pagina_de_edicion_de_binario_no_ofrece_editor(modulo, ana):
    subir(ana, "foto.png", b"\x89PNG\x00\x00")
    html = ana.get("/edit/1").get_data(as_text=True)
    assert "<textarea" not in html
    assert "no se puede editar como texto" in html


def test_otro_usuario_no_entra_a_editar(modulo, ana, bea):
    subir(ana, "nota.txt", b"hola", visibility="public")
    assert bea.get("/edit/1").status_code == 403
    assert bea.post("/edit/1", data={"contenido": "pirata"}).status_code == 403
    assert bea.post("/rename/1", data={"nombre": "pirata.txt"}).status_code == 403
    assert _en_disco(modulo) == b"hola"


def test_archivo_inexistente_da_404(ana):
    assert ana.get("/edit/99").status_code == 404
    assert ana.post("/rename/99", data={"nombre": "a.txt"}).status_code == 404


# Guardar texto

def test_guardar_texto_privado_sigue_cifrado(modulo, ana):
    subir(ana, "nota.txt", b"version uno\n")
    ana.post("/edit/1", data={"contenido": "version dos\r\nmas larga\r\n"})

    fila = _fila(modulo)
    assert fila["encrypted"] == 1
    assert fila["size_bytes"] == len(b"version dos\nmas larga\n")
    assert fila["modified_at"]
    assert b"version dos" not in _en_disco(modulo)
    assert ana.get("/download/1").data == b"version dos\nmas larga\n"


def test_guardar_texto_publico_conserva_crlf(modulo, ana):
    subir(ana, "nota.bat", b"echo uno\r\n", visibility="public")
    ana.post("/edit/1", data={"contenido": "echo dos\r\necho tres"})
    assert _en_disco(modulo) == b"echo dos\r\necho tres"
    assert _fila(modulo)["encrypted"] == 0


def test_guardar_sin_cambios_no_toca_la_fecha(modulo, ana):
    subir(ana, "nota.txt", b"igual\n")
    respuesta = ana.post("/edit/1", data={"contenido": "igual\r\n"}, follow_redirects=True)
    assert "No había cambios" in respuesta.get_data(as_text=True)
    assert _fila(modulo)["modified_at"] is None


def test_no_se_guarda_texto_por_encima_del_tope(crear_app):
    modulo = crear_app(EDIT_MAX_KB=1)
    crear_usuario(modulo, "ana", "contrasena-larga")
    ana = _cliente(modulo, "ana")
    subir(ana, "nota.txt", b"corto")

    ana.post("/edit/1", data={"contenido": "x" * 2000})
    assert ana.get("/download/1").data == b"corto"


def test_archivo_mayor_que_el_tope_no_se_edita(crear_app):
    modulo = crear_app(EDIT_MAX_KB=1)
    crear_usuario(modulo, "ana", "contrasena-larga")
    ana = _cliente(modulo, "ana")
    subir(ana, "grande.txt", b"x" * 2000)
    assert "<textarea" not in ana.get("/edit/1").get_data(as_text=True)


def test_editar_respeta_la_cuota_del_autor(crear_app):
    modulo = crear_app(USER_QUOTA_MB=1, EDIT_MAX_KB=2048)
    crear_usuario(modulo, "ana", "contrasena-larga")
    ana = _cliente(modulo, "ana")
    original = b"a" * (900 * 1024)
    subir(ana, "nota.txt", original)

    respuesta = ana.post("/edit/1", data={"contenido": "a" * (1100 * 1024)},
                         follow_redirects=True)
    assert "cuota" in respuesta.get_data(as_text=True)
    assert ana.get("/download/1").data == original
    # Recortar sí se puede.
    ana.post("/edit/1", data={"contenido": "a"})
    assert ana.get("/download/1").data == b"a"


def test_editar_no_deja_temporales(modulo, ana):
    subir(ana, "nota.txt", b"uno")
    ana.post("/edit/1", data={"contenido": "dos"})
    assert len(os.listdir(modulo.UPLOAD_DIR)) == 1


# Renombrar

def test_renombrar_cambia_nombre_y_tipo_pero_no_el_disco(modulo, ana):
    subir(ana, "nota.txt", b"hola", visibility="public")
    storedAntes = _fila(modulo)["stored_name"]

    ana.post("/rename/1", data={"nombre": "foto.png"})
    fila = _fila(modulo)
    assert fila["original_name"] == "foto.png"
    assert fila["mime_type"] == "image/png"
    assert fila["stored_name"] == storedAntes
    assert "foto.png" in ana.get("/download/1").headers["Content-Disposition"]


def test_renombrar_sanea_el_nombre(modulo, ana):
    subir(ana, "nota.txt", b"hola")
    ana.post("/rename/1", data={"nombre": "../../trampa.html"})
    assert _fila(modulo)["original_name"] == "trampa.html"


def test_renombrar_a_vacio_no_cambia_nada(modulo, ana):
    subir(ana, "nota.txt", b"hola")
    respuesta = ana.post("/rename/1", data={"nombre": "///"}, follow_redirects=True)
    assert "no es válido" in respuesta.get_data(as_text=True)
    assert _fila(modulo)["original_name"] == "nota.txt"


# Reemplazar

def _reemplazar(cliente, nombre, contenido, file_id=1):
    return cliente.post(
        f"/replace/{file_id}",
        data={"file": (io.BytesIO(contenido), nombre)},
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def test_reemplazar_privado_conserva_cifrado_y_permisos(modulo, ana, bea, usuarios):
    subir(ana, "informe.pdf", b"%PDF-viejo", visibility="private_select",
          compartir=(usuarios["bea"],))
    _reemplazar(ana, "otro-nombre.pdf", b"%PDF-nuevo y mas largo")

    fila = _fila(modulo)
    assert fila["original_name"] == "informe.pdf"
    assert fila["encrypted"] == 1
    assert fila["size_bytes"] == len(b"%PDF-nuevo y mas largo")
    assert fila["modified_at"]
    assert b"%PDF-nuevo" not in _en_disco(modulo)
    assert bea.get("/download/1").data == b"%PDF-nuevo y mas largo"
    assert len(os.listdir(modulo.UPLOAD_DIR)) == 1


def test_reemplazar_con_otra_extension_se_rechaza(modulo, ana):
    subir(ana, "informe.pdf", b"%PDF-viejo", visibility="public")
    respuesta = _reemplazar(ana, "foto.png", b"\x89PNG")
    assert "misma extensión" in respuesta.get_data(as_text=True)
    assert _en_disco(modulo) == b"%PDF-viejo"
    assert len(os.listdir(modulo.UPLOAD_DIR)) == 1


def test_reemplazar_respeta_la_cuota(crear_app):
    modulo = crear_app(USER_QUOTA_MB=1)
    crear_usuario(modulo, "ana", "contrasena-larga")
    ana = _cliente(modulo, "ana")
    subir(ana, "datos.bin", b"a" * 10, visibility="public")

    respuesta = _reemplazar(ana, "datos.bin", b"b" * (2 * MB))
    assert "cuota" in respuesta.get_data(as_text=True)
    assert _en_disco(modulo) == b"a" * 10
    assert len(os.listdir(modulo.UPLOAD_DIR)) == 1


def test_otro_usuario_no_reemplaza(modulo, ana, bea):
    subir(ana, "nota.txt", b"hola", visibility="public")
    assert bea.post("/replace/1", data={"file": (io.BytesIO(b"x"), "nota.txt")},
                    content_type="multipart/form-data").status_code == 403
    assert _en_disco(modulo) == b"hola"


# Lotes

def test_lote_borra_solo_lo_propio(modulo, ana, bea):
    subir(ana, "a.txt", b"a")
    subir(bea, "b.txt", b"b", visibility="public")
    subir(ana, "c.txt", b"c")

    respuesta = ana.post("/bulk", data={"accion": "delete", "file_ids": ["1", "2", "3", "99"]},
                         follow_redirects=True)
    texto = respuesta.get_data(as_text=True)
    assert "2 archivo(s) eliminado(s)" in texto
    assert "Se omitieron 2" in texto
    assert _fila(modulo, 1) is None and _fila(modulo, 3) is None
    assert _fila(modulo, 2) is not None


def test_lote_admin_actua_sobre_todo(modulo, ana, bea, root):
    subir(ana, "a.txt", b"a")
    subir(bea, "b.txt", b"b")
    root.post("/bulk", data={"accion": "delete", "file_ids": ["1", "2"]})
    assert _contar(modulo, "SELECT COUNT(*) FROM files") == 0


def test_lote_publico_descifra_y_privado_cifra_conservando_compartidos(modulo, ana, bea, usuarios):
    subir(ana, "a.txt", b"contenido-a", visibility="private_select",
          compartir=(usuarios["bea"],))
    subir(ana, "b.txt", b"contenido-b")

    ana.post("/bulk", data={"accion": "public", "file_ids": ["1", "2"]})
    for fileId, datos in ((1, b"contenido-a"), (2, b"contenido-b")):
        assert _fila(modulo, fileId)["visibility"] == "public"
        assert _fila(modulo, fileId)["encrypted"] == 0
        assert _en_disco(modulo, fileId) == datos

    ana.post("/bulk", data={"accion": "private", "file_ids": ["1", "2"]})
    assert _fila(modulo, 1)["encrypted"] == 1
    assert b"contenido-a" not in _en_disco(modulo, 1)
    # bea seguía en la lista de a.txt y la conserva.
    assert bea.get("/download/1").data == b"contenido-a"
    assert bea.get("/download/2").status_code == 403


def test_lote_a_privado_revoca_los_enlaces(modulo, ana):
    subir(ana, "a.txt", b"a", visibility="public")
    assert ana.post("/share/1", data={"caducidad": "1h"}).status_code == 200
    assert _contar(modulo, "SELECT COUNT(*) FROM share_links") == 1

    ana.post("/bulk", data={"accion": "private", "file_ids": ["1"]})
    assert _contar(modulo, "SELECT COUNT(*) FROM share_links") == 0


@pytest.mark.parametrize("datos", [
    {"accion": "chmod", "file_ids": ["1"]},
    {"accion": "delete", "file_ids": []},
    {"accion": "delete", "file_ids": ["abc"]},
])
def test_lote_invalido_no_hace_nada(modulo, ana, datos):
    subir(ana, "a.txt", b"a")
    respuesta = ana.post("/bulk", data=datos)
    assert respuesta.status_code == 302
    assert _fila(modulo) is not None


def test_lote_sin_nada_propio(modulo, ana, bea):
    subir(ana, "a.txt", b"a", visibility="public")
    respuesta = bea.post("/bulk", data={"accion": "delete", "file_ids": ["1"]},
                         follow_redirects=True)
    assert "No tienes permiso" in respuesta.get_data(as_text=True)
    assert _fila(modulo) is not None


def test_columna_modified_at_se_anade_a_una_base_antigua(crear_app, tmp_path):
    # Una base creada por la versión anterior, sin la columna.
    modulo = crear_app()
    db = sqlite3.connect(modulo.DB_PATH)
    db.execute("ALTER TABLE files DROP COLUMN modified_at")
    db.commit()
    db.close()

    modulo.init_db()

    db = sqlite3.connect(modulo.DB_PATH)
    try:
        columnas = {fila[1] for fila in db.execute("PRAGMA table_info(files)")}
    finally:
        db.close()
    assert "modified_at" in columnas

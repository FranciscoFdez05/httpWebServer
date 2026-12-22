"""Carpetas: quién puede meter qué y dónde, y que agrupar no da ni quita acceso."""

import sqlite3

import pytest

import carpetas
from conftest import crear_usuario, entrar, subir

CLAVE = "contrasena-larga"


@pytest.fixture
def escena(modulo):
    """ana y luis con sesión, y root como administración."""
    crear_usuario(modulo, "ana", CLAVE)
    crear_usuario(modulo, "luis", CLAVE)
    clientes = {}
    for nombre, clave in (("ana", CLAVE), ("luis", CLAVE), ("root", "contrasena-de-instalacion")):
        clientes[nombre] = modulo.app.test_client()
        entrar(clientes[nombre], nombre, clave)
    clientes["anonimo"] = modulo.app.test_client()
    return clientes


def consulta(modulo, sql, *args):
    db = modulo.conectar(modulo.DB_PATH)
    try:
        return [tuple(f) for f in db.execute(sql, args)]
    finally:
        db.close()


def crear(modulo, cliente, nombre):
    assert cliente.post("/folders", data={"nombre": nombre}).status_code == 302
    return consulta(modulo, "SELECT MAX(id) FROM folders")[0][0]


def carpetaDe(modulo, fileId):
    return consulta(modulo, "SELECT folder_id FROM files WHERE id = ?", fileId)[0][0]


def mover(cliente, fileId, carpeta, **extra):
    return cliente.post("/bulk", data={
        "accion": "move", "file_ids": [str(fileId)], "carpeta": str(carpeta), **extra})


# ── Lógica pura ──────────────────────────────────────────────────────────────

def test_nombre_admite_espacios_y_tildes():
    assert carpetas.nombreValido("  Vacaciones   de  año ") == "Vacaciones de año"


@pytest.mark.parametrize("nombre", ["", "   ", "a\x00b", "a\u202eb", "a\u200bb",
                                    "a" * (carpetas.LONGITUD_MAXIMA_NOMBRE + 1)])
def test_nombres_rechazados(nombre):
    with pytest.raises(carpetas.ErrorCarpeta):
        carpetas.nombreValido(nombre)


# ── Quién mete qué y dónde ───────────────────────────────────────────────────

def test_cada_uno_mete_sus_archivos_en_sus_carpetas(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["ana"], "a.txt")
    mover(escena["ana"], 1, carpeta)
    assert carpetaDe(modulo, 1) == carpeta
    mover(escena["ana"], 1, "")
    assert carpetaDe(modulo, 1) is None


def test_no_se_mueve_un_archivo_ajeno(modulo, escena):
    subir(escena["ana"], "a.txt", visibility="public")
    carpeta = crear(modulo, escena["luis"], "Mías")
    mover(escena["luis"], 1, carpeta)
    assert carpetaDe(modulo, 1) is None


def test_no_se_mete_nada_en_una_carpeta_ajena(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["luis"], "b.txt")
    mover(escena["luis"], 1, carpeta)
    assert carpetaDe(modulo, 1) is None
    escena["luis"].post("/upload", data={"carpeta": str(carpeta)})
    assert consulta(modulo, "SELECT COUNT(*) FROM files") == [(1,)]


def test_la_administracion_mete_cualquier_archivo_en_cualquier_carpeta(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["luis"], "b.txt")
    mover(escena["root"], 1, carpeta)
    assert carpetaDe(modulo, 1) == carpeta


def test_sin_sesion_no_se_crea_ni_se_mueve(modulo, escena):
    subir(escena["ana"], "a.txt", visibility="public")
    anonimo = escena["anonimo"]
    assert "/login" in anonimo.post("/folders", data={"nombre": "X"}).headers["Location"]
    assert "/login" in mover(anonimo, 1, "").headers["Location"]
    assert consulta(modulo, "SELECT COUNT(*) FROM folders") == [(0,)]


@pytest.mark.parametrize("valor", ["999", "abc", "-1", "²", "9" * 40])
def test_carpeta_de_destino_no_valida(modulo, escena, valor):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["ana"], "a.txt")
    mover(escena["ana"], 1, carpeta)
    assert mover(escena["ana"], 1, valor).status_code == 302
    assert carpetaDe(modulo, 1) == carpeta


def test_subir_directamente_a_una_carpeta(modulo, escena):
    import io
    carpeta = crear(modulo, escena["ana"], "Fotos")
    assert " selected" in escena["ana"].get(f"/upload?carpeta={carpeta}").data.decode()
    respuesta = escena["ana"].post("/upload", data={
        "files": (io.BytesIO(b"x"), "a.txt"), "carpeta": str(carpeta)})
    assert respuesta.headers["Location"] == f"/folder/{carpeta}"
    assert carpetaDe(modulo, 1) == carpeta


# ── Ver ──────────────────────────────────────────────────────────────────────

def test_una_carpeta_no_da_acceso_a_su_contenido(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["ana"], "publico.txt", visibility="public")
    subir(escena["ana"], "secreto.txt")
    for fileId in (1, 2):
        mover(escena["ana"], fileId, carpeta)
    for quien in ("luis", "anonimo"):
        cuerpo = escena[quien].get(f"/folder/{carpeta}").data.decode()
        assert "publico.txt" in cuerpo and "secreto.txt" not in cuerpo
        assert "Eliminar carpeta" not in cuerpo
        assert escena[quien].get("/download/2").status_code == 403


def test_carpeta_sin_nada_visible_no_se_revela(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Proyecto oculto")
    subir(escena["ana"], "secreto.txt")
    mover(escena["ana"], 1, carpeta)
    for quien in ("luis", "anonimo"):
        assert escena[quien].get(f"/folder/{carpeta}").status_code == 404
        assert "Proyecto oculto" not in escena[quien].get("/").data.decode()
    assert "Proyecto oculto" in escena["root"].get("/").data.decode()


def test_la_portada_oculta_lo_que_esta_en_carpetas_pero_lo_deja_buscar(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["ana"], "dentro.txt")
    subir(escena["ana"], "fuera.txt")
    mover(escena["ana"], 1, carpeta)
    cuerpo = escena["ana"].get("/").data.decode()
    assert 'class="hidden" data-en-carpeta data-nombre="dentro.txt"' in cuerpo
    assert '<tr data-nombre="fuera.txt"' in cuerpo
    dentro = escena["ana"].get(f"/folder/{carpeta}").data.decode()
    assert '<tr data-nombre="dentro.txt"' in dentro and "fuera.txt" not in dentro


def test_ver_todos_junta_lo_de_dentro_y_lo_de_fuera(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["ana"], "dentro.txt")
    subir(escena["ana"], "fuera.txt", visibility="public")
    mover(escena["ana"], 1, carpeta)
    assert 'href="/all"' in escena["ana"].get("/").data.decode()
    cuerpo = escena["ana"].get("/all").data.decode()
    assert '<tr data-nombre="dentro.txt"' in cuerpo and '<tr data-nombre="fuera.txt"' in cuerpo
    assert f'class="file-carpeta" href="/folder/{carpeta}"' in cuerpo
    # Juntar no da acceso: los demás solo ven lo público.
    for quien in ("luis", "anonimo"):
        ajeno = escena[quien].get("/all").data.decode()
        assert "fuera.txt" in ajeno and "dentro.txt" not in ajeno and "Fotos" not in ajeno


def test_las_acciones_desde_ver_todos_vuelven_a_ver_todos(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["ana"], "a.txt")
    ana = escena["ana"]
    assert 'name="origen" value="todos"' in ana.get("/all").data.decode()
    assert mover(ana, 1, carpeta, origen="todos").headers["Location"] == "/all"
    for ruta in ("/strip_metadata/1", "/delete/1"):
        assert ana.post(ruta, data={"origen": "todos"}).headers["Location"] == "/all"


# ── Renombrar y eliminar ─────────────────────────────────────────────────────

def test_nombre_repetido_solo_choca_con_las_propias(modulo, escena):
    crear(modulo, escena["ana"], "Fotos")
    crear(modulo, escena["ana"], "fotos")
    crear(modulo, escena["luis"], "Fotos")
    assert consulta(modulo, "SELECT COUNT(*) FROM folders") == [(2,)]


def test_renombrar_y_eliminar_solo_dueno_o_administracion(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    assert escena["luis"].post(f"/folder/{carpeta}/rename", data={"nombre": "X"}).status_code == 404
    assert escena["luis"].post(f"/folder/{carpeta}/delete").status_code == 404
    escena["ana"].post(f"/folder/{carpeta}/rename", data={"nombre": "Viajes"})
    assert consulta(modulo, "SELECT name FROM folders") == [("Viajes",)]
    escena["root"].post(f"/folder/{carpeta}/delete", data={"confirmacion": "Viajes"})
    assert consulta(modulo, "SELECT COUNT(*) FROM folders") == [(0,)]


@pytest.mark.parametrize("escrito", [None, "", "Fotos", "fotos 2025", "Fotos 2025 x"])
def test_eliminar_exige_escribir_el_nombre(modulo, escena, escrito):
    carpeta = crear(modulo, escena["ana"], "Fotos 2025")
    datos = {} if escrito is None else {"confirmacion": escrito}
    respuesta = escena["ana"].post(f"/folder/{carpeta}/delete", data=datos)
    assert respuesta.headers["Location"] == f"/folder/{carpeta}"
    assert consulta(modulo, "SELECT COUNT(*) FROM folders") == [(1,)]


def test_confirmar_ignora_espacios_de_mas_y_la_forma_de_las_tildes():
    assert carpetas.confirmaNombre("Año nuevo", "  An\u0303o   nuevo ")


def test_eliminar_la_carpeta_conserva_los_archivos(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["ana"], "a.txt", b"hola")
    mover(escena["ana"], 1, carpeta)
    escena["ana"].post(f"/folder/{carpeta}/delete", data={"confirmacion": "Fotos"})
    assert carpetaDe(modulo, 1) is None
    assert escena["ana"].get("/download/1").data == b"hola"


def test_eliminar_al_dueno_conserva_los_archivos_ajenos(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    subir(escena["luis"], "b.txt", b"hola")
    mover(escena["root"], 1, carpeta)
    ana = consulta(modulo, "SELECT id FROM users WHERE username = 'ana'")[0][0]
    escena["root"].post("/admin", data={"action": "delete_user", "user_id": str(ana)})
    assert consulta(modulo, "SELECT COUNT(*) FROM folders") == [(0,)]
    assert escena["luis"].get("/download/1").data == b"hola"


def test_tras_sacar_el_ultimo_archivo_de_una_carpeta_ajena_se_vuelve_a_la_portada(modulo, escena):
    carpeta = crear(modulo, escena["ana"], "Fotos")
    for nombre in ("b.txt", "c.txt"):
        subir(escena["luis"], nombre)
    for fileId in (1, 2):
        mover(escena["root"], fileId, carpeta)
    luis = escena["luis"]
    assert mover(luis, 1, "", origen=str(carpeta)).headers["Location"] == f"/folder/{carpeta}"
    assert luis.post("/delete/2").headers["Location"] == "/"


# ── Migración ────────────────────────────────────────────────────────────────

def test_migra_una_base_de_datos_anterior(tmp_path):
    db = sqlite3.connect(tmp_path / "vieja.db")
    db.row_factory = sqlite3.Row
    db.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT);"
        "CREATE TABLE files (id INTEGER PRIMARY KEY, original_name TEXT);"
        "INSERT INTO files VALUES (1, 'a.txt');"
    )
    carpetas.migrar(db)
    carpetas.migrar(db)  # cada arranque la repite
    assert db.execute("SELECT folder_id FROM files").fetchone()[0] is None
    db.close()

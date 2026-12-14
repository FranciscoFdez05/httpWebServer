"""Enlaces temporales de descarga por QR.

Un fallo aquí no da un error visible: da un archivo a quien tiene un enlace que
ya no debería valer. Por eso se prueba cada forma de invalidar un enlace
(caducidad, revocación, borrado, archivo perdido, permisos restringidos,
función desactivada) y que el token no se quede escrito en ningún sitio.
"""

import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import enlaces
from conftest import crear_usuario, entrar, subir

PATRON_TOKEN = re.compile(r"/s/([A-Za-z0-9_-]{43})")
AHORA = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


# ── Lógica pura ───────────────────────────────────────────────────────────────

def test_token_aleatorio_y_largo():
    tokens = {enlaces.generarToken() for _ in range(50)}
    assert len(tokens) == 50
    assert all(len(t) == 43 for t in tokens)


def test_hash_estable_y_distinto_del_token():
    token = enlaces.generarToken()
    assert enlaces.hashToken(token) == enlaces.hashToken(token)
    assert enlaces.hashToken(token) != token
    assert len(enlaces.hashToken(token)) == 64


@pytest.mark.parametrize("caducidad", ["", "1y", "0", "15M", None])
def test_caducidad_fuera_de_la_lista(caducidad):
    with pytest.raises(enlaces.CaducidadNoValida):
        enlaces.duracionDe(caducidad)


@pytest.mark.parametrize("ruta, esperada", [
    ("/s/AbC-123_x", "/s/***"),
    ("/s/AbC-123_x/descargar", "/s/***/descargar"),
    ("/s/AbC-123_x/ver?x=1", "/s/***/ver?x=1"),
    ("/share/3", "/share/3"),
    ("/download/1/s/abc", "/download/1/s/abc"),
])
def test_ruta_sin_token(ruta, esperada):
    assert enlaces.rutaSinToken(ruta) == esperada


@pytest.mark.parametrize("antes, compartidosAntes, despues, compartidosDespues, restringe", [
    ("public", [], "private", [], True),
    ("public", [], "private", [2, 3], True),
    ("private", [2, 3], "private", [2], True),
    ("private", [2], "private", [], True),
    ("private", [], "private", [], False),
    ("private", [2], "private", [2, 3], False),
    ("private", [2], "public", [], False),
    ("public", [], "public", [], False),
])
def test_se_restringe_acceso(antes, compartidosAntes, despues, compartidosDespues, restringe):
    assert enlaces.seRestringeAcceso(antes, compartidosAntes, despues, compartidosDespues) is restringe


def test_origenes_sin_loopback_y_sin_duplicados():
    opciones = enlaces.opcionesDeOrigen(
        "http://localhost:7080",
        ["https://nas.casa:7433", "http://192.168.1.5:7080", "http://192.168.1.5:7080",
         "http://127.0.0.1:7080", "http://[::1]:7080"],
    )
    assert opciones == ["https://nas.casa:7433", "http://192.168.1.5:7080"]


def test_origen_actual_primero_si_sirve():
    opciones = enlaces.opcionesDeOrigen("http://192.168.1.9:7080", ["http://192.168.1.5:7080"])
    assert opciones[0] == "http://192.168.1.9:7080"


def test_solo_loopback_se_ofrece_antes_que_nada():
    assert enlaces.opcionesDeOrigen("http://localhost:7080", []) == ["http://localhost:7080"]
    assert enlaces.opcionesDeOrigen(None, []) == []


# ── Repositorio ───────────────────────────────────────────────────────────────

@pytest.fixture
def conexion():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT);
        CREATE TABLE files (id INTEGER PRIMARY KEY, original_name TEXT, stored_name TEXT);
        INSERT INTO users VALUES (1, 'ana');
        INSERT INTO files VALUES (1, 'a.txt', 'x_a.txt'), (2, 'b.txt', 'x_b.txt');
        """
    )
    db.executescript(enlaces.ESQUEMA)
    yield db
    db.close()


def test_guarda_el_hash_y_no_el_token(conexion):
    creado = enlaces.RepositorioEnlaces(conexion).crear(1, 1, "1h", AHORA)
    volcado = "\n".join(conexion.iterdump())
    assert creado.token not in volcado
    assert enlaces.hashToken(creado.token) in volcado
    assert creado.expiraEn == AHORA + timedelta(hours=1)


def test_vigente_hasta_que_caduca(conexion):
    repositorio = enlaces.RepositorioEnlaces(conexion)
    creado = repositorio.crear(1, 1, "15m", AHORA)
    fila = repositorio.vigentePorToken(creado.token, AHORA + timedelta(minutes=14))
    assert fila["original_name"] == "a.txt"
    assert repositorio.vigentePorToken(creado.token, AHORA + timedelta(minutes=15)) is None
    assert repositorio.vigentePorToken("otro" + creado.token, AHORA) is None


def test_revocar_exige_el_archivo_correcto(conexion):
    repositorio = enlaces.RepositorioEnlaces(conexion)
    creado = repositorio.crear(1, 1, "1h", AHORA)
    assert repositorio.revocar(creado.id, 2) is False
    assert repositorio.vigentePorToken(creado.token, AHORA) is not None
    assert repositorio.revocar(creado.id, 1) is True
    assert repositorio.vigentePorToken(creado.token, AHORA) is None


def test_crear_purga_los_caducados(conexion):
    repositorio = enlaces.RepositorioEnlaces(conexion)
    repositorio.crear(1, 1, "15m", AHORA)
    repositorio.crear(1, 1, "7d", AHORA + timedelta(hours=1))
    assert conexion.execute("SELECT COUNT(*) FROM share_links").fetchone()[0] == 1


def test_borrar_el_archivo_borra_sus_enlaces(conexion):
    repositorio = enlaces.RepositorioEnlaces(conexion)
    repositorio.crear(1, 1, "1h", AHORA)
    repositorio.crear(2, 1, "1h", AHORA)
    conexion.execute("DELETE FROM files WHERE id = 1")
    assert len(repositorio.vigentesDeFichero(1, AHORA)) == 0
    assert len(repositorio.vigentesDeFichero(2, AHORA)) == 1


def test_borrar_al_creador_no_revoca(conexion):
    repositorio = enlaces.RepositorioEnlaces(conexion)
    creado = repositorio.crear(1, 1, "1h", AHORA)
    conexion.execute("DELETE FROM users WHERE id = 1")
    vigentes = repositorio.vigentesDeFichero(1, AHORA)
    assert len(vigentes) == 1 and vigentes[0]["creator_name"] is None
    assert repositorio.vigentePorToken(creado.token, AHORA) is not None


# ── Aplicación ────────────────────────────────────────────────────────────────

def _con_archivo(modulo, visibility="private_me", nombre="nota.txt", contenido=b"hola mundo"):
    crear_usuario(modulo, "ana", "contrasena-larga")
    de_ana = modulo.app.test_client()
    entrar(de_ana, "ana", "contrasena-larga")
    subir(de_ana, nombre, contenido, visibility=visibility)
    return de_ana


def _crear_enlace(cliente, file_id=1, caducidad="1h"):
    respuesta = cliente.post(f"/share/{file_id}", data={"caducidad": caducidad})
    assert respuesta.status_code == 200
    return PATRON_TOKEN.search(respuesta.get_data(as_text=True)).group(1)


def _filas(modulo, consulta, parametros=()):
    db = modulo.conectar(modulo.DB_PATH)
    try:
        return db.execute(consulta, parametros).fetchall()
    finally:
        db.close()


def test_descarga_sin_sesion_de_un_privado_cifrado(modulo):
    de_ana = _con_archivo(modulo)
    respuesta = de_ana.post("/share/1", data={"caducidad": "1h"})
    html = respuesta.get_data(as_text=True)
    assert "data:image/svg+xml" in html
    token = PATRON_TOKEN.search(html).group(1)

    anonimo = modulo.app.test_client()
    assert anonimo.get("/download/1").status_code == 403
    pagina = anonimo.get(f"/s/{token}")
    assert pagina.status_code == 200
    assert b"nota.txt" in pagina.data
    assert "noindex" in pagina.headers["X-Robots-Tag"]

    descarga = anonimo.get(f"/s/{token}/descargar")
    assert descarga.status_code == 200
    assert descarga.data == b"hola mundo"
    assert "attachment" in descarga.headers["Content-Disposition"]
    assert descarga.headers["Content-Security-Policy"] == modulo.CSP_FICHEROS

    vista = anonimo.get(f"/s/{token}/ver")
    assert vista.status_code == 200 and vista.data == b"hola mundo"


def test_vista_previa_solo_de_tipos_seguros(modulo):
    de_ana = _con_archivo(modulo, nombre="pagina.html", contenido=b"<script>x</script>")
    token = _crear_enlace(de_ana)
    anonimo = modulo.app.test_client()
    assert anonimo.get(f"/s/{token}/ver").status_code == 415
    assert b"Ver en el navegador" not in anonimo.get(f"/s/{token}").data


def test_token_inventado_y_caducado_dan_404(modulo):
    de_ana = _con_archivo(modulo)
    token = _crear_enlace(de_ana)
    anonimo = modulo.app.test_client()
    assert anonimo.get("/s/" + "a" * 43).status_code == 404

    db = modulo.conectar(modulo.DB_PATH)
    db.execute("UPDATE share_links SET expires_at = ?",
               ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),))
    db.commit()
    db.close()
    for ruta in ("", "/descargar", "/ver"):
        assert anonimo.get(f"/s/{token}{ruta}").status_code == 404


def test_caducidad_no_permitida_no_crea_nada(modulo):
    de_ana = _con_archivo(modulo)
    respuesta = de_ana.post("/share/1", data={"caducidad": "365d"})
    assert respuesta.status_code == 302
    assert _filas(modulo, "SELECT * FROM share_links") == []


def test_revocar_corta_el_acceso(modulo):
    de_ana = _con_archivo(modulo)
    token = _crear_enlace(de_ana)
    linkId = _filas(modulo, "SELECT id FROM share_links")[0]["id"]
    assert de_ana.post(f"/share/1/revoke/{linkId}").status_code == 302
    assert modulo.app.test_client().get(f"/s/{token}").status_code == 404


def test_solo_el_dueno_y_el_admin_crean_enlaces(modulo):
    id_bea = crear_usuario(modulo, "bea", "contrasena-larga")
    crear_usuario(modulo, "ana", "contrasena-larga")
    de_ana = modulo.app.test_client()
    entrar(de_ana, "ana", "contrasena-larga")
    subir(de_ana, "compartido.txt", b"hola", visibility="private_select", compartir=(id_bea,))

    de_bea = modulo.app.test_client()
    entrar(de_bea, "bea", "contrasena-larga")
    assert de_bea.get("/download/1").status_code == 200
    assert de_bea.get("/share/1").status_code == 403
    assert de_bea.post("/share/1", data={"caducidad": "1h"}).status_code == 403

    anonimo = modulo.app.test_client()
    assert anonimo.post("/share/1", data={"caducidad": "1h"}).status_code == 302

    admin = modulo.app.test_client()
    entrar(admin, "root", "contrasena-de-instalacion")
    assert _crear_enlace(admin)


def test_no_se_revoca_el_enlace_de_otro_archivo(modulo):
    de_ana = _con_archivo(modulo)
    subir(de_ana, "otro.txt", b"otro")
    token = _crear_enlace(de_ana, file_id=1)
    linkId = _filas(modulo, "SELECT id FROM share_links")[0]["id"]
    de_ana.post(f"/share/2/revoke/{linkId}")
    assert modulo.app.test_client().get(f"/s/{token}").status_code == 200


def test_borrar_el_archivo_revoca(modulo):
    de_ana = _con_archivo(modulo)
    token = _crear_enlace(de_ana)
    admin = modulo.app.test_client()
    entrar(admin, "root", "contrasena-de-instalacion")
    admin.post("/delete/1")
    assert _filas(modulo, "SELECT * FROM share_links") == []
    assert modulo.app.test_client().get(f"/s/{token}").status_code == 404


def test_archivo_perdido_en_disco_revoca(modulo):
    de_ana = _con_archivo(modulo)
    token = _crear_enlace(de_ana)
    _crear_enlace(de_ana)
    guardado = _filas(modulo, "SELECT stored_name FROM files")[0]["stored_name"]
    os.remove(os.path.join(modulo.UPLOAD_DIR, guardado))
    assert modulo.app.test_client().get(f"/s/{token}").status_code == 404
    assert _filas(modulo, "SELECT * FROM share_links") == []


def test_restringir_permisos_revoca_y_ampliar_no(modulo):
    id_bea = crear_usuario(modulo, "bea", "contrasena-larga")
    de_ana = _con_archivo(modulo, visibility="public")
    token = _crear_enlace(de_ana)
    anonimo = modulo.app.test_client()

    # Ampliar (público sigue público) no toca el enlace.
    de_ana.post("/permissions/1", data={"visibility": "public"})
    assert anonimo.get(f"/s/{token}").status_code == 200

    # Pasar a privado lo revoca, aunque se comparta con alguien.
    de_ana.post("/permissions/1", data={"visibility": "private_select",
                                        "shared_users": [str(id_bea)]})
    assert anonimo.get(f"/s/{token}").status_code == 404

    # Añadir gente no revoca; quitar a alguien sí.
    token = _crear_enlace(de_ana)
    de_ana.post("/permissions/1", data={"visibility": "private_select",
                                        "shared_users": [str(id_bea)]})
    assert anonimo.get(f"/s/{token}").status_code == 200
    de_ana.post("/permissions/1", data={"visibility": "private_me"})
    assert anonimo.get(f"/s/{token}").status_code == 404


def test_desactivado_en_ajustes(crear_app):
    modulo = crear_app(SHARE_LINKS_ENABLED="false")
    de_ana = _con_archivo(modulo)
    assert de_ana.get("/share/1").status_code == 404
    assert b"/share/1" not in de_ana.get("/").data

    db = modulo.conectar(modulo.DB_PATH)
    creado = enlaces.RepositorioEnlaces(db).crear(1, 1, "1h", datetime.now(timezone.utc))
    db.close()
    assert modulo.app.test_client().get(f"/s/{creado.token}").status_code == 404


def test_activado_muestra_el_boton(modulo):
    de_ana = _con_archivo(modulo)
    assert b"/share/1" in de_ana.get("/").data


def test_el_token_no_queda_en_el_registro_ni_en_el_log(modulo, caplog):
    de_ana = _con_archivo(modulo)
    token = _crear_enlace(de_ana)
    anonimo = modulo.app.test_client()
    with caplog.at_level("INFO", logger="httpWebServer"):
        anonimo.get(f"/s/{token}")
        anonimo.get(f"/s/{token}/descargar")
    assert token not in caplog.text
    assert "/s/***/descargar" in caplog.text
    rutas = [f["path"] for f in _filas(modulo, "SELECT path FROM request_log")]
    assert "/s/***/descargar" in rutas
    assert not any(token in r for r in rutas)


def test_qr_con_ip_de_la_lan_desde_localhost(crear_app):
    modulo = crear_app(HOST_LAN_IPS="192.168.1.50")
    de_ana = _con_archivo(modulo)
    html = de_ana.post("/share/1", data={"caducidad": "1h"},
                       base_url="http://localhost:7080").get_data(as_text=True)
    assert "http://192.168.1.50:" in html
    assert "http://localhost" not in html


def test_host_manipulado_no_entra_en_el_qr(crear_app):
    modulo = crear_app(HOST_LAN_IPS="192.168.1.50")
    with modulo.app.test_request_context(
            "/share/1", environ_overrides={"HTTP_HOST": "evil\"><script>:7080"}):
        opciones = modulo._origenes_para_qr()
    assert opciones == ["http://192.168.1.50:7080"]

"""Registro de peticiones y archivos por IP, y bloqueo de direcciones."""

import io
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import accesos
from conftest import crear_usuario, entrar, subir

AHORA = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)
INTRUSO = {"REMOTE_ADDR": "192.168.1.66"}


@pytest.fixture
def conexion():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(accesos.ESQUEMA)
    yield db
    db.close()


@pytest.fixture
def administrador(modulo):
    cliente = modulo.app.test_client()
    entrar(cliente, "root", "contrasena-de-instalacion")
    return cliente


def peticion(ip="192.168.1.10", codigo=200, ruta="/"):
    return accesos.Peticion(ip, "ana", "GET", ruta, codigo, 5)


def bloquear(cliente, red, motivo=""):
    return cliente.post(
        "/admin/bloqueos", data={"accion": "bloquear", "red": red, "motivo": motivo},
        follow_redirects=True,
    ).data.decode()


# ── Lógica ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto, esperada", [
    ("192.168.1.50", "192.168.1.50/32"),
    (" 192.168.1.50/24 ", "192.168.1.0/24"),
    ("::ffff:192.168.1.50", "192.168.1.50/32"),
    ("2001:db8::1", "2001:db8::1/128"),
])
def test_validar_red_normaliza(texto, esperada):
    assert str(accesos.validarRed(texto, "10.0.0.2")) == esperada


@pytest.mark.parametrize("texto", [
    "", "hola", "192.168.1.999", "10.0.0.2", "10.0.0.0/8", "0.0.0.0/0",
    "127.0.0.1", "::1", "::/0",
])
def test_validar_red_rechaza_lo_invalido_lo_propio_y_localhost(texto):
    with pytest.raises(accesos.ErrorBloqueo):
        accesos.validarRed(texto, "10.0.0.2")


def test_el_bloqueo_alcanza_a_la_ipv4_sobre_ipv6():
    redes = [accesos.validarRed("192.168.1.0/24", None)]
    assert accesos.estaBloqueada("::ffff:192.168.1.7", redes)
    assert not accesos.estaBloqueada("192.168.2.7", redes)
    assert not accesos.estaBloqueada("desconocida", redes)


def test_el_historial_caduca_por_fecha_y_por_numero(conexion, monkeypatch):
    repositorio = accesos.RepositorioPeticiones(conexion)
    repositorio.registrar(peticion(), AHORA - timedelta(days=accesos.DIAS_HISTORIAL, minutes=1))
    repositorio.registrar(peticion(), AHORA)
    assert repositorio.contar() == 1

    monkeypatch.setattr(accesos, "MAX_PETICIONES", 3)
    for _ in range(5):
        repositorio.registrar(peticion(), AHORA)
    assert repositorio.contar() == 3


def test_resumen_y_filtro_por_ip(conexion):
    repositorio = accesos.RepositorioPeticiones(conexion)
    repositorio.registrar(peticion(), AHORA)
    repositorio.registrar(peticion(codigo=404), AHORA)
    repositorio.registrar(peticion(ip="192.168.1.20"), AHORA + timedelta(seconds=1))
    resumen = [(f["ip"], f["total"], f["errores"]) for f in repositorio.resumenPorIp()]
    assert resumen == [("192.168.1.20", 1, 0), ("192.168.1.10", 2, 1)]
    assert repositorio.contar("192.168.1.10") == 2
    assert [f["status"] for f in repositorio.listar("192.168.1.10")] == [404, 200]


# ── Interfaz ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ruta", ["/admin/registro", "/admin/bloqueos"])
def test_solo_para_administradores(modulo, ruta):
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    assert cliente.get(ruta).status_code == 302
    entrar(cliente, "ana", "contrasena-larga")
    assert cliente.get(ruta).status_code == 403


def test_el_registro_muestra_las_peticiones_de_cada_direccion(modulo, administrador):
    modulo.app.test_client().get("/no-existe", environ_base=INTRUSO)
    cuerpo = administrador.get("/admin/registro?ip=192.168.1.66").data.decode()
    assert "/no-existe" in cuerpo and "404" in cuerpo
    assert "1 en total" in cuerpo


def test_el_registro_escapa_la_ruta(modulo, administrador):
    modulo.app.test_client().get("/<script>alert(1)</script>", environ_base=INTRUSO)
    cuerpo = administrador.get("/admin/registro").data.decode()
    assert "<script>alert(1)" not in cuerpo
    assert "&lt;script&gt;alert(1)" in cuerpo


def test_lo_automatico_no_se_registra(administrador):
    for ruta in ("/api/health", "/api/ping", "/api/estado", "/static/app.js"):
        administrador.get(ruta, environ_base=INTRUSO)
    assert "0 en total" in administrador.get("/admin/registro?ip=192.168.1.66").data.decode()


@pytest.mark.parametrize("pagina, esperada", [("0", 1), ("2", 2), ("99", 2), ("x", 1)])
def test_paginacion(modulo, administrador, monkeypatch, pagina, esperada):
    monkeypatch.setattr(accesos, "PETICIONES_POR_PAGINA", 2)
    for _ in range(3):
        modulo.app.test_client().get("/login", environ_base=INTRUSO)
    cuerpo = administrador.get(f"/admin/registro?ip=192.168.1.66&pagina={pagina}").data.decode()
    assert f"Página {esperada} de 2" in cuerpo


def test_bloquear_y_desbloquear(modulo, administrador):
    intruso = modulo.app.test_client()
    intruso.post(
        "/login", data={"username": "root", "password": "contrasena-de-instalacion"},
        environ_base=INTRUSO,
    )
    assert intruso.get("/admin/registro", environ_base=INTRUSO).status_code == 200

    assert "192.168.1.66 bloqueada" in bloquear(administrador, "192.168.1.66", "pruebas")
    # Con la sesión abierta también, y en los estáticos.
    assert intruso.get("/", environ_base=INTRUSO).status_code == 403
    assert intruso.get("/static/app.js", environ_base=INTRUSO).status_code == 403
    assert intruso.get("/api/health", environ_base=INTRUSO).status_code == 200
    assert administrador.get("/").status_code == 200
    assert "ya estaba bloqueada" in bloquear(administrador, "192.168.1.66")

    administrador.post("/admin/bloqueos", data={"accion": "desbloquear", "red": "192.168.1.66"})
    assert intruso.get("/", environ_base=INTRUSO).status_code == 200


def test_no_se_puede_bloquear_la_propia_direccion(modulo):
    cliente = modulo.app.test_client()
    cliente.post(
        "/login", data={"username": "root", "password": "contrasena-de-instalacion"},
        environ_base=INTRUSO,
    )
    cuerpo = cliente.post(
        "/admin/bloqueos", data={"accion": "bloquear", "red": "192.168.1.0/24"},
        environ_base=INTRUSO,
    ).data.decode()
    assert "incluye tu propia dirección" in cuerpo
    assert "No hay ninguna dirección bloqueada" in cuerpo


def test_a_una_direccion_bloqueada_no_se_le_lee_la_subida(modulo, monkeypatch):
    modulo.app.config["WTF_CSRF_ENABLED"] = True
    with modulo.app.app_context():
        accesos.RepositorioBloqueos(modulo.get_db()).bloquear(
            accesos.validarRed("192.168.1.66", None), "", AHORA)
    leidos = []
    monkeypatch.setattr(
        modulo.PeticionConSubidaDirecta, "_get_file_stream",
        lambda self, *args, **kwargs: leidos.append(1) or io.BytesIO(),
    )
    respuesta = modulo.app.test_client().post(
        "/upload", data={"files": (io.BytesIO(b"x"), "a.txt")}, environ_base=INTRUSO)
    assert respuesta.status_code == 403
    assert leidos == []


def test_un_fallo_del_registro_no_rompe_la_respuesta(administrador, monkeypatch):
    def falla(*args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(accesos.RepositorioPeticiones, "registrar", falla)
    assert administrador.get("/").status_code == 200


def test_el_registro_no_confirma_el_trabajo_a_medias_de_una_vista(modulo, monkeypatch):
    modulo.app.config["PROPAGATE_EXCEPTIONS"] = False

    def vistaRota():
        modulo.get_db().execute(
            "INSERT INTO login_attempts (ip, attempted_at) VALUES ('a-medias', '')")
        raise RuntimeError("fallo a mitad")

    monkeypatch.setitem(modulo.app.view_functions, "index", vistaRota)
    assert modulo.app.test_client().get("/").status_code == 500
    with modulo.app.app_context():
        db = modulo.get_db()
        assert db.execute("SELECT 1 FROM login_attempts WHERE ip = 'a-medias'").fetchone() is None
        assert accesos.RepositorioPeticiones(db).listar()[0]["status"] == 500


# ── Salida de emergencia ──────────────────────────────────────────────────────

def test_desbloquear_desde_la_linea_de_comandos(modulo, administrador, capsys):
    bloquear(administrador, "192.168.1.0/24", "toda la red")
    assert accesos.main(["listar"]) == 0
    assert "192.168.1.0/24\ttoda la red" in capsys.readouterr().out
    assert accesos.main(["desbloquear", "192.168.1.0/24"]) == 0
    assert accesos.main(["desbloquear", "192.168.1.0/24"]) == 1
    assert modulo.app.test_client().get("/login", environ_base=INTRUSO).status_code == 200


def test_la_linea_de_comandos_no_crea_una_base_de_datos(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert accesos.main(["listar"]) == 1
    assert not (tmp_path / "app.db").exists()


# ── Archivos ──────────────────────────────────────────────────────────────────

def movimiento(ip="192.168.1.10", archivo="a.txt"):
    return accesos.Movimiento(ip, "ana", accesos.ACCION_SUBIDA, archivo, 5)


def movimientosDe(modulo):
    """Movimientos guardados, del más antiguo al más reciente."""
    with modulo.app.app_context():
        filas = accesos.RepositorioArchivos(modulo.get_db()).listar()
        return [(f["ip"], f["username"], f["action"], f["file_name"], f["size_bytes"])
                for f in reversed(filas)]


def test_el_historial_de_archivos_caduca_por_fecha_y_por_numero(conexion, monkeypatch):
    repositorio = accesos.RepositorioArchivos(conexion)
    caducado = AHORA - timedelta(days=accesos.DIAS_HISTORIAL_ARCHIVOS, minutes=1)
    repositorio.registrar([movimiento()], caducado)
    repositorio.registrar([movimiento()], AHORA)
    assert repositorio.contar() == 1

    monkeypatch.setattr(accesos, "MAX_MOVIMIENTOS", 3)
    repositorio.registrar([movimiento(archivo=f"{n}.txt") for n in range(5)], AHORA)
    assert [f["file_name"] for f in repositorio.listar()] == ["4.txt", "3.txt", "2.txt"]


@pytest.mark.parametrize("visibility", ["public", "private_me"])
def test_se_apuntan_subida_y_descarga_y_sobreviven_al_borrado(modulo, administrador, visibility):
    subir(administrador, "nota.txt", b"hola", visibility=visibility, desde="192.168.1.66")
    assert administrador.get("/download/1", environ_base=INTRUSO).data == b"hola"
    administrador.post("/delete/1")
    esperados = [
        ("192.168.1.66", "root", "subida", "nota.txt", 4),
        ("192.168.1.66", "root", "descarga", "nota.txt", 4),
    ]
    assert movimientosDe(modulo) == esperados
    cuerpo = administrador.get("/admin/registro").data.decode()
    assert "nota.txt" in cuerpo and "Movimientos: 2." in cuerpo
    assert "Movimientos: 0." in administrador.get("/admin/registro?ip=10.0.0.9").data.decode()


def test_una_subida_multiple_apunta_cada_archivo(modulo, administrador):
    administrador.post("/upload", data={
        "files": [(io.BytesIO(b"1"), "a.txt"), (io.BytesIO(b"22"), "b.txt")],
        "visibility": "public",
    }, content_type="multipart/form-data")
    assert [m[3:] for m in movimientosDe(modulo)] == [("a.txt", 1), ("b.txt", 2)]


def test_se_apunta_el_reemplazo(modulo, administrador):
    subir(administrador, "nota.txt", b"hola")
    administrador.post("/replace/1", data={"file": (io.BytesIO(b"hola otra vez"), "x.txt")},
                       content_type="multipart/form-data")
    assert movimientosDe(modulo)[-1][2:] == ("reemplazo", "nota.txt", 13)


def test_se_apunta_la_descarga_por_enlace_sin_sesion(modulo, administrador):
    subir(administrador, "nota.txt", b"hola")
    with modulo.app.app_context():
        db = modulo.get_db()
        token = modulo.enlaces.RepositorioEnlaces(db).crear(
            1, 1, "1h", modulo.ahora()).token
    anonimo = modulo.app.test_client()
    anonimo.get(f"/s/{token}", environ_base=INTRUSO)
    anonimo.get(f"/s/{token}/descargar", environ_base=INTRUSO)
    assert movimientosDe(modulo)[1:] == [
        ("192.168.1.66", "", "descarga_enlace", "nota.txt", 4)]


@pytest.mark.parametrize("visibility", ["public", "private_me"])
def test_una_descarga_por_trozos_cuenta_una_vez(modulo, administrador, visibility):
    subir(administrador, "nota.txt", b"0123456789", visibility=visibility)
    for rango in ("bytes=0-4", "bytes=5-9"):
        assert administrador.get("/download/1", headers={"Range": rango}).status_code == 206
    administrador.head("/download/1")
    assert [m[2] for m in movimientosDe(modulo)] == ["subida", "descarga"]


def test_no_se_apunta_lo_denegado_ni_la_vista_previa(modulo, administrador):
    subir(administrador, "nota.txt", b"hola")
    assert modulo.app.test_client().get("/download/1").status_code == 403
    assert administrador.get("/preview/1").status_code == 200
    assert [m[2] for m in movimientosDe(modulo)] == ["subida"]


def test_un_fallo_al_apuntar_no_rompe_la_subida_ni_la_descarga(administrador, monkeypatch):
    def falla(*args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(accesos.RepositorioArchivos, "registrar", falla)
    subir(administrador, "nota.txt", b"hola")
    assert administrador.get("/download/1").data == b"hola"


def test_la_paginacion_de_archivos_es_independiente(administrador, monkeypatch):
    monkeypatch.setattr(accesos, "MOVIMIENTOS_POR_PAGINA", 2)
    for nombre in ("uno.txt", "dos.txt", "tres.txt"):
        subir(administrador, nombre)
    cuerpo = administrador.get("/admin/registro?pagina_archivos=2").data.decode()
    assert "Página 2 de 2" in cuerpo
    assert "uno.txt" in cuerpo and "tres.txt" not in cuerpo

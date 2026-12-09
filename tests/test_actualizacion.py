"""Actualizar desde la web: canal de ficheros con el vigilante y endpoints."""

import json
import os
from datetime import datetime

import pytest

import actualizacion
from conftest import crear_usuario, entrar

AHORA = 1_800_000_000.0


def _canal(tmp_path, ahora=AHORA, **plazos):
    directorio = tmp_path / "actualizacion"
    directorio.mkdir(exist_ok=True)
    canal = actualizacion.CanalActualizacion(
        str(directorio), actualizacion.Plazos(**plazos), reloj=lambda: ahora
    )
    return canal, directorio


def _latido(directorio, haceS, ahora=AHORA):
    ruta = directorio / actualizacion.ARCHIVO_LATIDO
    ruta.touch()
    os.utime(ruta, (ahora - haceS, ahora - haceS))


def _iso(instante):
    return datetime.fromtimestamp(instante).astimezone().isoformat(timespec="seconds")


# ── Canal ────────────────────────────────────────────────────────────────────

def test_sin_nada_el_vigilante_no_esta_activo(tmp_path):
    canal, _ = _canal(tmp_path)
    estado = canal.estado()
    assert estado["vigilanteActivo"] is False
    assert estado["latidoHaceS"] is None
    assert estado["pendiente"] is False
    assert estado["enMarcha"] is False
    assert estado["ultimo"] is None and estado["fase"] is None


def test_directorio_inexistente_no_falla(tmp_path):
    canal = actualizacion.CanalActualizacion(str(tmp_path / "no-existe"))
    assert canal.estado()["vigilanteActivo"] is False


def test_latido_reciente_y_antiguo(tmp_path):
    canal, directorio = _canal(tmp_path, latidoMaximoS=300)
    _latido(directorio, 60)
    assert canal.estado()["vigilanteActivo"] is True
    assert canal.estado()["latidoHaceS"] == 60
    _latido(directorio, 301)
    assert canal.estado()["vigilanteActivo"] is False


def test_solicitar_escribe_la_peticion(tmp_path):
    canal, directorio = _canal(tmp_path)
    _latido(directorio, 10)

    estado = canal.solicitar("2.0.0", "root")

    datos = json.loads((directorio / actualizacion.ARCHIVO_SOLICITUD).read_text("utf-8"))
    assert datos["version"] == "2.0.0"
    assert datos["usuario"] == "root"
    assert datetime.fromisoformat(datos["momento"]).timestamp() == AHORA
    assert estado["pendiente"] is True
    # Sin temporales olvidados en el volumen.
    assert sorted(p.name for p in directorio.iterdir()) == ["latido", "solicitud.json"]


def test_solicitar_sin_vigilante_se_rechaza(tmp_path):
    canal, directorio = _canal(tmp_path)
    with pytest.raises(actualizacion.VigilanteAusente):
        canal.solicitar("2.0.0", "root")
    assert not (directorio / actualizacion.ARCHIVO_SOLICITUD).exists()


def test_doble_peticion_se_rechaza(tmp_path):
    canal, directorio = _canal(tmp_path)
    _latido(directorio, 10)
    canal.solicitar("2.0.0", "root")
    with pytest.raises(actualizacion.ActualizacionEnCurso):
        canal.solicitar("2.0.0", "otro")


def test_peticion_caducada_admite_otra(tmp_path):
    canal, directorio = _canal(tmp_path, esperaMaximaS=600)
    _latido(directorio, 10)
    (directorio / actualizacion.ARCHIVO_SOLICITUD).write_text(
        json.dumps({"momento": _iso(AHORA - 601)}), "utf-8"
    )
    assert canal.estado()["pendiente"] is False
    canal.solicitar("2.0.0", "root")


def test_en_marcha_bloquea_hasta_el_plazo(tmp_path):
    canal, directorio = _canal(tmp_path, esperaMaximaS=600)
    _latido(directorio, 10)
    rutaEstado = directorio / actualizacion.ARCHIVO_ESTADO

    rutaEstado.write_text(json.dumps({"estado": "en_marcha", "momento": _iso(AHORA - 30)}), "utf-8")
    assert canal.estado()["enMarcha"] is True
    with pytest.raises(actualizacion.ActualizacionEnCurso):
        canal.solicitar("2.0.0", "root")

    rutaEstado.write_text(json.dumps({"estado": "en_marcha", "momento": _iso(AHORA - 601)}), "utf-8")
    assert canal.estado()["enMarcha"] is False


def test_en_marcha_sin_fecha_legible_no_bloquea(tmp_path):
    canal, directorio = _canal(tmp_path)
    (directorio / actualizacion.ARCHIVO_ESTADO).write_text(
        json.dumps({"estado": "en_marcha", "momento": "ayer"}), "utf-8"
    )
    assert canal.estado()["enMarcha"] is False


def test_fecha_del_host_con_zona_sin_dos_puntos(tmp_path):
    # Por si el `date` del host no lleva los dos puntos en la zona.
    canal, directorio = _canal(tmp_path)
    marca = datetime.fromtimestamp(AHORA - 30).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
    (directorio / actualizacion.ARCHIVO_ESTADO).write_text(
        json.dumps({"estado": "en_marcha", "momento": marca}), "utf-8"
    )
    assert canal.estado()["enMarcha"] is True


@pytest.mark.parametrize("contenido", [b"", b"{a medias", b"[1, 2]", b"\xff\xfe basura"])
def test_ficheros_estropeados_no_tumban_el_estado(tmp_path, contenido):
    canal, directorio = _canal(tmp_path)
    for nombre in (actualizacion.ARCHIVO_ESTADO, actualizacion.ARCHIVO_FASE,
                   actualizacion.ARCHIVO_SOLICITUD):
        (directorio / nombre).write_bytes(contenido)
    estado = canal.estado()
    assert estado["ultimo"] is None and estado["fase"] is None and estado["solicitud"] is None


def test_detalle_con_caracteres_de_control_se_lee(tmp_path):
    canal, directorio = _canal(tmp_path)
    (directorio / actualizacion.ARCHIVO_ESTADO).write_bytes(
        b'{"estado": "fallo", "codigo": 1, "detalle": "linea\x01rara"}'
    )
    assert canal.estado()["ultimo"]["estado"] == "fallo"


# ── Endpoints ────────────────────────────────────────────────────────────────

def _comoAdmin(modulo):
    cliente = modulo.app.test_client()
    entrar(cliente, "root", "contrasena-de-instalacion")
    return cliente


def _vigilanteVivo(modulo):
    directorio = modulo.ACTUALIZACION.directorio
    os.makedirs(directorio, exist_ok=True)
    open(os.path.join(directorio, actualizacion.ARCHIVO_LATIDO), "w").close()
    return directorio


def _publicada(monkeypatch, modulo, version):
    monkeypatch.setattr(modulo, "version_publicada", lambda forzar=False: version)


def test_endpoints_piden_sesion(cliente):
    assert cliente.get("/api/actualizacion").status_code == 302
    assert cliente.post("/api/actualizacion").status_code == 302


def test_endpoints_solo_para_admin(modulo):
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    assert cliente.get("/api/actualizacion").status_code == 403
    assert cliente.post("/api/actualizacion").status_code == 403


def test_get_devuelve_el_estado(modulo):
    respuesta = _comoAdmin(modulo).get("/api/actualizacion")
    assert respuesta.status_code == 200
    datos = respuesta.get_json()
    assert datos["instalada"] == modulo.__version__
    assert datos["vigilanteActivo"] is False


def test_post_deja_la_peticion(modulo, monkeypatch):
    directorio = _vigilanteVivo(modulo)
    _publicada(monkeypatch, modulo, "99.0.0")

    respuesta = _comoAdmin(modulo).post("/api/actualizacion")

    assert respuesta.status_code == 200
    datos = respuesta.get_json()
    assert datos["ok"] is True and datos["destino"] == "99.0.0" and datos["pendiente"] is True
    solicitud = json.loads(open(os.path.join(directorio, "solicitud.json"), encoding="utf-8").read())
    assert solicitud["usuario"] == "root"
    assert solicitud["version"] == modulo.__version__


def test_post_al_dia_no_pide_nada(modulo, monkeypatch):
    directorio = _vigilanteVivo(modulo)
    _publicada(monkeypatch, modulo, modulo.__version__)
    respuesta = _comoAdmin(modulo).post("/api/actualizacion")
    assert respuesta.status_code == 409
    assert not os.path.exists(os.path.join(directorio, "solicitud.json"))


def test_post_sin_github_no_pide_nada(modulo, monkeypatch):
    directorio = _vigilanteVivo(modulo)
    _publicada(monkeypatch, modulo, None)
    respuesta = _comoAdmin(modulo).post("/api/actualizacion")
    assert respuesta.status_code == 503
    assert not os.path.exists(os.path.join(directorio, "solicitud.json"))


def test_post_sin_vigilante_explica_como_instalarlo(modulo, monkeypatch):
    _publicada(monkeypatch, modulo, "99.0.0")
    respuesta = _comoAdmin(modulo).post("/api/actualizacion")
    assert respuesta.status_code == 503
    assert "instalar.sh" in respuesta.get_json()["error"]


def test_post_dos_veces_da_conflicto(modulo, monkeypatch):
    _vigilanteVivo(modulo)
    _publicada(monkeypatch, modulo, "99.0.0")
    cliente = _comoAdmin(modulo)
    assert cliente.post("/api/actualizacion").status_code == 200
    assert cliente.post("/api/actualizacion").status_code == 409


def test_post_exige_csrf(crear_app, monkeypatch):
    modulo = crear_app()
    modulo.app.config["WTF_CSRF_ENABLED"] = True
    _vigilanteVivo(modulo)
    _publicada(monkeypatch, modulo, "99.0.0")
    cliente = modulo.app.test_client()
    # El login también lleva CSRF: se entra con la protección apagada.
    modulo.app.config["WTF_CSRF_ENABLED"] = False
    entrar(cliente, "root", "contrasena-de-instalacion")
    modulo.app.config["WTF_CSRF_ENABLED"] = True
    assert cliente.post("/api/actualizacion").status_code == 400


def test_desplegable_lleva_la_url_de_actualizacion(modulo):
    pagina = _comoAdmin(modulo).get("/").get_data(as_text=True)
    assert 'data-url-actualizacion="/api/actualizacion"' in pagina
    assert 'id="version-actualizar"' in pagina

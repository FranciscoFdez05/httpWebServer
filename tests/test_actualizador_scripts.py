"""Vigilante e instalador del host (tools/actualizador), con docker y crontab falsos.

El `docker` falso ejecuta en local lo que el vigilante mandaría al contenedor
(`docker compose exec -T <servicio> sh -c ...`), con el canal en un temporal
(CANAL_DIR). Así se prueba el script de verdad, sin Docker.
"""

import json
import os
import shutil
import subprocess

import pytest

import actualizacion

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SH = shutil.which("sh")

pytestmark = pytest.mark.skipif(SH is None, reason="hace falta sh")

DOCKER_FALSO = """#!/bin/sh
# docker compose exec -T <servicio> sh -c "<orden>"
[ -n "${DOCKER_CAIDO:-}" ] && exit 1
[ "$1" = compose ] && [ "$2" = exec ] || exit 0
shift 4
exec "$@"
"""

CRONTAB_FALSO = """#!/bin/sh
case "$1" in
    -l) [ -f "$CRONTAB_FICHERO" ] || exit 1; cat "$CRONTAB_FICHERO" ;;
    -) cat > "$CRONTAB_FICHERO" ;;
esac
"""

# docker-update.sh falso: deja constancia de que se ejecutó y de cómo, y sale
# con el código que se le pida. La salida lleva colores y comillas, como la real.
UPDATE_FALSO = """#!/bin/sh
echo "desde_vigilante=${FS_DESDE_VIGILANTE:-}" > ejecutado
printf '\\033[36m── Paso\\033[0m\\n'
printf '%s\\n' 'detalle con "comillas" y \\barra'
exit "${CODIGO_UPDATE:-0}"
"""


def _ejecutable(ruta, contenido):
    ruta.write_text(contenido, encoding="utf-8", newline="\n")
    ruta.chmod(0o755)


@pytest.fixture
def entorno(tmp_path):
    """Proyecto falso con los scripts reales, y binarios falsos en el PATH."""
    proyecto = tmp_path / "proyecto"
    herramientas = proyecto / "tools" / "actualizador"
    herramientas.mkdir(parents=True)
    for nombre in ("canal.sh", "vigilante.sh", "instalar.sh"):
        shutil.copy(os.path.join(RAIZ, "tools", "actualizador", nombre), herramientas / nombre)
    _ejecutable(proyecto / "docker-update.sh", UPDATE_FALSO)

    binarios = tmp_path / "bin"
    binarios.mkdir()
    _ejecutable(binarios / "docker", DOCKER_FALSO)
    _ejecutable(binarios / "crontab", CRONTAB_FALSO)

    canal = tmp_path / "volumen" / "actualizacion"
    variables = dict(os.environ)
    variables.update(
        PATH=str(binarios) + os.pathsep + os.environ.get("PATH", ""),
        CANAL_DIR=canal.as_posix(),
        CRONTAB_FICHERO=(tmp_path / "crontab").as_posix(),
    )
    return {"proyecto": proyecto, "canal": canal, "env": variables, "tmp": tmp_path}


def _vigilante(entorno, **extra):
    variables = {**entorno["env"], **extra}
    return subprocess.run(
        [SH, "tools/actualizador/vigilante.sh", entorno["proyecto"].as_posix()],
        cwd=entorno["proyecto"], env=variables, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )


def _pedir(entorno):
    entorno["canal"].mkdir(parents=True, exist_ok=True)
    (entorno["canal"] / "solicitud.json").write_text(
        json.dumps({"momento": "2026-12-09T10:00:00+01:00", "usuario": "root"}), "utf-8"
    )


def _estado(entorno):
    canal = actualizacion.CanalActualizacion(str(entorno["canal"]))
    return canal.estado()


# ── Vigilante ────────────────────────────────────────────────────────────────

def test_sin_peticion_solo_deja_el_latido(entorno):
    resultado = _vigilante(entorno)
    assert resultado.returncode == 0, resultado.stderr
    assert (entorno["canal"] / "latido").exists()
    assert not (entorno["proyecto"] / "ejecutado").exists()
    assert _estado(entorno)["vigilanteActivo"] is True
    # El cerrojo se suelta al terminar.
    assert not (entorno["proyecto"] / "logs" / "actualizador.lock").exists()


def test_con_peticion_actualiza_y_deja_ok(entorno):
    _pedir(entorno)
    resultado = _vigilante(entorno)

    assert resultado.returncode == 0, resultado.stderr
    assert (entorno["proyecto"] / "ejecutado").read_text().strip() == "desde_vigilante=1"
    estado = _estado(entorno)
    assert estado["solicitud"] is None
    assert estado["ultimo"]["estado"] == "ok"
    assert estado["ultimo"]["codigo"] == 0
    registro = (entorno["proyecto"] / "logs" / "actualizacion.log").read_text("utf-8")
    assert "Actualización pedida desde la web" in registro
    assert "Resultado: ok" in registro
    assert not (entorno["proyecto"] / "logs" / "actualizador.lock").exists()


def test_fallo_deja_json_valido_sin_colores(entorno):
    _pedir(entorno)
    _vigilante(entorno, CODIGO_UPDATE="3")

    ultimo = _estado(entorno)["ultimo"]
    assert ultimo["estado"] == "fallo"
    assert ultimo["codigo"] == 3
    assert "\x1b" not in ultimo["detalle"]
    assert 'detalle con "comillas" y \\barra' in ultimo["detalle"]


def test_la_peticion_se_consume_una_sola_vez(entorno):
    _pedir(entorno)
    _vigilante(entorno)
    (entorno["proyecto"] / "ejecutado").unlink()
    _vigilante(entorno)
    assert not (entorno["proyecto"] / "ejecutado").exists()


def test_contenedor_caido_no_hace_nada(entorno):
    _pedir(entorno)
    resultado = _vigilante(entorno, DOCKER_CAIDO="1")
    assert resultado.returncode == 0
    assert not (entorno["proyecto"] / "ejecutado").exists()
    assert (entorno["canal"] / "solicitud.json").exists()


def test_cerrojo_ocupado_no_hace_nada(entorno):
    # Recién creado y sin pid: otra pasada que acaba de entrar.
    (entorno["proyecto"] / "logs" / "actualizador.lock").mkdir(parents=True)
    _pedir(entorno)
    _vigilante(entorno)
    assert not (entorno["proyecto"] / "ejecutado").exists()
    assert (entorno["canal"] / "solicitud.json").exists()


def test_cerrojo_de_un_proceso_muerto_se_recupera(entorno):
    cerrojo = entorno["proyecto"] / "logs" / "actualizador.lock"
    cerrojo.mkdir(parents=True)
    (cerrojo / "pid").write_text("999999999")
    _pedir(entorno)
    _vigilante(entorno)
    assert (entorno["proyecto"] / "ejecutado").exists()


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                    reason="docker-update.sh se niega a correr como root")
def test_update_a_mano_respeta_el_cerrojo_del_vigilante(entorno):
    for nombre in ("docker-update.sh", "docker-puertos.sh", "docker-compose.yml"):
        shutil.copy(os.path.join(RAIZ, nombre), entorno["proyecto"] / nombre)
    (entorno["proyecto"] / "logs" / "actualizador.lock").mkdir(parents=True)

    resultado = subprocess.run(
        [SH, "docker-update.sh"], cwd=entorno["proyecto"], env=entorno["env"],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )

    assert resultado.returncode == 1
    assert "Ya hay una actualización en marcha" in resultado.stderr


# ── Instalador ───────────────────────────────────────────────────────────────

def _instalar(entorno, *argumentos):
    return subprocess.run(
        [SH, "tools/actualizador/instalar.sh", *argumentos],
        cwd=entorno["proyecto"], env=entorno["env"], capture_output=True, text=True, encoding="utf-8", timeout=60,
    )


def _crontab(entorno):
    ruta = entorno["tmp"] / "crontab"
    return ruta.read_text("utf-8").splitlines() if ruta.exists() else []


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                    reason="el instalador se niega a correr como root")
def test_instalar_es_idempotente_y_respeta_lo_demas(entorno):
    otro = "0 3 * * * /bin/sh /srv/otro.sh # httpWebServer-actualizador /srv/web2"
    (entorno["tmp"] / "crontab").write_text("MAILTO=\"\"\n" + otro + "\n", "utf-8")

    assert _instalar(entorno).returncode == 0
    lineas = _crontab(entorno)
    nuestras = [linea for linea in lineas if "vigilante.sh" in linea]
    assert len(nuestras) == 1
    assert nuestras[0].startswith("* * * * * /bin/sh ")
    assert 'MAILTO=""' in lineas and otro in lineas

    resultado = _instalar(entorno)
    assert "ya está instalado" in resultado.stdout
    assert _crontab(entorno) == lineas

    assert _instalar(entorno, "--quitar").returncode == 0
    assert _crontab(entorno) == ['MAILTO=""', otro]


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                    reason="el instalador se niega a correr como root")
def test_instalar_con_crontab_vacio(entorno):
    assert _instalar(entorno, "--silencioso").returncode == 0
    assert len(_crontab(entorno)) == 1

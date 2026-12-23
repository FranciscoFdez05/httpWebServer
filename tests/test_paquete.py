"""Paquete .tar.gz de las releases: qué lleva y que docker-update.sh lo actualiza.

Con docker y curl falsos; la CI lo instala además con Docker de verdad.
"""

import os
import shutil
import subprocess
import tarfile

import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SH = shutil.which("sh")
IMAGEN = "ghcr.io/ana/httpwebserver"

pytestmark = [
    pytest.mark.skipif(SH is None, reason="hace falta sh"),
    pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                       reason="docker-update.sh se niega a correr como root"),
]

DOCKER_FALSO = """#!/bin/sh
echo "$* [$APP_VERSION]" >> "$REGISTRO"
[ "$1" = image ] && exit 1
[ "$1" = pull ] && [ -n "$SIN_IMAGEN" ] && exit 1
exit 0
"""

CURL_FALSO = """#!/bin/sh
destino=""
while [ $# -gt 0 ]; do
    [ "$1" = -o ] && destino="$2"
    url="$1"; shift
done
case "$url" in
    https://github.com/ana/httpwebserver/releases/latest) printf 'https://github.com/ana/httpwebserver/releases/tag/v9.9.9' ;;
    */releases/download/v9.9.9/httpwebserver-docker-9.9.9.tar.gz) cp "$PAQUETE" "$destino" ;;
    */api/health) echo ok ;;
    *) exit 22 ;;
esac
"""


def _empaquetar(tmp_path, version):
    """Ejecuta empaquetar.sh sobre una copia, para no dejar dist/ en el proyecto."""
    copia = tmp_path / "repo"
    if not copia.exists():
        copia.mkdir()
        for nombre in (".env.example", "config.ini", "Caddyfile", "CHANGELOG.md", "LICENSE",
                       "docker-compose.yml", "docker-up.sh", "docker-update.sh", "docker-puertos.sh"):
            shutil.copy(os.path.join(RAIZ, nombre), copia / nombre)
        shutil.copytree(os.path.join(RAIZ, "tools"), copia / "tools")
    subprocess.run([SH, "tools/paquete/empaquetar.sh", version, IMAGEN], cwd=copia, check=True,
                   capture_output=True, timeout=60)
    return copia / "dist" / f"httpwebserver-docker-{version}.tar.gz"


@pytest.fixture
def instalacion(tmp_path):
    """La 1.0.0 instalada desde su paquete, con la 9.9.9 recién publicada."""
    with tarfile.open(_empaquetar(tmp_path, "1.0.0")) as tar:
        tar.extractall(tmp_path, filter="data")
    carpeta = tmp_path / "httpwebserver-docker"
    (carpeta / ".env").write_text("SECRET_KEY=la-de-siempre\n", "utf-8")
    binarios = tmp_path / "bin"
    binarios.mkdir()
    for nombre, contenido in (("docker", DOCKER_FALSO), ("curl", CURL_FALSO), ("crontab", "#!/bin/sh\n")):
        (binarios / nombre).write_text(contenido, "utf-8", newline="\n")
        (binarios / nombre).chmod(0o755)
    registro = tmp_path / "docker.log"
    entorno = {**os.environ, "PATH": str(binarios) + os.pathsep + os.environ["PATH"],
               "REGISTRO": registro.as_posix(), "PAQUETE": _empaquetar(tmp_path, "9.9.9").as_posix()}
    entorno.pop("APP_VERSION", None)

    def ejecutar(script, **extra):
        return subprocess.run([SH, script], cwd=carpeta, env={**entorno, **extra},
                              capture_output=True, text=True, encoding="utf-8", timeout=100)

    return carpeta, registro, ejecutar


def test_el_paquete_descarga_la_imagen_y_no_lleva_secretos(tmp_path):
    with tarfile.open(_empaquetar(tmp_path, "1.2.3")) as tar:
        nombres = [n.removeprefix("httpwebserver-docker/") for n in tar.getnames()]
        compose = tar.extractfile("httpwebserver-docker/docker-compose.yml").read().decode()
    assert {".env.example", "docker-compose.yml", "docker-up.sh", "INSTALAR.md", "VERSION"} <= set(nombres)
    assert ".env" not in nombres and "app.py" not in nombres
    assert f'image: "{IMAGEN}:${{APP_VERSION:-1.2.3}}"' in compose
    assert "build:" not in compose


def test_docker_up_descarga_su_version_o_la_pedida(instalacion):
    _, registro, ejecutar = instalacion
    for extra, version in (({}, "1.0.0"), ({"APP_VERSION": "0.9.0"}, "0.9.0")):
        registro.unlink(missing_ok=True)
        resultado = ejecutar("docker-up.sh", **extra)
        assert resultado.returncode == 0, resultado.stderr
        ordenes = registro.read_text("utf-8")
        assert f"pull {IMAGEN}:{version}" in ordenes and f"compose up -d [{version}]" in ordenes
        assert "compose build" not in ordenes


def test_actualizar_el_paquete(instalacion):
    carpeta, registro, ejecutar = instalacion
    resultado = ejecutar("docker-update.sh")
    assert resultado.returncode == 0, resultado.stdout + resultado.stderr
    assert (carpeta / "VERSION").read_text().strip() == "9.9.9"
    assert ":-9.9.9}" in (carpeta / "docker-compose.yml").read_text("utf-8")
    assert (carpeta / ".env").read_text() == "SECRET_KEY=la-de-siempre\n"
    assert "compose up -d [9.9.9]" in registro.read_text("utf-8")
    assert not (carpeta / ".descarga").exists()


def test_si_la_imagen_no_se_descarga_no_cambia_nada(instalacion):
    carpeta, registro, ejecutar = instalacion
    assert ejecutar("docker-update.sh", SIN_IMAGEN="1").returncode != 0
    assert (carpeta / "VERSION").read_text().strip() == "1.0.0"
    assert "compose up" not in registro.read_text("utf-8")

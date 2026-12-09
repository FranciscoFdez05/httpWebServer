"""El ciclo completo contra un Caddy de verdad: emitir, comprobar, activar, desactivar.

Los demás tests sustituyen la API de admin; estos comprueban que Caddy acepta
de verdad los Caddyfile que genera tls.py y que hace lo que se espera de cada
modo. Se saltan si no hay un Caddy al que hablar. En CI se levanta con la
misma imagen fijada en docker-compose.yml (ver .github/workflows/ci.yml); en
local:

    docker run --rm -d --name caddy-pruebas --network host \\
        caddy:2.11.7-alpine caddy run
    CADDY_PRUEBAS_ADMIN=http://127.0.0.1:2019 python -m pytest tests/test_tls_caddy_real.py

Caddy y la «aplicación» (un servidor mínimo que contesta como /api/health)
comparten la red del host, así que escuchan en puertos distintos: para eso
existe ConfigTls.puertoApp.
"""

import http.server
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request

import pytest

import tls

ADMIN = os.environ.get("CADDY_PRUEBAS_ADMIN", "").rstrip("/")
pytestmark = pytest.mark.skipif(not ADMIN, reason="sin Caddy real (CADDY_PRUEBAS_ADMIN)")

PUERTO_HTTP = 17080
PUERTO_HTTPS = 17433


class _App(http.server.BaseHTTPRequestHandler):
    """Hace de aplicación: contesta /api/health y apunta las cabeceras recibidas."""

    vistas = []

    def do_GET(self):
        _App.vistas.append(dict(self.headers))
        cuerpo = json.dumps({"status": "ok", "version": "real"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def app_falsa():
    servidor = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _App)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    yield servidor.server_address[1]
    servidor.shutdown()


@pytest.fixture
def servicio(tmp_path, app_falsa):
    config = tls.ConfigTls(
        dataDir=str(tmp_path), adminUrl=ADMIN, upstreamHost="127.0.0.1",
        puertoHttp=PUERTO_HTTP, puertoHttps=PUERTO_HTTPS, puertoApp=app_falsa,
    )
    s = tls.ServicioTls(config)
    yield s
    # Cada test deja Caddy en claro, como lo encontró el siguiente.
    s.desactivar()


def _get(url, contexto=None, intentos=20):
    """GET con reintentos cortos: Caddy aplica la configuración en segundo plano."""
    ultimo = None
    for _ in range(intentos):
        try:
            with urllib.request.urlopen(url, timeout=5, context=contexto) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as error:
            ultimo = error
            time.sleep(0.25)
    raise AssertionError(f"{url} no responde: {ultimo}")


def test_en_claro_el_proxy_llega_a_la_aplicacion(servicio):
    servicio.desactivar()
    estado, cuerpo = _get(f"http://127.0.0.1:{PUERTO_HTTP}/api/health")
    assert estado == 200 and '"real"' in cuerpo


def test_ciclo_completo(servicio):
    # 1. Emitir: CA creada y página de prueba en el puerto HTTPS.
    servicio.emitirCertificado(["localhost"], "localhost")
    raiz = servicio.raizCa()
    contexto = ssl.create_default_context(cadata=raiz)
    _, cuerpo = _get(f"https://localhost:{PUERTO_HTTPS}/", contexto)
    assert "El certificado funciona" in cuerpo
    # El HTTP sigue llevando a la aplicación.
    _, cuerpo = _get(f"http://127.0.0.1:{PUERTO_HTTP}/api/health")
    assert '"real"' in cuerpo

    # Handshake nombre a nombre, contra la CA de verdad de Caddy.
    for nombre in ("localhost", "127.0.0.1"):
        resultado = tls.probarNombre("127.0.0.1", PUERTO_HTTPS, raiz, nombre)
        assert resultado["ok"], resultado["error"]
    assert not tls.probarNombre("127.0.0.1", PUERTO_HTTPS, raiz, "otro.lan")["ok"]

    # 2. Activar: el HTTPS sirve la aplicación, marcada como https.
    servicio.activar("localhost")
    _App.vistas.clear()
    _, cuerpo = _get(f"https://localhost:{PUERTO_HTTPS}/api/health", contexto)
    assert '"real"' in cuerpo
    assert _App.vistas[-1].get("X-Forwarded-Proto") == "https"
    assert servicio.diagnosticar("localhost")["ok"] is True

    # 3. Desactivar: el HTTPS deja de servir y el HTTP sigue en pie.
    servicio.desactivar()
    with pytest.raises(AssertionError):
        _get(f"https://localhost:{PUERTO_HTTPS}/api/health", contexto, intentos=4)
    _, cuerpo = _get(f"http://127.0.0.1:{PUERTO_HTTP}/api/health")
    assert '"real"' in cuerpo


def test_reactivar_conserva_la_misma_ca(servicio):
    servicio.emitirCertificado(["localhost"], "localhost")
    antes = servicio.raizCa()
    servicio.desactivar()
    servicio.emitirCertificado(["localhost", "127.0.0.1"], "localhost")
    assert servicio.raizCa() == antes


def test_un_caddyfile_invalido_no_tumba_la_configuracion_en_marcha(servicio):
    servicio.desactivar()
    with pytest.raises(tls.ErrorCaddy):
        servicio.cliente.cargar("esto { no es un caddyfile")
    _, cuerpo = _get(f"http://127.0.0.1:{PUERTO_HTTP}/api/health")
    assert '"real"' in cuerpo

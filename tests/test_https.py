"""HTTPS con el Caddy propio: lógica, servicio, handshakes reales e interfaz.

La API de admin de Caddy se sustituye por `CaddyFalso` (el servicio la recibe
por inyección). Lo que sí es real son los handshakes TLS: se levanta un
servidor local con un certificado firmado por una CA de pruebas, para que
probarNombre() y el diagnóstico validen de verdad, no contra un simulacro.

El camino completo contra un Caddy de verdad está en test_tls_caddy_real.py.
"""

import datetime
import http.server
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

import tls
from conftest import RAIZ, crear_usuario, entrar


# ── Utilidades de prueba ──────────────────────────────────────────────────────

def _nombre(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def crear_ca():
    """CA de pruebas: (pem, clave, certificado)."""
    clave = ec.generate_private_key(ec.SECP256R1())
    ahora = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_nombre("CA de pruebas"))
        .issuer_name(_nombre("CA de pruebas"))
        .public_key(clave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - datetime.timedelta(minutes=1))
        .not_valid_after(ahora + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True,
                content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()), critical=False)
        .sign(clave, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode(), clave, cert


def crear_hoja(ca_clave, ca_cert, nombres, directorio):
    """Certificado de servidor firmado por la CA; devuelve (ruta_crt, ruta_key)."""
    clave = ec.generate_private_key(ec.SECP256R1())
    alternativos = []
    for n in nombres:
        try:
            alternativos.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            alternativos.append(x509.DNSName(n))
    ahora = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_nombre(nombres[0]))
        .issuer_name(ca_cert.subject)
        .public_key(clave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - datetime.timedelta(minutes=1))
        .not_valid_after(ahora + datetime.timedelta(hours=12))
        .add_extension(x509.SubjectAlternativeName(alternativos), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()),
            critical=False,
        )
        .sign(ca_clave, hashes.SHA256())
    )
    crt = os.path.join(directorio, "hoja.crt")
    key = os.path.join(directorio, "hoja.key")
    with open(crt, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(key, "wb") as f:
        f.write(clave.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
    return crt, key


class _Health(http.server.BaseHTTPRequestHandler):
    """Responde como /api/health de la aplicación."""

    cuerpo = json.dumps({"status": "ok", "version": "9.9.9"}).encode()

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.cuerpo)))
        self.end_headers()
        self.wfile.write(self.cuerpo)

    def log_message(self, *args):
        pass


class _ServidorSilencioso(http.server.ThreadingHTTPServer):
    # Varios tests rechazan el handshake a propósito (otra CA, otro nombre), y
    # el servidor imprimiría la traza de cada conexión cortada.
    def handle_error(self, request, client_address):
        pass


@pytest.fixture(scope="module")
def ca():
    return crear_ca()


@pytest.fixture(scope="module")
def servidor_tls(ca, tmp_path_factory):
    """Servidor HTTPS local con un certificado para localhost y 127.0.0.1.

    Hace el papel del puerto HTTPS de Caddy. Devuelve (puerto, pem_de_la_ca).
    """
    pem, clave, cert = ca
    crt, key = crear_hoja(clave, cert, ["localhost", "127.0.0.1"], str(tmp_path_factory.mktemp("tls")))
    servidor = _ServidorSilencioso(("127.0.0.1", 0), _Health)
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexto.load_cert_chain(crt, key)
    servidor.socket = contexto.wrap_socket(servidor.socket, server_side=True)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    yield servidor.server_address[1], pem
    servidor.shutdown()


class CaddyFalso:
    """Sustituto de tls.ClienteCaddy: guarda lo que se carga y simula la CA.

    Igual que el real, no tiene CA hasta que se carga una configuración con
    `tls internal`.
    """

    def __init__(self, raiz_pem, disponible=True, fallos_al_cargar=0):
        self.raiz_pem = raiz_pem
        self.vivo = disponible
        self.fallos_al_cargar = fallos_al_cargar
        self.cargas = []
        self.hay_ca = False

    def cargar(self, caddyfile):
        if not self.vivo or self.fallos_al_cargar > 0:
            self.fallos_al_cargar -= 1
            raise tls.ErrorCaddy("proxy caído")
        self.cargas.append(caddyfile)
        if "tls internal" in caddyfile:
            self.hay_ca = True

    def raizCa(self):
        if not self.vivo or not self.hay_ca:
            raise tls.ErrorCaddy("sin CA")
        return self.raiz_pem

    def configuracion(self):
        if not self.vivo:
            raise tls.ErrorCaddy("proxy caído")
        return (self.cargas[-1] if self.cargas else "").encode()

    def disponible(self):
        return self.vivo

    @property
    def ultima(self):
        return self.cargas[-1]


@pytest.fixture(autouse=True)
def sin_esperas(monkeypatch):
    # Los reintentos son para dar tiempo a un Caddy real; aquí solo alargarían.
    monkeypatch.setattr(tls, "ESPERA_REINTENTO", 0)
    monkeypatch.setattr(tls, "ESPERA_CA", 0)


def servicio(tmp_path, caddy=None, **config):
    """ServicioTls con el Caddy falso y un directorio de datos propio."""
    ajustes = {"dataDir": str(tmp_path), "adminUrl": "http://127.0.0.1:2019"}
    ajustes.update(config)
    return tls.ServicioTls(tls.ConfigTls(**ajustes), cliente=caddy)


# ── Nombres ───────────────────────────────────────────────────────────────────

def test_normalizar_acepta_urls_y_quita_puerto_y_duplicados():
    assert tls.normalizarNombres(
        ["https://192.168.1.50:7433/admin", "Servidor.LAN.", "servidor.lan", "[fe80::1]:7080"]
    ) == ["192.168.1.50", "servidor.lan", "fe80::1"]


def test_normalizar_acepta_una_cadena_con_espacios_o_comas():
    assert tls.normalizarNombres("192.168.1.50, nas.casa.lan  *.casa.lan") == [
        "192.168.1.50", "nas.casa.lan", "*.casa.lan",
    ]


@pytest.mark.parametrize("malicioso", [
    "a.lan}\n:9999 {", "nas#comentario", "x y", "{$SECRET_KEY}", "uno..dos", "",
])
def test_normalizar_descarta_lo_que_podria_inyectar_en_el_caddyfile(malicioso):
    # El nombre se escribe tal cual en el Caddyfile: un salto de línea o una
    # llave cambiarían lo que Caddy interpreta.
    limpios = tls.normalizarNombres([malicioso])
    for nombre in limpios:
        assert re.fullmatch(r"[a-z0-9_.*:-]+", nombre)
    assert "}" not in "".join(limpios) and "{" not in "".join(limpios)


def test_cubre_con_localhost_siempre_y_comodin_de_una_etiqueta():
    assert tls.cubre(["192.168.1.50"], "localhost:7080")
    assert tls.cubre(["192.168.1.50"], "192.168.1.50:7433")
    assert not tls.cubre(["192.168.1.50"], "192.168.1.51")
    assert tls.cubre(["*.casa.lan"], "nas.casa.lan")
    assert not tls.cubre(["*.casa.lan"], "casa.lan")
    assert not tls.cubre(["*.casa.lan"], "a.nas.casa.lan")


def test_host_sin_puerto():
    assert tls.hostSinPuerto("192.168.1.5:7080") == "192.168.1.5"
    assert tls.hostSinPuerto("[fe80::1]:7080") == "fe80::1"
    assert tls.hostSinPuerto("nas.lan") == "nas.lan"


def test_nombre_por_defecto_prefiere_la_ip_de_la_lan():
    assert tls.nombrePorDefecto(["nas.lan", "10.0.0.2", "192.168.1.50"], ("192.168.1.50",)) == "192.168.1.50"
    assert tls.nombrePorDefecto(["nas.lan", "10.0.0.2"]) == "10.0.0.2"
    assert tls.nombrePorDefecto(["*.casa.lan", "nas.lan"]) == "nas.lan"
    assert tls.nombrePorDefecto([]) is None


@pytest.mark.parametrize("valor, esperado", [
    ("7433", 7433), (7080, 7080), (80, None), (70000, None), ("x", None), (True, None), (None, None),
])
def test_puerto_valido(valor, esperado):
    assert tls.puertoValido(valor) == esperado


# ── Caddyfile ─────────────────────────────────────────────────────────────────

def _caddyfile(modo, nombres=("192.168.1.50",)):
    return tls.construirCaddyfile(list(nombres), 7080, 7433, "httpwebserver", modo)


def test_modo_claro_no_tiene_tls_ni_puerto_https():
    texto = _caddyfile("claro")
    assert "auto_https off" in texto
    assert "tls internal" not in texto
    assert ":7433" not in texto
    assert "reverse_proxy httpwebserver:7080" in texto


def test_modo_prueba_emite_pero_no_sirve_la_aplicacion_por_https():
    texto = _caddyfile("prueba")
    bloque_https = texto.split("https://", 1)[1]
    assert "tls internal" in bloque_https
    assert "respond" in bloque_https
    assert "reverse_proxy" not in bloque_https
    # El HTTP sigue sirviendo la app, en claro.
    assert "http://:7080 {\n\treverse_proxy httpwebserver:7080" in texto


def test_modo_activo_sirve_la_aplicacion_por_los_dos_puertos():
    texto = _caddyfile("activo")
    assert texto.count("reverse_proxy httpwebserver:7080") == 2
    assert "https://192.168.1.50:7433, https://localhost:7433, https://127.0.0.1:7433 {" in texto
    assert "default_sni 192.168.1.50" in texto
    assert "disable_redirects" in texto


def test_sin_nombres_nunca_se_genera_tls():
    # Un proxy que rechaza todo dejaría al administrador fuera de su propia app.
    assert "tls internal" not in _caddyfile("activo", nombres=())


def test_el_proxy_no_corta_subidas_largas_ni_comprime_descargas():
    texto = _caddyfile("activo")
    assert "timeout" not in texto
    assert "encode" not in texto


def test_la_pagina_de_prueba_no_rompe_el_token_del_caddyfile():
    assert '"' not in tls.PAGINA_PRUEBA
    assert "{" not in tls.PAGINA_PRUEBA and "}" not in tls.PAGINA_PRUEBA


def test_modo_desconocido():
    with pytest.raises(ValueError):
        _caddyfile("otro")


def test_el_caddyfile_de_arranque_coincide_con_el_modo_claro():
    """El Caddyfile del repositorio es el estado seguro del primer arranque:
    tiene que decir lo mismo que el modo claro que genera la app."""
    with open(os.path.join(RAIZ, "Caddyfile"), encoding="utf-8") as f:
        # Solo las directivas: los comentarios explican el modo activo.
        directivas = [l for l in f.read().splitlines() if not l.lstrip().startswith("#")]
    arranque = "\n".join(directivas)
    assert "origins caddy:2019 localhost:2019 127.0.0.1:2019" in arranque
    assert "auto_https off" in arranque
    assert "tls internal" not in arranque


# ── Estado en disco ───────────────────────────────────────────────────────────

def test_estado_por_defecto(tmp_path):
    assert tls.AlmacenEstado(str(tmp_path)).leer()["activado"] is False


def test_estado_corrupto_no_tumba_nada(tmp_path):
    almacen = tls.AlmacenEstado(str(tmp_path))
    almacen.directorio.mkdir()
    almacen.fichero.write_text("{roto", encoding="utf-8")
    assert almacen.leer()["activado"] is False


def test_estado_ignora_puertos_editados_a_mano_fuera_de_rango(tmp_path):
    almacen = tls.AlmacenEstado(str(tmp_path))
    almacen.directorio.mkdir()
    almacen.fichero.write_text('{"puertoHttp": 80, "puertoHttps": "7433"}', encoding="utf-8")
    estado = almacen.leer()
    assert estado["puertoHttp"] is None
    assert estado["puertoHttps"] == 7433


def test_guardar_no_deja_temporales(tmp_path):
    almacen = tls.AlmacenEstado(str(tmp_path))
    almacen.guardar(activado=True, nombres=["192.168.1.50"])
    assert os.listdir(almacen.directorio) == ["estado.json"]


def test_el_formato_es_el_que_leen_los_scripts_del_host(tmp_path):
    """docker-puertos.sh lee estado.json con sed, una clave por línea."""
    almacen = tls.AlmacenEstado(str(tmp_path))
    almacen.guardar(activado=True, nombres=["a.lan"], puertoHttp=7081, puertoHttps=7444)
    texto = almacen.fichero.read_text("utf-8")
    assert re.search(r'^\s*"puertoHttp": 7081,?$', texto, re.M)
    assert re.search(r'^\s*"puertoHttps": 7444,?$', texto, re.M)
    assert re.search(r'"activado"\s*:\s*true', texto)


# ── Servicio ──────────────────────────────────────────────────────────────────

def test_sin_caddy_no_se_gestiona(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]), adminUrl="")
    assert s.gestionado() is False
    with pytest.raises(tls.ErrorConflicto):
        s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    assert s.converger() is False
    assert s.convergerEnSegundoPlano() is None


def test_emitir_carga_la_pagina_de_prueba_y_no_enciende(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    s = servicio(tmp_path, caddy)
    assert s.emitirCertificado("192.168.1.50 nas.lan", "192.168.1.50") == ["192.168.1.50", "nas.lan"]
    assert "respond" in caddy.ultima
    assert s.httpsActivo() is False
    assert s.almacen.leer()["nombres"] == ["192.168.1.50", "nas.lan"]


def test_emitir_sin_nombres_validos(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]))
    with pytest.raises(tls.ErrorValidacion):
        s.emitirCertificado("{} ##", "192.168.1.50")


def test_emitir_con_demasiados_nombres(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]))
    with pytest.raises(tls.ErrorValidacion):
        s.emitirCertificado([f"n{i}.lan" for i in range(tls.MAX_NOMBRES + 1)], "localhost")


def test_emitir_falla_si_caddy_no_llega_a_crear_la_ca(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    caddy.raizCa = lambda: (_ for _ in ()).throw(tls.ErrorCaddy("sin CA"))
    s = servicio(tmp_path, caddy)
    with pytest.raises(tls.ErrorCaddy):
        s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    # Sin CA no se guarda nada: el panel no debe decir «emitido».
    assert s.almacen.leer()["nombres"] == []


def test_activar_sin_emitir(tmp_path, ca):
    with pytest.raises(tls.ErrorConflicto):
        servicio(tmp_path, CaddyFalso(ca[0])).activar("192.168.1.50")


def test_activar_rechaza_si_no_cubre_por_donde_se_entra(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    s = servicio(tmp_path, caddy)
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    with pytest.raises(tls.ErrorValidacion):
        s.activar("192.168.1.99")
    assert s.httpsActivo() is False


def test_activar_y_desactivar(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    s = servicio(tmp_path, caddy)
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    s.activar("192.168.1.50")
    assert s.httpsActivo() is True
    assert caddy.ultima.count("reverse_proxy") == 2

    s.desactivar()
    assert s.httpsActivo() is False
    assert "tls internal" not in caddy.ultima
    # Los nombres se recuerdan: reactivar no obliga a escribirlos otra vez.
    assert s.almacen.leer()["nombres"] == ["192.168.1.50"]


def test_reemitir_con_el_https_activo_lo_mantiene_activo(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    s = servicio(tmp_path, caddy)
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    s.activar("192.168.1.50")
    s.emitirCertificado(["192.168.1.50", "192.168.1.60"], "192.168.1.50")
    assert s.httpsActivo() is True
    assert "192.168.1.60:7433" in caddy.ultima and "respond" not in caddy.ultima


def test_reemitir_activo_sin_la_direccion_actual_se_rechaza(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]))
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    s.activar("192.168.1.50")
    with pytest.raises(tls.ErrorValidacion):
        s.emitirCertificado(["192.168.1.60"], "192.168.1.50")


def test_si_caddy_rechaza_no_cambia_el_estado(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    s = servicio(tmp_path, caddy)
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    caddy.vivo = False
    with pytest.raises(tls.ErrorCaddy):
        s.activar("192.168.1.50")
    assert s.httpsActivo() is False


def test_https_enabled_false_es_la_salida_de_emergencia(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    s = servicio(tmp_path, caddy)
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    s.activar("192.168.1.50")

    bloqueado = servicio(tmp_path, caddy, httpsBloqueado=True)
    assert bloqueado.httpsActivo() is False
    assert bloqueado.converger() is True
    assert "tls internal" not in caddy.ultima
    with pytest.raises(tls.ErrorConflicto):
        bloqueado.emitirCertificado(["192.168.1.50"], "192.168.1.50")


def test_levantar_comprobacion_recarga_la_pagina_de_prueba(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    s = servicio(tmp_path, caddy)
    with pytest.raises(tls.ErrorConflicto):
        s.levantarComprobacion()
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    s.converger()                       # tras un reinicio: modo claro
    assert ":7433" not in caddy.ultima
    assert s.levantarComprobacion() == 7433
    assert "respond" in caddy.ultima


def test_elegir_puertos(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]), puertoHttp=7080, puertoHttps=7433)
    with pytest.raises(tls.ErrorValidacion):
        s.elegirPuertos("7080", "7080")
    with pytest.raises(tls.ErrorValidacion):
        s.elegirPuertos("80", "7433")
    s.elegirPuertos("8080", "8443")
    assert (s.puertoHttpPedido(), s.puertoHttpsPedido()) == (8080, 8443)
    assert s.puertosPendientes() is True


def test_con_el_https_activo_su_puerto_no_cambia(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]))
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    s.activar("192.168.1.50")
    with pytest.raises(tls.ErrorConflicto):
        s.elegirPuertos("7080", "7444")
    s.elegirPuertos("7090", "7433")     # el HTTP sí
    assert s.puertoHttpPedido() == 7090


def test_un_puerto_fijado_en_env_no_se_toca(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]), puertoHttp=8000, puertosDeEnv=frozenset({"http"}))
    s.elegirPuertos("9999", "7500")
    assert s.puertoHttpPedido() == 8000
    assert s.puertoHttpsPedido() == 7500


def test_converger_reintenta_y_no_lanza(tmp_path, ca):
    caddy = CaddyFalso(ca[0], fallos_al_cargar=2)
    s = servicio(tmp_path, caddy)
    assert s.converger() is True
    assert len(caddy.cargas) == 1

    caido = servicio(tmp_path, CaddyFalso(ca[0], disponible=False))
    assert caido.converger() is False


def test_converger_reaplica_el_https_activo(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    s = servicio(tmp_path, caddy)
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    s.activar("192.168.1.50")
    nuevo = CaddyFalso(ca[0])           # Caddy recreado, sin configuración
    servicio(tmp_path, nuevo).converger()
    assert nuevo.ultima.count("reverse_proxy") == 2


def test_migrar_retira_la_bandera_del_https_anterior(tmp_path, ca):
    directorio = tmp_path / "tls"
    directorio.mkdir()
    (directorio / "enabled").write_text("{}")
    (directorio / "ca.key").write_text("clave vieja")
    s = servicio(tmp_path, CaddyFalso(ca[0]))
    assert s.converger() is True
    assert not (directorio / "enabled").exists()
    assert (directorio / tls.FLAG_LEGADO_MIGRADO).exists()
    # Los ficheros del administrador no se borran.
    assert (directorio / "ca.key").exists()


def test_estado_publico(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]), lanIps=("192.168.1.50",))
    vacio = s.estadoPublico("nas.lan")
    assert vacio["nombresSugeridos"] == ["nas.lan", "192.168.1.50"]
    assert vacio["caDisponible"] is False and vacio["huellaCa"] is None

    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    estado = s.estadoPublico("nas.lan")
    assert estado["hayCertificado"] is True
    assert estado["cubreHostActual"] is False
    assert re.fullmatch(r"[0-9A-F]{64}", estado["huellaCa"])


@pytest.mark.parametrize("nombre, esperado", [
    ("localhost", True), ("127.0.0.1", True), ("::1", True),
    ("192.168.1.50", False), ("nas.lan", False),
])
def test_es_loopback(nombre, esperado):
    assert tls.esLoopback(nombre) is esperado


def test_origen_pone_corchetes_a_ipv6():
    assert tls.origen("http", "192.168.1.50", 7080) == "http://192.168.1.50:7080"
    assert tls.origen("https", "fe80::1", 7433) == "https://[fe80::1]:7433"


def test_huella_en_pares():
    assert tls.huellaEnPares("0A1B2C") == "0A:1B:2C"
    assert tls.huellaEnPares("") == ""


def test_url_de_la_ca_va_por_http_y_cambia_localhost_por_la_lan(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]), lanIps=("192.168.1.50",), puertoHttp=7080)
    assert s.urlCaParaAparatos("nas.lan") == "http://nas.lan:7080/ca.crt"
    assert s.urlCaParaAparatos("localhost") == "http://192.168.1.50:7080/ca.crt"
    assert s.urlCaParaAparatos("127.0.0.1") == "http://192.168.1.50:7080/ca.crt"


def test_url_de_la_ca_sin_direccion_valida(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]))
    assert s.urlCaParaAparatos("a;b") is None
    assert s.urlCaParaAparatos("localhost") == "http://localhost:7080/ca.crt"  # sin LAN no hay otra


def test_origen_https_solo_con_el_https_activo(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]), lanIps=("192.168.1.50",), puertoHttps=7433)
    assert s.origenHttps("192.168.1.50") is None
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    assert s.origenHttps("192.168.1.50") is None                # emitido, sin activar
    s.activar("192.168.1.50")
    assert s.origenHttps("192.168.1.50") == "https://192.168.1.50:7433"


def test_origen_https_usa_un_nombre_cubierto(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]), lanIps=("192.168.1.50",), puertoHttps=7433)
    s.emitirCertificado(["192.168.1.50", "nas.lan"], "192.168.1.50")
    s.activar("192.168.1.50")
    assert s.origenHttps("nas.lan") == "https://nas.lan:7433"
    # Una dirección que el certificado no cubre daría aviso: se cambia por la de defecto.
    assert s.origenHttps("10.0.0.9") == "https://192.168.1.50:7433"
    assert s.origenHttps("localhost") == "https://localhost:7433"
    assert s.origenHttps("localhost", otroAparato=True) == "https://192.168.1.50:7433"


def test_origen_https_bloqueado_por_env(tmp_path, ca):
    caddy = CaddyFalso(ca[0])
    servicio(tmp_path, caddy).emitirCertificado(["192.168.1.50"], "192.168.1.50")
    servicio(tmp_path, caddy).activar("192.168.1.50")
    assert servicio(tmp_path, caddy, httpsBloqueado=True).origenHttps("192.168.1.50") is None


# ── Handshakes reales ─────────────────────────────────────────────────────────

def test_probar_nombre_valida_contra_la_ca(servidor_tls):
    puerto, raiz = servidor_tls
    resultado = tls.probarNombre("127.0.0.1", puerto, raiz, "localhost")
    assert resultado["ok"] is True, resultado["error"]
    assert "localhost" in resultado["cubre"]
    # Renueva en horas: un certificado de 12 h no puede salir como «0 días».
    assert 0 <= resultado["horas"] <= 12


def test_probar_nombre_no_cubierto(servidor_tls):
    puerto, raiz = servidor_tls
    resultado = tls.probarNombre("127.0.0.1", puerto, raiz, "otro.lan")
    assert resultado["ok"] is False
    assert "no vale para este nombre" in resultado["error"]


def test_probar_nombre_con_otra_ca(servidor_tls):
    puerto, _ = servidor_tls
    otra_ca = crear_ca()[0]
    resultado = tls.probarNombre("127.0.0.1", puerto, otra_ca, "localhost")
    assert resultado["ok"] is False


def test_probar_nombre_puerto_cerrado(ca):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        libre = s.getsockname()[1]
    resultado = tls.probarNombre("127.0.0.1", libre, ca[0], "localhost", timeout=1)
    assert resultado["ok"] is False
    assert "No se puede conectar" in resultado["error"]


def test_probar_la_aplicacion_por_https(servidor_tls):
    puerto, raiz = servidor_tls
    resultado = tls.probarAplicacionPorHttps("127.0.0.1", puerto, raiz)
    assert resultado["llegaALaApp"] is True, resultado["error"]
    assert resultado["version"] == "9.9.9"


def test_huella_sha256(ca):
    pem, _, cert = ca
    assert tls.huellaSha256(pem) == cert.fingerprint(hashes.SHA256()).hex().upper()


# ── Diagnóstico ───────────────────────────────────────────────────────────────

def test_diagnostico_completo_en_verde(tmp_path, servidor_tls):
    puerto, raiz = servidor_tls
    s = servicio(tmp_path, CaddyFalso(raiz), puertoHttps=puerto, puertoHttp=7080)
    # localhost: lo cubre el servidor de pruebas, que es quien contesta.
    s.emitirCertificado(["localhost"], "localhost")
    s.activar("localhost")
    resultado = s.diagnosticar("localhost")
    assert resultado["ok"] is True, resultado["pasos"]
    assert [p["estado"] for p in resultado["pasos"]] == ["ok"] * 5


def test_diagnostico_detecta_nombres_que_no_validan(tmp_path, servidor_tls):
    puerto, raiz = servidor_tls
    s = servicio(tmp_path, CaddyFalso(raiz), puertoHttps=puerto)
    s.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    resultado = s.diagnosticar("192.168.1.50")
    assert resultado["ok"] is False
    fallo = next(r for r in resultado["nombres"] if r["nombre"] == "192.168.1.50")
    assert fallo["ok"] is False
    # Sin activar, el paso de la aplicación se omite en vez de fallar.
    assert resultado["pasos"][4]["estado"] == "omitido"


def test_diagnostico_con_el_proxy_caido_para_en_el_primer_paso(tmp_path, ca):
    resultado = servicio(tmp_path, CaddyFalso(ca[0], disponible=False)).diagnosticar("x")
    estados = [p["estado"] for p in resultado["pasos"]]
    assert estados == ["error", "omitido", "omitido", "omitido", "omitido"]


def test_diagnostico_avisa_de_puertos_pendientes(tmp_path, servidor_tls):
    puerto, raiz = servidor_tls
    s = servicio(tmp_path, CaddyFalso(raiz), puertoHttps=puerto)
    s.emitirCertificado(["localhost"], "localhost")
    s.elegirPuertos("7090", str(puerto))
    titulos = [p["titulo"] for p in s.diagnosticar("localhost")["pasos"] if p["estado"] == "aviso"]
    assert "Puertos" in titulos


# ── Interfaz ──────────────────────────────────────────────────────────────────

@pytest.fixture
def con_caddy(crear_app, ca, monkeypatch):
    """La app como en Docker (CADDY_ADMIN_URL), con el Caddy falso inyectado.

    Sin el hilo de arranque: convergería contra el Caddy falso en paralelo con
    el test, y el orden de las cargas dependería de la suerte.
    """
    monkeypatch.setattr(tls.ServicioTls, "convergerEnSegundoPlano", lambda self: None)
    modulo = crear_app(CADDY_ADMIN_URL="http://127.0.0.1:1", HOST_LAN_IPS="192.168.1.50")
    modulo.TLS.cliente = CaddyFalso(ca[0])
    return modulo


def cliente_desde(modulo, base="http://192.168.1.50:7080"):
    cliente = modulo.app.test_client()
    cliente.post(
        "/login", data={"username": "root", "password": "contrasena-de-instalacion"}, base_url=base,
    )
    return cliente


def test_el_panel_es_solo_para_administradores(modulo):
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    assert cliente.get("/admin/https").status_code == 403
    assert cliente.post("/admin/https", data={"accion": "activar"}).status_code == 403


def test_sin_docker_el_panel_lo_explica(modulo):
    cliente = modulo.app.test_client()
    entrar(cliente, "root", "contrasena-de-instalacion")
    cuerpo = cliente.get("/admin/https").data.decode()
    assert "no se ha levantado con Docker" in cuerpo
    assert 'value="emitir"' not in cuerpo


def test_emitir_y_activar_desde_el_panel(con_caddy):
    base = "http://192.168.1.50:7080"
    cliente = cliente_desde(con_caddy, base)
    cuerpo = cliente.get("/admin/https", base_url=base).data.decode()
    assert "Emitir certificado" in cuerpo

    cliente.post("/admin/https", data={"accion": "emitir", "nombres": "192.168.1.50"}, base_url=base)
    cuerpo = cliente.get("/admin/https", base_url=base).data.decode()
    assert "Descargar la CA" in cuerpo
    assert "Certificado emitido, sin activar" in cuerpo

    cliente.post("/admin/https", data={"accion": "activar"}, base_url=base)
    assert con_caddy.TLS.httpsActivo() is True
    assert con_caddy.app.test_client().get("/api/health").get_json()["https"] is True


def test_emitir_cubre_solo_las_direcciones_del_servidor(con_caddy):
    """Sin lista en el formulario: la dirección en uso, las de la LAN y las guardadas."""
    con_caddy.TLS.emitirCertificado(["*.casa.lan"], "192.168.1.50")
    base = "http://nas.lan:7080"
    cliente = cliente_desde(con_caddy, base)
    assert 'name="nombres"' not in cliente.get("/admin/https", base_url=base).data.decode()
    cliente.post("/admin/https", data={"accion": "emitir"}, base_url=base)
    assert con_caddy.TLS.almacen.leer()["nombres"] == ["nas.lan", "192.168.1.50", "*.casa.lan"]


def test_los_nombres_automaticos_no_pasan_del_maximo(tmp_path, ca):
    s = servicio(tmp_path, CaddyFalso(ca[0]), lanIps=("192.168.1.50",))
    s.almacen.guardar(nombres=[f"viejo{n}.lan" for n in range(tls.MAX_NOMBRES)])
    nombres = s.nombresSugeridos("nas.lan")
    assert len(nombres) == tls.MAX_NOMBRES
    assert nombres[:2] == ["nas.lan", "192.168.1.50"]


def test_activar_desde_una_direccion_no_cubierta_se_explica(con_caddy):
    con_caddy.TLS.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    base = "http://192.168.1.99:7080"
    cliente = cliente_desde(con_caddy, base)
    respuesta = cliente.post("/admin/https", data={"accion": "activar"}, base_url=base, follow_redirects=True)
    assert "no cubre esa dirección" in respuesta.data.decode()
    assert con_caddy.TLS.httpsActivo() is False


def test_comprobar_en_este_aparato(con_caddy):
    con_caddy.TLS.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    base = "http://192.168.1.50:7080"
    cliente = cliente_desde(con_caddy, base)
    respuesta = cliente.post("/admin/https", data={"accion": "comprobar"}, base_url=base)
    assert "comprobar=1" in respuesta.headers["Location"]

    pagina = cliente.get("/admin/https?comprobar=1", base_url=base)
    assert 'data-url="https://192.168.1.50:7433/api/health"' in pagina.data.decode()
    # La CSP abre exactamente ese origen para el fetch, y nada más.
    assert "connect-src 'self' https://192.168.1.50:7433" in pagina.headers["Content-Security-Policy"]


def test_el_diagnostico_se_pinta(con_caddy):
    cliente = cliente_desde(con_caddy)
    cuerpo = cliente.get("/admin/https?diagnostico=1", base_url="http://192.168.1.50:7080").data.decode()
    assert "badge-diag-error" in cuerpo       # sin certificado emitido aún
    assert "Certificado emitido" in cuerpo


def test_guardar_puertos_desde_el_panel(con_caddy):
    base = "http://192.168.1.50:7080"
    cliente = cliente_desde(con_caddy, base)
    respuesta = cliente.post(
        "/admin/https", data={"accion": "puertos", "puerto_http": "8080", "puerto_https": "8443"},
        base_url=base, follow_redirects=True,
    )
    assert "./docker-up.sh" in respuesta.data.decode()
    assert con_caddy.TLS.puertoHttpsPedido() == 8443


def test_puerto_fijado_en_env_sale_bloqueado(crear_app, ca, monkeypatch):
    monkeypatch.setattr(tls.ServicioTls, "convergerEnSegundoPlano", lambda self: None)
    # Con monkeypatch y no como argumento: PORT no está en la lista que limpia
    # conftest (hay tests que lo fijan así), y se quedaría para los siguientes.
    monkeypatch.setenv("PORT", "8000")
    modulo = crear_app(CADDY_ADMIN_URL="http://127.0.0.1:1", PUERTOS_DE_ENV="http")
    modulo.TLS.cliente = CaddyFalso(ca[0])
    cuerpo = cliente_desde(modulo).get("/admin/https", base_url="http://192.168.1.50:7080").data.decode()
    assert "Fijado en .env (PORT)" in cuerpo


def test_un_error_del_proxy_se_cuenta_sin_500(con_caddy):
    con_caddy.TLS.cliente.vivo = False
    base = "http://192.168.1.50:7080"
    cliente = cliente_desde(con_caddy, base)
    respuesta = cliente.post(
        "/admin/https", data={"accion": "emitir", "nombres": "192.168.1.50"},
        base_url=base, follow_redirects=True,
    )
    assert respuesta.status_code == 200
    assert "proxy caído" in respuesta.data.decode()


def test_descarga_de_la_ca(con_caddy):
    anonimo = con_caddy.app.test_client()
    assert anonimo.get("/ca.crt").status_code == 404           # aún no hay CA

    con_caddy.TLS.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    respuesta = anonimo.get("/ca.crt")                          # pública, sin sesión
    assert respuesta.status_code == 200
    assert respuesta.mimetype == "application/x-x509-ca-cert"
    assert b"PRIVATE KEY" not in respuesta.data
    x509.load_pem_x509_certificate(respuesta.data)


def test_sin_docker_no_hay_ca_que_descargar(modulo):
    assert modulo.app.test_client().get("/ca.crt").status_code == 404


# ── Cookies con HTTP y HTTPS a la vez ─────────────────────────────────────────

def _cookies(respuesta):
    return respuesta.headers.getlist("Set-Cookie")


def test_por_http_las_cookies_van_sin_secure_y_con_su_nombre(con_caddy):
    respuesta = con_caddy.app.test_client().post(
        "/login", data={"username": "root", "password": "contrasena-de-instalacion"},
    )
    cookies = _cookies(respuesta)
    assert any(c.startswith("session=") and "Secure" not in c for c in cookies)
    assert any(c.startswith("remember_token=") and "Secure" not in c for c in cookies)


def test_por_https_las_cookies_llevan_secure_y_otro_nombre(con_caddy):
    """Caddy marca la petición con X-Forwarded-Proto: https (ProxyFix lo lee)."""
    respuesta = con_caddy.app.test_client().post(
        "/login", data={"username": "root", "password": "contrasena-de-instalacion"},
        headers={"X-Forwarded-Proto": "https"},
    )
    cookies = _cookies(respuesta)
    assert any(c.startswith("session_https=") and "Secure" in c for c in cookies)
    assert any(c.startswith("remember_token_https=") and "Secure" in c for c in cookies)
    assert not any(c.startswith("session=") for c in cookies)


def test_la_sesion_https_funciona_por_https(con_caddy):
    cliente = con_caddy.app.test_client()
    https = {"X-Forwarded-Proto": "https"}
    cliente.post(
        "/login", data={"username": "root", "password": "contrasena-de-instalacion"},
        headers=https, base_url="https://localhost",
    )
    assert cliente.get("/admin/https", headers=https, base_url="https://localhost").status_code == 200


def test_con_caddy_no_se_manda_hsts(con_caddy):
    """HSTS vale para el host entero sin mirar el puerto: convertiría en https
    el puerto en claro, que es el acceso de rescate."""
    respuesta = con_caddy.app.test_client().get("/login", headers={"X-Forwarded-Proto": "https"})
    assert "Strict-Transport-Security" not in respuesta.headers


def test_con_proxy_ajeno_todo_es_secure_y_hay_hsts(crear_app):
    modulo = crear_app(BEHIND_PROXY="true")
    respuesta = modulo.app.test_client().get("/login")
    assert "Strict-Transport-Security" in respuesta.headers
    assert modulo.app.config["SESSION_COOKIE_SECURE"] is True


# ── Contrato con los scripts del host ─────────────────────────────────────────

SH = shutil.which("sh")


def _resolver(tmp_path, env="", estado=None, config_ini="[server]\nport = 7080\nhttps_port = 7433\n"):
    (tmp_path / "config.ini").write_text(config_ini, encoding="utf-8")
    (tmp_path / ".env").write_text(env, encoding="utf-8")
    fichero_estado = tmp_path / "estado.json"
    fichero_estado.write_text(estado or "", encoding="utf-8")
    script = os.path.join(RAIZ, "docker-puertos.sh").replace("\\", "/")
    # leer_estado_tls se sustituye por un cat: es la única parte que necesita Docker.
    orden = (
        f'. "{script}"; leer_estado_tls() {{ cat estado.json; }}; '
        'resolver_puertos imagen; echo "$PORT $HTTPS_PORT $PUERTOS_DE_ENV"'
    )
    salida = subprocess.run([SH, "-c", orden], cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert salida.returncode == 0, salida.stderr
    return salida.stdout.split()


@pytest.mark.skipif(SH is None, reason="hace falta un sh para probar los scripts")
def test_scripts_usan_config_ini_por_defecto(tmp_path):
    assert _resolver(tmp_path) == ["7080", "7433"]


@pytest.mark.skipif(SH is None, reason="hace falta un sh para probar los scripts")
def test_scripts_leen_los_puertos_que_guarda_el_panel(tmp_path):
    datos = tmp_path / "datos"
    tls.AlmacenEstado(str(datos)).guardar(puertoHttp=8080, puertoHttps=8443)
    estado = (datos / "tls" / "estado.json").read_text("utf-8")
    assert _resolver(tmp_path, estado=estado) == ["8080", "8443"]


@pytest.mark.skipif(SH is None, reason="hace falta un sh para probar los scripts")
def test_scripts_env_manda_sobre_el_panel(tmp_path):
    datos = tmp_path / "datos"
    tls.AlmacenEstado(str(datos)).guardar(puertoHttp=8080, puertoHttps=8443)
    estado = (datos / "tls" / "estado.json").read_text("utf-8")
    assert _resolver(tmp_path, env="PORT=9000\n", estado=estado) == ["9000", "8443", "http"]


@pytest.mark.skipif(SH is None, reason="hace falta un sh para probar los scripts")
def test_scripts_nunca_publican_el_mismo_puerto_dos_veces(tmp_path):
    assert _resolver(tmp_path, env="PORT=7433\n")[:2] == ["7433", "7434"]


def test_un_host_manipulado_no_cuela_directivas_en_la_csp(con_caddy):
    cliente = cliente_desde(con_caddy, "http://localhost")
    respuesta = cliente.get("/admin/https", headers={"Host": "evil;script-src *"})
    csp = respuesta.headers["Content-Security-Policy"]
    assert "script-src *" not in csp
    assert csp.count("script-src") == 1


# ── QR y avisos de conexión ───────────────────────────────────────────────────

def test_el_panel_ensena_el_qr_de_la_ca_con_la_huella(con_caddy):
    base = "http://192.168.1.50:7080"
    cliente = cliente_desde(con_caddy, base)
    cuerpo = cliente.get("/admin/https", base_url=base).data.decode()
    assert 'class="qr"' not in cuerpo                           # aún no hay CA

    cliente.post("/admin/https", data={"accion": "emitir"}, base_url=base)
    cuerpo = cliente.get("/admin/https", base_url=base).data.decode()
    assert cuerpo.count('class="qr"') == 1                      # solo el de la CA
    assert "data:image/svg+xml" in cuerpo
    assert "http://192.168.1.50:7080/ca.crt" in cuerpo
    huella = tls.huellaEnPares(con_caddy.TLS.estadoPublico("192.168.1.50")["huellaCa"])
    assert huella in cuerpo


def test_desde_localhost_el_qr_lleva_la_ip_de_la_lan(con_caddy):
    base = "http://localhost:7080"
    cliente = cliente_desde(con_caddy, base)
    cliente.post("/admin/https", data={"accion": "emitir"}, base_url=base)
    cuerpo = cliente.get("/admin/https", base_url=base).data.decode()
    # Solo el bloque del QR: el texto de antes enseña la dirección de la barra.
    inicio = cuerpo.index('class="qr-bloque"')
    bloque = cuerpo[inicio:cuerpo.index("<h3>Windows</h3>", inicio)]
    assert "<code>http://192.168.1.50:7080/ca.crt</code>" in bloque
    assert "localhost" not in bloque


def test_con_el_https_activo_hay_qr_de_la_direccion_cifrada(con_caddy):
    base = "http://192.168.1.50:7080"
    cliente = cliente_desde(con_caddy, base)
    cliente.post("/admin/https", data={"accion": "emitir"}, base_url=base)
    cliente.post("/admin/https", data={"accion": "activar"}, base_url=base)
    cuerpo = cliente.get("/admin/https", base_url=base).data.decode()
    assert cuerpo.count('class="qr"') == 2
    assert "https://192.168.1.50:7433/" in cuerpo


def test_login_sin_https_avisa_de_que_va_en_claro(modulo):
    cuerpo = modulo.app.test_client().get("/login").data.decode()
    assert "Conexión sin cifrar" in cuerpo


def test_login_por_http_con_https_activo_enlaza_al_cifrado(con_caddy):
    con_caddy.TLS.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    con_caddy.TLS.activar("192.168.1.50")
    cuerpo = con_caddy.app.test_client().get(
        "/login", base_url="http://192.168.1.50:7080").data.decode()
    assert 'href="https://192.168.1.50:7433/login"' in cuerpo
    assert "Conexión sin cifrar" not in cuerpo


def test_login_por_https_no_avisa(con_caddy):
    con_caddy.TLS.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    con_caddy.TLS.activar("192.168.1.50")
    cuerpo = con_caddy.app.test_client().get(
        "/login", base_url="https://192.168.1.50:7433").data.decode()
    assert "sin cifrar" not in cuerpo


def test_el_aviso_sigue_tras_un_login_fallido(modulo):
    respuesta = modulo.app.test_client().post(
        "/login", data={"username": "root", "password": "mala"})
    assert "Conexión sin cifrar" in respuesta.data.decode()


def test_un_host_manipulado_no_entra_en_el_enlace_del_login(con_caddy):
    con_caddy.TLS.emitirCertificado(["192.168.1.50"], "192.168.1.50")
    con_caddy.TLS.activar("192.168.1.50")
    cuerpo = con_caddy.app.test_client().get(
        "/login", headers={"Host": "evil.example\"><script>:7080"}).data.decode()
    assert "evil" not in cuerpo
    assert 'href="https://192.168.1.50:7433/login"' in cuerpo

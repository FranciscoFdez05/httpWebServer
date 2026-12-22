"""Novedades de la versión publicada: lectura del CHANGELOG, caché y endpoint."""

import os

import pytest

import novedades
from conftest import RAIZ, crear_usuario, entrar

CHANGELOG = """# Registro de cambios

Introducción.

## [Sin publicar]

- Todavía no.

## [9.9.9] - 2026-12-01

### Añadido
- **Lo último**: con
  dos líneas.

## [9.9.8] — 2026-11-30

- Lo penúltimo.

## [1.0.0] - 2020-01-01

- Lo de siempre.
"""


def _consulta(respuestas, reloj=lambda: 0.0):
    """Consulta que va devolviendo (o lanzando) `respuestas`, y sus llamadas."""
    llamadas = []

    def descargar(url):
        respuesta = respuestas[min(len(llamadas), len(respuestas) - 1)]
        llamadas.append(url)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    return novedades.ConsultaNovedades("1.0.0", descargar=descargar, reloj=reloj), llamadas


# ── Extracción ───────────────────────────────────────────────────────────────

def test_solo_las_posteriores_a_la_instalada():
    resultado = novedades.extraerNovedades(CHANGELOG, "1.0.0")
    assert [n["version"] for n in resultado] == ["9.9.9", "9.9.8"]
    assert [n["fecha"] for n in resultado] == ["2026-12-01", "2026-11-30"]
    assert resultado[0]["texto"] == "### Añadido\n- **Lo último**: con\n  dos líneas."


def test_al_dia_no_hay_novedades():
    assert novedades.extraerNovedades(CHANGELOG, "9.9.9") == []


def test_compara_como_numeros_y_no_como_texto():
    texto = "## [2.10.0] - 2026-01-01\n- Nueva.\n\n## [2.9.0] - 2025-01-01\n- Vieja.\n"
    assert [n["version"] for n in novedades.extraerNovedades(texto, "2.9.0")] == ["2.10.0"]


def test_la_seccion_cortada_se_descarta():
    cortado = CHANGELOG.split("- Lo penúltimo")[0] + "- Lo pen"
    resultado = novedades.extraerNovedades(cortado, "1.0.0", cortado=True)
    assert [n["version"] for n in resultado] == ["9.9.9"]


def test_la_ultima_seccion_de_un_fichero_entero_vale():
    resultado = novedades.extraerNovedades("## [2.0.0]\r\n- Algo.\r\n", "1.0.0")
    assert resultado == [{"version": "2.0.0", "fecha": None, "texto": "- Algo."}]


@pytest.mark.parametrize("texto", ["", "sin títulos", "<html>404</html>"])
def test_texto_sin_versiones(texto):
    assert novedades.extraerNovedades(texto, "1.0.0") == []
    assert novedades.extraerNovedades(texto, "1.0.0", cortado=True) == []


def test_topes_de_versiones_y_de_longitud():
    texto = "".join(f"## [2.{n}.0]\n" + "- linea\n" * 2000 for n in range(20, 0, -1))
    resultado = novedades.extraerNovedades(texto, "1.0.0")
    assert len(resultado) == novedades.MAX_VERSIONES
    assert len(resultado[0]["texto"]) <= novedades.MAX_CARACTERES_VERSION + 3
    assert resultado[0]["texto"].endswith("- linea\n\n…")


def test_el_changelog_del_proyecto_se_entiende():
    with open(os.path.join(RAIZ, "CHANGELOG.md"), encoding="utf-8") as fichero:
        texto = fichero.read()
    # Sin nombrar versiones: el tope de MAX_VERSIONES deja fuera a las antiguas
    # conforme se publican nuevas.
    publicadas = [linea[4:linea.index("]")] for linea in texto.splitlines()
                  if linea.startswith("## [")]
    resultado = novedades.extraerNovedades(texto, publicadas[-1])
    assert [n["version"] for n in resultado] == publicadas[:-1][:novedades.MAX_VERSIONES]
    assert all(n["texto"] and n["fecha"] for n in resultado)
    # La instalada no cuenta como novedad.
    assert [n["version"] for n in novedades.extraerNovedades(texto, publicadas[1])] == publicadas[:1]


# ── Caché ────────────────────────────────────────────────────────────────────

def test_cache_hasta_que_caduca_se_fuerza_o_cambia_la_version():
    instante = [0.0]
    consulta, llamadas = _consulta([CHANGELOG.encode()], reloj=lambda: instante[0])
    assert len(consulta.hasta("9.9.9")) == 2
    consulta.hasta("9.9.9")
    assert len(llamadas) == 1
    consulta.hasta("9.9.9", forzar=True)
    assert len(llamadas) == 2
    consulta.hasta("10.0.0")
    assert len(llamadas) == 3
    instante[0] = novedades.CACHE_ACIERTO_S + 1
    consulta.hasta("10.0.0")
    assert len(llamadas) == 4


def test_un_fallo_deja_la_lista_vacia_y_se_reintenta_pronto():
    instante = [0.0]
    consulta, _ = _consulta([OSError("sin red"), CHANGELOG.encode()], reloj=lambda: instante[0])
    assert consulta.hasta("9.9.9") == []
    instante[0] = novedades.CACHE_FALLO_S + 1
    assert len(consulta.hasta("9.9.9")) == 2


def test_descarga_mas_grande_que_el_tope():
    relleno = "- linea\n" * (novedades.BYTES_MAXIMOS // 8)
    crudo = f"## [3.0.0]\n- Cabe.\n\n## [2.0.0]\n{relleno}".encode()
    consulta, _ = _consulta([crudo])
    assert [n["version"] for n in consulta.hasta("3.0.0")] == ["3.0.0"]


# ── Endpoint ─────────────────────────────────────────────────────────────────

def _preparar(monkeypatch, modulo, publicada):
    consulta, llamadas = _consulta([CHANGELOG.encode()])
    monkeypatch.setattr(modulo, "version_publicada", lambda forzar=False: publicada)
    monkeypatch.setattr(modulo, "NOVEDADES", consulta)
    cliente = modulo.app.test_client()
    entrar(cliente, "root", "contrasena-de-instalacion")
    return cliente, llamadas


def test_version_nueva_trae_sus_novedades(modulo, monkeypatch):
    cliente, _ = _preparar(monkeypatch, modulo, "9.9.9")
    datos = cliente.get("/api/version?forzar=1").get_json()
    assert datos["al_dia"] is False
    assert [n["version"] for n in datos["novedades"]] == ["9.9.9", "9.9.8"]


@pytest.mark.parametrize("publicada", [None, "0.0.1"])
def test_sin_version_nueva_no_se_descarga_el_changelog(modulo, monkeypatch, publicada):
    cliente, llamadas = _preparar(monkeypatch, modulo, publicada)
    assert cliente.get("/api/version").get_json()["novedades"] == []
    assert llamadas == []


def test_version_solo_para_admin(modulo):
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    assert cliente.get("/api/version").status_code == 403


def test_la_ventana_lleva_el_hueco_de_las_novedades(modulo, monkeypatch):
    cliente, _ = _preparar(monkeypatch, modulo, "9.9.9")
    pagina = cliente.get("/").get_data(as_text=True)
    assert 'id="act-novedades"' in pagina and 'id="act-comprobar"' in pagina

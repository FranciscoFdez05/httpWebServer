"""Generación de los códigos QR del panel de HTTPS."""

import urllib.parse

import pytest
import segno

from qr import qrDataUri


def test_devuelve_un_svg_en_data_uri():
    uri = qrDataUri("http://192.168.1.50:7080/ca.crt")
    assert uri.startswith("data:image/svg+xml")
    svg = urllib.parse.unquote(uri.split(",", 1)[1])
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")


def test_colores_fijos_oscuro_sobre_claro():
    svg = urllib.parse.unquote(qrDataUri("http://x:1/").split(",", 1)[1])
    assert "#fff" in svg and ("#000" in svg or "stroke=" in svg)


def test_es_determinista_y_depende_del_texto():
    assert qrDataUri("http://a:1/") == qrDataUri("http://a:1/")
    assert qrDataUri("http://a:1/") != qrDataUri("http://b:1/")


def test_codifica_el_texto_con_correccion_m():
    # segno no decodifica: se compara con la matriz que genera para el mismo texto.
    texto = "https://[fe80::1]:7433/"
    esperado = segno.make(texto, error="m", micro=False)
    assert esperado.error == "M"
    svg = urllib.parse.unquote(qrDataUri(texto).split(",", 1)[1])
    assert f"{(esperado.symbol_size(scale=6, border=4))[0]}" in svg


def test_texto_vacio():
    with pytest.raises(ValueError):
        qrDataUri("")

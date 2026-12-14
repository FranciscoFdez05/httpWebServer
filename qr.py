"""Códigos QR para abrir una dirección del servidor desde el móvil.

Se generan en el servidor como SVG dentro de un data: URI, así que la página
no carga JavaScript ni hojas externas y la CSP no cambia (img-src ya admite
data:). segno es Python puro y no arrastra dependencias.
"""

from __future__ import annotations

import segno

# Nivel M (15 % de redundancia): aguanta reflejos de pantalla sin que el
# código crezca tanto como con Q o H.
NIVEL_CORRECCION = "m"
ESCALA = 6
# Los lectores necesitan un margen claro de 4 módulos alrededor del código.
MARGEN = 4
# Fijos y no del tema: un QR claro sobre oscuro no lo leen todos los móviles.
COLOR_OSCURO = "#000"
COLOR_CLARO = "#fff"


def qrDataUri(texto: str) -> str:
    """QR del texto como imagen SVG lista para el atributo src de un <img>.

    Args:
        texto: lo que codifica el QR, normalmente una URL.

    Returns:
        Un URI data:image/svg+xml.

    Raises:
        ValueError: si el texto está vacío.

    Example:
        >>> qrDataUri("http://192.168.1.50:7080/ca.crt").startswith("data:image/svg+xml")
        True
    """
    if not texto:
        raise ValueError("No hay nada que codificar en el QR.")
    codigo = segno.make(texto, error=NIVEL_CORRECCION, micro=False)
    return codigo.svg_data_uri(scale=ESCALA, border=MARGEN,
                               dark=COLOR_OSCURO, light=COLOR_CLARO)

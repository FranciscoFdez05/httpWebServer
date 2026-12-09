"""Utilidades de red: pertenencia a la LAN e IP local de la máquina."""

from __future__ import annotations

import ipaddress
import socket

# Las redes que cuentan como "de casa", escritas una a una a propósito. La
# alternativa cómoda —ipaddress.is_private— mete dentro cosas que no son una
# LAN (los rangos de documentación como 203.0.113.0/24, por ejemplo), y aquí de
# esta lista depende a quién se le aplica el límite de subida.
REDES_LAN = tuple(ipaddress.ip_network(red) for red in (
    "10.0.0.0/8",        # RFC 1918
    "172.16.0.0/12",     # RFC 1918 (incluye el puente de Docker, 172.17.x)
    "192.168.0.0/16",    # RFC 1918
    "127.0.0.0/8",       # la propia máquina
    "169.254.0.0/16",    # enlace local, sin DHCP
    "::1/128",           # la propia máquina, IPv6
    "fc00::/7",          # direcciones únicas locales, IPv6
    "fe80::/10",         # enlace local, IPv6
))

# Separadas por versión una sola vez: así cada consulta solo recorre las redes
# que pueden contener la dirección, sin filtrar la tupla entera en cada petición.
_REDES_POR_VERSION = {
    4: tuple(red for red in REDES_LAN if red.version == 4),
    6: tuple(red for red in REDES_LAN if red.version == 6),
}


def esDeLaLan(ip: str | None) -> bool:
    """Si la petición viene de la propia red (o de la propia máquina).

    Se mira la IP de origen tal cual la ve la aplicación. Detrás de un proxy
    inverso eso es la IP del proxy —privada— salvo que BEHIND_PROXY esté a true
    y ProxyFix esté leyendo X-Forwarded-For; de ahí el aviso en la pantalla de
    Ajustes, porque con un proxy mal configurado todo el mundo parecería estar
    dentro de la LAN.

    Args:
        ip: Dirección IPv4 o IPv6 en texto; None o basura cuentan como fuera.

    Returns:
        True si la dirección está en alguna de REDES_LAN.

    Example:
        >>> esDeLaLan("192.168.1.10")
        True
        >>> esDeLaLan("8.8.8.8")
        False
    """
    if not ip:
        return False
    try:
        direccion = ipaddress.ip_address(ip)
    except ValueError:
        return False
    # Un cliente IPv4 sobre un socket IPv6 llega como ::ffff:192.168.1.7, y
    # sobre esa forma is_private no responde por la IPv4 que lleva dentro.
    direccion = getattr(direccion, "ipv4_mapped", None) or direccion
    return any(direccion in red for red in _REDES_POR_VERSION[direccion.version])


def lanIp() -> str:
    """IP de esta máquina en la LAN, para imprimir una URL utilizable.

    Returns:
        La IP de la interfaz de salida, o 127.0.0.1 si no hay red.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as conexion:
        try:
            # No envía nada: solo hace que el SO elija la interfaz de salida.
            conexion.connect(("8.8.8.8", 80))
            return conexion.getsockname()[0]
        except OSError:
            return "127.0.0.1"

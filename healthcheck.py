"""Comprobación de salud del contenedor de la aplicación.

Sale con 0 si la aplicación responde y con 1 si no. Docker lo usa para marcar
el contenedor como healthy o unhealthy.

La app sirve siempre en claro (el TLS lo termina Caddy, en su contenedor), así
que basta con una petición http a 127.0.0.1. El camino completo a través del
proxy lo comprueban el healthcheck de Caddy y docker-update.sh.
"""

import os
import sys
import urllib.error
import urllib.request

PUERTO = os.environ.get("PORT", "7080")
URL = f"http://127.0.0.1:{PUERTO}/api/health"


def main() -> int:
    """Pide /api/health y traduce la respuesta a un código de salida.

    Returns:
        0 si la aplicación responde 200, 1 en cualquier otro caso.
    """
    try:
        with urllib.request.urlopen(URL, timeout=5) as respuesta:
            return 0 if respuesta.status == 200 else 1
    except (urllib.error.URLError, OSError):
        return 1


if __name__ == "__main__":
    sys.exit(main())

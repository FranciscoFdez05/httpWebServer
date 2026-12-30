"""Ganchos de Gunicorn. Lo lee solo, por el nombre, al arrancar en /app."""


def post_worker_init(worker):
    """Reaplica en Caddy el HTTPS guardado, una vez y desde un worker ya creado.

    No puede hacerse al importar app.py: con --preload eso ocurre antes del
    fork, y un worker creado mientras el hilo trabaja hereda bloqueados los
    cerrojos que el hilo tuviera cogidos. Se quedaba colgado para siempre en la
    primera petición que calculase un hash.
    """
    if worker.age == 1:     # solo el primero; los que lo sustituyan, no
        import app
        app.TLS.convergerEnSegundoPlano()

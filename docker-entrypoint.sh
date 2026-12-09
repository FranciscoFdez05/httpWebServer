#!/usr/bin/env sh
# Arranque del contenedor.
#
# Antes esto era una línea CMD con un python -c dentro de comillas dentro de un
# sh -c, y un fallo ahí solo se veía como un contenedor que reinicia en bucle.
#
# La app sirve SIEMPRE en claro: el TLS lo termina el contenedor de Caddy
# (ver tls.py y docker-compose.yml), que se reconfigura en caliente sin
# reiniciar esto.
set -e

# Mismo criterio que app.py: manda el entorno, y si no hay nada, config.ini.
if [ -z "$PORT" ]; then
    PORT=$(python -c "import configparser;c=configparser.ConfigParser();c.read('config.ini');print(c.getint('server','port',fallback=7080))")
fi

echo "Aplicación escuchando en http://0.0.0.0:${PORT} (detrás de Caddy)."

# --timeout 0 desactiva el límite por petición: con subidas grandes en una red
# lenta, el timeout por defecto de gunicorn (30 s) corta la conexión a mitad
# de subida y se ve como un "WORKER TIMEOUT" sin más explicación.
exec gunicorn \
    --preload \
    --timeout 0 \
    --bind "0.0.0.0:${PORT}" \
    --workers 2 \
    app:app

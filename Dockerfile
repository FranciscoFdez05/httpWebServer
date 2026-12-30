FROM python:3.12-slim

WORKDIR /app

# exiftool para "Ver metadatos". --no-install-recommends evita arrastrar
# decenas de MB de extras que no se usan (solo hace falta el binario y Perl).
RUN apt-get update     && apt-get install -y --no-install-recommends libimage-exiftool-perl     && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Avisos de licencia de lo que va dentro de la imagen. Salen de los propios
# paquetes instalados, así que no se quedan atrás al cambiar una versión.
RUN { \
        echo "Avisos de licencia de terceros incluidos en esta imagen."; \
        echo "Los de los paquetes de Debian (ExifTool, Perl...) están en /usr/share/doc/*/copyright."; \
        find /usr/local/lib/python3.12/LICENSE.txt /usr/local/lib/python3.12/site-packages/*.dist-info -type f \
            \( -iname "*licen[sc]e*" -o -iname "copying*" -o -iname "notice*" -o -iname "copyright*" \) \
            | sort | while IFS= read -r f; do \
                printf '\n===== %s =====\n\n' "${f#/usr/local/lib/python3.12/}"; cat "$f"; \
            done; \
    } > THIRD-PARTY-NOTICES.txt

COPY app.py accesos.py actualizacion.py ajustes.py carpetas.py cifrado.py copias.py doblefactor.py empaquetado.py enlaces.py estado.py gestion.py mantenimiento.py metadatos.py novedades.py papelera.py qr.py subidas.py tls.py healthcheck.py gunicorn.conf.py config.ini ./
COPY templates/ templates/
COPY static/ static/
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# UID/GID fijo para el usuario no-root. Se crea /data (uploads + app.db +
# secret_key + tls) ya con este dueño: como ftp_data es un volumen con nombre,
# Docker copia el contenido/permisos de esta carpeta a la primera creación
# del volumen, así el proceso puede escribir en él sin correr como root.
#
# /data/tls con 700: ahí vive el estado del HTTPS y, en instalaciones que
# vienen de la 1.x, la clave de la CA antigua (ya sin uso, pero sigue siendo
# una clave). La CA actual la guarda Caddy en su propio volumen.
RUN chmod +x /usr/local/bin/docker-entrypoint.sh \
    && groupadd -g 1000 appuser \
    && useradd -u 1000 -g appuser -M -s /usr/sbin/nologin appuser \
    && mkdir -p /data/uploads /data/tls /copias \
    && chown -R appuser:appuser /data /app /copias \
    && chmod 700 /data/tls /copias

ENV DATA_DIR=/data
# Otro volumen, para poder ponerlo en otro disco (ver docker-compose.yml).
ENV BACKUP_DIR=/copias

USER appuser

# Puerto informativo (documentación): el valor real siempre viene del entorno
# o de config.ini. Este contenedor no publica nada: lo hace el de Caddy.
EXPOSE 7080

# El arranque vive en docker-entrypoint.sh: en una línea CMD con un python -c
# dentro de comillas dentro de un sh -c, un fallo solo se ve como un
# contenedor reiniciando en bucle.
CMD ["docker-entrypoint.sh"]

#!/usr/bin/env sh
# Crea dist/httpwebserver-docker-<versión>.tar.gz: lo justo para instalar sin
# clonar el repositorio. La aplicación va en la imagen de ghcr.io.
#
# El compose sale del docker-compose.yml de siempre cambiando solo de dónde
# viene la imagen, para no mantener dos.
#
# Uso: sh tools/paquete/empaquetar.sh <versión> <imagen sin etiqueta>
set -eu

VERSION="$1"
IMAGEN="$2"
cd "$(dirname "$0")/../.."

NOMBRE="httpwebserver-docker"
DESTINO="dist/$NOMBRE"
rm -rf "$DESTINO"
mkdir -p "$DESTINO/tools/actualizador"

# «name» fijo: el proyecto de Compose no depende de cómo se llame la carpeta.
awk -v imagen="$IMAGEN" -v version="$VERSION" '
    NR == 1 { print "name: httpwebserver" }
    /^    build: \.$/ { saltar = 1; builds++; next }
    saltar && /^    image:/ {
        printf "    image: \"%s:${APP_VERSION:-%s}\"\n", imagen, version
        saltar = 0; imagenes++; next
    }
    !saltar { print }
    END { if (builds != 1 || imagenes != 1) exit 1 }
' docker-compose.yml > "$DESTINO/docker-compose.yml" || {
    echo "docker-compose.yml ha cambiado de forma: revisa tools/paquete/empaquetar.sh" >&2
    exit 1
}

echo "$VERSION" > "$DESTINO/VERSION"
cp .env.example config.ini Caddyfile CHANGELOG.md LICENSE \
    docker-up.sh docker-update.sh docker-puertos.sh "$DESTINO/"
cp tools/paquete/INSTALAR.md "$DESTINO/"
cp tools/actualizador/canal.sh tools/actualizador/vigilante.sh \
    tools/actualizador/instalar.sh "$DESTINO/tools/actualizador/"
chmod 755 "$DESTINO/docker-up.sh" "$DESTINO/docker-update.sh"

tar -czf "dist/$NOMBRE-$VERSION.tar.gz" -C dist "$NOMBRE"
rm -rf "$DESTINO"
echo "dist/$NOMBRE-$VERSION.tar.gz"

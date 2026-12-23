#!/usr/bin/env sh
# Lanza el stack (la app y su Caddy) con los puertos y la versión que usa la
# propia app, para que el mapeo host:contenedor de docker-compose.yml
# (${PORT}, ${HTTPS_PORT}) y la etiqueta de la imagen (${APP_VERSION}) no
# puedan desincronizarse del código. También es como se aplica un cambio de
# puertos hecho desde Administración → HTTPS.
# Para ACTUALIZAR una instalación ya en marcha usa ./docker-update.sh.
# Uso: ./docker-up.sh [args...]
set -e
cd "$(dirname "$0")"

SERVICIO="httpwebserver"

# La regla de qué puerto manda (.env, panel, config.ini) vive en un solo sitio.
. ./docker-puertos.sh

if ! command -v docker >/dev/null 2>&1; then
    echo "Error: docker no está instalado o no está en el PATH." >&2
    exit 1
fi

# Si no existe .env todavía (primer arranque en esta máquina), lo crea a
# partir de .env.example con una SECRET_KEY aleatoria ya generada, para
# no tener que hacerlo a mano. Los puertos NO se siembran: sin PORT en .env
# se pueden elegir desde Administración → HTTPS, y si no, salen de config.ini.
if [ ! -f .env ]; then
    if command -v openssl >/dev/null 2>&1; then
        SECRET_KEY=$(openssl rand -hex 32)
    else
        # Sin openssl: 64 hex desde el generador del kernel.
        SECRET_KEY=$(od -An -tx1 -N32 /dev/urandom | tr -d ' \n')
    fi
    if [ ${#SECRET_KEY} -lt 32 ]; then
        echo "Error: no se pudo generar una SECRET_KEY aleatoria." >&2
        exit 1
    fi
    sed -e "s|^SECRET_KEY=.*|SECRET_KEY=$SECRET_KEY|" .env.example > .env
    chmod 600 .env
    echo "Creado .env con una SECRET_KEY nueva generada automáticamente."
fi

# Etiqueta de la imagen. Sin esto cada build dejaría la imagen anterior sin
# nombre, y docker-update.sh no tendría ninguna versión a la que volver si la
# nueva no llega a arrancar.
#
# En el paquete se puede pedir otra versión: APP_VERSION=2.3.1 ./docker-up.sh
if ! es_paquete || [ -z "${APP_VERSION:-}" ]; then
    APP_VERSION=$(version_del_codigo)
fi
[ -n "$APP_VERSION" ] || APP_VERSION="dev"
export APP_VERSION

# Las IPs de este servidor en la LAN. Se pasan al contenedor porque desde
# dentro no se pueden averiguar —allí solo se ve la IP del puente de Docker— y
# son justo las que tiene que cubrir el certificado si se activa el HTTPS.
ips_de_la_lan() {
    if command -v hostname >/dev/null 2>&1 && hostname -I >/dev/null 2>&1; then
        hostname -I
    elif command -v ip >/dev/null 2>&1; then
        ip -4 -o addr show scope global | awk '{split($4,a,"/"); printf "%s ", a[1]}'
    fi
}
HOST_LAN_IPS=$(ips_de_la_lan)
export HOST_LAN_IPS

# El volumen es "external": lo crea el script, no Compose. Así "docker compose
# down -v" no puede borrar los archivos subidos ni la base de datos. Crearlo es
# idempotente: si ya existe, no hace nada.
docker volume create httpWebServer >/dev/null

# Primero la imagen y después los puertos: lo elegido en el panel vive en el
# volumen de datos y se lee con la propia imagen de la app (ver
# docker-puertos.sh), así que tiene que existir antes.
IMAGEN=$(imagen_del_compose)
preparar_imagen "$IMAGEN" "$APP_VERSION"
resolver_puertos "$IMAGEN:$APP_VERSION"

docker compose up -d "$@"

# El vigilante del host es quien atiende el botón «Actualizar» de la web (ver
# tools/actualizador/). Idempotente; si no se puede instalar, se avisa y la
# web sigue funcionando, solo que sin ese botón.
sh ./tools/actualizador/instalar.sh --silencioso \
    || echo "Aviso: no se pudo instalar el vigilante de actualizaciones (tools/actualizador/instalar.sh)." >&2

# "up -d" vuelve en cuanto crea los contenedores, aunque la app se caiga al
# segundo. Si no está en marcha, mejor decirlo aquí que dejar que se descubra
# al abrir la web.
if ! docker compose ps --status running --services 2>/dev/null | grep -qx "$SERVICIO"; then
    echo "Aviso: la aplicación no está en marcha. Mira: docker compose logs $SERVICIO" >&2
fi

# La app escucha dentro de su contenedor y Caddy publica los puertos en el
# host, así que cualquier equipo de la LAN entra por la IP de este servidor.
# Se muestran las IPs locales para no tener que buscarlas.
IPS=$(ips_de_la_lan)
[ -n "$IPS" ] || IPS="<IP-de-este-servidor>"
echo
echo "Servidor $APP_VERSION levantado. Accesos desde la LAN:"
for ip in $IPS; do
    echo "  http://$ip:$PORT"
done
if json_https_activo "$ESTADO_TLS"; then
    for ip in $IPS; do
        echo "  https://$ip:$HTTPS_PORT"
    done
else
    echo
    echo "Va por HTTP sin cifrar: la contraseña y la sesión viajan en claro."
    echo "Para cifrarlo en la LAN, entra como administrador en /admin/https."
fi
echo
echo "Si no responde desde otro equipo, abre los puertos en el firewall:"
echo "  sudo ufw allow $PORT/tcp && sudo ufw allow $HTTPS_PORT/tcp"

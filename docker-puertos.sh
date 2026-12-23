# shellcheck shell=sh
# Puertos con los que levantar el stack. Se carga con "." desde docker-up.sh y
# docker-update.sh (no se ejecuta suelto), para que la regla viva en un solo
# sitio: si cada script la repitiese, bastaría con que uno cambiara para que el
# puerto que publica Docker y el que usa la app se separasen.
#
# Orden de prioridad, para cada uno de los dos puertos:
#
#   1. .env (PORT, HTTPS_PORT): la configuración de ESTA máquina. Manda sobre
#      todo, y el panel la enseña bloqueada (se le pasa PUERTOS_DE_ENV).
#   2. Lo elegido en Administración → HTTPS, en /data/tls/estado.json, dentro
#      del volumen de datos.
#   3. config.ini ([server] port y https_port), los valores de fábrica.
#   4. 7080 y 7443.
#
# Shell puro, sin python en el host, como el resto de los scripts.

# Con VERSION y sin app.py esto es el paquete de una release: la imagen se
# descarga de ghcr.io en vez de construirse (ver tools/paquete/).
es_paquete() {
    [ -f VERSION ] && [ ! -f app.py ]
}

# La versión vive en app.py (`__version__`), que es lo que devuelve también
# /api/health; en el paquete, en VERSION.
version_del_codigo() {
    if es_paquete; then
        head -n 1 VERSION
    else
        sed -n 's/^__version__ = "\(.*\)"/\1/p' app.py | head -n 1
    fi
}

# Nombre de la imagen de la app, sin etiqueta, tal como está en el compose.
imagen_del_compose() {
    sed -n 's/^ *image: "\(.*\):\${APP_VERSION.*/\1/p' docker-compose.yml | head -n 1
}

# Deja lista la imagen $1:$2: la construye o, en el paquete, la descarga si no
# está ya.
preparar_imagen() {
    if ! es_paquete; then
        docker compose build
    elif ! docker image inspect "$1:$2" >/dev/null 2>&1; then
        docker pull "$1:$2"
    fi
}

PUERTO_HTTP_FABRICA=7080
PUERTO_HTTPS_FABRICA=7443

# Valor de una clave de una sección de config.ini.
valor_ini() {
    awk -F= -v seccion="$1" -v clave="$2" '
        /^[[:space:]]*\[/ { s=$0; gsub(/[][ \t\r]/, "", s); next }
        s == seccion {
            k=$1; gsub(/[ \t\r]/, "", k)
            if (k == clave) { v=$2; gsub(/[ \t\r]/, "", v); print v; exit }
        }
    ' config.ini 2>/dev/null
}

# Valor numérico de una variable de .env (vacío si no está o está comentada).
valor_env() {
    [ -f .env ] || return 0
    sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*\([0-9][0-9]*\).*/\1/p" .env | head -n 1
}

# Un puerto que el contenedor puede abrir sin privilegios.
puerto_valido() {
    case "$1" in
        ''|*[!0-9]*) return 1 ;;
    esac
    [ "$1" -ge 1024 ] && [ "$1" -le 65535 ]
}

# Número de una clave de estado.json leído por la entrada estándar. tls.py lo
# escribe con una clave por línea (json.dump con indent), que es lo que permite
# leerlo con sed; un null o una clave ausente dan vacío.
json_numero() {
    sed -n "s/.*\"$1\"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p" | head -n 1
}

# Si estado.json dice que el HTTPS está activo.
json_https_activo() {
    printf '%s' "$1" | grep -q '"activado"[[:space:]]*:[[:space:]]*true'
}

# Lee estado.json del volumen con la imagen de la app, que ya está construida
# y trae el usuario dueño de /data/tls (700). Sin red: solo lee un fichero.
leer_estado_tls() {
    docker run --rm --network none -v httpWebServer:/data:ro --entrypoint cat \
        "$1" /data/tls/estado.json 2>/dev/null || true
}

# Resuelve y exporta PORT, HTTPS_PORT y PUERTOS_DE_ENV.
# $1: imagen de la app con la que leer el estado (httpwebserver:<versión>).
# Deja también ESTADO_TLS con el contenido de estado.json, por si quien llama
# quiere saber si el HTTPS está activo.
resolver_puertos() {
    ESTADO_TLS=$(leer_estado_tls "$1")
    PUERTOS_DE_ENV=""

    PORT=$(valor_env PORT)
    if puerto_valido "$PORT"; then
        PUERTOS_DE_ENV="http"
    else
        PORT=$(printf '%s' "$ESTADO_TLS" | json_numero puertoHttp)
        puerto_valido "$PORT" || PORT=$(valor_ini server port)
        puerto_valido "$PORT" || PORT=$PUERTO_HTTP_FABRICA
    fi

    HTTPS_PORT=$(valor_env HTTPS_PORT)
    if puerto_valido "$HTTPS_PORT"; then
        PUERTOS_DE_ENV="$PUERTOS_DE_ENV https"
    else
        HTTPS_PORT=$(printf '%s' "$ESTADO_TLS" | json_numero puertoHttps)
        puerto_valido "$HTTPS_PORT" || HTTPS_PORT=$(valor_ini server https_port)
        puerto_valido "$HTTPS_PORT" || HTTPS_PORT=$PUERTO_HTTPS_FABRICA
    fi

    # Dos servicios no pueden publicar el mismo puerto: Docker se negaría a
    # levantar y el servidor se quedaría parado. Antes que eso, se mueve el HTTPS.
    if [ "$PORT" = "$HTTPS_PORT" ]; then
        if [ "$PORT" = "$PUERTO_HTTPS_FABRICA" ]; then
            HTTPS_PORT=$((PORT + 1))
        else
            HTTPS_PORT=$PUERTO_HTTPS_FABRICA
        fi
        echo "Aviso: el puerto HTTP y el HTTPS coincidían ($PORT); el HTTPS pasa al $HTTPS_PORT." >&2
    fi

    export PORT HTTPS_PORT PUERTOS_DE_ENV
}

# shellcheck shell=sh
# Funciones compartidas por vigilante.sh y docker-update.sh. No se ejecuta:
# se carga con `.`.
#
# El canal entre la web y el host son unos pocos ficheros en
# /data/actualizacion, dentro del volumen de datos:
#
#   solicitud.json  lo escribe la web al pulsar «Actualizar»
#   latido          lo toca el vigilante en cada pasada (prueba de vida)
#   estado.json     lo escribe el vigilante: en_marcha, ok o fallo
#   fase.json       lo escribe docker-update.sh en cada paso (progreso)
#
# El volumen es un volumen con nombre, no una carpeta del host: leerlo
# directamente desde fuera exigiría root. Por eso todo pasa por
# `docker compose exec`, que además escribe como el usuario sin privilegios
# del contenedor: nada de lo que hay en el volumen puede hacer que el host
# siga un enlace simbólico y escriba donde no debe.

CANAL_SERVICIO="${CANAL_SERVICIO:-httpwebserver}"
# El mismo directorio que actualizacion.py (DATA_DIR del contenedor + nombre).
CANAL_DIR="${CANAL_DIR:-/data/actualizacion}"
# Segundos como mucho por llamada al contenedor: un contenedor colgado no
# puede dejar la pasada del vigilante (ni la actualización) esperando para
# siempre.
CANAL_TOPE=20

CERROJO="logs/actualizador.lock"
# Más que lo que puede tardar una actualización entera. Pasado este plazo un
# cerrojo se da por abandonado aunque el pid siga existiendo (el pid puede
# haberlo reutilizado otro proceso tras un reinicio del host).
MINUTOS_CERROJO=60

canal_con_tope() {
    if command -v timeout >/dev/null 2>&1; then
        timeout "$CANAL_TOPE" "$@"
    else
        "$@"
    fi
}

# Ejecuta $1 con sh dentro del contenedor de la aplicación. La entrada
# estándar pasa tal cual.
canal_sh() {
    canal_con_tope docker compose exec -T "$CANAL_SERVICIO" sh -c "$1"
}

# Escribe la entrada estándar en $CANAL_DIR/$1. Temporal y renombrado: la web
# lee estos ficheros cada pocos segundos y no puede pillarlos a medias. $1 es
# siempre un nombre fijo de estos scripts, nunca un dato externo.
canal_escribir() {
    canal_sh "mkdir -p $CANAL_DIR && cat > $CANAL_DIR/.$1.tmp && mv -f $CANAL_DIR/.$1.tmp $CANAL_DIR/$1"
}

# Deja $1 listo para ir entre comillas en un JSON, en una línea y con tope de
# longitud. La salida de docker-update.sh lleva colores ANSI: sin quitarlos, el
# ESC se cuela en el JSON, que no admite caracteres de control.
canal_json_texto() {
    esc=$(printf '\033')
    printf '%s' "$1" \
        | sed "s/${esc}\[[0-9;]*[A-Za-z]//g" \
        | tr '\n\r\t' '   ' | tr -d '\000-\037\177' \
        | sed 's/\\/\\\\/g; s/"/\\"/g' \
        | cut -c1-500
}

# Fecha ISO 8601 con zona («+01:00», con los dos puntos que exige el estándar).
# Sin `date -Is`, que solo existe en GNU.
canal_ahora() {
    date +%Y-%m-%dT%H:%M:%S%z | sed 's/\([0-9][0-9]\)$/:\1/'
}

# $1 estado (en_marcha | ok | fallo) · $2 código de salida · $3 detalle
canal_estado() {
    printf '{"estado": "%s", "momento": "%s", "codigo": %s, "detalle": "%s"}\n' \
        "$1" "$(canal_ahora)" "$2" "$(canal_json_texto "$3")" | canal_escribir estado.json
}

# $1 fase (clave fija que entiende la web) · $2 detalle opcional
canal_fase() {
    printf '{"fase": "%s", "momento": "%s", "detalle": "%s"}\n' \
        "$1" "$(canal_ahora)" "$(canal_json_texto "${2:-}")" | canal_escribir fase.json
}

# ── Cerrojo ──────────────────────────────────────────────────────────────────
# Lo comparten el vigilante y docker-update.sh lanzado a mano: dos
# actualizaciones a la vez se pisarían el build, el `up` y la vuelta atrás.
# Vive en logs/ del host, que el contenedor no monta.

cerrojo_obsoleto() {
    if [ -f "$CERROJO/pid" ]; then
        pid=$(cat "$CERROJO/pid" 2>/dev/null)
        case "$pid" in
            ''|*[!0-9]*) return 0 ;;
        esac
        kill -0 "$pid" 2>/dev/null || return 0
        [ -n "$(find "$CERROJO/pid" -mmin "+$MINUTOS_CERROJO" 2>/dev/null)" ]
        return
    fi
    # Sin pid: otra pasada acaba de crear el directorio y aún no lo ha
    # escrito. Un minuto de margen antes de darlo por abandonado.
    [ -n "$(find "$CERROJO" -maxdepth 0 -mmin +1 2>/dev/null)" ]
}

# Devuelve 0 si se ha cogido el cerrojo para el proceso $1.
coger_cerrojo() {
    mkdir -p "$(dirname "$CERROJO")"
    # mkdir es atómico: de dos procesos a la vez solo uno lo crea.
    if ! mkdir "$CERROJO" 2>/dev/null; then
        cerrojo_obsoleto || return 1
        # mv y no rm: de dos que lo vean obsoleto a la vez, solo uno se lo
        # lleva, y el otro no borra el cerrojo recién creado.
        mv "$CERROJO" "$CERROJO.obsoleto.$1" 2>/dev/null || return 1
        rm -rf "$CERROJO.obsoleto.$1"
        mkdir "$CERROJO" 2>/dev/null || return 1
    fi
    echo "$1" > "$CERROJO/pid"
}

soltar_cerrojo() {
    rm -rf "$CERROJO"
}

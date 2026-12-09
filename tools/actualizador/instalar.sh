#!/usr/bin/env sh
# Instala el vigilante de actualizaciones en el crontab de tu usuario, para
# que se ejecute cada minuto. Sin sudo: el vigilante lanza docker-update.sh,
# que se niega a correr como root, así que tiene que ser el crontab del mismo
# usuario que actualiza a mano.
#
# Es idempotente: si ya está instalado para este proyecto no cambia nada, y si
# el proyecto se ha movido de carpeta sustituye la línea vieja. docker-up.sh y
# docker-update.sh lo llaman solos; a mano solo hace falta una vez, tras
# actualizar desde una versión que todavía no lo traía.
#
# Uso:  sh tools/actualizador/instalar.sh            instalar
#       sh tools/actualizador/instalar.sh --quitar   desinstalar
#       sh tools/actualizador/instalar.sh --silencioso
set -eu

AQUI=$(cd "$(dirname "$0")" && pwd)
PROYECTO=$(cd "$AQUI/../.." && pwd)
# La marca lleva la ruta: varios proyectos en la misma máquina no se pisan.
MARCA="# httpWebServer-actualizador $PROYECTO"

QUITAR=0
SILENCIOSO=0
for argumento in "$@"; do
    case "$argumento" in
        --quitar) QUITAR=1 ;;
        --silencioso) SILENCIOSO=1 ;;
        *) echo "Uso: $0 [--quitar] [--silencioso]" >&2; exit 2 ;;
    esac
done

decir() {
    [ "$SILENCIOSO" -eq 1 ] || echo "$*"
}

if [ "$(id -u)" -eq 0 ]; then
    echo "No lo instales como root: docker-update.sh no se ejecuta con sudo." >&2
    echo "Hazlo con tu usuario normal (el que está en el grupo docker)." >&2
    exit 1
fi

if ! command -v crontab >/dev/null 2>&1; then
    echo "Aviso: no hay cron en este servidor; el botón «Actualizar» de la web no funcionará." >&2
    echo "  Instálalo (sudo apt install cron) y vuelve a ejecutar: sh $AQUI/instalar.sh" >&2
    echo "  O déjalo en un bucle (tmux/screen):" >&2
    echo "    while true; do sh $AQUI/vigilante.sh; sleep 30; done" >&2
    exit 0
fi

# En una línea de crontab el «%» es un salto de línea, y la comilla simple
# rompería el entrecomillado de las rutas.
case "$PROYECTO" in
    *"'"*|*%*)
        echo "La ruta del proyecto contiene ' o %, que el crontab no admite: $PROYECTO" >&2
        exit 1
        ;;
esac

LINEA="* * * * * /bin/sh '$AQUI/vigilante.sh' '$PROYECTO' >/dev/null 2>&1 $MARCA"

actual=$(crontab -l 2>/dev/null || true)
# Todas las líneas menos la de este proyecto. Comparando el final exacto, no
# una subcadena: la marca de /srv/web es subcadena de la de /srv/web2.
resto=$(printf '%s\n' "$actual" | awk -v m="$MARCA" \
    'length($0) < length(m) || substr($0, length($0) - length(m) + 1) != m')

instalar_crontab() {
    if [ -n "$resto" ]; then
        printf '%s\n' "$resto"
    fi
    if [ "$QUITAR" -eq 0 ]; then
        printf '%s\n' "$LINEA"
    fi
}

if [ "$QUITAR" -eq 1 ]; then
    instalar_crontab | crontab -
    decir "Vigilante de actualizaciones quitado del crontab."
    exit 0
fi

if printf '%s\n' "$actual" | grep -qxF "$LINEA"; then
    decir "El vigilante de actualizaciones ya está instalado."
    exit 0
fi

instalar_crontab | crontab -
echo "Vigilante de actualizaciones instalado en el crontab de $(id -un)."
echo "  En un minuto la web podrá actualizarse desde el desplegable de versión."

# El crontab no sirve de nada sin el demonio de cron en marcha. Solo es un
# aviso: no en todos los sistemas se llama igual ni se puede comprobar.
if command -v pgrep >/dev/null 2>&1 && ! pgrep -x cron >/dev/null 2>&1 \
   && ! pgrep -x crond >/dev/null 2>&1; then
    echo "Aviso: el servicio cron no parece estar en marcha (sudo systemctl enable --now cron)." >&2
fi
exit 0

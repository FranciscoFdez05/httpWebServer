#!/usr/bin/env sh
# Actualiza la instalación en marcha y la deja comprobada.
#
# La actualización a mano era `git pull && ./docker-up.sh`, con cuatro cosas que
# solo se descubrían tarde:
#
#   1. `config.ini` está versionado y se monta desde el host. Si lo has editado
#      en el servidor, el pull da un conflicto en mitad de la actualización.
#      Aquí se comprueba ANTES de tocar nada y se explica que lo que hay que
#      editar en producción es `.env`, que no se versiona.
#   2. Nada verificaba que la versión nueva arrancase. El contenedor se quedaba
#      arriba con `restart: unless-stopped` reiniciándose en bucle, y te
#      enterabas al abrir la web. Aquí se espera a que `/api/health` responda,
#      que es una comprobación de verdad: consulta la base de datos y el
#      directorio de subidas.
#   3. `docker compose build` sin etiqueta deja solo la imagen nueva, así que
#      volver atrás era reconstruir desde el código anterior, varios minutos con
#      la base de datos ya migrada. Ahora cada versión queda etiquetada
#      (`httpwebserver:<version>`) y la vuelta atrás es inmediata.
#   4. Este script se actualiza a sí mismo. El `git pull` reemplaza el fichero
#      que el intérprete está leyendo, y `sh` guarda un desplazamiento dentro de
#      él: si el fichero nuevo tiene otro tamaño, las órdenes que quedan por leer
#      se descolocan y la actualización se queda a medias por un error de
#      sintaxis absurdo. Por eso lo primero que hace es ejecutarse desde una
#      copia (ver abajo).
#
# Si el arranque no responde, se vuelve solo a la imagen anterior. Lo que este
# script NO deshace es la migración del esquema que hace `init_db()` al
# arrancar: para eso está la copia previa de la base de datos, cuya ruta se
# imprime antes de reconstruir.
#
# Uso: ./docker-update.sh [--sin-pull]
set -e

# El directorio del proyecto se fija antes que nada: la copia de la que se
# reejecuta vive en /tmp, así que allí `dirname "$0"` ya no sirve.
FS_PROYECTO="${FS_PROYECTO:-$(cd "$(dirname "$0")" && pwd)}"
export FS_PROYECTO
cd "$FS_PROYECTO"

# Reejecutarse desde una copia: lo que corre es una foto del script, y el pull
# de más abajo puede reemplazar el original sin descolocar esta ejecución. Si no
# se pudiera crear la copia se sigue igualmente: es una protección, no un
# requisito.
if [ -z "$FS_UPDATE_COPIA" ]; then
    copia=$(mktemp "${TMPDIR:-/tmp}/docker-update.XXXXXX" 2>/dev/null) || copia=""
    if [ -n "$copia" ] && cp "$0" "$copia" 2>/dev/null; then
        FS_UPDATE_COPIA="$copia"
        export FS_UPDATE_COPIA
        codigo=0
        sh "$copia" "$@" || codigo=$?
        rm -f "$copia"
        exit "$codigo"
    fi
fi

SIN_PULL=0
[ "$1" = "--sin-pull" ] && SIN_PULL=1

# Con sudo, el git pull deja los ficheros del repositorio a nombre de root y la
# siguiente actualización como usuario normal falla por permisos. Docker no
# necesita sudo cuando el usuario pertenece al grupo docker:
#   sudo usermod -aG docker "$USER"     (y volver a entrar en la sesión)
if [ "$(id -u)" -eq 0 ]; then
    echo "ERROR: no ejecutes docker-update.sh con sudo." >&2
    echo "       Ejecútalo como tu usuario normal: ./docker-update.sh" >&2
    exit 1
fi

SERVICIO="httpwebserver"
. ./docker-puertos.sh
IMAGEN=$(imagen_del_compose)
ESPERA_SALUD=90   # segundos que se le dan a la versión nueva para responder

aviso()  { printf '\n\033[33m%s\033[0m\n' "$*"; }
error()  { printf '\n\033[31m%s\033[0m\n' "$*" >&2; }
paso()   { printf '\n\033[36m── %s\033[0m\n' "$*"; }

# ── Botón «Actualizar» de la web ──────────────────────────────────────────────
# Con FS_DESDE_VIGILANTE lo lanza tools/actualizador/vigilante.sh, que ya tiene
# el cerrojo y quiere la fase en curso para la barra de progreso de la web. A
# mano, el cerrojo se coge aquí: una actualización pedida desde la web en mitad
# de esta pisaría el build, el `up` y la vuelta atrás.
#
# Y de paso se instala el vigilante en el crontab, si falta: así basta con
# actualizar una vez a mano para que las siguientes se puedan hacer desde la
# web. Si no se puede instalar, se avisa y se sigue: no es motivo para no
# actualizar.
fase() { :; }
if [ -f ./tools/actualizador/canal.sh ]; then
    . ./tools/actualizador/canal.sh
    if [ -n "${FS_DESDE_VIGILANTE:-}" ]; then
        fase() { canal_fase "$@" >/dev/null 2>&1 || true; }
    else
        if ! coger_cerrojo "$$"; then
            error "Ya hay una actualización en marcha, pedida desde la web."
            echo "  Su salida va a logs/actualizacion.log." >&2
            exit 1
        fi
        trap 'soltar_cerrojo' EXIT
        trap 'exit 1' INT TERM HUP
        sh ./tools/actualizador/instalar.sh --silencioso \
            || aviso "No se pudo instalar el vigilante de actualizaciones: el botón de la web no funcionará."
    fi
fi

# git ignorando el bit de ejecución.
#
# Un "chmod +x docker-update.sh" —que en Linux hace falta si el fichero llegó
# sin el bit puesto— cuenta para git como una modificación del fichero. La
# guarda de más abajo lo veía como "tienes cambios sin confirmar" y se negaba a
# actualizar: el propio acto de hacer ejecutable el script impedía ejecutarlo,
# y el diff que se imprimía decía "0 insertions(+), 0 deletions(-)", que no
# ayuda nada a entender qué pasa.
#
# core.fileMode=false hace que git no mire los permisos. Solo afecta a los
# comandos que pasan por aquí, no a la configuración del repositorio.
#
# Y tiene que pasar por aquí TAMBIÉN el pull, no solo las comprobaciones. Que
# la guarda perdonara el bit de ejecución no servía de nada si el `git pull`
# de dos pasos más abajo seguía mirándolo: dejaba pasar la actualización para
# abortarla acto seguido con "your local changes would be overwritten by
# merge", ya con la copia de seguridad hecha y sin haber tocado el contenido
# del fichero en ningún momento.
git_sin_modos() {
    git -c core.fileMode=false "$@"
}

# Adónde volver para dejar también el código como estaba.
#
# Esto decía siempre "git checkout v<version anterior>", y esa etiqueta podía
# no existir: se crean a mano al publicar, y una sola que se olvide deja el
# consejo apuntando a la nada. Encima se imprime justo después de que una
# actualización haya salido mal, que es el peor momento para descubrir que el
# comando que te dan no funciona.
#
# El commit de antes del pull sí existe siempre. La etiqueta se prefiere solo
# porque se lee mejor, y solo si está de verdad ahí.
referencia_anterior() {
    if [ "$VERSION_ANTERIOR" != "desconocida" ]        && git rev-parse -q --verify "refs/tags/v${VERSION_ANTERIOR}" >/dev/null 2>&1; then
        echo "v${VERSION_ANTERIOR}"
    elif [ -n "$COMMIT_ANTERIOR" ]; then
        echo "$COMMIT_ANTERIOR"
    else
        echo "HEAD@{1}"   # el sitio donde estaba el repositorio antes del pull
    fi
}

# En el paquete de una release no hay repositorio: en vez del `git pull` se
# descarga el .tar.gz de la última release y se ponen sus ficheros encima. .env
# no viene en él, así que no se toca.
descargar_paquete() {
    if ! command -v curl >/dev/null 2>&1; then
        error "Hace falta curl para descargar la versión nueva."
        exit 1
    fi
    repo="https://github.com/${IMAGEN#ghcr.io/}"
    # /releases/latest redirige a /releases/tag/vX.Y.Z.
    ultima=$(curl -fsSL --max-time 60 -o /dev/null -w '%{url_effective}' "$repo/releases/latest") || ultima=""
    ultima=${ultima##*/tag/v}
    case "$ultima" in
        ''|*[!0-9.]*) error "No se pudo averiguar la última versión en $repo/releases"; exit 1 ;;
    esac
    if [ "$ultima" = "$VERSION_ANTERIOR" ]; then
        return 0
    fi
    rm -rf .descarga
    mkdir .descarga
    curl -fsSL --max-time 300 -o .descarga/paquete.tar.gz \
        "$repo/releases/download/v$ultima/httpwebserver-docker-$ultima.tar.gz"
    tar -xzf .descarga/paquete.tar.gz -C .descarga
    if [ "$(cat .descarga/httpwebserver-docker/VERSION 2>/dev/null)" != "$ultima" ]; then
        error "El paquete descargado no es de la $ultima. No se ha cambiado nada."
        exit 1
    fi
    # La imagen antes que los ficheros: si no se puede bajar, todo queda como
    # estaba.
    docker pull "$IMAGEN:$ultima"
    mkdir -p backups
    cp config.ini "backups/config.ini-$VERSION_ANTERIOR"
    # mv y no cp: renombrar deja intacto el fichero que esté leyendo otro
    # proceso (el vigilante que ha lanzado esto).
    (cd .descarga/httpwebserver-docker && find . -type f) | while IFS= read -r f; do
        mkdir -p "$(dirname "$f")"
        mv -f ".descarga/httpwebserver-docker/$f" "$f"
    done
    rm -rf .descarga
}

# La sonda va al puerto HTTP de Caddy, que sirve SIEMPRE en claro: comprueba
# el camino completo, proxy y aplicación, sin depender de si el HTTPS está
# activo. Cada intento con su tope de tiempo: cuando lo que se comprueba es si
# el servidor arrancó bien, lo último que se puede dar por hecho es que va a
# contestar.
#
# El host puede no tener curl ni wget. Como último recurso se pregunta desde
# dentro del contenedor de Caddy, que trae wget, por el mismo puerto.
SONDA_TIMEOUT=5   # segundos como mucho por intento

comprobar_salud() {
    url="http://localhost:${PORT}/api/health"
    if command -v curl >/dev/null 2>&1; then
        curl -fsS --connect-timeout 3 --max-time "$SONDA_TIMEOUT" "$url" 2>/dev/null
    elif command -v wget >/dev/null 2>&1; then
        wget -qO- --tries=1 --timeout="$SONDA_TIMEOUT" "$url" 2>/dev/null
    else
        docker compose exec -T caddy wget -qO- -T "$SONDA_TIMEOUT" \
            "http://127.0.0.1:${PORT}/api/health" 2>/dev/null
    fi
}

# ── 1. Comprobaciones previas ─────────────────────────────────────────────────
paso "Comprobando el estado local"
fase comprobando

# Lo que se comprueba con git no aplica al paquete.
CON_GIT=1
if [ "$SIN_PULL" -eq 1 ] || es_paquete; then CON_GIT=0; fi

if ! command -v docker >/dev/null 2>&1; then
    error "docker no está instalado o no está en el PATH."
    exit 1
fi

if [ ! -f .env ]; then
    error "No hay .env. Esto es una instalación nueva: usa ./docker-up.sh."
    exit 1
fi
# `config.ini` se distribuye con el código, así que editarlo en el servidor
# choca con cada actualización. El puerto tiene su variable de entorno, y ese es
# el canal que sobrevive a los pulls.
if [ "$CON_GIT" -eq 1 ] && ! git_sin_modos diff --quiet -- config.ini 2>/dev/null; then
    error "config.ini tiene cambios locales y el pull chocaría con ellos."
    cat <<'FIN'

  config.ini son los valores de fábrica y se actualizan con el código. Para
  configurar esta instalación usa .env, que no se versiona y por tanto
  sobrevive a las actualizaciones (ver .env.example).

  Para ver qué has cambiado:      git diff config.ini
  Para pasarlo a .env:            añade  PORT=<tu puerto>  a .env
  Para descartarlo y actualizar:  git checkout -- config.ini && ./docker-update.sh

FIN
    exit 1
fi

# Cualquier otro cambio local hace fallar el pull a mitad. Mejor pararse aquí,
# con el servicio antiguo todavía intacto, que a medio camino.
if [ "$CON_GIT" -eq 1 ] && ! git_sin_modos diff --quiet 2>/dev/null; then
    error "Hay cambios locales sin confirmar en el repositorio:"
    git_sin_modos --no-pager diff --stat >&2
    echo >&2
    echo "  Guárdalos (git stash), confírmalos o descártalos antes de actualizar." >&2
    echo "  Si solo quieres reconstruir sin traer nada: ./docker-update.sh --sin-pull" >&2
    exit 1
fi

VERSION_ANTERIOR=$(version_del_codigo)
[ -n "$VERSION_ANTERIOR" ] || VERSION_ANTERIOR="desconocida"
echo "Versión instalada: $VERSION_ANTERIOR"

# El commit que hay ahora mismo, antes de que el pull lo mueva: es exactamente
# el código con el que se construyó la imagen que está en marcha. Se guarda
# aquí porque es lo único que se puede garantizar cuando más tarde haya que
# decirle a alguien adónde volver (ver referencia_anterior).
COMMIT_ANTERIOR=$(git rev-parse --short HEAD 2>/dev/null) || COMMIT_ANTERIOR=""

# Primera actualización con este script: la imagen que está corriendo se
# construyó sin etiqueta de versión, así que no habría a dónde volver. Se
# etiqueta ahora, mientras todavía es la buena.
if [ "$VERSION_ANTERIOR" != "desconocida" ] \
   && ! docker image inspect "${IMAGEN}:${VERSION_ANTERIOR}" >/dev/null 2>&1; then
    imagen_actual=$(docker compose images -q "$SERVICIO" 2>/dev/null | head -n 1)
    if [ -n "$imagen_actual" ]; then
        docker tag "$imagen_actual" "${IMAGEN}:${VERSION_ANTERIOR}" 2>/dev/null \
            && echo "Etiquetada la imagen en marcha como ${IMAGEN}:${VERSION_ANTERIOR} (para poder volver a ella)."
    fi
fi

# ── 2. Copia de seguridad de la base de datos ─────────────────────────────────
# Antes de nada, porque `init_db()` migra el esquema al arrancar la versión
# nueva y eso no lo deshace volver a la imagen anterior. Se usa la API `backup`
# de sqlite3 y no un `cp`: copiar en caliente un fichero SQLite con escrituras
# en curso da una copia rota justo cuando más falta hace.
RUTA_BACKUP=""
if docker compose ps --status running --services 2>/dev/null | grep -qx "$SERVICIO"; then
    paso "Copia de seguridad de la base de datos"
    fase copia
    RUTA_BACKUP=$(docker compose exec -T -e V="$VERSION_ANTERIOR" "$SERVICIO" python -c '
import datetime, os, sqlite3, sys
os.makedirs("/data/backups", exist_ok=True)
sello = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
destino = "/data/backups/app_pre-%s_%s.db" % (os.environ.get("V", "x"), sello)
origen = sqlite3.connect("/data/app.db")
copia = sqlite3.connect(destino)
origen.backup(copia)
origen.close()
copia.close()
sys.stdout.write(destino)
' 2>/dev/null) || RUTA_BACKUP=""

    # Los certificados van aparte de la base de datos, pero perder ca.key
    # obliga a crear una CA nueva y a reinstalarla en TODOS los dispositivos.
    # Es lo más caro de recuperar de todo el volumen.
    if docker compose exec -T "$SERVICIO" test -f /data/tls/ca.key 2>/dev/null; then
        mkdir -p backups
        if docker compose cp "${SERVICIO}:/data/tls" backups/tls >/dev/null 2>&1; then
            chmod -R go-rwx backups/tls 2>/dev/null || true
            echo "Certificados copiados a backups/tls (incluye la clave de la CA:"
            echo "  guárdala como guardarías una contraseña)."
        fi
    fi

    # La CA de Caddy (raíz e intermedia, con sus claves). Perderla obliga a
    # instalar una CA nueva en todos los aparatos, y su volumen no es external
    # (ver docker-compose.yml): esta copia es la red de seguridad.
    if docker compose exec -T caddy test -d /data/caddy/pki/authorities/local 2>/dev/null; then
        mkdir -p backups
        # A un temporal primero: si la copia falla, la anterior sigue intacta.
        rm -rf backups/caddy-pki.nueva
        if docker compose cp "caddy:/data/caddy/pki/authorities/local" backups/caddy-pki.nueva >/dev/null 2>&1; then
            rm -rf backups/caddy-pki
            mv backups/caddy-pki.nueva backups/caddy-pki
            chmod -R go-rwx backups/caddy-pki 2>/dev/null || true
            echo "CA de Caddy copiada a backups/caddy-pki (incluye su clave privada:"
            echo "  guárdala como guardarías una contraseña)."
        fi
    fi

    if [ -n "$RUTA_BACKUP" ]; then
        # También al host: si algún día el problema es el propio volumen, una
        # copia que vive dentro de él no sirve de nada.
        mkdir -p backups
        docker compose cp "${SERVICIO}:${RUTA_BACKUP}" "backups/$(basename "$RUTA_BACKUP")" >/dev/null 2>&1 || true
        echo "Copia guardada en:"
        echo "  volumen: $RUTA_BACKUP"
        [ -f "backups/$(basename "$RUTA_BACKUP")" ] && echo "  host:    backups/$(basename "$RUTA_BACKUP")"
    else
        aviso "No se pudo copiar la base de datos. Se continúa, pero sin red de seguridad
ante una migración de esquema. Ctrl+C ahora si prefieres pararlo."
    fi
else
    aviso "El servicio no está en marcha: no hay base de datos que copiar."
fi

# ── 3. Traer los cambios ──────────────────────────────────────────────────────
if [ "$SIN_PULL" -eq 0 ]; then
    paso "Descargando la versión nueva"
    fase descargando
    if es_paquete; then
        descargar_paquete
    else
        git_sin_modos pull --ff-only
    fi
fi

VERSION_NUEVA=$(version_del_codigo)
[ -n "$VERSION_NUEVA" ] || VERSION_NUEVA="desconocida"

if [ "$VERSION_NUEVA" = "$VERSION_ANTERIOR" ]; then
    aviso "Ya estabas en la $VERSION_NUEVA. Se vuelve a levantar igualmente."
else
    echo "Actualizando: $VERSION_ANTERIOR → $VERSION_NUEVA"
    if [ -f CHANGELOG.md ]; then
        paso "Novedades de la $VERSION_NUEVA"
        awk '/^## \[/{n++} n==1{print} n==2{exit}' CHANGELOG.md
    fi
fi

# ── 4. Versión e IPs para docker compose ──────────────────────────────────────
# APP_VERSION es la etiqueta de la imagen; exportarla aquí es lo que hace
# posible la vuelta atrás del paso 7. Los puertos se resuelven en el paso 5,
# después de construir: lo elegido en el panel se lee con la imagen nueva.
export APP_VERSION="$VERSION_NUEVA"

# Las IPs de este servidor en la LAN, para que el certificado HTTPS pueda
# cubrirlas: desde dentro del contenedor solo se ve la IP del puente de Docker.
HOST_LAN_IPS=$(
    if command -v hostname >/dev/null 2>&1 && hostname -I >/dev/null 2>&1; then
        hostname -I
    elif command -v ip >/dev/null 2>&1; then
        ip -4 -o addr show scope global | awk '{split($4,a,"/"); printf "%s ", a[1]}'
    fi
)
export HOST_LAN_IPS

# ── 5. Construir y levantar ───────────────────────────────────────────────────
# El volumen es "external": lo crea el script, no Compose. Así "docker compose
# down -v" no puede borrar los archivos subidos ni la base de datos. Crearlo es
# idempotente: si ya existe, no hace nada.
docker volume create httpWebServer >/dev/null

paso "Preparando la imagen ${IMAGEN}:${VERSION_NUEVA}"
fase construyendo "$VERSION_NUEVA"
# Otra vez, por si la actualización ha traído un docker-puertos.sh nuevo.
. ./docker-puertos.sh
preparar_imagen "$IMAGEN" "$VERSION_NUEVA"
resolver_puertos "${IMAGEN}:${VERSION_NUEVA}"
echo "Puertos: HTTP ${PORT}, HTTPS ${HTTPS_PORT}."

paso "Levantando"
fase levantando "$VERSION_NUEVA"
docker compose up -d

# ── 6. Comprobar que arranca de verdad ────────────────────────────────────────
# /api/health consulta la base de datos y el directorio de subidas, y devuelve
# 503 si algo falla; esperar aquí distingue «el contenedor está arriba» de «la
# aplicación funciona».
paso "Esperando a que responda (hasta ${ESPERA_SALUD}s)"
fase esperando "$VERSION_NUEVA"

# El límite se cuenta con el reloj, no contando vueltas. Contando vueltas,
# "hasta 90s" era en realidad "hasta 90 intentos", y un intento que tarda no
# gasta espera: con las sondas de arriba sin tope, la primera que se colgaba
# congelaba el bucle entero.
sano=0
LIMITE=$(( $(date +%s) + ESPERA_SALUD ))
while [ "$(date +%s)" -lt "$LIMITE" ]; do
    if comprobar_salud >/dev/null 2>&1; then
        sano=1
        break
    fi
    printf '.'
    sleep 1
done
printf '\n'

if [ "$sano" -eq 1 ]; then
    paso "Actualización correcta"
    fase correcta "$VERSION_NUEVA"
    comprobar_salud || true
    if json_https_activo "$ESTADO_TLS"; then
        printf '\n\nVersión %s en marcha: HTTP en el puerto %s y HTTPS en el %s.\n' \
            "$VERSION_NUEVA" "$PORT" "$HTTPS_PORT"
    else
        printf '\n\nVersión %s en marcha en el puerto %s (HTTP; el HTTPS se activa en /admin/https).\n' \
            "$VERSION_NUEVA" "$PORT"
    fi
    if [ "$VERSION_NUEVA" != "$VERSION_ANTERIOR" ] && [ "$VERSION_ANTERIOR" != "desconocida" ]; then
        printf 'Si aparece algún problema más tarde:  APP_VERSION=%s docker compose up -d --no-build\n' \
            "$VERSION_ANTERIOR"
    fi
    exit 0
fi

# ── 7. Vuelta atrás ───────────────────────────────────────────────────────────
error "La versión $VERSION_NUEVA no responde tras ${ESPERA_SALUD}s. Volviendo atrás."
fase volviendo "$VERSION_ANTERIOR"

echo
echo "Últimas líneas del log:"
docker compose logs --tail 40 "$SERVICIO" 2>&1 || true

if [ "$VERSION_ANTERIOR" != "desconocida" ] \
   && docker image inspect "${IMAGEN}:${VERSION_ANTERIOR}" >/dev/null 2>&1; then
    paso "Levantando de nuevo la $VERSION_ANTERIOR"
    APP_VERSION="$VERSION_ANTERIOR" docker compose up -d --no-build
    if es_paquete; then
        # Para que el siguiente ./docker-up.sh no levante la que ha fallado.
        echo "$VERSION_ANTERIOR" > VERSION
        aviso "Se ha vuelto a la $VERSION_ANTERIOR."
    else
        aviso "Se ha vuelto a la $VERSION_ANTERIOR. El código del repositorio SÍ está actualizado:
para dejarlo también como estaba:  git checkout $(referencia_anterior)
y para volver luego a la última versión:  git checkout main"
    fi
elif es_paquete; then
    error "La imagen de la $VERSION_ANTERIOR no está en este servidor. Para volver a ella:
  APP_VERSION=$VERSION_ANTERIOR ./docker-up.sh"
else
    error "No hay imagen etiquetada de la $VERSION_ANTERIOR; no se puede volver sola.
Para reconstruir la anterior:  git checkout $(referencia_anterior) && ./docker-update.sh --sin-pull"
fi

echo
echo "  Si la versión nueva llegó a migrar el esquema, los datos ya están migrados y"
echo "  volver a la imagen anterior no basta. La copia previa a la migración está en:"
echo
if [ -n "$RUTA_BACKUP" ]; then
    echo "      $RUTA_BACKUP   (dentro del volumen httpWebServer)"
    if [ -f "backups/$(basename "$RUTA_BACKUP")" ]; then
        echo "      backups/$(basename "$RUTA_BACKUP")   (en este servidor)"
    fi
else
    echo "      (no se pudo hacer la copia en este intento)"
fi
cat <<'FIN'

  Para restaurarla, para el contenedor y sustituye /data/app.db por esa copia:

      docker compose stop
      docker compose cp <copia> httpwebserver:/data/app.db
      docker compose start

FIN
exit 1

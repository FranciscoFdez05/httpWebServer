#!/usr/bin/env sh
# Vigilante del host: recoge la petición de actualización que deja la web y
# ejecuta docker-update.sh.
#
# El botón «Actualizar» de la web no puede ejecutar docker-update.sh: el
# contenedor no tiene Docker ni el repositorio, y el script para y recrea el
# contenedor que lo estaría ejecutando, matándolo justo antes de comprobar que
# la versión nueva arranca y de volver atrás si no. Lo que hace la web es dejar
# una petición en el volumen de datos; este script, que corre EN EL HOST cada
# minuto desde el crontab del usuario (ver instalar.sh), la recoge y lanza la
# actualización desde fuera.
#
# Cada pasada:
#   1. Coge el cerrojo; si hay una actualización en curso, se va sin más.
#   2. Toca el latido (la web lo usa para saber que el vigilante está vivo) y,
#      en la misma llamada, recoge la petición si la hay. La petición se borra
#      ANTES de actualizar: si se borrase al final, un corte de luz a mitad la
#      volvería a disparar sola en el siguiente arranque.
#   3. Escribe estado «en_marcha», ejecuta docker-update.sh volcando todo a
#      logs/actualizacion.log y escribe el resultado («ok» o «fallo», con la
#      cola de la salida), que es lo único que le llega a la web, porque para
#      entonces el contenedor ya se ha reiniciado.
#
# Uso:  sh tools/actualizador/vigilante.sh [ruta-del-proyecto]
set -u

# cron arranca con un PATH mínimo; docker suele estar en /usr/bin, pero no
# siempre.
PATH="$PATH:/usr/local/bin:/usr/bin:/bin:/snap/bin"
export PATH

PROYECTO="${1:-$(cd "$(dirname "$0")/../.." && pwd)}"
cd "$PROYECTO" || exit 1

. ./tools/actualizador/canal.sh

REGISTRO="logs/actualizacion.log"
# Intentos para dejar el resultado: justo después de una actualización el
# contenedor puede tardar unos segundos en aceptar `exec`.
INTENTOS_RESULTADO=6
PAUSA_RESULTADO=5

command -v docker >/dev/null 2>&1 || exit 0

coger_cerrojo "$$" || exit 0
trap 'soltar_cerrojo' EXIT
trap 'exit 1' INT TERM HUP

# Una sola llamada al contenedor por pasada. mv antes de leer: así la
# petición se consume entera aunque la web escriba otra justo en ese momento.
# Si el contenedor no está en marcha, exec falla y no hay nada que hacer: sin
# web nadie ha podido pedir nada.
solicitud=$(canal_sh "mkdir -p $CANAL_DIR && touch $CANAL_DIR/latido && \
if [ -f $CANAL_DIR/solicitud.json ]; then \
mv -f $CANAL_DIR/solicitud.json $CANAL_DIR/.recogida && cat $CANAL_DIR/.recogida; \
rm -f $CANAL_DIR/.recogida; fi" 2>/dev/null) || exit 0

[ -n "$solicitud" ] || exit 0

# ── Hay petición: actualizar ─────────────────────────────────────────────────
mkdir -p "$(dirname "$REGISTRO")"

# La fase de una actualización anterior no puede colarse en el progreso de
# esta.
canal_sh "rm -f $CANAL_DIR/fase.json" >/dev/null 2>&1 || true
canal_estado en_marcha 0 "Actualización pedida desde la web" >/dev/null 2>&1 || true

# Copia privada de la salida para la cola que se muestra en la web.
SALIDA=$(mktemp)
CODIGO=$(mktemp)
trap 'rm -f "$SALIDA" "$CODIGO"; soltar_cerrojo' EXIT

{
    echo "───────────────────────────────────────────────────────────────"
    # Sin caracteres de control: el JSON de la petición lo escribe la web.
    echo "$(canal_ahora)  Actualización pedida desde la web: $(printf '%s' "$solicitud" | tr -d '\000-\037\177')"
} >> "$REGISTRO"

# En sh una tubería devuelve el código del último comando (tee), así que el de
# docker-update.sh se guarda aparte. FS_DESDE_VIGILANTE le dice que ya tiene
# el cerrojo y que vaya escribiendo la fase para la barra de progreso.
{
    codigo=0
    FS_DESDE_VIGILANTE=1 sh ./docker-update.sh 2>&1 || codigo=$?
    echo "$codigo" > "$CODIGO"
} | tee "$SALIDA" >> "$REGISTRO"

codigo=$(cat "$CODIGO" 2>/dev/null)
[ -n "$codigo" ] || codigo=1
cola=$(tail -n 5 "$SALIDA" 2>/dev/null || echo "")

if [ "$codigo" -eq 0 ]; then
    resultado=ok
else
    resultado=fallo
fi

intento=1
until canal_estado "$resultado" "$codigo" "$cola" >/dev/null 2>&1; do
    if [ "$intento" -ge "$INTENTOS_RESULTADO" ]; then
        echo "$(canal_ahora)  No se pudo dejar el resultado ($resultado) en el volumen" >> "$REGISTRO"
        break
    fi
    intento=$((intento + 1))
    sleep "$PAUSA_RESULTADO"
done

echo "$(canal_ahora)  Resultado: $resultado (código $codigo)" >> "$REGISTRO"
exit 0

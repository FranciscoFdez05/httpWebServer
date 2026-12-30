# Registro de cambios

El formato sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/)
y el versionado es [semántico](https://semver.org/lang/es/).

`docker-update.sh` imprime la sección de la versión nueva al actualizar, así
que el primer bloque `## [...]` de este fichero es lo que verá quien despliegue.

## [2.4.0] - 2026-12-30

### Cambiado
- **Eliminar ya no libera el espacio al momento**: lo eliminado pasa a la
  papelera, ocupa disco y cuenta para la cuota hasta que se vacía o caduca. Para
  borrar al instante, como antes, pon a 0 los días de la papelera en *Ajustes*.
- Al actualizar desde la 2.3.1, la base de datos se amplía sola y nadie pierde
  la sesión. Se crea un volumen de Docker nuevo, `httpWebServer-copias`.
- La imagen de Docker incluye los avisos de licencia de sus dependencias, en
  `/app/THIRD-PARTY-NOTICES.txt`.

### Añadido
- **Papelera**: lo eliminado se puede recuperar durante 30 días, con sus permisos
  y su carpeta. Al eliminar un usuario, sus archivos quedan ahí para la
  administración. Los días se cambian en *Ajustes*; 0 la desactiva.
- **Copias de seguridad** completas en *Ajustes → Copias de seguridad*: a mano o
  cada cierto tiempo, a otro disco si se quiere, y restaurables con un comando.
  Las automáticas vienen desactivadas, porque ocupan sitio. Para guardarlas en
  otro disco, pon `BACKUP_HOST_DIR` en `.env` (ver `.env.example`).
- **Descargar en ZIP** una carpeta o los archivos seleccionados.
- **Subidas que se reanudan** solas tras un corte. Si se cierra la página, basta
  con volver a elegir el mismo archivo antes de 24 horas.
- **Verificación en dos pasos** con una aplicación de códigos, en *Mi cuenta*.
- **Enlaces QR** con contraseña y con máximo de descargas.
- **Enlaces de carpeta**: para descargarla entera o para que alguien sin cuenta
  te envíe archivos sin ver lo que hay.
- *Mi cuenta* permite cerrar la sesión en los demás aparatos.

### Corregido
- **A veces la web arrancaba medio bloqueada** en Docker: parte de las peticiones
  se quedaban esperando para siempre hasta reiniciar el contenedor.
- **Dos transferencias largas dejaban la web sin responder** en Docker hasta que
  terminaban. Ahora se atienden a la vez.
- **Cambiar la contraseña no cerraba las sesiones abiertas** en otros aparatos.
  Tampoco cuando la reseteaba la administración. Es un fallo de seguridad:
  conviene actualizar.

## [2.3.1] - 2026-12-22

### Añadido
- **Ver todos**: en la portada, junto a las carpetas, abre una lista con todos
  los archivos a los que tienes acceso, estén dentro o fuera de una carpeta.

### Cambiado
- **Eliminar una carpeta** abre una ventana de confirmación en la que hay que
  escribir su nombre. Sus archivos siguen sin borrarse: vuelven a la portada.

### Arreglado
- **«No se pudo contactar con el servidor» al actualizar**: salía si la página
  llevaba más de una hora abierta, porque caducaba el token de seguridad del
  formulario. Ahora dura lo que la sesión, también al subir archivos.
- Si el servidor rechaza la actualización, la ventana dice el código y qué hacer
  en vez de hablar de un fallo de conexión.

### Al actualizar desde la 2.3.0
- No cambia la base de datos ni hay variables nuevas.
- Si te sale ese aviso al actualizar a esta versión, recarga la página y repite.

## [2.3.0] - 2026-12-22

### Añadido
- **Carpetas**: botón *Nueva carpeta* en la portada. Se puede elegir carpeta al
  subir, y mover archivos ya subidos con las casillas (*Mover a carpeta*) o desde
  *Editar*. Cada usuario mete sus archivos en sus carpetas; la administración,
  cualquier archivo en cualquier carpeta.
- Una carpeta no cambia los permisos de lo que contiene. Eliminarla no borra sus
  archivos: vuelven a la portada.
- El buscador de la portada encuentra también lo que está dentro de las carpetas.

### Al actualizar desde la 2.2.4
- La base de datos se amplía sola: una tabla nueva y una columna en la de
  archivos. No hay variables nuevas y los archivos actuales quedan sin carpeta.

## [2.2.4] - 2026-12-15

### Arreglado
- **Icono de la pestaña**: su dirección lleva ahora la versión, para que el
  navegador lo vuelva a pedir en vez de seguir con el genérico que tuviera
  guardado.

### Al actualizar desde la 2.2.3
- No cambia la base de datos ni hay variables nuevas.

## [2.2.3] - 2026-12-15

### Añadido
- **Registro de archivos**: *Ajustes → Registro* muestra qué IP y qué usuario
  sube, reemplaza o descarga cada archivo, también por enlace QR. Guarda 90 días
  y conserva el nombre aunque el archivo se borre. Las vistas previas no cuentan.

### Cambiado
- Las tablas largas del registro tienen su propio scroll, con la cabecera fija.

### Al actualizar desde la 2.2.2
- Se crea sola una tabla nueva en la base de datos; no hay variables nuevas.
- El registro de archivos empieza vacío: lo anterior no se puede recuperar.

## [2.2.2] - 2026-12-15

### Arreglado
- **Doble clic en la configuración inicial**: enviar dos veces el alta del
  administrador creaba la cuenta, pero dejaba sin sesión iniciada o daba error.
  Ahora se entra igualmente y el botón se bloquea al enviar.

### Cambiado
- **El puerto HTTPS de fábrica pasa del 7433 al 7443.**
- *Editar archivo* se reparte en dos columnas en pantallas anchas. Si el archivo
  no se puede editar como texto, ya no sale un panel de contenido vacío.
- El botón *Volver a los archivos* es más grande en *Editar archivo* y en
  *Enlace QR de descarga*.

### Al actualizar desde la 2.2.1
- No cambia la base de datos ni hay variables nuevas.
- **Si usas el HTTPS en el 7433 sin haber elegido puerto** en el panel ni en
  `.env`, pasa al 7443: ábrelo en el firewall (`sudo ufw allow 7443/tcp`) y
  entra por `https://<ip>:7443`. Los enlaces y QR que lleven el 7433 dejan de
  funcionar. Para conservarlo, pon `HTTPS_PORT=7433` en `.env` antes de
  actualizar.

## [2.2.1] - 2026-12-15

### Arreglado
- **Reintentar una actualización fallida**: tras un fallo, la ventana se quedaba
  en el resultado y había que recargar la página para volver a pedirla. Ahora
  lleva *Reintentar* y *Comprobar otra vez*.
- Los desplegables de los formularios y de la barra de acciones en lote, y las
  casillas de la lista, salían con el aspecto del navegador en lugar del de la
  web.

### Añadido
- **Los cambios, antes de actualizar**: *Comprobar versiones* abre la ventana de
  actualización y, si hay versión nueva, enseña lo que trae cada una según el
  `CHANGELOG.md` publicado, con el botón para instalarla.
- La versión de la barra superior lleva un punto cuando hay una más nueva.
- **Panel de cifrado** (*Engranaje → Cifrado*, solo admin): cuántos archivos hay
  cifrados y en claro, dónde está la clave maestra y su huella, y cómo sacarla
  del volumen de datos.

### Cambiado
- *Sincronizar cifrado* pasa de *Engranaje → Usuarios* a *Engranaje → Cifrado*.
- La página del enlace QR se reparte en dos columnas en pantallas anchas.

### Al actualizar desde la 2.1
- No cambia la base de datos ni hay variables nuevas.

## [2.1.0] - 2026-12-14

### Añadido
- **Cifrado en disco de los archivos privados**: los archivos solo para ti o
  compartidos con usuarios concretos se guardan cifrados con AES-256-GCM y una
  clave propia por archivo, envuelta con una clave maestra. Descargar,
  previsualizar (también adelantar un vídeo), ver y quitar metadatos funciona
  igual que en claro. Al pasar un archivo a público se descifra en disco, y al
  volver a privado se cifra. La cuota cuenta el tamaño en claro.
- **Sincronizar cifrado** (*Engranaje → Usuarios*, solo admin): cifra los
  archivos privados subidos antes de esta versión y repara los que una caída
  dejara a medias. Se puede repetir sin riesgo.
- **Gestión de archivos** desde el botón *Editar* (autor o admin): renombrar,
  editar archivos de texto en el navegador (hasta `EDIT_MAX_KB`, 1024 KB de
  fábrica) y reemplazar el contenido por una versión nueva conservando enlaces
  y permisos. *Propiedades* muestra la fecha de la última modificación.
- **Acciones en lote**: casillas en la lista para borrar o hacer públicos o
  privados varios archivos a la vez.
- **Enlace QR de descarga**: el dueño de un archivo (o el admin) crea un enlace
  temporal (15 min, 1 h, 24 h o 7 días) para bajarlo en el móvil sin iniciar
  sesión ni hacerlo público. Se puede revocar, y cae solo al borrar el archivo
  o al restringir su acceso. El servidor guarda solo una huella del enlace y
  en los logs aparece como `/s/***`. Se desactiva en *Ajustes → Enlaces QR* o
  con `SHARE_LINKS_ENABLED=false`.
- **QR en el panel de HTTPS**: uno para descargar la CA desde el móvil (con la
  IP de la LAN aunque se entre por `localhost`) y, con el HTTPS activo, otro
  con la dirección cifrada. La huella de la CA se muestra en pares `AA:BB:…`,
  como la enseñan Android, iOS y Windows.
- **El login avisa de la conexión**: por HTTP con el HTTPS activo enlaza a la
  dirección cifrada; sin HTTPS avisa de que la contraseña viaja en claro.
- Nuevas variables: `MASTER_KEY`, `EDIT_MAX_KB` y `SHARE_LINKS_ENABLED`.
- Dependencia nueva: `segno` (generación de los QR).

### Cambiado
- **Actualizar desde la web en una ventana**: *Actualizar ahora* abre una
  ventana con la versión instalada y la nueva en lugar del aviso del
  navegador. Al confirmar enseña los pasos de la actualización uno a uno
  (con su tiempo y una barra de progreso), avisa si el vigilante no recoge la
  petición y, si falla, deja el motivo a la vista. Se puede cerrar y reabrir
  desde el desplegable de versión sin cortar la actualización.

### Arreglado
- La vista previa de un archivo cifrado anuncia `Accept-Ranges: bytes` también
  en la respuesta completa, para que el reproductor sepa que puede adelantar.

### Al actualizar desde la 2.0
- La base de datos se migra sola al arrancar (columnas `encrypted` y
  `modified_at`, tabla `share_links`).
- **Clave maestra**: si no fijas `MASTER_KEY` en `.env`, se genera en
  `/data/master_key`, dentro del mismo volumen que los archivos. Para que el
  cifrado proteja de verdad, pásala a `.env` y borra el fichero (ver
  *Cifrado en disco* en el README). **Si se pierde, los archivos privados no
  se pueden recuperar**: guarda una copia aparte.
- Los archivos privados que ya existían siguen en claro hasta pulsar
  **Sincronizar cifrado**.

## [2.0.0] - 2026-12-09

### Cambiado
- **El HTTPS lo pone ahora un Caddy propio del proyecto**, en su propio
  contenedor, igual que en WebsTools y PorfolioManager. La aplicación lo
  reconfigura en caliente por su API de admin, que no sale de la red de Docker:
  **activar o desactivar el HTTPS ya no necesita reiniciar nada**, y Caddy
  renueva el certificado solo.
- **Dos puertos**: HTTP en el **7080** (siempre en claro, también con el HTTPS
  activo, como acceso de rescate) y HTTPS en el **7433**. Son los nuevos
  valores de fábrica; una instalación que ya tenga `PORT` en `.env` conserva
  su puerto.
- La aplicación ya no publica ningún puerto: se llega a ella solo a través de
  Caddy.
- Las cookies de sesión llevan `Secure` y un nombre propio cuando la petición
  llega por HTTPS, y no por HTTP, para que el login funcione por los dos
  puertos a la vez. Con el Caddy propio no se envía HSTS (inutilizaría el
  puerto en claro); con `BEHIND_PROXY=true` todo sigue como antes.
- **Acciones de la lista de archivos más compactas**: *Descargar* sigue con
  texto y el resto (comando, vista previa, propiedades, metadatos, permisos,
  quitar metadatos y eliminar) pasan a botones de icono con su nombre al pasar
  el ratón. *Eliminar* queda separado y en rojo solo al pasar por encima, y
  los iconos caen en la misma columna en todas las filas. Se corrige además el
  desalineado entre los botones que eran enlaces y los que eran formularios.

### Añadido
- **Prueba de velocidad tipo medidor**, en una ventana: latencia y jitter,
  10 s de descarga y 10 s de subida entre el navegador y el servidor, con
  indicador en vivo. Sustituye a la medida rápida del pie, que con una sola
  petición corta daba cifras absurdas (3 Mbps de descarga en local). Las
  peticiones correctas de la prueba ya no se escriben en el log de acceso.
- **Ver metadatos con ExifTool**: botón *Metadatos* en cada archivo que abre
  sus etiquetas agrupadas (EXIF, GPS, XMP, QuickTime, PDF...) con un filtro.
  Lo ve quien puede descargar el archivo. No se muestran los datos del sistema
  de ficheros del servidor (ruta, nombre interno, permisos). La imagen Docker
  incluye exiftool; fuera de Docker el botón solo aparece si está instalado
  (`EXIFTOOL_PATH`). Las mismas etiquetas salen también en *Propiedades*, que
  avisa si falta exiftool en vez de quedarse vacío.
- **Panel *Administración → HTTPS***: emitir el certificado sin encender nada,
  descargar la CA con instrucciones por sistema y su huella SHA-256,
  **comprobar desde cada aparato** si se fía del certificado, activar,
  desactivar y reemitir al cambiar la IP sin reinstalar la CA.
- **Diagnóstico paso a paso**: proxy, certificado, CA, handshake real nombre a
  nombre, que el puerto HTTPS lleve a la aplicación, dirección no cubierta y
  puertos pendientes de publicar.
- **Elegir los puertos HTTP y HTTPS desde el panel.** Se aplican con
  `./docker-up.sh`; los fijados en `.env` salen bloqueados.
- `docker-update.sh` copia la CA de Caddy a `backups/caddy-pki`.
- **Actualizar desde la web**: en el desplegable de versión, un administrador
  puede pulsar *Actualizar ahora* cuando GitHub tiene una versión más nueva, y
  ver el progreso paso a paso (copia, descarga, construcción, reinicio,
  comprobación). La web solo deja una petición en el volumen; la ejecuta un
  vigilante del host (`tools/actualizador/vigilante.sh`, cada minuto desde el
  crontab del usuario) con `docker-update.sh`, que conserva la copia previa y
  la vuelta atrás automática. Se instala solo con `./docker-up.sh` o
  `./docker-update.sh`; el registro queda en `logs/actualizacion.log`.
  `docker-update.sh` lanzado a mano ya no puede solaparse con uno pedido desde
  la web.
- CI: un job que valida el Caddyfile y prueba el ciclo completo (emitir,
  comprobar, activar, desactivar) contra un Caddy de verdad.

### Eliminado
- El HTTPS servido por gunicorn con la CA generada por la aplicación, y el
  interruptor de HTTPS de *Ajustes* (ahora enlaza al panel).

### Al actualizar desde la 1.x
- Si tenías el HTTPS activo, el servidor vuelve a **HTTP por el mismo puerto**
  y hay que **instalar la CA nueva** en los aparatos: emite el certificado en
  *Administración → HTTPS* y sigue los pasos. La CA anterior no se puede
  reutilizar en Caddy (se creó sin permitir una CA intermedia). Sus ficheros
  de `/data/tls` no se borran.
- Abre el puerto HTTPS en el firewall del servidor:
  `sudo ufw allow 7433/tcp`.
- No uses `docker compose down -v`: borraría el volumen de Caddy con la CA.

## [1.3.0] - 2026-10-08

### Añadido
- **Botón «Comando» en la lista de archivos**: abre una ventana con el
  `wget "http://<servidor>/download/<id>/<nombre>"` del archivo, listo para
  copiar (botón «Copiar», que también funciona por `http` en la LAN) y pegar
  en el servidor donde se quiere descargar.
- Nueva URL de descarga `/download/<id>/<nombre>`: el nombre del final lo
  ignora el servidor (manda el id), pero hace que wget guarde el fichero con su
  nombre real y no como `3`. La URL anterior `/download/<id>` sigue igual y
  ambas respetan los mismos permisos.

### Nota
- wget no inicia sesión, así que con archivos privados recibe un 403; la
  ventana lo avisa. Solo sirve para archivos públicos.

## [1.2.3] - 2026-09-04

### Arreglado
- **La flecha de subir y bajar de los campos numéricos de Ajustes salía en
  claro**: un bloque blanco pegado al número, dentro de un campo oscuro. Esa
  flecha la dibuja el navegador, no el CSS de la página, y mientras no se le
  diga de qué color va la interfaz la pinta clara aunque el campo sea negro.
  Ahora el esquema está declarado (`color-scheme: dark`), así que el navegador
  usa su propia versión oscura —y de paso también en las barras de
  desplazamiento y en el botón de elegir fichero.
- La flecha se dibuja dentro del hueco del texto y, con el número alineado a
  la derecha, las dos cosas quedaban tocándose. Ahora hay un margen entre ellas.

## [1.2.2] - 2026-09-04

### Arreglado
- **El `git pull` de la actualización abortaba por el bit de ejecución del
  propio script.** En Linux hay que hacer `chmod +x docker-update.sh` para
  poder ejecutarlo, y eso cuenta para git como una modificación del fichero.
  Las comprobaciones previas ya lo perdonaban a propósito (`core.fileMode=
  false`), pero el `git pull` de dos pasos más abajo no: dejaba pasar la
  actualización para abortarla acto seguido con «your local changes to the
  following files would be overwritten by merge», ya con la copia de seguridad
  hecha y sin que el contenido del fichero hubiera cambiado en ningún momento.
  Ahora el pull ignora los permisos igual que el resto.
- Los tres `.sh` se guardan ya como ejecutables en el repositorio, así que en
  una instalación nueva no hace falta el `chmod +x` que causaba todo esto.

## [1.2.1] - 2026-09-04

### Arreglado
- **`docker-update.sh` se quedaba colgado esperando a que la versión nueva
  respondiera.** La comprobación de salud probaba `https` antes que `http`, y
  pedir `https` a un servidor que está sirviendo `http` no da error: se queda
  esperando. `curl` manda el saludo TLS y espera respuesta; `gunicorn` recibe
  unos bytes binarios, no encuentra el final de la línea de petición y sigue
  leyendo del socket a la espera de más. Los dos esperando al otro, y sin nadie
  que corte, porque el servidor arranca con `--timeout 0` justo para no cortar
  las subidas largas.
  - Ahora se prueba `http` primero. Al revés no pasa: una petición en claro
    contra un servidor con TLS se rechaza al instante.
  - Y cada sonda tiene su tope de 5 s. Cuando lo que se comprueba es si el
    servidor arrancó bien, lo último que se puede dar por hecho es que va a
    contestar.
- La espera del arranque se cuenta con el reloj y no contando vueltas del
  bucle. «Hasta 90s» era en realidad «hasta 90 intentos»: un intento que se
  colgaba no gastaba espera, así que no se llegaba nunca ni al aviso ni a la
  vuelta atrás automática. Se quedaba ahí parado, con un punto en pantalla.
- La comprobación de salud del contenedor (`healthcheck.py`, la que ejecuta
  Docker cada 30 s) probaba los esquemas en el mismo orden y por el mismo
  motivo: con HTTP en claro dejaba clavado uno de los dos workers cinco
  segundos de cada treinta, para nada.
- Cuando una actualización falla y se vuelve a la versión anterior, el aviso
  decía «ejecuta `git checkout v<version>`» y esa etiqueta podía no existir: se
  crean a mano al publicar y no había ninguna en el repositorio, así que el
  comando fallaba justo en el momento en el que uno menos lo necesita. Ahora se
  usa la etiqueta solo si está de verdad, y si no, el commit que había antes
  del `git pull`, que es exactamente el código de la imagen anterior. También
  se dice cómo volver luego a la última versión (`git checkout main`), que con
  un `checkout` a pelo se queda uno con el HEAD desatado sin saberlo.
  - Publicadas además las etiquetas que faltaban: `v1.0.0`, `v1.1.0`, `v1.2.0`.

## [1.2.0] - 2026-09-04

### Cambiado
- **Las subidas escriben en disco una sola vez.** Cada fichero que llegaba se
  guardaba primero en un temporal del sistema y se copiaba después al volumen
  de datos en trozos de 16 KB: dos escrituras completas y una lectura entera de
  más por cada subida. Ahora el temporal se crea ya dentro del directorio de
  subidas, así que guardar es un `rename` y no se copia ni un byte. En una LAN
  rápida el cuello de botella era eso, no la red.
  - Un temporal que no llegue a renombrarse (subida cancelada, red caída,
    rechazo por tamaño) se borra al cerrar la petición, y al arrancar se
    barren los que dejara un corte de luz.
- **Sin límite de tiempo en las subidas, y bien contado.**
  - `gunicorn` ya arrancaba con `--timeout 0`; ahora el servidor local
    (waitress) tampoco cierra la conexión a los 120 s de un bache de red, y
    lee del socket en trozos de 64 KB en vez de 8 KB.
  - La velocidad de la barra de progreso se calcula sobre los últimos 5
    segundos y no como media desde el principio. Al empezar, el navegador
    vuelca de golpe unos megas en el búfer del socket y los da por enviados:
    la media arrancaba disparada y bajaba durante el resto de la subida, que
    se leía como que el servidor iba frenando. No frenaba; era el contador.

### Añadido
- Ajuste **«Sin límite de tamaño desde la red local»** (activado de fábrica).
  El tope por subida está pensado para un servidor expuesto a internet; dentro
  de casa cortaba subidas grandes sin proteger de nada. Desde una IP privada
  (192.168.x, 10.x, 172.16-31.x) o desde la propia máquina se sube sin tope, y
  desde fuera se sigue aplicando el límite configurado.
  - Con un proxy inverso delante y `BEHIND_PROXY` sin poner a `true`, todas las
    peticiones llegan con la IP privada del proxy y parecerían venir de la LAN.
    La pantalla de Ajustes lo advierte.
- La pantalla de Ajustes admite ajustes de sí/no, con interruptor.

### Arreglado
- Los campos numéricos de Ajustes salían con el fondo blanco del navegador: el
  CSS solo daba estilo a los de texto y contraseña.
- Rediseño de la pantalla de Ajustes: cada ajuste es una fila con su
  explicación a la izquierda y el campo alineado a la derecha, agrupados en
  tarjetas. Antes era un bloque estrecho con todo el texto centrado.

## [1.1.0] - 2026-09-04

### Añadido
- Pantalla de **Ajustes**, enlazada desde la barra superior: límites de subida,
  cuota por usuario, reserva de disco, política de contraseñas, bloqueo por
  intentos fallidos, y el interruptor del HTTPS. Antes había que entrar al
  servidor a editar ficheros para cambiar cualquiera de estas cosas.
  - Se aplican **al momento**, sin reiniciar. Los valores se leen en cada
    petición: con varios workers de gunicorn, un ajuste guardado en memoria
    solo lo vería el que atendió el formulario, y el resultado dependería de a
    qué worker cayera cada petición.
  - Lo guardado vive en el volumen de datos, que es el único sitio donde el
    contenedor puede escribir: `config.ini` se monta en solo lectura y `.env`
    ni siquiera está dentro del contenedor.
  - Precedencia `.env` > Ajustes > `config.ini`. Un ajuste fijado en `.env`
    sale **bloqueado** en la pantalla diciendo por qué, en vez de dejar guardar
    algo que luego se ignoraría.
- El número de versión se muestra en el pie de todas las páginas, para poder
  comprobar de un vistazo qué versión está sirviendo el servidor.

### Cambiado
- El HTTPS se activa y desactiva desde **Ajustes**. Estaba escondido detrás de
  Administración y no se encontraba.
- El contenedor y el volumen de Docker pasan a llamarse `httpWebServer`. La
  imagen se queda en `httpwebserver` (minúsculas) porque Docker no admite
  mayúsculas en el nombre de una imagen.
- El volumen de datos se declara `external`, y lo crean los scripts en vez de
  Compose. Así `docker compose down -v` **no puede** borrar los archivos
  subidos, la base de datos ni los certificados: Compose se niega a tocar un
  volumen que no gestiona él. De paso desaparece el aviso «volume already
  exists but was not created by Docker Compose».
- La salida de `docker-up.sh` indica si el servidor quedó en `http` o `https`.

### Corregido
- Una errata en `config.ini` (`min_free_disk_mb = mil`) tumbaba **todas** las
  peticiones. El `fallback` de `getint()` solo cubre que la opción no esté, no
  que sea inválida, y el valor se resolvía en cada petición. Como también
  afectaba a `/api/health`, `docker-update.sh` habría revertido una versión que
  funcionaba por un simple error tipográfico. Ahora se resuelve una sola vez al
  importar: avisa por el log y sigue con el valor por defecto.
- `./docker-update.sh` se negaba a actualizar diciendo «hay cambios locales sin
  confirmar» cuando lo único que había cambiado era el bit de ejecución. Los
  scripts se publicaban sin él, así que en Linux había que hacerles `chmod +x`
  para poder usarlos — y ese `chmod` era justo lo que bloqueaba la
  actualización: hacer el script ejecutable impedía ejecutarlo. Ahora se
  publican ya como ejecutables, y la comprobación ignora los permisos.
- `/data/tls` se creaba con permisos `0755` en instalaciones que ya tenían
  datos. El Dockerfile lo deja en `700`, pero eso solo llega al volumen la
  primera vez que Docker lo crea; si el volumen no está vacío, no copia nada.
  Las claves ya se escribían con `0600`, así que nunca estuvieron expuestas,
  pero el directorio no decía lo mismo que el Dockerfile.

## [1.0.0] - 2026-09-04

Primera versión publicada.

### Compartir archivos
- Subida de varios archivos a la vez, sin límite de tamaño por defecto.
- Permisos por archivo: público (descargable sin iniciar sesión), privado solo
  para quien lo sube, o compartido con una lista concreta de usuarios.
  Modificables en cualquier momento.
- Vista previa en el navegador de imágenes, PDF, audio, vídeo y texto. La lista
  de tipos que se sirven en línea es una allowlist explícita: nunca incluye
  HTML, XML ni SVG, que podrían ejecutar código en el mismo origen. El tipo se
  deduce siempre del nombre en el servidor, nunca del `Content-Type` que manda
  el navegador.
- Eliminación de metadatos de imágenes y PDF. Se escribe en un temporal y se
  sustituye de forma atómica, para que un fallo a media escritura no destruya
  el archivo original.
- Usuarios y sesiones: el primer arranque lleva a crear la cuenta de
  administrador. Desde `/admin` se dan de alta usuarios, se resetean
  contraseñas y se eliminan cuentas; los usuarios nuevos deben cambiar su
  contraseña al entrar por primera vez.

### HTTPS en la red local
- Activable desde la interfaz, desactivado por defecto. Crea una autoridad
  certificadora propia y firma con ella el certificado del servidor,
  y ofrece la CA para descargar e instalar en PC y móvil con las instrucciones
  de cada sistema.
- La CA dura 10 años; el certificado del servidor, 825 días (el máximo que
  acepta iOS). El certificado se puede regenerar cuando cambie la IP **sin**
  tocar la CA, así que no hay que reinstalar nada en los dispositivos.
- El SAN incluye las IPs y los nombres por los que se entra, separados como
  corresponde: un navegador que entra por IP no acepta un certificado que solo
  la declare como nombre DNS.
- `/ca.crt` es público a propósito, para que un dispositivo nuevo pueda
  instalar el certificado sin iniciar sesión. La clave privada de la CA nunca
  se sirve y se guarda con permisos `600`.
- La pantalla avisa si el certificado no cubre la dirección por la que se está
  entrando, que es la causa más desconcertante de que el aviso del navegador no
  desaparezca.

### Seguridad
- Protección CSRF en todos los formularios y contraseñas hasheadas.
- Política de contraseñas: longitud mínima configurable (12 por defecto),
  rechazo de las más comunes y de la igual al nombre de usuario.
- Bloqueo por intentos fallidos de login, contado por IP en la base de datos
  para que funcione con varios workers.
- Cabeceras de seguridad: CSP sin `unsafe-inline` (todo el JavaScript vive en
  `static/app.js`, ninguna plantilla lleva `onclick` ni `<script>` en línea),
  `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, y HSTS cuando hay
  TLS. Los archivos servidos llevan una CSP más estricta todavía.
- Soporte de proxy inverso (`BEHIND_PROXY`) y cookies `Secure`, que se activan
  solas cuando hay TLS.
- Reserva de espacio en disco (`min_free_disk_mb`, activa por defecto), límite
  de subida y cuota por usuario, ambos opcionales.

### Despliegue
- `./docker-up.sh` para una instalación nueva: genera el `.env` con una
  `SECRET_KEY` aleatoria y resuelve el puerto sin necesitar Python en el host.
- `./docker-update.sh` para actualizar una instalación en marcha: comprueba el
  estado local, copia la base de datos y los certificados, construye la imagen
  etiquetada con su versión, y **espera a que `/api/health` responda**. Si la
  versión nueva no arranca, vuelve sola a la anterior.
- Imágenes etiquetadas por versión, que es lo que hace posible volver atrás en
  segundos en vez de reconstruyendo.
- Endpoint `/api/health`: comprueba la base de datos y que el directorio de
  subidas sea escribible. Devuelve 503 si algo falla.
- Configuración en dos capas: `config.ini` son los valores de fábrica y viaja
  con el código; `.env` es la configuración de cada instalación, no se versiona
  y siempre manda.
- SQLite en modo WAL con `busy_timeout`, para que una subida en curso no tumbe
  otra petición con «database is locked».
- Rotación de los logs de Docker, y batería de tests con CI en GitHub Actions.

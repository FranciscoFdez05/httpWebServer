# httpWebServer

---
Servidor web para compartir archivos en tu red local: subes, decides quién puede
ver cada archivo (solo tú, usuarios concretos o cualquiera) y lo levantas entero
con un solo comando gracias a Docker.

![Vista principal: listado de archivos con su visibilidad y acciones](img/mainMenu.png)

## ✨ Características ✨
---

- 🔐 **Usuarios y sesiones**: el primer arranque te lleva a crear la cuenta de
  administrador. Desde `/admin` das de alta más usuarios, reseteas contraseñas o
  eliminas cuentas. Los usuarios nuevos están obligados a cambiar su contraseña
  al entrar por primera vez.
- 👁️ **Permisos por archivo**: público (descargable sin iniciar sesión), privado
  solo para ti, o privado compartido con una lista concreta de usuarios. Se puede
  cambiar en cualquier momento desde la vista de permisos.
- **Gestión de archivos**: el autor de un archivo (y la administración)
  puede renombrarlo, editar archivos de texto en el navegador, reemplazar su
  contenido por una versión nueva conservando enlaces y permisos, y borrarlo.
  Desde la lista se pueden seleccionar varios para borrarlos o hacerlos
  públicos o privados de una vez. Todo respeta la cuota, la reserva de disco
  y el cifrado de los archivos privados.
- **Carpetas**: cada usuario crea las suyas y mete en ellas sus archivos, al
  subirlos o después. La administración puede meter cualquier archivo en
  cualquier carpeta. No cambian los permisos: quien puede ver un archivo de una
  carpeta ve también el nombre de esta, pero no el resto de su contenido.
- **Cifrado en disco de los archivos privados**: todo archivo privado (solo
  para ti o compartido con usuarios concretos) se guarda cifrado con
  AES-256-GCM y una clave propia por archivo. Quien se lleve el disco o una
  copia de `uploads/` sin la clave maestra solo ve bytes aleatorios. Descargar,
  previsualizar (incluido adelantar un vídeo), ver y quitar metadatos funciona
  igual que con uno en claro. Ver [Cifrado en disco](#cifrado-en-disco).
- 📤 **Subidas sin límite de tamaño ni de tiempo** por defecto: el tope real lo
  pone tu disco. Se pueden subir varios archivos a la vez. Si lo expones fuera
  de la LAN puedes poner un límite por subida y una cuota por usuario
  (`MAX_UPLOAD_MB`, `USER_QUOTA_MB`) —y ese límite **no se aplica dentro de la
  red local**, que es donde no protege de nada—, y el servidor reserva siempre
  un margen de disco libre para que nadie pueda dejarlo inservible llenándolo.
  Cada archivo se escribe en el disco una sola vez, sin el temporal intermedio
  y la copia que hace por defecto la biblioteca web.
- 🔍 **Vista previa en el navegador** de imágenes, PDF, audio, vídeo y texto,
  sin tener que descargar nada. La lista de tipos permitidos es una allowlist
  explícita, para que no se pueda ejecutar HTML o SVG malicioso.
- 🧹 **Borrado de metadatos** de imágenes y PDFs con un clic, útil antes de
  compartir algo públicamente.
- **Visor de metadatos** con ExifTool para cualquier tipo de archivo (EXIF,
  GPS, XMP, QuickTime, PDF...), agrupados y con filtro. Lo puede usar quien
  pueda descargar el archivo.
- **Enlace QR de descarga**: el dueño de un archivo (o el admin) crea un
  enlace temporal (15 min, 1 h, 24 h o 7 días) y lo enseña como QR para
  bajarlo en el móvil sin iniciar sesión y sin hacerlo público. Se puede
  revocar, y cae solo si se borra el archivo o se le quita el acceso a alguien.
- 🛡️ **Seguridad**: protección CSRF en todos los formularios, contraseñas
  hasheadas con política mínima, bloqueo por intentos fallidos de login,
  cabeceras de seguridad (CSP sin `unsafe-inline`, HSTS con un proxy TLS para
  todo) y nombres de archivo saneados en disco.
- 🔒 **HTTPS en la red local, gestionado desde la web**: el proyecto trae su
  propio Caddy, con su propia autoridad certificadora. Desde *Ajustes →
  HTTPS* se emite el certificado, se descarga la CA con las instrucciones de cada
  sistema, se comprueba cada aparato y se activa, **sin reiniciar nada**. Caddy
  renueva el certificado solo. El HTTP sigue siempre disponible en su puerto
  como acceso de rescate, y un diagnóstico paso a paso dice qué falla si algo
  falla.
- 🔄 **Actualización con vuelta atrás**: `./docker-update.sh` actualiza, espera a
  que la versión nueva responda y vuelve sola a la anterior si no arranca.
- 📜 **Logs por consola**: cada petición queda registrada con IP, método, ruta,
  código de respuesta, usuario y tiempo de proceso.

## 🖥️ Requisitos
---

- 🐳 **Docker** y **Docker Compose** (método recomendado). Nada más: los scripts
  resuelven el puerto y la versión con `sed` y `awk`, sin necesitar Python en el
  host.

Si prefieres ejecutarlo sin Docker, necesitas Python 3 y las dependencias de
[`requirements.txt`](requirements.txt) (Flask, Flask-Login, Flask-WTF, Pillow,
pypdf, waitress y segno, que genera los QR del panel de HTTPS).

## 📦 Guía de instalación ⚙️
---

### 🚀 Con Docker (recomendado)

```bash
git clone https://github.com/FranciscoFdez05/httpWebServer.git
cd httpWebServer
chmod +x docker-up.sh   # solo la primera vez
./docker-up.sh
```

El script se encarga de todo:

1. 🔑 Crea el `.env` a partir de `.env.example` con una `SECRET_KEY` aleatoria,
   si todavía no existe en esta máquina.
2. 🏗️ Construye la imagen de la aplicación.
3. 🔌 Resuelve los puertos HTTP y HTTPS (`.env`, luego lo elegido en
   *Ajustes → Conexión y HTTPS*, luego `config.ini`: 7080 y 7443) y los exporta,
   para que lo que publica Docker y lo que usa la app coincidan siempre.
4. 🚀 Levanta los dos contenedores, la aplicación y su Caddy, en segundo plano.
   La aplicación no publica ningún puerto: solo se llega a ella a través de
   Caddy.

### 📥 Sin clonar el repositorio

Cada [release](https://github.com/FranciscoFdez05/httpWebServer/releases/latest)
trae un `.tar.gz` con lo justo para arrancar. La aplicación se descarga ya
construida de `ghcr.io/franciscofdez05/httpwebserver`, para x86-64 y ARM de 64
bits (Raspberry Pi 4 o 5).

1. Descarga `httpwebserver-docker-X.Y.Z.tar.gz` de la última release.
2. Descomprímelo y arranca:

   ```bash
   tar -xzf httpwebserver-docker-*.tar.gz
   cd httpwebserver-docker
   ./docker-up.sh
   ```

3. Para actualizar, `./docker-update.sh` en esa carpeta o el botón de la web.
   Hace lo mismo que con el repositorio clonado (copia previa, comprobación y
   vuelta atrás), pero descarga la última release en vez de hacer `git pull`.
   Necesita `curl`.

### 🔧 A mano (sin el script)

```bash
cp .env.example .env                                     # 1. secretos
python3 -c "import secrets; print(secrets.token_hex(32))" # pega el valor en SECRET_KEY
docker volume create httpWebServer                       # 2. el volumen de datos
docker compose up -d --build                             # 3. arrancar (7080 y 7443)
```

Sin el script no se aplican los puertos elegidos en el panel: Compose usa los
de `.env` o, si no hay, 7080 y 7443.

### 🐍 Sin Docker

```bash
pip install -r requirements.txt
python app.py
```

Arranca con **waitress** (multihilo, para que las subidas grandes por LAN no se
atasquen) y muestra por consola la URL local y la de la red:

```
[INFO] httpWebServer: Servidor escuchando en http://0.0.0.0:7080
[INFO] httpWebServer:   local: http://127.0.0.1:7080
[INFO] httpWebServer:   LAN:   http://192.168.1.152:7080
```

Sin Docker no hay Caddy, así que el panel de HTTPS queda en modo informativo.

## 📋 Guía de uso 🕹️
---

### 🏁 Primer arranque

Entra a `http://<ip-del-servidor>:<puerto>` (por defecto el puerto `7080`). Como
todavía no hay ningún usuario, la app te redirige a `/setup` para que crees la
cuenta de administrador. A partir de ahí ya puedes iniciar sesión.

### 📂 Día a día

| Quiero... | Dónde |
| --- | --- |
| Ver los archivos a los que tengo acceso | `/` (portada) |
| Ver los archivos en lista o en bloques | Botones de vista junto a **Subir archivo** (se recuerda en el navegador) |
| Subir archivos y elegir su visibilidad | Botón **Subir archivo** de la portada |
| Cambiar quién puede ver un archivo ya subido | Botón **Permisos** de su fila |
| Renombrar, editar un texto o subir una versión nueva | Botón **Editar** de su fila (autor o admin) |
| Crear una carpeta | Botón **Nueva carpeta** de la portada |
| Meter en una carpeta archivos ya subidos | Casillas de la lista → **Mover a carpeta**, o botón **Editar** de su fila |
| Ver juntos los archivos de dentro y fuera de las carpetas | **Ver todos**, en la portada junto a las carpetas |
| Renombrar o eliminar una carpeta | Dentro de la carpeta (dueño o admin). Eliminar pide escribir su nombre; sus archivos no se borran |
| Borrar un archivo | Botón **Eliminar** de su fila (autor o admin) |
| Borrar o cambiar la visibilidad de varios a la vez | Casillas de la lista → barra de acciones que aparece encima |
| Pasar un archivo al móvil con un QR, sin iniciar sesión allí | Botón **Enlace QR** de su fila |
| Ver un archivo sin descargarlo | Botón **Vista previa** |
| Ver los metadatos de un archivo (ExifTool) | Botón **Metadatos** o sección *Metadatos* de **Propiedades** |
| Limpiar los metadatos de una imagen o PDF | Botón **Quitar metadatos** |
| Crear usuarios o resetear contraseñas | Engranaje → **Usuarios** (solo admin) |
| Cifrar los archivos privados subidos antes del cifrado | Engranaje → **Cifrado** → **Sincronizar cifrado** (solo admin) |
| Ver qué peticiones hace cada dirección IP | Engranaje → **Registro** (solo admin) |
| Ver qué IP sube y descarga cada archivo | Engranaje → **Registro** → *Archivos* (solo admin) |
| Bloquear o desbloquear una IP o una red | Engranaje → **Bloqueos** (solo admin) |
| Certificado HTTPS, puertos y diagnóstico | Engranaje → **Conexión y HTTPS** (solo admin) |
| Cambiar mi propia contraseña | Engranaje → **Mi cuenta** |
| Ajustes del servidor | Engranaje → **Sistema** (solo admin) |
| Medir la velocidad entre mi aparato y el servidor | Botón **Medir velocidad** del pie |

Quien no ha iniciado sesión solo ve los archivos marcados como públicos.

La cabecera muestra tu IP tal como la ve el servidor y la hora local. El pie
lleva una barra de conexión: latencia (se mide sola cada minuto), velocidad de
descarga y de subida (solo al pulsar **Medir velocidad**, para no gastar datos
móviles a quien entre desde fuera; se recuerda durante la sesión del
navegador), tiempo en marcha del servidor, disco libre y si la conexión va por
HTTP o HTTPS. Sin sesión solo se ven la latencia y el tipo de conexión. 
**Medir velocidad** abre una ventana tipo medidor: 20 pings (latencia y
jitter), luego 10 s de descarga y 10 s de subida contra el servidor, con la
velocidad en vivo en un indicador. Los 2 primeros segundos de cada fase no
cuentan para el resultado. Mide la red entre tu aparato y el servidor, no tu
conexión a internet. Cada petición de la prueba mueve como mucho 64 MB y nada se
escribe en disco; la subida se ajusta al límite de subida configurado. Cerrar la
ventana corta la prueba.

### ⚙️ Configuración

Lo habitual es no tocar ningún fichero: entra como administrador y ve a
**Ajustes** en la barra superior. Ahí se cambian los límites de subida, la
política de contraseñas y el bloqueo por intentos fallidos. El **HTTPS** y los
puertos tienen su propio panel en *Ajustes → Conexión y HTTPS*. Todo se aplica al
momento, sin reiniciar; solo un cambio de puertos necesita `./docker-up.sh`,
porque Docker abre los puertos al crear los contenedores.

Lo que guardas ahí vive en el volumen de datos, porque es el único sitio donde
el contenedor puede escribir: `config.ini` se monta en solo lectura y `.env` ni
siquiera está dentro del contenedor.

Para lo que no se puede cambiar en caliente (el puerto, la clave de sesión, si
hay un proxy delante) hay dos ficheros, y la diferencia importa:

- **`config.ini`** son los **valores de fábrica**. Viaja con el código y se
  actualiza con él, así que editarlo en un servidor hace que cada `git pull` dé
  un conflicto. Sirve como documentación: cada ajuste lleva encima el nombre de
  su variable de entorno, en la línea que empieza por `· env`.
- **`.env`** es la configuración de **tu instalación**. No se versiona, así que
  sobrevive a las actualizaciones, y **siempre manda** sobre `config.ini`. Es
  aquí donde se configura un servidor real. Ver [`.env.example`](.env.example).

El orden de precedencia, de más fuerte a más débil, es:

**`.env` → Ajustes de la web → `config.ini`**

`.env` gana a propósito: es la configuración de la máquina, y quien la pone no
quiere que se la cambien desde el navegador. Un ajuste fijado ahí sale
**bloqueado** en la pantalla de Ajustes, diciendo por qué, en vez de dejarte
guardar un valor que luego se ignoraría.

Los ajustes principales:

| Ajuste | Variable | Por defecto | Para qué |
| --- | --- | --- | --- |
| Puerto HTTP | `PORT` | `7080` | Siempre en claro (también se elige en el panel) |
| Puerto HTTPS | `HTTPS_PORT` | `7443` | El del Caddy propio (también se elige en el panel) |
| Clave de sesión | `SECRET_KEY` | (se genera) | Firma cookies y tokens CSRF |
| Clave maestra del cifrado | `MASTER_KEY` | (se genera en `/data/master_key`) | Cifra los archivos privados. **Si se pierde, se pierden los archivos privados** |
| Proxy ajeno con TLS para todo | `BEHIND_PROXY` | `false` | Cookies `Secure` siempre + HSTS + IP real. **No** para el Caddy propio |
| Límite por subida | `MAX_UPLOAD_MB` | `0` (sin límite) | Frenar subidas enormes |
| Sin límite en la LAN | `LAN_SIN_LIMITE` | `true` | El límite por subida solo se aplica desde fuera |
| Cuota por usuario | `USER_QUOTA_MB` | `0` (sin cuota) | Repartir el disco |
| Reserva de disco | `MIN_FREE_DISK_MB` | `1024` | Que el volumen no se llene del todo |
| Longitud mínima de contraseña | `MIN_PASSWORD_LENGTH` | `12` | Política de contraseñas |
| Tope del editor de texto | `EDIT_MAX_KB` | `1024` | Tamaño máximo de un archivo para editarlo en el navegador; los mayores se pueden reemplazar |
| *(los cinco anteriores se cambian mejor desde **Ajustes**)* | | | |
| Forzar HTTP | `HTTPS_ENABLED` | (sin fijar) | `false` deja a Caddy solo en claro aunque el HTTPS esté activo |
| Intentos antes de bloquear | `LOGIN_MAX_ATTEMPTS` | `10` | Frenar la fuerza bruta |
| Enlaces QR de descarga | `SHARE_LINKS_ENABLED` | `true` | `false` desactiva el botón y anula al momento los enlaces existentes (también en **Ajustes**) |
| Ruta de exiftool | `EXIFTOOL_PATH` | `exiftool` | Botón **Metadatos** y **Propiedades**. La imagen Docker ya lo trae; sin él el botón no aparece y Propiedades lo avisa |

**Datos** → volumen Docker `httpWebServer`, montado en `/data` dentro del contenedor
(`/data/uploads` para los archivos, `/data/app.db` para la base de datos y
`/data/backups` para las copias previas a cada actualización, `/data/tls` para
el estado del HTTPS). Sobrevive a `docker compose down` y a reconstruir la
imagen. La **CA del HTTPS** vive en el volumen `httpWebServer-caddy-data`, del
contenedor de Caddy: no uses `docker compose down -v`, que lo borraría y te
obligaría a reinstalar la CA en todos los aparatos.

### Cifrado en disco

Los archivos privados se guardan cifrados; los públicos, en claro (cualquiera
puede descargarlos, cifrarlos no protegería nada). Al cambiar un archivo de
privado a público se descifra en disco, y al revés se cifra.

**Qué protege y qué no.** Protege los archivos si alguien se lleva el disco,
el volumen o una copia de `/data/uploads` **sin la clave maestra**. No protege
de quien controle el servidor en marcha: la aplicación tiene la clave para
poder servir los archivos, y el administrador puede descargar cualquier
archivo, como siempre.

**La clave maestra.** Si no fijas `MASTER_KEY` en `.env`, se genera la primera
vez en `/data/master_key`, en el mismo volumen que los archivos: así funciona
sin configurar nada, pero entonces quien se lleve el volumen entero se lleva
también la clave. Para que proteja de verdad, ponla en `.env` (fuera del
volumen) y borra `/data/master_key` **después** de comprobar que el servidor
arranca con ella (el registro muestra al arrancar la misma *huella de la clave*
que antes):

```bash
docker compose exec httpwebserver cat /data/master_key   # copia el valor a MASTER_KEY en .env
./docker-up.sh
docker compose logs httpwebserver | grep huella           # debe coincidir con la anterior
docker compose exec httpwebserver rm /data/master_key
```

**Si pierdes la clave maestra, los archivos privados no se pueden recuperar.**
No se puede rotar ni cambiar: guarda una copia en un sitio seguro y distinto
de las copias de seguridad de los datos. *Engranaje → Cifrado* enseña de dónde
sale la clave, su huella y si queda una copia junto a los archivos. Si el servidor arranca con una clave
distinta, esos archivos dan error al descargarse, pero no se modifican.

**Archivos subidos antes del cifrado.** Siguen en claro hasta que un
administrador pulse **Sincronizar cifrado** en *Engranaje → Cifrado*. Esa
acción deja cada archivo en disco como dice su visibilidad y repara el estado
si una caída dejó alguno a medias. Se puede repetir sin riesgo.

**Detalles.** Cifrado de sobre: una clave aleatoria por archivo, envuelta con
la maestra y guardada en la cabecera del propio archivo. El contenido va en
bloques de 1 MiB con AES-256-GCM, autenticados uno a uno, así que una
modificación o un truncado se detectan, y un rango de un vídeo solo descifra
los bloques que toca. La cuota cuenta el tamaño en claro. Ver los metadatos o
quitarlos usa una copia en claro temporal dentro de `/data/uploads` que se
borra al terminar; si el proceso muere antes, la borra el barrido de arranque.

### Enlaces QR de descarga

Para bajar un archivo en otro aparato sin iniciar sesión en él ni hacerlo
público. Pulsa **Enlace QR** en la fila del archivo, elige cuánto dura el
enlace (15 minutos, 1 hora, 24 horas o 7 días) y escanea el QR. El móvil
abre una página con el nombre, el tamaño y la caducidad, y desde ahí se
descarga o, si el tipo lo permite, se ve en el navegador.

- **Quién puede crearlos**: el dueño del archivo y el administrador, igual que
  con los permisos. A quien solo se le ha compartido un archivo no puede
  sacarlo fuera con un enlace.
- **Dirección dentro del QR**: la que tienes en la barra del navegador. Si has
  entrado por `localhost`, que en el móvil no sirve, se usa la IP de la red
  local; con el HTTPS activo se ofrecen también sus nombres. Si hay varias,
  se elige en un desplegable.
- **Solo se ve una vez**: el servidor guarda una huella SHA-256 del enlace, no
  el enlace. Al salir de la página el QR ya no se puede volver a mostrar. Si
  lo pierdes, revócalo y crea otro.
- **Cuándo deja de valer**: al caducar, al revocarlo en la misma página, al
  borrar el archivo, si el archivo desaparece del disco y si en **Permisos**
  se restringe el acceso (de público a privado, o quitando a algún usuario).
  Ampliar el acceso no lo anula.
- **Desactivarlos**: *Ajustes → Enlaces QR* o `SHARE_LINKS_ENABLED=false`. Los
  enlaces que ya existen dejan de funcionar al momento.

Quien tenga el enlace puede descargar el archivo hasta que caduque: trátalo
como una llave. El enlace no aparece completo en los logs ni en el registro
de peticiones (se escribe como `/s/***`). Con el HTTPS activo, usa la
dirección `https://` para que no viaje en claro por la red.

### 🔄 Actualizar una instalación en marcha

```bash
./docker-update.sh
```

No es `git pull && ./docker-up.sh`. El script, por orden:

1. Se para si has editado `config.ini` en el servidor (el pull chocaría) y te
   explica que eso va en `.env`.
2. Etiqueta la imagen que está corriendo, para tener a dónde volver.
3. Copia la base de datos con la API `backup` de SQLite, antes de tocar nada,
   y la CA de Caddy a `backups/caddy-pki`.
4. Hace el `git pull`, construye la imagen nueva etiquetada con su versión y
   la levanta.
5. **Espera a que `/api/health` responda a través de Caddy**, por el puerto
   HTTP. Si no lo hace en 90 s, enseña el log y vuelve solo a la imagen
   anterior.

Lo que el script *no* deshace es una migración del esquema: para eso está la
copia del paso 3, cuya ruta se imprime.

Para reconstruir sin traer cambios: `./docker-update.sh --sin-pull`.

#### Desde la web

Un administrador puede actualizar desde el desplegable de versión de la barra
superior, que lleva un punto cuando hay una más nueva. *Comprobar versiones*
abre una ventana y consulta el `app.py` publicado en la rama `main` de GitHub.
Si hay una versión más nueva, enseña la instalada, la nueva y los cambios de
cada versión intermedia (salen del `CHANGELOG.md` de la misma rama), con el
botón **Actualizar**. Al confirmar, muestra la lista de pasos (petición, recogida por el vigilante,
copia de la base de datos, descarga, construcción, reinicio y comprobación)
con una barra de progreso y el tiempo de cada uno, y recarga la página al
terminar. Se puede cerrar a mitad: la actualización sigue en el servidor y
pinchando el estado en el desplegable se vuelve a abrir.

La web no actualiza nada por sí misma (dentro del contenedor no hay Docker ni
repositorio, y el script reinicia el propio contenedor). Deja una petición en
el volumen de datos y la recoge un **vigilante del host**,
`tools/actualizador/vigilante.sh`, que corre cada minuto desde el crontab de tu
usuario y ejecuta `./docker-update.sh` con todas sus garantías: copia previa,
comprobación de arranque y vuelta atrás.

- **Instalación**: automática al ejecutar `./docker-up.sh` o
  `./docker-update.sh` (sin sudo; necesita `cron` instalado y en marcha). A
  mano: `sh tools/actualizador/instalar.sh`. Para quitarlo:
  `sh tools/actualizador/instalar.sh --quitar`.
- **Requisitos**: los mismos que la actualización a mano. El usuario debe
  poder usar `docker` sin sudo, el repositorio no puede tener cambios locales y
  el `git pull` tiene que funcionar sin pedir contraseña (repositorio público
  por HTTPS o clave SSH sin frase).
- **Registro**: cada actualización queda en `logs/actualizacion.log`; si
  falla, el panel muestra el código y las últimas líneas.
- **Sin vigilante** (no instalado, o sin señales en 5 minutos), el panel lo
  dice y recuerda el comando por SSH en vez de ofrecer el botón.
- Solo se ofrece cuando la versión publicada es **mayor** que la instalada:
  sube `__version__` en `app.py` en cada publicación y dale su sección
  `## [X.Y.Z] - AAAA-MM-DD` en `CHANGELOG.md`, que es lo que se enseña.

| Variable | Por defecto | Qué hace |
|---|---|---|
| `ACTUALIZACION_ESPERA_MINUTOS` | 30 | Cuánto se espera una petición sin recoger o una actualización sin noticias antes de admitir otra. |
| `ACTUALIZACION_LATIDO_MINUTOS` | 5 | Minutos sin señales para dar el vigilante por ausente. |

### 🏷️ Publicar una versión

1. Sube `__version__` en `app.py` y añade su sección `## [X.Y.Z] - AAAA-MM-DD`
   al `CHANGELOG.md`: será el texto de la release.
2. Haz commit, súbelo a `main` y espera a que la CI esté en verde.
3. Crea la etiqueta, con la `v` delante, y súbela:

   ```bash
   git tag -a vX.Y.Z -m "X.Y.Z"
   git push origin vX.Y.Z
   ```

[`release.yml`](.github/workflows/release.yml) pasa los tests, sube la imagen a
ghcr.io como `X.Y.Z` y `latest`, y al final crea la release con el `.tar.gz`. Si
algo falla, no hay release. También falla si la etiqueta no coincide con
`app.py` o si falta la sección del CHANGELOG.

- Haz los pasos 2 y 3 seguidos: la web avisa de la versión nueva en cuanto está
  en `main`, y las instalaciones sin clonar no la reciben hasta que hay release.
- Si corriges `release.yml` después de crear la etiqueta, hay que mover la
  etiqueta al commit nuevo. Solo si esa versión no se ha publicado todavía.

### Registro y bloqueos

**Registro** muestra las peticiones de cada dirección IP: fecha, usuario, ruta,
código y tiempo. Guarda 7 días y un máximo de 50.000 peticiones, sin los
ficheros estáticos ni las consultas automáticas de la propia web.

En la misma pantalla, **Archivos** muestra qué IP y qué usuario sube, reemplaza
o descarga cada archivo, también por enlace QR. Guarda 90 días y un máximo de
50.000 movimientos, y conserva el nombre aunque el archivo se borre. Apunta
descargas iniciadas, no si llegaron a terminar, y no incluye las vistas previas.

**Bloqueos** corta con un 403 una IP (`192.168.1.50`) o una red entera
(`192.168.1.0/24`). No deja bloquear tu propia dirección ni `localhost`, y
`/api/health` sigue respondiendo siempre porque lo usan Docker y
`docker-update.sh`. El bloqueo va por IP: un aparato que cambie de dirección se
lo salta, así que no sustituye a un firewall.

Si te quedas fuera, quítalo desde el servidor:

```bash
docker exec httpWebServer python accesos.py listar
docker exec httpWebServer python accesos.py desbloquear 192.168.1.50
```

### 🧰 Comandos útiles

```bash
docker compose ps                     # estado de la app y de Caddy (y si están healthy)
docker logs -f httpWebServer          # logs de la aplicación en vivo
docker logs -f httpWebServer-caddy    # logs del proxy
curl http://localhost:7080/api/health # ¿responde? (el HTTP está siempre en claro)
docker compose down                   # parar (sin borrar datos)
./docker-up.sh                        # instalación nueva: construir y levantar
./docker-update.sh                    # instalación existente: actualizar
docker volume ls | grep httpWebServer # dónde viven los datos
python -m pytest -q                   # tests (pip install -r requirements-dev.txt)
```

### 🔒 Activar HTTPS en la red local

Por defecto va por HTTP sin cifrar. Para cifrarlo **sin salir de la LAN** no
sirve Let's Encrypt: no emite certificados para direcciones como
`192.168.1.50`. La solución es una autoridad certificadora propia. La pone el
Caddy de este proyecto, que es quien termina el TLS: cada proyecto tiene el
suyo, con su CA, y la aplicación lo reconfigura en caliente por su API de admin
(que no se publica fuera de la red de Docker).

Todo se hace en **Ajustes → Conexión y HTTPS**, por orden:

1. **Emitir el certificado.** Cubre solo la dirección que estás usando, las
   IPs del servidor y las que ya tuviera. Para cubrir un nombre (`nas.lan`),
   entra por él y emite desde ahí. Emitir **no enciende nada**: el puerto HTTPS (7443)
   sirve solo una página de prueba.
2. **Descargar la CA e instalarla** en cada PC y móvil. La página trae las
   instrucciones de Windows, Android, iPhone, macOS y Linux, y la huella
   SHA-256 para comprobar que es la buena. Desde el móvil, **escanea el QR**
   del panel: abre `http://<ip>:7080/ca.crt` sin iniciar sesión (si estás en
   el propio servidor, el QR lleva la IP de la LAN y no `localhost`). Esa
   descarga viaja sin cifrar, así que antes de confiar en la CA compara la
   huella que enseña el móvil con la del panel, que sale en pares `AA:BB:…`
   como la muestran Android, iOS y Windows: si no coincide, no la instales.
3. **Comprobar en este aparato.** El navegador abre una conexión cifrada al
   puerto HTTPS: si se completa sin aviso, ese aparato se fía del certificado.
   Hazlo en cada uno antes de activar.
4. **Activar.** Se aplica al momento, sin reiniciar. Desde ahí entra por
   `https://<ip>:7443`. El `http://<ip>:7080` **sigue funcionando** en claro,
   como acceso de rescate si algún día el certificado deja de valer. Con el
   HTTPS activo, el panel enseña un segundo QR con la dirección cifrada para
   abrirla en los aparatos que ya tienen la CA.

El botón **Ejecutar diagnóstico** comprueba desde el servidor, paso a paso: que
Caddy responde, que hay certificado y CA, que el certificado valida **nombre a
nombre con un handshake real**, que el puerto HTTPS lleva a esta aplicación, si
estás entrando por una dirección que el certificado no cubre y si hay puertos
elegidos que Docker aún no publica. El primer paso en rojo dice qué arreglar.

Detalles que evitan los tropiezos habituales:

- **En iPhone hay un segundo paso** que casi todo el mundo se salta: después de
  instalar el perfil, hay que activarlo en *Ajustes → General → Información →
  Ajustes de confianza de certificados* («Caddy Local Authority»).
- **Si cambia la IP del servidor**, entra por la nueva y pulsa *Reemitir*: se firma
  con la misma CA, así que **no** hay que reinstalar nada en los aparatos.
- **El login avisa de la conexión**: si entras por HTTP con el HTTPS activo,
  enlaza a la dirección cifrada; si no hay HTTPS, avisa de que la contraseña
  viaja en claro.
- **Desactivar el HTTPS no borra la CA**: reactivarlo no obliga a repetir la
  instalación en todos lados.
- **Las sesiones de HTTP y de HTTPS son independientes**: con los dos puertos a
  la vez, la cookie de HTTPS lleva `Secure` y un nombre propio, para que el
  navegador no rompa el login por el puerto en claro. Por lo mismo no se envía
  HSTS, que convertiría en `https://` también el puerto de rescate.
- **Puertos:** se eligen en el mismo panel y se aplican con `./docker-up.sh`.
  Un puerto fijado en `.env` (`PORT`, `HTTPS_PORT`) manda y sale bloqueado.
  Con el HTTPS activo su puerto no se cambia, porque los aparatos apuntan a él.
- La clave privada de la CA vive en el volumen de Caddy y la aplicación ni
  siquiera lo monta. `./docker-update.sh` la copia a `backups/caddy-pki`:
  guárdala como guardarías una contraseña.
- `HTTPS_ENABLED=false` en `.env` es la salida de emergencia: Caddy sirve solo
  en claro aunque el panel diga activo.
- Abre los dos puertos en el firewall del servidor:
  `sudo ufw allow 7080/tcp && sudo ufw allow 7443/tcp`.

**Si vienes de la 1.x:** el HTTPS anterior (certificado propio servido por la
aplicación) desaparece, y al actualizar el servidor vuelve a HTTP por el mismo
puerto de siempre. Hay que emitir el certificado de nuevo e **instalar la CA
nueva** en los aparatos. La CA vieja no se puede reutilizar: se creó sin
permitir una CA intermedia, y Caddy firma siempre a través de una. Los ficheros
viejos de `/data/tls` no se borran.

Esto cifra el tráfico dentro de tu red. Para exponer el servidor a internet
sigue siendo mejor un proxy con un certificado público:

### ⚠️ Exponerlo fuera de la LAN

Por defecto va por **HTTP plano**, que es lo razonable en una red local de
confianza pero no fuera de ella: sin TLS, la contraseña y la cookie de sesión
viajan en claro y cualquiera en el mismo camino las lee.

Para exponerlo a internet hacen falta dos cosas, y las dos:

1. **Un proxy inverso con TLS para todo** delante (por ejemplo, otro Caddy con
   un dominio y Let's Encrypt, nginx o Traefik), y sin publicar el puerto en
   claro.
2. **`BEHIND_PROXY=true` en `.env`.** Marca las cookies como `Secure` y hace que
   el servidor lea la IP real del cliente de las cabeceras `X-Forwarded-*`. Sin
   esto, todas las peticiones parecen venir del proxy y el bloqueo por intentos
   fallidos cuenta a todo el mundo en el mismo cubo, con lo que deja de servir.

   Actívalo **solo cuando el proxy ya esté puesto**: con `Secure` y sin TLS, el
   navegador nunca devuelve la cookie y el login se queda en un bucle sin
   ningún mensaje de error. No lo actives para el Caddy propio del proyecto:
   rompería el login por el puerto HTTP, que con él sigue en claro.

Conviene además ponerle un `MAX_UPLOAD_MB` y un `USER_QUOTA_MB`. Ojo con dos
cosas al exponerlo:

- `MAX_UPLOAD_MB` **no se aplica a quien entra desde una IP privada**, porque de
  fábrica `LAN_SIN_LIMITE` está en `true`. Con un proxy inverso delante y sin
  `BEHIND_PROXY=true`, todas las peticiones llegan con la IP del proxy y
  parecerían venir de la LAN: o pones `BEHIND_PROXY=true` (que es lo correcto
  igualmente), o desactivas el ajuste desde **Ajustes**.
- Sigue sin haber 2FA.

## 🤝 Contribuciones 🤝
---

Las contribuciones son bienvenidas. Si encuentras un fallo o se te ocurre una
mejora:

1. 🍴 Haz un fork del repositorio.
2. 🌿 Crea una rama para tu cambio (`git checkout -b mejora/nueva-funcion`).
3. ✅ Pasa los tests (`pip install -r requirements-dev.txt && python -m pytest`).
4. 💾 Haz commit de tus cambios (`git commit -m "Añade nueva función"`).
5. 🚀 Sube la rama (`git push origin mejora/nueva-funcion`).
6. 📬 Abre un Pull Request explicando qué cambia y por qué.

Para errores o ideas sueltas, abrir un *issue* también vale.

## 📜 Licencia
---
📄 Este proyecto está licenciado bajo la Licencia MIT. Consulta el archivo `LICENSE` para más detalles..

---

**Developed with ❤️ by [Francisco](https://github.com/FranciscoFdez05)**

# Documentación de httpWebServer

Detalle técnico de la versión 2.4.0. Para instalar y empezar a usarlo, ve al [README](README.md). [Read in English](DOCUMENTATION.en.md).

- [Arquitectura](#arquitectura)
- [Estructura de carpetas](#estructura-de-carpetas)
- [Datos en disco](#datos-en-disco)
- [Configuración](#configuración)
- [Usuarios y sesiones](#usuarios-y-sesiones)
- [Archivos y carpetas](#archivos-y-carpetas)
- [Subidas](#subidas)
- [Enlaces temporales](#enlaces-temporales)
- [Cifrado en disco](#cifrado-en-disco)
- [Copias de seguridad](#copias-de-seguridad)
- [HTTPS en la red local](#https-en-la-red-local)
- [Exponerlo a internet](#exponerlo-a-internet)
- [Registro y bloqueos](#registro-y-bloqueos)
- [Seguridad web](#seguridad-web)
- [Actualización](#actualización)
- [Rutas y API](#rutas-y-api)
- [Desarrollo y pruebas](#desarrollo-y-pruebas)
- [Publicación](#publicación)

## Arquitectura

```text
Navegador ──HTTP :7080──┐
                        ├─► Caddy ──HTTP──► aplicación (Flask + gunicorn) ──► volumen /data
Navegador ──HTTPS :7443─┘     ▲                  │
                              └── API de admin ──┘
                                  (solo en la red de Docker)

Host: cron ──► vigilante.sh ──► docker-update.sh
```

| Pieza | Qué hace |
|---|---|
| Contenedor `httpWebServer` | La aplicación Flask con gunicorn: 2 procesos de 16 hilos y sin límite de tiempo por petición. No publica ningún puerto |
| Proceso de mantenimiento | Dentro del mismo contenedor: copias de seguridad, papelera y subidas abandonadas |
| Contenedor `httpWebServer-caddy` | Publica los dos puertos y termina el TLS. La aplicación lo reconfigura en caliente |
| Vigilante del host | Ejecuta desde `cron` las actualizaciones pedidas en la web |

La base de datos es SQLite en modo WAL, para que lecturas y escrituras convivan entre procesos. Las plantillas son Jinja2, y el JavaScript y el CSS son propios, sin librerías externas ni paso de compilación.

Sin Docker, `python app.py` usa waitress con 16 hilos, el mantenimiento corre en un hilo y el panel de HTTPS queda en modo informativo.

## Estructura de carpetas

| Ruta | Contenido |
|---|---|
| `app.py` | Rutas, permisos, esquema de la base de datos y arranque. Contiene `__version__`, la única fuente de la versión |
| `accesos.py` | Registro por IP y bloqueos. También se usa desde la consola |
| `actualizacion.py`, `novedades.py` | Petición de actualización desde la web y cambios publicados en GitHub |
| `ajustes.py` | Ajustes que se cambian desde la web |
| `carpetas.py`, `gestion.py`, `papelera.py` | Carpetas; renombrar, editar, reemplazar y lotes; papelera |
| `cifrado.py` | Cifrado en disco y clave maestra |
| `copias.py`, `mantenimiento.py` | Copias de seguridad (también desde la consola) y tareas periódicas |
| `doblefactor.py` | Verificación en dos pasos. También se usa desde la consola |
| `empaquetado.py` | ZIP generado durante la descarga |
| `enlaces.py`, `qr.py` | Enlaces temporales y códigos QR |
| `estado.py`, `healthcheck.py` | Barra del pie y prueba de velocidad; sonda de Docker |
| `metadatos.py` | Lectura con ExifTool |
| `subidas.py` | Subidas por trozos |
| `tls.py` | HTTPS: Caddy, certificados, puertos y diagnóstico |
| `config.ini` | Valores de fábrica |
| `gunicorn.conf.py` | Lo que hace Gunicorn al arrancar en Docker |
| `templates/`, `static/` | Páginas, estilos y JavaScript |
| `docker-*.sh`, `Dockerfile`, `docker-compose.yml`, `Caddyfile` | Despliegue |
| `tools/actualizador/` | Vigilante del host |
| `tools/paquete/` | Paquete `.tar.gz` de las releases |
| `tests/` | Pruebas con pytest |

Los módulos no dependen de Flask: `app.py` comprueba los permisos y traduce sus errores a mensajes.

## Datos en disco

En Docker, los datos están en `/data`. Sin Docker, en `data/` o donde diga `DATA_DIR`.

| Ruta | Contenido |
|---|---|
| `/data/app.db` | Base de datos |
| `/data/uploads/` | Archivos, con un identificador aleatorio delante del nombre |
| `/data/ajustes.json` | Lo guardado en **Sistema** |
| `/data/master_key` | Clave maestra, si no está en `.env` |
| `/data/secret_key` | Clave de sesión, si no está en `.env` |
| `/data/tls/estado.json` | Estado del HTTPS y puertos elegidos |
| `/data/actualizacion/` | Canal entre la web y el vigilante |
| `/data/backups/` | Copias de la base de datos previas a cada actualización |
| `/copias/` | Copias de seguridad completas |

| Volumen de Docker | Contenido | ¿Lo borra `docker compose down -v`? |
|---|---|---|
| `httpWebServer` | `/data` | No: es externo y lo crean los scripts |
| `httpWebServer-copias` | `/copias`, si no se fija `BACKUP_HOST_DIR` | **Sí** |
| `httpWebServer-caddy-data` | La CA y los certificados | **Sí**, y obliga a reinstalar la CA en todos los aparatos |
| `httpWebServer-caddy-config` | Configuración cargada en Caddy | Sí, pero se regenera |

### Tablas

| Tabla | Contenido |
|---|---|
| `users` | Cuentas, versión de sesión y secreto del segundo factor (cifrado) |
| `files`, `file_shares` | Archivos y usuarios con acceso individual |
| `folders` | Carpetas; el nombre es único por dueño |
| `share_links`, `folder_links` | Enlaces temporales de archivos y de carpetas |
| `trash` | Archivos eliminados |
| `upload_sessions` | Subidas por trozos |
| `login_attempts`, `totp_attempts`, `totp_recovery` | Intentos fallidos y códigos de recuperación |
| `request_log`, `file_log`, `blocked_networks` | Registro y bloqueos |

El esquema se amplía solo al arrancar.

## Configuración

Cada ajuste se busca en este orden y gana el primero que lo tenga:

1. **`.env`**: la configuración de tu instalación. No se versiona, así que sobrevive a las actualizaciones. Parte de [`.env.example`](.env.example).
2. **Ajustes de la web** (engranaje → **Sistema** y **Conexión y HTTPS**): se guardan en el volumen de datos.
3. **[`config.ini`](config.ini)**: los valores de fábrica. No lo edites en un servidor: chocaría con cada actualización.

Lo fijado en `.env` sale bloqueado en la web. Los cambios de `.env` y de puertos se aplican con `./docker-up.sh`; los de **Sistema**, al momento. Un valor no válido se ignora y se usa el de fábrica, salvo `MASTER_KEY`: si está mal escrita, la aplicación no arranca.

### Ajustes que también están en la web

| Variable | Por defecto | Para qué |
|---|---|---|
| `MAX_UPLOAD_MB` | `0` | Límite por subida. `0` = sin límite |
| `LAN_SIN_LIMITE` | `true` | No aplicar ese límite a las IP privadas |
| `USER_QUOTA_MB` | `0` | Cuota por usuario. `0` = sin cuota |
| `MIN_FREE_DISK_MB` | `1024` | Disco que siempre queda libre. Si se llenara, SQLite no podría escribir |
| `TRASH_DAYS` | `30` | Días en la papelera. `0` = borrar al momento |
| `BACKUP_EVERY_HOURS` | `0` | Horas entre copias. `0` = desactivadas |
| `BACKUP_KEEP` | `7` | Copias que se conservan |
| `MIN_PASSWORD_LENGTH` | `12` | Longitud mínima de las contraseñas nuevas |
| `LOGIN_MAX_ATTEMPTS` | `10` | Intentos fallidos por IP antes de bloquear |
| `LOGIN_WINDOW_MINUTES` | `15` | Ventana en la que se cuentan y duración del bloqueo |
| `SHARE_LINKS_ENABLED` | `true` | Enlaces temporales. `false` anula también los existentes |
| `PORT` | `7080` | Puerto HTTP |
| `HTTPS_PORT` | `7443` | Puerto HTTPS |

Los puertos van de 1024 a 65535 y tienen que ser distintos.

### Ajustes solo del servidor

| Variable | Por defecto | Para qué |
|---|---|---|
| `SECRET_KEY` | Se genera | Firma las sesiones. Cambiarla las cierra todas |
| `MASTER_KEY` | Se genera | Clave maestra del cifrado: 64 caracteres hexadecimales |
| `BACKUP_HOST_DIR` | Volumen de Docker | Carpeta del servidor para las copias |
| `HTTPS_ENABLED` | Sin fijar | `false` fuerza HTTP aunque el HTTPS esté activo |
| `BEHIND_PROXY` | `false` | Hay un proxy ajeno con TLS para todo |
| `SECURE_COOKIES` | `auto` | Marca `Secure` de las cookies. `auto` es lo correcto casi siempre |
| `EDIT_MAX_KB` | `1024` | Tamaño máximo para editar texto en el navegador |
| `DB_TIMEOUT_SECONDS` | `30` | Espera máxima a que se libere la base de datos |
| `EXIFTOOL_PATH` | `exiftool` | Ruta de ExifTool. La imagen ya lo trae |
| `ACTUALIZACION_ESPERA_MINUTOS` | `30` | Espera antes de admitir otra petición de actualización |
| `ACTUALIZACION_LATIDO_MINUTOS` | `5` | Minutos sin señales para dar el vigilante por ausente |
| `DATA_DIR` | `data/` | Carpeta de datos. En Docker es `/data` |
| `BACKUP_DIR` | `copias/` dentro de los datos | Carpeta de las copias sin Docker. En Docker es `/copias` |

`docker-compose.yml` y los scripts fijan además `HOST_LAN_IPS`, `PUERTOS_DE_ENV`, `CADDY_ADMIN_URL`, `CADDY_UPSTREAM_HOST` y `APP_VERSION`. No hay que tocarlas.

## Usuarios y sesiones

- El primer acceso lleva a `/setup`, que crea la única cuenta de administración. Las demás se crean en **Usuarios** y son normales.
- Una cuenta nueva, o con la contraseña reseteada, tiene que cambiarla al entrar.
- La contraseña se rechaza si es corta, muy común, igual al nombre de usuario o tiene menos de cinco caracteres distintos.
- El bloqueo por intentos fallidos cuenta por IP y se levanta solo.
- La sesión dura 30 días. Cambiar la contraseña, resetearla o activar los dos pasos cierra las sesiones de los demás aparatos. También se puede hacer a mano en **Mi cuenta**.
- Al eliminar un usuario, sus archivos pasan a la papelera, a la vista de la administración.

### Verificación en dos pasos

Cada usuario la activa en **Mi cuenta** con una aplicación de códigos (TOTP de 6 dígitos cada 30 segundos). Recibe diez códigos de recuperación de un solo uso. Tras la contraseña hay 5 minutos para escribir el código, y los intentos fallidos se limitan también por cuenta.

Si alguien pierde el móvil y los códigos, la administración pulsa **Quitar dos pasos** en **Usuarios**. Si le pasa a la propia administración, desde el servidor:

```bash
docker exec httpWebServer python doblefactor.py desactivar NOMBRE
```

## Archivos y carpetas

| Quién | Qué ve y qué puede hacer |
|---|---|
| Sin sesión | Ver y descargar los públicos |
| Usuario | Además, los suyos y los compartidos con él. Gestiona solo los suyos |
| Administración | Ver y gestionar todos |

- **Carpetas**: solo agrupan, con un único nivel. Quien puede ver un archivo de una carpeta ve también el nombre de esta, pero no el resto. Cada usuario usa las suyas; la administración puede meter cualquier archivo en cualquiera. Para eliminar una hay que escribir su nombre, y sus archivos vuelven a la portada. El buscador de la portada encuentra también lo que hay dentro.
- **Editor de texto**: solo UTF-8 y hasta `EDIT_MAX_KB`. Los archivos mayores se pueden reemplazar.
- **Reemplazar**: conserva dirección, permisos y enlaces.
- **Lotes**: hasta 1000 archivos. Los que no puedes gestionar se omiten y se cuentan.
- **ZIP**: se genera al descargar, sin comprimir y sin ocupar disco. Por eso el navegador no muestra el porcentaje.
- **Vista previa**: PDF, texto plano, JPEG, PNG, GIF, WebP, BMP, TIFF, ICO y los formatos habituales de audio y vídeo. HTML y SVG quedan fuera porque podrían ejecutar código.
- **Metadatos**: los ve quien puede descargar el archivo, sin datos internos del servidor. Se quitan de JPEG, PNG, WebP, BMP, TIFF y PDF; si algo falla, el original no cambia.
- **Papelera**: conserva permisos y carpeta, pero no los enlaces. Ocupa disco y cuenta para la cuota hasta que se vacía o caduca.
- **`wget`**: la dirección `/download/<id>/<nombre>` hace que se guarde con su nombre real. Solo sirve para archivos públicos, porque `wget` no inicia sesión.

## Subidas

El navegador envía cada archivo en trozos de hasta 32 MB. Si la conexión se corta, reintenta y sigue desde el último byte recibido. Si se cierra la página, basta con volver a elegir el mismo archivo antes de 24 horas. Sin JavaScript se usa el formulario clásico.

- Los datos se escriben una sola vez en su disco definitivo, sin temporal intermedio.
- La cuota y el espacio se comprueban antes de empezar y al terminar.
- Un archivo privado se cifra cuando ha llegado entero. Mientras tanto, lo recibido está en claro en el disco y caduca a las 24 horas.

## Enlaces temporales

| | De archivo | De carpeta |
|---|---|---|
| Quién los crea | El dueño y la administración | El dueño de la carpeta y la administración |
| Para qué | Ver y descargar | Descargar su contenido, o recibir archivos |
| Caducidad | 15 minutos, 1 hora, 24 horas o 7 días | Igual |
| Contraseña opcional | De 6 a 200 caracteres | Igual |
| Máximo opcional | Hasta 10 000 descargas | Hasta 10 000 descargas o archivos recibidos |

- El enlace es un valor aleatorio de 256 bits. El servidor guarda solo su SHA-256, así que el QR no se puede volver a mostrar.
- Abre una página con el nombre, el tamaño y la caducidad: no descarga nada por sí solo.
- El QR lleva la dirección con la que has entrado. Si es `localhost`, usa la IP de la red local; con el HTTPS activo ofrece también sus nombres.
- Se revoca al borrar el archivo, si desaparece del disco o si se restringe el acceso en **Permisos**. Ampliar el acceso no lo anula.
- Con un máximo no hay vista previa ni se puede reanudar una descarga, y una cortada cuenta. En una carpeta, además, solo se ofrece el ZIP.
- El enlace de descarga de una carpeta incluye lo privado y lo que se añada después. No incluye archivos de otras personas, salvo que lo cree la administración.
- El de envío no enseña lo que hay. Lo recibido llega privado, a nombre del dueño, y cuenta para su cuota.
- En los registros aparece como `/s/***` o `/c/***`. Con el HTTPS activo, comparte la dirección `https://`.

## Cifrado en disco

Todo archivo privado se guarda cifrado. Al hacerlo público se descifra en disco, y al revés.

**Protege** si alguien se lleva el disco, el volumen o una copia sin la clave maestra. **No protege** de quien controle el servidor en marcha: la aplicación necesita la clave para servir los archivos, y la administración puede descargarlos todos.

### Mover la clave maestra a `.env`

Sin `MASTER_KEY`, la clave se genera en `/data/master_key`, junto a los archivos. Quien se lleve el volumen entero se lleva también la clave. Para separarlas:

```bash
docker compose exec httpwebserver cat /data/master_key   # copia el valor a MASTER_KEY en .env
./docker-up.sh
docker compose logs httpwebserver | grep huella          # debe coincidir con la anterior
docker compose exec httpwebserver rm /data/master_key
```

Borra el fichero solo cuando hayas comprobado la huella. **Cifrado** muestra de dónde sale la clave, su huella y si queda una copia junto a los archivos.

> [!WARNING]
> La clave no se puede cambiar por otra. Si se pierde, los archivos privados no se recuperan. Con una clave distinta dan error al descargarse, pero no se modifican.

### Sincronizar cifrado

Los archivos privados anteriores a la 2.1 siguen en claro hasta que la administración pulsa **Sincronizar cifrado** en **Cifrado**. Deja cada archivo como dice su visibilidad y repara lo que una caída dejara a medias. Se puede repetir sin riesgo.

### Formato

Cada archivo lleva su propia clave aleatoria, envuelta con la maestra y guardada en su cabecera.

| Parte | Bytes | Contenido |
|---|---|---|
| Firma | 4 | `HWSE` |
| Versión | 1 | `1` |
| Tamaño de bloque | 4 | 1 MiB, en big-endian |
| Prefijo del nonce | 7 | Aleatorio |
| Nonce del envoltorio | 12 | Aleatorio |
| Clave envuelta | 48 | Clave del archivo cifrada con la maestra |
| Bloques | Variable | AES-256-GCM, con una etiqueta de 16 bytes cada uno |

Cada bloque se autentica por separado: una modificación o un truncado se detectan, y adelantar un vídeo solo descifra los bloques necesarios. La cuota cuenta el tamaño en claro.

Ver o quitar metadatos usa una copia temporal en claro dentro de `/data/uploads`, que se borra al terminar o, si el proceso muere, en un arranque posterior.

## Copias de seguridad

Se piden en **Copias de seguridad** o se programan en **Sistema**. Las hace el proceso de mantenimiento y cada una es una carpeta que se restaura sola:

```text
copia-20261230-030000/
  manifiesto.json   contenido y SHA-256 de cada archivo
  app.db
  ajustes.json
  uploads/
```

Lo que no cambia entre dos copias se enlaza y solo ocupa una vez, si el disco admite enlaces duros (ext4 y NTFS, pero no exFAT). Si una copia automática falla, se reintenta a la hora.

| No va en la copia | Qué hacer |
|---|---|
| Clave maestra | Guárdala aparte: sin ella no se recuperan los archivos privados |
| `SECRET_KEY` | Nada: solo obliga a volver a iniciar sesión |
| CA del HTTPS | `./docker-update.sh` la copia a `backups/caddy-pki` |

Para guardarlas en otro disco, fija `BACKUP_HOST_DIR` con una carpeta del usuario 1000 (ver el [README](README.md#copias-de-seguridad)).

### Restaurar una copia

```bash
docker compose exec httpwebserver python copias.py listar
docker compose exec httpwebserver python copias.py verificar copia-20261230-030000
docker compose stop httpwebserver
docker compose run --rm httpwebserver python copias.py restaurar copia-20261230-030000
docker compose start httpwebserver
```

Antes de cambiar nada comprueba la copia entera y que la clave maestra sea la misma. Con `--sin-clave` restaura aunque no lo sea, pero los archivos privados no se podrán abrir. Lo que había queda en `/data/antes-de-restaurar-…`: bórralo cuando todo vaya bien.

## HTTPS en la red local

Let's Encrypt no emite certificados para direcciones como `192.168.1.50`. La solución es una autoridad certificadora (CA) propia, la de Caddy. Todo se gestiona en **Conexión y HTTPS**, sin reiniciar:

1. **Emitir certificado.** Cubre la dirección que estás usando, las IP del servidor y las que ya tuviera. Para cubrir un nombre como `nas.lan`, entra por él y emite desde ahí. El puerto HTTPS sirve solo una página de prueba.
2. **Descargar la CA** e instalarla en cada aparato. La página trae los pasos para Windows, Android, iPhone, macOS y Linux, y un QR que abre `http://<ip>:7080/ca.crt`. Esa descarga viaja sin cifrar: si la huella SHA-256 no coincide con la del panel, no la instales.
3. **Comprobar en este aparato.** Si la conexión se completa sin aviso, el aparato se fía del certificado.
4. **Activar HTTPS.** Un segundo QR lleva a la dirección cifrada.

Detalles:

- **iPhone**: tras instalar el perfil, activa «Caddy Local Authority» en *Ajustes → General → Información → Ajustes de confianza de certificados*.
- **Cambio de IP**: entra por la nueva y pulsa **Reemitir certificado**. La CA es la misma.
- **Renovación**: Caddy renueva el certificado solo.
- **Desactivarlo** no borra la CA, así que reactivarlo no obliga a reinstalarla.
- **Sesiones**: las de HTTP y HTTPS son independientes, con cookies distintas, para poder entrar por los dos puertos.
- **HSTS**: no se envía, porque bloquearía el acceso de rescate por HTTP.
- **Puertos**: con el HTTPS activo, el suyo no se puede cambiar.
- **Inicio de sesión**: avisa si la contraseña va a viajar en claro y enlaza a la dirección cifrada si existe.
- **Clave de la CA**: vive en el volumen de Caddy, que la aplicación no monta. `backups/caddy-pki` contiene una copia: protégela como una contraseña.
- **Salida de emergencia**: `HTTPS_ENABLED=false` en `.env`.

**Ejecutar diagnóstico** comprueba que Caddy responde, que hay certificado y CA, que cada nombre valida con una conexión real, que el puerto lleva a la aplicación, que el certificado cubre tu dirección y si hay puertos sin publicar.

### Si vienes de la 1.x

El HTTPS anterior desaparece y el servidor vuelve a HTTP por el mismo puerto. Emite el certificado de nuevo e instala la CA nueva en los aparatos. La antigua no se puede reutilizar: se creó sin permitir una CA intermedia, que Caddy necesita. Los ficheros viejos de `/data/tls` no se borran.

## Exponerlo a internet

Sin TLS, la contraseña y la sesión viajan en claro. Hacen falta las dos cosas:

1. **Un proxy inverso con TLS para todo** (otro Caddy con un dominio, nginx o Traefik), sin publicar el puerto en claro.
2. **`BEHIND_PROXY=true`**. Marca las cookies como `Secure`, envía HSTS y lee la IP real del cliente.

Con esa opción y sin TLS, el navegador no devuelve la cookie y el inicio de sesión se repite sin mostrar un error. Tampoco vale para el Caddy del proyecto.

Conviene fijar `MAX_UPLOAD_MB` y `USER_QUOTA_MB`, y activar los dos pasos. El límite por subida no se aplica a las IP privadas mientras `LAN_SIN_LIMITE` sea `true`, así que un proxy mal configurado haría que todos parecieran estar en la red local.

## Registro y bloqueos

| Registro | Qué guarda | Límite |
|---|---|---|
| Peticiones | Fecha, IP, usuario, ruta, código y tiempo | 7 días o 50 000 |
| Archivos | Quién sube, reemplaza o descarga, también por enlace | 90 días o 50 000 |

- No se registran los ficheros estáticos ni las consultas automáticas de la web.
- El nombre del archivo se conserva aunque se borre. Se apuntan las descargas iniciadas, no si terminaron, y no las vistas previas.

**Bloqueos** responde con un 403 a una IP (`192.168.1.50`) o a una red (`192.168.1.0/24`). No deja bloquear tu dirección ni `localhost`, y `/api/health` siempre responde. Un aparato que cambie de IP se lo salta: no sustituye a un cortafuegos.

Si te quedas fuera:

```bash
docker exec httpWebServer python accesos.py listar
docker exec httpWebServer python accesos.py desbloquear 192.168.1.50
```

## Seguridad web

- Todos los formularios llevan un token CSRF que dura lo que la sesión.
- La CSP solo permite scripts propios, sin `unsafe-inline`. Los archivos servidos no pueden cargar nada.
- El tipo de cada archivo se decide en el servidor por su nombre, nunca por lo que diga el navegador.
- Las contraseñas se guardan con hash.
- La aplicación corre con un usuario sin privilegios, y la API de Caddy no sale de la red de Docker.

## Actualización

`./docker-update.sh` hace lo siguiente:

1. Se detiene si hay cambios locales en el repositorio, incluido `config.ini`.
2. Etiqueta la imagen en marcha, para poder volver a ella.
3. Copia la base de datos al volumen y a `backups/`, y la CA de Caddy a `backups/caddy-pki`.
4. Hace `git pull` y construye la imagen. En el paquete de una release, descarga la última release y su imagen, y guarda tu `config.ini` en `backups/`.
5. Levanta la versión nueva y espera hasta 90 segundos a que `/api/health` responda a través de Caddy.
6. Si no responde, muestra el registro y vuelve a la imagen anterior.

`./docker-update.sh --sin-pull` reconstruye sin traer cambios.

La vuelta atrás no deshace los cambios de la base de datos. Para eso está la copia del paso 3, cuya ruta se muestra:

```bash
docker compose stop
docker compose cp backups/COPIA.db httpwebserver:/data/app.db
docker compose start
```

En el paquete de una release se puede elegir versión con `APP_VERSION=2.3.1 ./docker-up.sh`.

### Desde la web

El desplegable de versión lleva un punto cuando hay una más nueva. **Comprobar versiones** compara la instalada con la publicada en `main` y enseña los cambios del `CHANGELOG.md`. **Actualizar** muestra el progreso paso a paso, y la ventana se puede cerrar sin cortarlo.

La web solo deja una petición en el volumen de datos. La recoge `tools/actualizador/vigilante.sh`, que corre cada minuto desde el `crontab` de tu usuario y ejecuta `docker-update.sh`.

| Acción | Comando |
|---|---|
| Instalar el vigilante | `sh tools/actualizador/instalar.sh` |
| Quitarlo | `sh tools/actualizador/instalar.sh --quitar` |

`docker-up.sh` y `docker-update.sh` lo instalan solos, sin `sudo`. Necesita `cron` en marcha y que `git pull` funcione sin pedir contraseña. El resultado queda en `logs/actualizacion.log`. Si el vigilante no da señales en 5 minutos, la web muestra el comando en lugar del botón.

## Rutas y API

No es una API pública: la usa la propia web, con la sesión del navegador. Las peticiones que cambian algo necesitan el token CSRF, en el campo `csrf_token` o en la cabecera `X-CSRFToken`.

| Ruta | Método | Acceso | Qué hace |
|---|---|---|---|
| `/api/health` | GET | Público | Estado de la base de datos y las subidas. 200 o 503 |
| `/api/ping` | GET | Público | Respuesta vacía para medir la latencia |
| `/api/estado` | GET | Sesión | Tiempo en marcha, disco libre y HTTPS |
| `/api/velocidad/descarga` | GET | Sesión | Datos de prueba, hasta 64 MB por petición |
| `/api/velocidad/subida` | POST | Sesión | Recibe y descarta datos de prueba |
| `/api/version` | GET | Administración | Versión instalada, publicada y novedades |
| `/api/actualizacion` | GET, POST | Administración | Estado de la actualización, o pedirla |
| `/download/<id>` | GET | Según permisos | Descarga |
| `/preview/<id>` | GET | Según permisos | Vista previa |
| `/metadata/<id>` | GET | Según permisos | Metadatos en JSON |
| `/folder/<id>/zip` | GET | Según permisos | Carpeta en ZIP |
| `/zip` | POST | Según permisos | Selección en ZIP |
| `/s/<token>` | GET | Con el enlace | Enlace de archivo |
| `/c/<token>` | GET | Con el enlace | Enlace de carpeta |
| `/ca.crt` | GET | Público | Certificado de la CA |

Respuesta de `/api/health`:

```json
{
  "status": "ok",
  "version": "2.4.0",
  "https": false,
  "checks": {"database": "ok", "uploads": "ok"}
}
```

### Subidas por trozos

| Paso | Petición | Respuesta |
|---|---|---|
| Abrir o recuperar | `POST /api/subidas` con `nombre`, `tamano`, `huella`, `visibilidad`, `compartidos` y `carpeta` en JSON | `id`, `recibido` y `trozo` (tamaño máximo) |
| Enviar un trozo | `PATCH /api/subidas/<id>?desde=<byte>` con los datos en crudo | `recibido` |
| Consultar | `GET /api/subidas/<id>` | `estado` y `recibido` |
| Cerrar | `POST /api/subidas/<id>/terminar` | `estado` y `url`; 202 si aún se está cerrando |

`visibilidad` es `private_me`, `private_select` o `public`. Los errores llegan como `{"error": "…"}`. Repetir un trozo o el cierre es seguro.

### Prueba de velocidad

Hace 20 mediciones de latencia, 10 segundos de descarga y 10 de subida. Los dos primeros segundos de cada fase no cuentan. No escribe en el disco y respeta el límite de subida. Cerrar la ventana la corta.

## Desarrollo y pruebas

```bash
python -m venv .venv
source .venv/bin/activate        # en Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python app.py
```

Pruebas:

```bash
python -m pytest -q
```

Cada prueba usa su propia carpeta de datos temporal. Las de ExifTool y las de Caddy real se omiten si no están disponibles. Para las de Caddy, con uno en marcha y su API accesible:

```bash
CADDY_PRUEBAS_ADMIN=http://127.0.0.1:2019 python -m pytest -q tests/test_tls_caddy_real.py
```

| Trabajo de la CI | Qué comprueba |
|---|---|
| `tests` | pytest con Python 3.12 |
| `scripts` | Sintaxis y `shellcheck` de los scripts, y lectura de la versión |
| `docker` | Compose, imagen, arranque, ausencia de secretos, avisos de licencia, instalación del paquete y actualización desde la última release |
| `caddy` | `Caddyfile` y ciclo completo del HTTPS con la imagen de Caddy del proyecto |

Se ejecuta en cada push a `main`, en los Pull Request y antes de publicar.

Imagen local, sin los scripts:

```bash
docker build -t httpwebserver:dev .
```

## Publicación

Los pasos están en el [README](README.md#publicar-una-versión). Al subir la etiqueta `vX.Y.Z`, [`release.yml`](.github/workflows/release.yml):

1. Pasa toda la CI.
2. Comprueba que la etiqueta coincide con `__version__` y que el `CHANGELOG.md` tiene su sección.
3. Crea el paquete `.tar.gz` con su `SHA256SUMS` y comprueba que la imagen ARM arranca.
4. Sube la imagen para x64 y ARM64 a `ghcr.io/franciscofdez05/httpwebserver`, como `X.Y.Z`.
5. Crea la release en borrador con el paquete y el texto del CHANGELOG.

Al publicar el borrador, [`latest.yml`](.github/workflows/latest.yml) mueve `latest` a esa versión. Si algo falla, no hay release.

- Sube la etiqueta y publica justo después de llevar el cambio a `main`: la web avisa de la versión en cuanto está ahí, pero el paquete no la recibe hasta que la release se publica.
- Si hay que cambiar código después de subir la etiqueta, no la muevas: usa la versión siguiente.

<p align="center">
	<a href="README.md"><img src="https://img.shields.io/badge/Espa%C3%B1ol-238636?style=for-the-badge" alt="Español (idioma actual)" /></a>
	<a href="README.en.md"><img src="https://img.shields.io/badge/English-30363D?style=for-the-badge" alt="Read in English" /></a>
</p>

<p align="center">
	<img src="static/favicon.svg" alt="Logo de httpWebServer" width="140" />
</p>

<h1 align="center">httpWebServer</h1>

<p align="center">
	<a href="https://github.com/FranciscoFdez05/httpWebServer/releases/latest"><img src="https://img.shields.io/badge/versi%C3%B3n-2.4.0-3DDC97" alt="Versión 2.4.0" /></a>
	<a href="https://github.com/FranciscoFdez05/httpWebServer/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/FranciscoFdez05/httpWebServer/ci.yml?branch=main&label=CI&logo=github" alt="Estado de la CI en la rama main" /></a>
	<a href="LICENSE"><img src="https://img.shields.io/badge/licencia-MIT-blue" alt="Licencia MIT" /></a>
</p>

<p align="center">
	<img src="https://img.shields.io/badge/Linux-compatible-E95420" alt="Compatible con Linux" />
	<img src="https://img.shields.io/badge/arquitectura-x64%20%7C%20ARM64-6E7681" alt="Imagen para x64 y ARM64" />
	<img src="https://img.shields.io/badge/Python-3.12-3776AB" alt="Python 3.12" />
	<img src="https://img.shields.io/badge/Docker-Compose-2496ED" alt="Docker Compose" />
	<img src="https://img.shields.io/badge/Caddy-2.11.7-1F88C0" alt="Caddy 2.11.7" />
</p>

Servidor web para compartir archivos en tu red local: subes, decides quién puede ver cada archivo y lo descargas desde cualquier navegador. Está pensado para quien quiere su propio servidor en casa o en una oficina pequeña, y se levanta con un solo comando gracias a Docker.

<p align="center">
	<img src="assets/preview.png" alt="Ventana principal de httpWebServer" width="840" />
</p>

## ✨ Características ✨

**Archivos**

- **Permisos por archivo**: público (sin iniciar sesión), solo para ti o compartido con usuarios concretos. Se cambian cuando quieras.
- **Subidas sin límite** de tamaño ni de tiempo por defecto, de varios archivos a la vez. Si la conexión se corta, continúan por donde iban.
- **Carpetas** para agrupar archivos sin cambiar sus permisos.
- **Edición**: renombrar, editar texto en el navegador o subir una versión nueva conservando enlaces y permisos.
- **Acciones en lote**: mover, borrar, hacer públicos o privados, y descargar en ZIP lo seleccionado o una carpeta entera.
- **Papelera**: lo eliminado se recupera durante 30 días, con sus permisos y su carpeta.
- **Vista previa** de imágenes, PDF, audio, vídeo y texto, solo de tipos seguros.
- **Metadatos**: se ven con ExifTool (EXIF, GPS, XMP…) y se quitan de imágenes y PDF con un clic.

**Compartir**

- **Enlaces QR** temporales para bajar un archivo sin iniciar sesión, con contraseña y máximo de descargas opcionales.
- **Enlaces de carpeta**, para descargarla o para que alguien sin cuenta te envíe archivos.
- **Comando `wget`** listo para copiar en los archivos públicos.

**Seguridad**

- **Usuarios** con contraseña, verificación en dos pasos opcional y bloqueo tras varios intentos fallidos.
- **Cifrado en disco** de los archivos privados con AES-256-GCM y una clave por archivo.
- **HTTPS en la red local**, gestionado desde la web con un Caddy propio y sin reiniciar nada.
- **Registro** de peticiones y de archivos por IP, y bloqueo de direcciones o redes.
- Protección CSRF, CSP sin `unsafe-inline` y nombres de archivo saneados.

**Mantenimiento**

- **Copias de seguridad** completas, a otro disco si quieres, y restaurables con un comando.
- **Actualización con vuelta atrás**, desde la web o con `./docker-update.sh`: si la versión nueva no responde, vuelve sola a la anterior.
- **Prueba de velocidad** entre tu aparato y el servidor.

## 🖥 Requisitos

**Para usarlo con Docker (recomendado)**

| Necesitas | Detalle |
|---|---|
| Servidor Linux | x64 o ARM de 64 bits (Raspberry Pi 4 o 5) |
| Docker con Docker Compose | Tu usuario debe poder usar `docker` sin `sudo` |
| Puertos `7080` y `7443` | HTTP y HTTPS; se pueden cambiar |
| `git` o `curl` | `git` si clonas el repositorio; `curl` para actualizar el paquete de la release |
| `cron` | Opcional: solo para actualizar desde la web |

**Para ejecutarlo sin Docker o desarrollar**

| Necesitas | Detalle |
|---|---|
| Python 3.12 | La versión de la imagen y de la CI |
| Dependencias | `requirements.txt`; para las pruebas, `requirements-dev.txt` |
| ExifTool | Opcional: sin él no aparece el botón **Metadatos** |

Para entrar basta un navegador actual, también desde el móvil.

## 📦 Guía de instalación ⚙

### Con Docker, sin clonar el repositorio

La aplicación se descarga ya construida de `ghcr.io/franciscofdez05/httpwebserver`.

1. Descarga `httpwebserver-docker-X.Y.Z.tar.gz` de la [última release](https://github.com/FranciscoFdez05/httpWebServer/releases/latest).
2. Descomprímelo y arranca:

   ```bash
   tar -xzf httpwebserver-docker-*.tar.gz
   cd httpwebserver-docker
   ./docker-up.sh
   ```

3. Abre la dirección que muestra al terminar, por ejemplo `http://192.168.1.50:7080`, y crea la cuenta de administrador.

### Con Docker, desde el código

```bash
git clone https://github.com/FranciscoFdez05/httpWebServer.git
cd httpWebServer
./docker-up.sh
```

En los dos casos, el script crea `.env` con una `SECRET_KEY` aleatoria, prepara la imagen, resuelve los puertos y levanta la aplicación y su Caddy.

### Con Docker, sin el script

```bash
cp .env.example .env
python3 -c "import secrets; print(secrets.token_hex(32))"   # pega el valor en SECRET_KEY
docker volume create httpWebServer
docker compose up -d --build
```

Así no se aplican los puertos elegidos en la web: se usan los de `.env` o, si no hay, 7080 y 7443.

### Sin Docker

```bash
pip install -r requirements.txt
python app.py
```

La consola muestra la dirección local y la de la red. Los datos se guardan en `data/`, y el HTTPS no está disponible porque lo pone Caddy. El archivo `.env` solo lo lee Docker: aquí los ajustes se pasan como variables de entorno.

### Actualizar

```bash
./docker-update.sh
```

Copia la base de datos, trae la versión nueva, la levanta y espera a que responda. Si no lo hace en 90 segundos, vuelve a la anterior. No uses `sudo` ni edites `config.ini` en el servidor: la configuración va en `.env`.

También se puede desde la web: abre el desplegable de versión de la barra superior y pulsa **Comprobar versiones**. [Cómo funciona la actualización](DOCUMENTACION.md#actualización).

> [!IMPORTANT]
> Si vienes de la 1.x, el servidor vuelve a HTTP y hay que emitir el certificado de nuevo e instalar la CA nueva en los aparatos.

## 📋 Guía de uso 🕹

### Primeros pasos

1. Entra en `http://<ip-del-servidor>:7080` y crea la cuenta de administrador.
2. Pulsa **Subir archivo**, elige la visibilidad y sube.
3. Da de alta a los demás en el engranaje → **Usuarios**. Tendrán que cambiar su contraseña al entrar por primera vez.
4. Si te preocupa quién más hay en tu red, [activa el HTTPS](#activar-el-https-en-la-red-local).

Quien no ha iniciado sesión solo ve los archivos públicos.

### Archivos y carpetas

| Quiero… | Dónde |
|---|---|
| Ver los archivos en lista o en bloques | Botones de vista de la portada |
| Ver juntos los de dentro y fuera de las carpetas | **Ver todos** |
| Crear una carpeta | **Nueva carpeta** |
| Meter archivos en una carpeta | Casillas → **Mover a carpeta**, o **Editar** en su fila |
| Renombrar o eliminar una carpeta | Dentro de ella; al eliminarla, sus archivos vuelven a la portada |
| Cambiar quién ve un archivo | **Permisos** en su fila |
| Renombrar, editar texto o subir una versión nueva | **Editar** en su fila |
| Borrar o cambiar la visibilidad de varios | Casillas → elige la acción → **Aplicar** |
| Descargar varios o una carpeta | Casillas → **Descargar ZIP**, o **ZIP** dentro de la carpeta |
| Descargar desde otro servidor | **Comando wget** en su fila (solo archivos públicos) |
| Verlo sin descargarlo | **Vista previa** |
| Ver o limpiar los metadatos | **Metadatos** y **Quitar metadatos** |
| Recuperar algo eliminado | **Papelera** |

Editar, borrar y cambiar permisos solo puede hacerlo el autor del archivo o la administración.

### Cuenta y administración

Todo está en el engranaje de la barra superior. Un usuario normal solo tiene **Mi cuenta**.

| Quiero… | Sección |
|---|---|
| Cambiar mi contraseña, activar los dos pasos o cerrar mis otras sesiones | **Mi cuenta** |
| Límites de subida, papelera, copias, contraseñas y enlaces QR | **Sistema** |
| Certificado, puertos y diagnóstico | **Conexión y HTTPS** |
| Estado de la clave maestra y **Sincronizar cifrado** | **Cifrado** |
| Hacer una copia y ver las guardadas | **Copias de seguridad** |
| Crear o eliminar usuarios, y resetear contraseñas | **Usuarios** |
| Ver qué pide, sube y descarga cada IP | **Registro** |
| Cortar el paso a una IP o a una red | **Bloqueos** |

<p align="center">
	<img src="assets/ajustes.png" alt="Sección Sistema de los ajustes de httpWebServer" width="840" />
</p>

El pie muestra la latencia, el tiempo en marcha, el disco libre y si la conexión va por HTTP o HTTPS. **Medir velocidad** prueba la red entre tu aparato y el servidor, no tu conexión a internet.

### Enlaces QR

Pulsa **Enlace QR de descarga** en la fila del archivo, elige la caducidad (15 minutos, 1 hora, 24 horas o 7 días) y escanea el código.

<p align="center">
	<img src="assets/enlace-qr.png" alt="Enlace QR de descarga recién creado" width="840" />
</p>

- **Solo se ve una vez**: el servidor guarda una huella, no el enlace. Si lo pierdes, revócalo y crea otro.
- **Deja de valer** al caducar, al revocarlo, al borrar el archivo o al restringir sus permisos.
- **Con un máximo de descargas** no hay vista previa ni se puede reanudar, y una descarga cortada también cuenta.
- **Enlaces de carpeta**: botón **Enlaces** dentro de ella. El de descarga incluye lo privado y lo que añadas después. En el de envío, lo que llega es privado y cuenta para la cuota del dueño.

Quien tenga el enlace puede usarlo hasta que caduque: trátalo como una llave.

### Activar el HTTPS en la red local

En el engranaje → **Conexión y HTTPS**, por orden:

1. **Emitir certificado.** Cubre la dirección por la que has entrado y las IP del servidor. Todavía no activa nada.
2. **Descargar la CA** e instalarla en cada aparato, con las instrucciones de la página o su QR. Compara antes la huella SHA-256 con la del panel: esa descarga viaja sin cifrar.
3. **Comprobar en este aparato**, en cada uno de ellos.
4. **Activar HTTPS** y entrar por `https://<ip>:7443`.

- El HTTP del puerto 7080 sigue funcionando en claro, como acceso de rescate.
- En iPhone hay que activar además el certificado en *Ajustes → General → Información → Ajustes de confianza de certificados*.
- Si cambia la IP del servidor, entra por la nueva y pulsa **Reemitir certificado**: no hay que reinstalar la CA.
- Si algo falla, **Ejecutar diagnóstico** señala qué arreglar.

Más detalles en [HTTPS en la red local](DOCUMENTACION.md#https-en-la-red-local).

### Ajustes

Lo habitual se cambia en el engranaje → **Sistema** y se aplica al momento. Para fijar un valor en el servidor, ponlo en `.env` y ejecuta `./docker-up.sh`. Manda siempre en este orden: **`.env` → ajustes de la web → `config.ini`**. Lo fijado en `.env` sale bloqueado en la web.

| Ajuste | Variable | Por defecto |
|---|---|---|
| Puerto HTTP | `PORT` | `7080` |
| Puerto HTTPS | `HTTPS_PORT` | `7443` |
| Clave de sesión | `SECRET_KEY` | Se genera |
| Clave maestra del cifrado | `MASTER_KEY` | Se genera en `/data/master_key` |
| Límite por subida, en MB | `MAX_UPLOAD_MB` | `0` (sin límite) |
| Sin límite desde la red local | `LAN_SIN_LIMITE` | `true` |
| Cuota por usuario, en MB | `USER_QUOTA_MB` | `0` (sin cuota) |
| Disco reservado, en MB | `MIN_FREE_DISK_MB` | `1024` |
| Días en la papelera | `TRASH_DAYS` | `30` (`0` borra al momento) |
| Horas entre copias | `BACKUP_EVERY_HOURS` | `0` (desactivadas) |
| Copias que se conservan | `BACKUP_KEEP` | `7` |
| Carpeta de las copias | `BACKUP_HOST_DIR` | Volumen de Docker |
| Longitud mínima de contraseña | `MIN_PASSWORD_LENGTH` | `12` |
| Intentos antes de bloquear | `LOGIN_MAX_ATTEMPTS` | `10` |
| Minutos de bloqueo | `LOGIN_WINDOW_MINUTES` | `15` |
| Enlaces QR | `SHARE_LINKS_ENABLED` | `true` |

El resto está en la [configuración completa](DOCUMENTACION.md#configuración).

### Cifrado en disco

Los archivos privados se guardan cifrados y los públicos, en claro. Protege si alguien se lleva el disco sin la clave maestra, pero no de quien controle el servidor en marcha.

> [!WARNING]
> Si pierdes la clave maestra, los archivos privados no se pueden recuperar. Guarda una copia lejos de las copias de seguridad.

Por defecto la clave está junto a los datos. Para que proteja de verdad, [pásala a `.env`](DOCUMENTACION.md#mover-la-clave-maestra-a-env). Los archivos privados anteriores a la 2.1 siguen en claro hasta pulsar **Sincronizar cifrado**.

### Copias de seguridad

En el engranaje → **Copias de seguridad** se hacen a mano, y en **Sistema** se programan. Guárdalas en otro disco, o no protegerán de una avería:

```bash
sudo mkdir -p /mnt/disco2/copias && sudo chown 1000:1000 /mnt/disco2/copias
echo "BACKUP_HOST_DIR=/mnt/disco2/copias" >> .env
./docker-up.sh
```

La copia lleva la base de datos, los archivos y los ajustes, pero **no la clave maestra**: guárdala aparte. Para volver a una copia, sigue los pasos de [Restaurar una copia](DOCUMENTACION.md#restaurar-una-copia).

### Exponerlo a internet

Está pensado para una red local. Para abrirlo fuera:

1. Pon delante un proxy con TLS para todo y no publiques el puerto en claro.
2. Pon `BEHIND_PROXY=true` en `.env`, solo cuando el proxy ya funcione. No lo uses con el Caddy del proyecto: rompería el inicio de sesión por HTTP.
3. Fija `MAX_UPLOAD_MB` y `USER_QUOTA_MB`, y activa los dos pasos al menos en la cuenta de administración.

### Comandos útiles

```bash
docker compose ps                       # estado de la aplicación y de Caddy
docker logs -f httpWebServer            # registro de la aplicación
docker logs -f httpWebServer-caddy      # registro del proxy
curl http://localhost:7080/api/health   # ¿responde?
docker compose down                     # parar sin borrar datos
```

No uses `docker compose down -v`: borra la CA del HTTPS y, si no has fijado `BACKUP_HOST_DIR`, también las copias de seguridad.

### Problemas frecuentes

| Problema | Solución |
|---|---|
| No responde desde otro equipo | Abre los puertos: `sudo ufw allow 7080/tcp && sudo ufw allow 7443/tcp` |
| He bloqueado mi propia IP | `docker exec httpWebServer python accesos.py desbloquear 192.168.1.50` |
| He perdido el móvil y los códigos de recuperación | La administración pulsa **Quitar dos pasos** en **Usuarios**, o en el servidor: `docker exec httpWebServer python doblefactor.py desactivar NOMBRE` |
| El HTTPS falla y no puedo entrar | Entra por el puerto HTTP, o pon `HTTPS_ENABLED=false` en `.env` y ejecuta `./docker-up.sh` |
| El inicio de sesión se repite sin mensaje de error | `BEHIND_PROXY=true` sin un proxy con TLS delante: quítalo |
| No aparece el botón de actualizar | Falta el vigilante: `sh tools/actualizador/instalar.sh` |
| `wget` da un error 403 | El archivo es privado: `wget` no inicia sesión |

### Limitaciones

- La interfaz está solo en español.
- Las carpetas tienen un único nivel.
- Solo hay una cuenta de administración: la que se crea al principio.
- La clave maestra no se puede cambiar por otra.
- El editor solo abre texto en UTF-8 de hasta 1024 KB (`EDIT_MAX_KB`).

### Documentación

- [Documentación completa](DOCUMENTACION.md)
- [Historial de cambios](CHANGELOG.md)

## 🤝 Contribuciones 🤝

Para un fallo o una idea suelta, abre un [issue](https://github.com/FranciscoFdez05/httpWebServer/issues). Para proponer un cambio:

1. Haz un fork y crea una rama: `git checkout -b mejora/nueva-funcion`.
2. Haz el cambio y pasa las pruebas:

   ```bash
   pip install -r requirements-dev.txt
   python -m pytest -q
   ```

3. Haz commit, sube la rama y abre un Pull Request explicando qué cambia y por qué.

La CI repite las pruebas, revisa los scripts con `shellcheck`, construye la imagen y prueba el HTTPS contra un Caddy real.

### Publicar una versión

1. Sube `__version__` en `app.py` y añade su sección `## [X.Y.Z] - AAAA-MM-DD` al `CHANGELOG.md`: será el texto de la release.
2. Haz commit, súbelo a `main` y espera a que la CI esté en verde.
3. Crea la etiqueta y súbela:

   ```bash
   git tag -a vX.Y.Z -m "X.Y.Z"
   git push origin vX.Y.Z
   ```

4. [`release.yml`](.github/workflows/release.yml) deja la release en borrador. Revísala y publícala: `gh release edit vX.Y.Z --draft=false --latest`.

Los detalles están en [Publicación](DOCUMENTACION.md#publicación).

## 📜 Licencia

Publicado bajo la [licencia MIT](LICENSE). Las dependencias, Caddy y ExifTool conservan sus propias licencias.

---

<p align="center">Developed with ❤ by <a href="https://github.com/FranciscoFdez05">Francisco</a></p>

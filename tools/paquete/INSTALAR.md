# httpWebServer: instalación con Docker

Necesitas Docker con Docker Compose y `curl`. La aplicación se descarga ya
construida (PC y servidores x86-64, y ARM de 64 bits como Raspberry Pi 4 o 5).

## Instalar

```bash
./docker-up.sh
```

Crea `.env` con una clave aleatoria, descarga la imagen y arranca. Al terminar
muestra la dirección, por ejemplo `http://192.168.1.50:7080`. Ábrela para crear
la cuenta de administrador.

No uses `sudo`: tu usuario tiene que estar en el grupo `docker`.

## Configurar

Edita `.env` y vuelve a ejecutar `./docker-up.sh`. No cambies `config.ini`: se
sustituye en cada actualización.

## Actualizar

```bash
./docker-update.sh
```

Copia la base de datos, descarga la última versión y comprueba que arranca. Si
no responde, vuelve sola a la anterior. También se puede hacer desde la web, en
el desplegable de versión.

## Volver a una versión anterior

```bash
APP_VERSION=2.3.1 ./docker-up.sh
```

## Guarda copia de

- `.env`
- el volumen `httpWebServer` (archivos, usuarios y claves)
- la carpeta `backups/`

<p align="center">
	<a href="README.md"><img src="https://img.shields.io/badge/Espa%C3%B1ol-30363D?style=for-the-badge" alt="Leer en español" /></a>
	<a href="README.en.md"><img src="https://img.shields.io/badge/English-238636?style=for-the-badge" alt="English (current language)" /></a>
</p>

<p align="center">
	<img src="static/favicon.svg" alt="httpWebServer logo" width="140" />
</p>

<h1 align="center">httpWebServer</h1>

<p align="center">
	<a href="https://github.com/FranciscoFdez05/httpWebServer/releases/latest"><img src="https://img.shields.io/badge/version-2.4.0-3DDC97" alt="Version 2.4.0" /></a>
	<a href="https://github.com/FranciscoFdez05/httpWebServer/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/FranciscoFdez05/httpWebServer/ci.yml?branch=main&label=CI&logo=github" alt="CI status on the main branch" /></a>
	<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license" /></a>
</p>

<p align="center">
	<img src="https://img.shields.io/badge/Linux-compatible-E95420" alt="Linux compatible" />
	<img src="https://img.shields.io/badge/architecture-x64%20%7C%20ARM64-6E7681" alt="Image for x64 and ARM64" />
	<img src="https://img.shields.io/badge/Python-3.12-3776AB" alt="Python 3.12" />
	<img src="https://img.shields.io/badge/Docker-Compose-2496ED" alt="Docker Compose" />
	<img src="https://img.shields.io/badge/Caddy-2.11.7-1F88C0" alt="Caddy 2.11.7" />
</p>

A web server for sharing files on your local network: upload a file, decide who can see it and download it from any browser. It is meant for anyone who wants their own server at home or in a small office, and Docker brings it up with a single command.

<p align="center">
	<img src="assets/preview.png" alt="httpWebServer main window" width="840" />
</p>

## ✨ Features ✨

**Files**

- **Per-file permissions**: public (no sign-in), only you, or shared with specific users. Change them at any time.
- **Unlimited uploads** by default, in both size and time, with several files at once. If the connection drops, they pick up where they left off.
- **Folders** to group files without changing their permissions.
- **Editing**: rename, edit text in the browser or upload a new version while keeping links and permissions.
- **Bulk actions**: move, delete, make public or private, and download a selection or a whole folder as a ZIP.
- **Trash**: deleted files can be recovered for 30 days, with their permissions and folder.
- **Preview** of images, PDF, audio, video and text, limited to safe types.
- **Metadata**: view it with ExifTool (EXIF, GPS, XMP…) and strip it from images and PDFs in one click.

**Sharing**

- **Temporary QR links** to download a file without signing in, with an optional password and download limit.
- **Folder links**, to download a folder or let someone without an account send you files.
- **`wget` command** ready to copy for public files.

**Security**

- **Users** with passwords, optional two-step verification and lockout after repeated failed attempts.
- **Encryption at rest** for private files, using AES-256-GCM and one key per file.
- **HTTPS on the local network**, managed from the web with a dedicated Caddy and no restarts.
- **Logs** of requests and files by IP, plus blocking of addresses or networks.
- CSRF protection, a CSP without `unsafe-inline` and sanitized file names.

**Maintenance**

- **Full backups**, to another disk if you like, restorable with one command.
- **Updates with rollback**, from the web or with `./docker-update.sh`: if the new version does not respond, it goes back to the previous one on its own.
- **Speed test** between your device and the server.

## 🖥 Requirements

**To use it with Docker (recommended)**

| You need | Details |
|---|---|
| Linux server | x64 or 64-bit ARM (Raspberry Pi 4 or 5) |
| Docker with Docker Compose | Your user must be able to run `docker` without `sudo` |
| Ports `7080` and `7443` | HTTP and HTTPS; both can be changed |
| `git` or `curl` | `git` if you clone the repository; `curl` to update the release package |
| `cron` | Optional: only needed to update from the web |

**To run it without Docker or develop**

| You need | Details |
|---|---|
| Python 3.12 | The version used by the image and CI |
| Dependencies | `requirements.txt`; for the tests, `requirements-dev.txt` |
| ExifTool | Optional: without it the **Metadatos** button is not shown |

To access it you only need a current browser, on a phone too.

## 📦 Installation guide ⚙

### With Docker, without cloning the repository

The application is downloaded prebuilt from `ghcr.io/franciscofdez05/httpwebserver`.

1. Download `httpwebserver-docker-X.Y.Z.tar.gz` from the [latest release](https://github.com/FranciscoFdez05/httpWebServer/releases/latest).
2. Extract it and start it:

   ```bash
   tar -xzf httpwebserver-docker-*.tar.gz
   cd httpwebserver-docker
   ./docker-up.sh
   ```

3. Open the address it prints at the end, for example `http://192.168.1.50:7080`, and create the administrator account.

### With Docker, from source

```bash
git clone https://github.com/FranciscoFdez05/httpWebServer.git
cd httpWebServer
./docker-up.sh
```

Either way, the script creates `.env` with a random `SECRET_KEY`, prepares the image, works out the ports and starts the application and its Caddy.

### With Docker, without the script

```bash
cp .env.example .env
python3 -c "import secrets; print(secrets.token_hex(32))"   # paste the value into SECRET_KEY
docker volume create httpWebServer
docker compose up -d --build
```

This ignores any ports chosen on the web: it uses those in `.env` or, failing that, 7080 and 7443.

### Without Docker

```bash
pip install -r requirements.txt
python app.py
```

The console prints the local and network addresses. Data is stored in `data/`, and HTTPS is unavailable because Caddy provides it. Only Docker reads the `.env` file: here, settings are passed as environment variables.

### Updating

```bash
./docker-update.sh
```

It backs up the database, fetches the new version, starts it and waits for it to respond. If it does not within 90 seconds, it goes back to the previous one. Do not use `sudo` or edit `config.ini` on the server: your configuration belongs in `.env`.

You can also do it from the web: open the version menu in the top bar and click **Comprobar versiones**. [How updating works](DOCUMENTATION.en.md#updating).

> [!IMPORTANT]
> If you are coming from 1.x, the server goes back to HTTP and you must issue the certificate again and install the new CA on your devices.

## 📋 User guide 🕹

The interface is in Spanish, so buttons and menus are quoted here exactly as they appear.

### Getting started

1. Go to `http://<server-ip>:7080` and create the administrator account.
2. Click **Subir archivo**, choose the visibility and upload.
3. Add other people in the gear icon → **Usuarios**. They will have to change their password the first time they sign in.
4. If you are concerned about who else is on your network, [turn on HTTPS](#turning-on-https-on-the-local-network).

Anyone who is not signed in only sees public files.

### Files and folders

| I want to… | Where |
|---|---|
| See files as a list or as tiles | View buttons on the home page |
| See files inside and outside folders together | **Ver todos** |
| Create a folder | **Nueva carpeta** |
| Put files in a folder | Checkboxes → **Mover a carpeta**, or **Editar** on its row |
| Rename or delete a folder | Inside it; when deleted, its files return to the home page |
| Change who can see a file | **Permisos** on its row |
| Rename, edit text or upload a new version | **Editar** on its row |
| Delete or change the visibility of several files | Checkboxes → choose the action → **Aplicar** |
| Download several files or a folder | Checkboxes → **Descargar ZIP**, or **ZIP** inside the folder |
| Download from another server | **Comando wget** on its row (public files only) |
| View it without downloading | **Vista previa** |
| View or strip metadata | **Metadatos** and **Quitar metadatos** |
| Recover something deleted | **Papelera** |

Only the file's author or the administrator can edit it, delete it or change its permissions.

### Account and administration

Everything is under the gear icon in the top bar. Regular users only get **Mi cuenta**.

| I want to… | Section |
|---|---|
| Change my password, turn on two-step verification or close my other sessions | **Mi cuenta** |
| Upload limits, trash, backups, passwords and QR links | **Sistema** |
| Certificate, ports and diagnostics | **Conexión y HTTPS** |
| Master key status and **Sincronizar cifrado** | **Cifrado** |
| Make a backup and see the stored ones | **Copias de seguridad** |
| Create or delete users, and reset passwords | **Usuarios** |
| See what each IP requests, uploads and downloads | **Registro** |
| Block an IP or a network | **Bloqueos** |

<p align="center">
	<img src="assets/ajustes.png" alt="Sistema section of the httpWebServer settings" width="840" />
</p>

The footer shows latency, uptime, free disk space and whether the connection uses HTTP or HTTPS. **Medir velocidad** tests the network between your device and the server, not your internet connection.

### QR links

Click **Enlace QR de descarga** on the file's row, choose when it expires (15 minutes, 1 hour, 24 hours or 7 days) and scan the code.

<p align="center">
	<img src="assets/enlace-qr.png" alt="Newly created QR download link" width="840" />
</p>

- **It is shown only once**: the server stores a hash, not the link. If you lose it, revoke it and create another.
- **It stops working** when it expires, is revoked, the file is deleted or its permissions are restricted.
- **With a download limit** there is no preview and downloads cannot be resumed, and an interrupted download still counts.
- **Folder links**: the **Enlaces** button inside the folder. A download link includes private files and anything you add later. With a send link, whatever arrives is private and counts towards the owner's quota.

Anyone who has the link can use it until it expires: treat it like a key.

### Turning on HTTPS on the local network

In the gear icon → **Conexión y HTTPS**, in this order:

1. **Emitir certificado.** It covers the address you came in through and the server's IPs. Nothing is turned on yet.
2. **Descargar la CA** and install it on every device, using the instructions on the page or its QR code. First compare the SHA-256 fingerprint with the one in the panel: that download is not encrypted.
3. **Comprobar en este aparato**, on each of them.
4. **Activar HTTPS** and go to `https://<ip>:7443`.

- Plain HTTP on port 7080 keeps working, as a way back in.
- On iPhone you must also enable the certificate in *Settings → General → About → Certificate Trust Settings*.
- If the server's IP changes, go in through the new one and click **Reemitir certificado**: there is no need to reinstall the CA.
- If something fails, **Ejecutar diagnóstico** points out what to fix.

More details in [HTTPS on the local network](DOCUMENTATION.en.md#https-on-the-local-network).

### Settings

Common settings are changed in the gear icon → **Sistema** and apply immediately. To pin a value on the server, put it in `.env` and run `./docker-up.sh`. The order of precedence is always **`.env` → web settings → `config.ini`**. Anything set in `.env` is locked on the web.

| Setting | Variable | Default |
|---|---|---|
| HTTP port | `PORT` | `7080` |
| HTTPS port | `HTTPS_PORT` | `7443` |
| Session key | `SECRET_KEY` | Generated |
| Encryption master key | `MASTER_KEY` | Generated in `/data/master_key` |
| Limit per upload, in MB | `MAX_UPLOAD_MB` | `0` (no limit) |
| No limit from the local network | `LAN_SIN_LIMITE` | `true` |
| Quota per user, in MB | `USER_QUOTA_MB` | `0` (no quota) |
| Reserved disk space, in MB | `MIN_FREE_DISK_MB` | `1024` |
| Days in the trash | `TRASH_DAYS` | `30` (`0` deletes immediately) |
| Hours between backups | `BACKUP_EVERY_HOURS` | `0` (off) |
| Backups kept | `BACKUP_KEEP` | `7` |
| Backup folder | `BACKUP_HOST_DIR` | Docker volume |
| Minimum password length | `MIN_PASSWORD_LENGTH` | `12` |
| Attempts before lockout | `LOGIN_MAX_ATTEMPTS` | `10` |
| Lockout minutes | `LOGIN_WINDOW_MINUTES` | `15` |
| QR links | `SHARE_LINKS_ENABLED` | `true` |

The rest are in the [full configuration](DOCUMENTATION.en.md#configuration).

### Encryption at rest

Private files are stored encrypted and public ones are not. This protects you if someone takes the disk without the master key, but not from whoever controls the running server.

> [!WARNING]
> If you lose the master key, private files cannot be recovered. Keep a copy well away from your backups.

By default the key sits next to the data. For real protection, [move it to `.env`](DOCUMENTATION.en.md#moving-the-master-key-to-env). Private files from before 2.1 stay unencrypted until you click **Sincronizar cifrado**.

### Backups

Make them by hand in the gear icon → **Copias de seguridad**, and schedule them in **Sistema**. Keep them on another disk, or they will not protect you from a disk failure:

```bash
sudo mkdir -p /mnt/disco2/copias && sudo chown 1000:1000 /mnt/disco2/copias
echo "BACKUP_HOST_DIR=/mnt/disco2/copias" >> .env
./docker-up.sh
```

A backup contains the database, the files and the settings, but **not the master key**: store that separately. To go back to a backup, follow [Restoring a backup](DOCUMENTATION.en.md#restoring-a-backup).

### Exposing it to the internet

It is designed for a local network. To open it up:

1. Put a proxy with TLS for everything in front of it, and do not publish the plain port.
2. Set `BEHIND_PROXY=true` in `.env`, only once the proxy is working. Do not use it with the project's own Caddy: it would break signing in over HTTP.
3. Set `MAX_UPLOAD_MB` and `USER_QUOTA_MB`, and turn on two-step verification at least for the administrator account.

### Useful commands

```bash
docker compose ps                       # status of the application and Caddy
docker logs -f httpWebServer            # application log
docker logs -f httpWebServer-caddy      # proxy log
curl http://localhost:7080/api/health   # is it responding?
docker compose down                     # stop without deleting data
```

Do not use `docker compose down -v`: it deletes the HTTPS CA and, if you have not set `BACKUP_HOST_DIR`, your backups too.

### Common problems

| Problem | Solution |
|---|---|
| It does not respond from another computer | Open the ports: `sudo ufw allow 7080/tcp && sudo ufw allow 7443/tcp` |
| I blocked my own IP | `docker exec httpWebServer python accesos.py desbloquear 192.168.1.50` |
| I lost my phone and the recovery codes | The administrator clicks **Quitar dos pasos** in **Usuarios**, or on the server: `docker exec httpWebServer python doblefactor.py desactivar NAME` |
| HTTPS fails and I cannot get in | Use the HTTP port, or set `HTTPS_ENABLED=false` in `.env` and run `./docker-up.sh` |
| Signing in loops with no error message | `BEHIND_PROXY=true` without a TLS proxy in front: remove it |
| The update button does not appear | The watcher is missing: `sh tools/actualizador/instalar.sh` |
| `wget` returns a 403 error | The file is private: `wget` does not sign in |

### Limitations

- The interface is only available in Spanish.
- Folders have a single level.
- There is only one administrator account: the one created at the start.
- The master key cannot be replaced with another.
- The editor only opens UTF-8 text of up to 1024 KB (`EDIT_MAX_KB`).

### Documentation

- [Full documentation](DOCUMENTATION.en.md)
- [Changelog](CHANGELOG.md)

## 🤝 Contributing 🤝

For a bug or a quick idea, open an [issue](https://github.com/FranciscoFdez05/httpWebServer/issues). To propose a change:

1. Fork the repository and create a branch: `git checkout -b mejora/nueva-funcion`.
2. Make the change and run the tests:

   ```bash
   pip install -r requirements-dev.txt
   python -m pytest -q
   ```

3. Commit, push the branch and open a Pull Request explaining what changes and why.

CI runs the tests again, checks the scripts with `shellcheck`, builds the image and tests HTTPS against a real Caddy.

### Publishing a version

1. Bump `__version__` in `app.py` and add its `## [X.Y.Z] - YYYY-MM-DD` section to `CHANGELOG.md`: it becomes the release text.
2. Commit, push to `main` and wait for CI to pass.
3. Create the tag and push it:

   ```bash
   git tag -a vX.Y.Z -m "X.Y.Z"
   git push origin vX.Y.Z
   ```

4. [`release.yml`](.github/workflows/release.yml) leaves the release as a draft. Review it and publish it: `gh release edit vX.Y.Z --draft=false --latest`.

See [Publishing](DOCUMENTATION.en.md#publishing) for the details.

## 📜 License

Released under the [MIT license](LICENSE). The dependencies, Caddy and ExifTool keep their own licenses.

---

<p align="center">Developed with ❤ by <a href="https://github.com/FranciscoFdez05">Francisco</a></p>

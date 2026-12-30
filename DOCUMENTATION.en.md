# httpWebServer documentation

Technical details for version 2.4.0. To install it and get started, see the [README](README.en.md). [Leer en español](DOCUMENTACION.md).

The interface is in Spanish, so buttons and menus are quoted here exactly as they appear.

- [Architecture](#architecture)
- [Folder structure](#folder-structure)
- [Data on disk](#data-on-disk)
- [Configuration](#configuration)
- [Users and sessions](#users-and-sessions)
- [Files and folders](#files-and-folders)
- [Uploads](#uploads)
- [Temporary links](#temporary-links)
- [Encryption at rest](#encryption-at-rest)
- [Backups](#backups)
- [HTTPS on the local network](#https-on-the-local-network)
- [Exposing it to the internet](#exposing-it-to-the-internet)
- [Logs and blocking](#logs-and-blocking)
- [Web security](#web-security)
- [Updating](#updating)
- [Routes and API](#routes-and-api)
- [Development and testing](#development-and-testing)
- [Publishing](#publishing)

## Architecture

```text
Browser ──HTTP :7080──┐
                      ├─► Caddy ──HTTP──► application (Flask + gunicorn) ──► /data volume
Browser ──HTTPS :7443─┘     ▲                  │
                            └──── admin API ───┘
                                  (Docker network only)

Host: cron ──► vigilante.sh ──► docker-update.sh
```

| Part | What it does |
|---|---|
| `httpWebServer` container | The Flask application on gunicorn: 2 processes with 16 threads each and no per-request timeout. It publishes no ports |
| Maintenance process | Inside the same container: backups, trash and abandoned uploads |
| `httpWebServer-caddy` container | Publishes both ports and terminates TLS. The application reconfigures it on the fly |
| Host watcher | Runs updates requested on the web, from `cron` |

The database is SQLite in WAL mode, so that reads and writes from several processes can coexist. Templates use Jinja2, and the JavaScript and CSS are custom, with no external libraries or build step.

Without Docker, `python app.py` uses waitress with 16 threads, maintenance runs in a thread and the HTTPS panel is informational only.

## Folder structure

| Path | Contents |
|---|---|
| `app.py` | Routes, permissions, database schema and startup. Holds `__version__`, the single source of the version |
| `accesos.py` | Per-IP logs and blocking. Also used from the console |
| `actualizacion.py`, `novedades.py` | Update requests from the web and changes published on GitHub |
| `ajustes.py` | Settings that can be changed on the web |
| `carpetas.py`, `gestion.py`, `papelera.py` | Folders; renaming, editing, replacing and bulk actions; trash |
| `cifrado.py` | Encryption at rest and master key |
| `copias.py`, `mantenimiento.py` | Backups (also from the console) and periodic tasks |
| `doblefactor.py` | Two-step verification. Also used from the console |
| `empaquetado.py` | ZIP generated during the download |
| `enlaces.py`, `qr.py` | Temporary links and QR codes |
| `estado.py`, `healthcheck.py` | Footer bar and speed test; Docker probe |
| `metadatos.py` | Reading with ExifTool |
| `subidas.py` | Chunked uploads |
| `tls.py` | HTTPS: Caddy, certificates, ports and diagnostics |
| `config.ini` | Factory defaults |
| `gunicorn.conf.py` | What Gunicorn does on startup in Docker |
| `templates/`, `static/` | Pages, styles and JavaScript |
| `docker-*.sh`, `Dockerfile`, `docker-compose.yml`, `Caddyfile` | Deployment |
| `tools/actualizador/` | Host watcher |
| `tools/paquete/` | Release `.tar.gz` package |
| `tests/` | pytest tests |

The modules do not depend on Flask: `app.py` checks permissions and turns their errors into messages.

## Data on disk

With Docker, data lives in `/data`. Without Docker, in `data/` or wherever `DATA_DIR` points.

| Path | Contents |
|---|---|
| `/data/app.db` | Database |
| `/data/uploads/` | Files, with a random identifier before the name |
| `/data/ajustes.json` | What is saved in **Sistema** |
| `/data/master_key` | Master key, if not in `.env` |
| `/data/secret_key` | Session key, if not in `.env` |
| `/data/tls/estado.json` | HTTPS state and chosen ports |
| `/data/actualizacion/` | Channel between the web and the watcher |
| `/data/backups/` | Database copies made before each update |
| `/copias/` | Full backups |

| Docker volume | Contents | Does `docker compose down -v` delete it? |
|---|---|---|
| `httpWebServer` | `/data` | No: it is external and created by the scripts |
| `httpWebServer-copias` | `/copias`, if `BACKUP_HOST_DIR` is not set | **Yes** |
| `httpWebServer-caddy-data` | The CA and the certificates | **Yes**, and you have to reinstall the CA on every device |
| `httpWebServer-caddy-config` | Configuration loaded in Caddy | Yes, but it is regenerated |

### Tables

| Table | Contents |
|---|---|
| `users` | Accounts, session version and second-factor secret (encrypted) |
| `files`, `file_shares` | Files and users with individual access |
| `folders` | Folders; the name is unique per owner |
| `share_links`, `folder_links` | Temporary links to files and folders |
| `trash` | Deleted files |
| `upload_sessions` | Chunked uploads |
| `login_attempts`, `totp_attempts`, `totp_recovery` | Failed attempts and recovery codes |
| `request_log`, `file_log`, `blocked_networks` | Logs and blocking |

The schema is extended automatically at startup.

## Configuration

Each setting is looked up in this order, and the first place that has it wins:

1. **`.env`**: the configuration of your installation. It is not versioned, so it survives updates. Start from [`.env.example`](.env.example).
2. **Web settings** (gear icon → **Sistema** and **Conexión y HTTPS**): stored in the data volume.
3. **[`config.ini`](config.ini)**: the factory defaults. Do not edit it on a server: it would conflict with every update.

Anything set in `.env` is locked on the web. Changes to `.env` and to ports are applied with `./docker-up.sh`; those in **Sistema**, immediately. An invalid value is ignored and the factory default is used, except for `MASTER_KEY`: if it is malformed, the application does not start.

### Settings also available on the web

| Variable | Default | Purpose |
|---|---|---|
| `MAX_UPLOAD_MB` | `0` | Limit per upload. `0` = no limit |
| `LAN_SIN_LIMITE` | `true` | Do not apply that limit to private IPs |
| `USER_QUOTA_MB` | `0` | Quota per user. `0` = no quota |
| `MIN_FREE_DISK_MB` | `1024` | Disk space always kept free. If it filled up, SQLite could not write |
| `TRASH_DAYS` | `30` | Days in the trash. `0` = delete immediately |
| `BACKUP_EVERY_HOURS` | `0` | Hours between backups. `0` = off |
| `BACKUP_KEEP` | `7` | Backups kept |
| `MIN_PASSWORD_LENGTH` | `12` | Minimum length of new passwords |
| `LOGIN_MAX_ATTEMPTS` | `10` | Failed attempts per IP before lockout |
| `LOGIN_WINDOW_MINUTES` | `15` | Window in which they are counted and lockout duration |
| `SHARE_LINKS_ENABLED` | `true` | Temporary links. `false` also disables existing ones |
| `PORT` | `7080` | HTTP port |
| `HTTPS_PORT` | `7443` | HTTPS port |

Ports range from 1024 to 65535 and must be different.

### Server-only settings

| Variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | Generated | Signs sessions. Changing it closes them all |
| `MASTER_KEY` | Generated | Encryption master key: 64 hexadecimal characters |
| `BACKUP_HOST_DIR` | Docker volume | Server folder for backups |
| `HTTPS_ENABLED` | Not set | `false` forces HTTP even if HTTPS is on |
| `BEHIND_PROXY` | `false` | There is a separate proxy with TLS for everything |
| `SECURE_COOKIES` | `auto` | `Secure` flag on cookies. `auto` is almost always right |
| `EDIT_MAX_KB` | `1024` | Maximum size for editing text in the browser |
| `DB_TIMEOUT_SECONDS` | `30` | Maximum wait for the database to be free |
| `EXIFTOOL_PATH` | `exiftool` | Path to ExifTool. The image already includes it |
| `ACTUALIZACION_ESPERA_MINUTOS` | `30` | Wait before accepting another update request |
| `ACTUALIZACION_LATIDO_MINUTOS` | `5` | Minutes without a signal before the watcher is considered missing |
| `DATA_DIR` | `data/` | Data folder. `/data` in Docker |
| `BACKUP_DIR` | `copias/` inside the data folder | Backup folder without Docker. `/copias` in Docker |

`docker-compose.yml` and the scripts also set `HOST_LAN_IPS`, `PUERTOS_DE_ENV`, `CADDY_ADMIN_URL`, `CADDY_UPSTREAM_HOST` and `APP_VERSION`. Leave them alone.

## Users and sessions

- The first visit leads to `/setup`, which creates the only administrator account. All others are created in **Usuarios** and are regular accounts.
- A new account, or one whose password was reset, has to change it on sign-in.
- A password is rejected if it is short, very common, the same as the username or has fewer than five different characters.
- The lockout for failed attempts counts per IP and lifts on its own.
- Sessions last 30 days. Changing the password, having it reset or turning on two-step verification closes the sessions on other devices. You can also do it by hand in **Mi cuenta**.
- When a user is deleted, their files go to the trash, visible to the administrator.

### Two-step verification

Each user turns it on in **Mi cuenta** with an authenticator app (6-digit TOTP every 30 seconds). They get ten single-use recovery codes. After the password there are 5 minutes to enter the code, and failed attempts are also limited per account.

If someone loses their phone and codes, the administrator clicks **Quitar dos pasos** in **Usuarios**. If it happens to the administrator, from the server:

```bash
docker exec httpWebServer python doblefactor.py desactivar NAME
```

## Files and folders

| Who | What they can see and do |
|---|---|
| Not signed in | View and download public files |
| User | Also their own and those shared with them. Manages only their own |
| Administrator | View and manage all of them |

- **Folders**: they only group files, with a single level. Anyone who can see a file in a folder also sees the folder's name, but not the rest. Each user uses their own; the administrator can put any file in any folder. To delete one you must type its name, and its files return to the home page. The search on the home page also finds what is inside.
- **Text editor**: UTF-8 only, up to `EDIT_MAX_KB`. Larger files can be replaced.
- **Replacing**: keeps the address, permissions and links.
- **Bulk actions**: up to 1000 files. Those you cannot manage are skipped and counted.
- **ZIP**: generated as it downloads, uncompressed and without using disk space. That is why the browser shows no percentage.
- **Preview**: PDF, plain text, JPEG, PNG, GIF, WebP, BMP, TIFF, ICO and the usual audio and video formats. HTML and SVG are excluded because they could run code.
- **Metadata**: visible to anyone who can download the file, without internal server data. It can be stripped from JPEG, PNG, WebP, BMP, TIFF and PDF; if anything fails, the original is unchanged.
- **Trash**: keeps permissions and folder, but not links. It uses disk space and counts towards the quota until emptied or expired.
- **`wget`**: the address `/download/<id>/<name>` makes it save under its real name. It only works for public files, because `wget` does not sign in.

## Uploads

The browser sends each file in chunks of up to 32 MB. If the connection drops, it retries and continues from the last byte received. If the page is closed, just choose the same file again within 24 hours. Without JavaScript, the classic form is used.

- Data is written only once, straight to its final disk, with no intermediate temporary copy.
- Quota and space are checked before starting and on completion.
- A private file is encrypted once it has fully arrived. Until then, what has been received is unencrypted on disk and expires after 24 hours.

## Temporary links

| | File links | Folder links |
|---|---|---|
| Who creates them | The owner and the administrator | The folder's owner and the administrator |
| Purpose | View and download | Download its contents, or receive files |
| Expiry | 15 minutes, 1 hour, 24 hours or 7 days | Same |
| Optional password | 6 to 200 characters | Same |
| Optional maximum | Up to 10,000 downloads | Up to 10,000 downloads or received files |

- The link is a random 256-bit value. The server stores only its SHA-256, so the QR code cannot be shown again.
- It opens a page with the name, size and expiry: it does not download anything on its own.
- The QR code carries the address you came in through. If that is `localhost`, it uses the local network IP; with HTTPS on, it also offers those names.
- It is revoked when the file is deleted, if it disappears from disk or if access is restricted in **Permisos**. Widening access does not revoke it.
- With a maximum there is no preview and downloads cannot be resumed, and an interrupted one counts. For a folder, only the ZIP is offered.
- A folder download link includes private files and anything added later. It does not include other people's files, unless the administrator creates it.
- A send link does not show what is in the folder. Files received are private, belong to the owner and count towards their quota.
- In the logs it appears as `/s/***` or `/c/***`. With HTTPS on, share the `https://` address.

## Encryption at rest

Every private file is stored encrypted. Making it public decrypts it on disk, and vice versa.

**It protects you** if someone takes the disk, the volume or a copy without the master key. **It does not protect you** from whoever controls the running server: the application needs the key to serve the files, and the administrator can download them all.

### Moving the master key to `.env`

Without `MASTER_KEY`, the key is generated in `/data/master_key`, next to the files. Anyone who takes the whole volume also takes the key. To separate them:

```bash
docker compose exec httpwebserver cat /data/master_key   # copy the value into MASTER_KEY in .env
./docker-up.sh
docker compose logs httpwebserver | grep huella          # must match the previous one
docker compose exec httpwebserver rm /data/master_key
```

Only delete the file once you have checked the fingerprint (*huella*). **Cifrado** shows where the key comes from, its fingerprint and whether a copy remains next to the files.

> [!WARNING]
> The key cannot be replaced with another. If it is lost, private files cannot be recovered. With a different key they fail to download, but they are not modified.

### Synchronizing encryption

Private files from before 2.1 stay unencrypted until the administrator clicks **Sincronizar cifrado** in **Cifrado**. It leaves each file as its visibility requires and repairs anything a crash left half done. It is safe to repeat.

### Format

Each file has its own random key, wrapped with the master key and stored in its header.

| Part | Bytes | Contents |
|---|---|---|
| Signature | 4 | `HWSE` |
| Version | 1 | `1` |
| Block size | 4 | 1 MiB, big-endian |
| Nonce prefix | 7 | Random |
| Wrapping nonce | 12 | Random |
| Wrapped key | 48 | File key encrypted with the master key |
| Blocks | Variable | AES-256-GCM, with a 16-byte tag each |

Each block is authenticated separately: any modification or truncation is detected, and skipping ahead in a video only decrypts the blocks needed. The quota counts the unencrypted size.

Viewing or stripping metadata uses a temporary unencrypted copy inside `/data/uploads`, deleted when finished or, if the process dies, on a later startup.

## Backups

Request them in **Copias de seguridad** or schedule them in **Sistema**. The maintenance process makes them, and each one is a folder that can be restored on its own:

```text
copia-20261230-030000/
  manifiesto.json   contents and SHA-256 of each file
  app.db
  ajustes.json
  uploads/
```

Anything unchanged between two backups is linked and only takes up space once, if the disk supports hard links (ext4 and NTFS, but not exFAT). If an automatic backup fails, it is retried after an hour.

| Not in the backup | What to do |
|---|---|
| Master key | Store it separately: without it, private files cannot be recovered |
| `SECRET_KEY` | Nothing: it only means signing in again |
| HTTPS CA | `./docker-update.sh` copies it to `backups/caddy-pki` |

To keep them on another disk, set `BACKUP_HOST_DIR` to a folder owned by user 1000 (see the [README](README.en.md#backups)).

### Restoring a backup

```bash
docker compose exec httpwebserver python copias.py listar
docker compose exec httpwebserver python copias.py verificar copia-20261230-030000
docker compose stop httpwebserver
docker compose run --rm httpwebserver python copias.py restaurar copia-20261230-030000
docker compose start httpwebserver
```

Before changing anything, it checks the whole backup and that the master key is the same. With `--sin-clave` it restores even if it is not, but private files cannot be opened. The previous data is kept in `/data/antes-de-restaurar-…`: delete it once everything works.

## HTTPS on the local network

Let's Encrypt does not issue certificates for addresses like `192.168.1.50`. The solution is a private certificate authority (CA), provided by Caddy. Everything is managed in **Conexión y HTTPS**, with no restarts:

1. **Emitir certificado.** It covers the address you are using, the server's IPs and any it already had. To cover a name such as `nas.lan`, go in through it and issue from there. The HTTPS port only serves a test page.
2. **Descargar la CA** and install it on every device. The page has the steps for Windows, Android, iPhone, macOS and Linux, and a QR code that opens `http://<ip>:7080/ca.crt`. That download is not encrypted: if the SHA-256 fingerprint does not match the one in the panel, do not install it.
3. **Comprobar en este aparato.** If the connection completes without a warning, the device trusts the certificate.
4. **Activar HTTPS.** A second QR code leads to the encrypted address.

Details:

- **iPhone**: after installing the profile, enable "Caddy Local Authority" in *Settings → General → About → Certificate Trust Settings*.
- **IP change**: go in through the new one and click **Reemitir certificado**. The CA stays the same.
- **Renewal**: Caddy renews the certificate on its own.
- **Turning it off** does not delete the CA, so turning it back on does not mean reinstalling it.
- **Sessions**: HTTP and HTTPS sessions are independent, with different cookies, so you can use both ports.
- **HSTS**: not sent, because it would block the way back in over HTTP.
- **Ports**: while HTTPS is on, its port cannot be changed.
- **Sign-in**: it warns you if the password will travel unencrypted and links to the encrypted address if there is one.
- **CA key**: it lives in Caddy's volume, which the application does not mount. `backups/caddy-pki` contains a copy: protect it like a password.
- **Emergency exit**: `HTTPS_ENABLED=false` in `.env`.

**Ejecutar diagnóstico** checks that Caddy responds, that there is a certificate and a CA, that each name validates over a real connection, that the port leads to the application, that the certificate covers your address and whether any ports are not yet published.

### If you are coming from 1.x

The previous HTTPS is gone and the server goes back to HTTP on the same port. Issue the certificate again and install the new CA on your devices. The old one cannot be reused: it was created without allowing an intermediate CA, which Caddy needs. The old files in `/data/tls` are not deleted.

## Exposing it to the internet

Without TLS, the password and the session travel unencrypted. You need both of these:

1. **A reverse proxy with TLS for everything** (another Caddy with a domain, nginx or Traefik), without publishing the plain port.
2. **`BEHIND_PROXY=true`**. It marks cookies as `Secure`, sends HSTS and reads the client's real IP.

With that option and no TLS, the browser does not return the cookie and signing in loops without showing an error. It is not meant for the project's own Caddy either.

It is a good idea to set `MAX_UPLOAD_MB` and `USER_QUOTA_MB`, and to turn on two-step verification. The upload limit does not apply to private IPs while `LAN_SIN_LIMITE` is `true`, so a badly configured proxy would make everyone look like they are on the local network.

## Logs and blocking

| Log | What it stores | Limit |
|---|---|---|
| Requests | Date, IP, user, path, status code and time | 7 days or 50,000 |
| Files | Who uploads, replaces or downloads, including by link | 90 days or 50,000 |

- Static files and the web's own automatic requests are not logged.
- The file name is kept even after it is deleted. Downloads are logged when started, not when finished, and previews are not logged.

**Bloqueos** answers with a 403 to an IP (`192.168.1.50`) or a network (`192.168.1.0/24`). It will not let you block your own address or `localhost`, and `/api/health` always responds. A device that changes its IP gets around it: it does not replace a firewall.

If you lock yourself out:

```bash
docker exec httpWebServer python accesos.py listar
docker exec httpWebServer python accesos.py desbloquear 192.168.1.50
```

## Web security

- Every form carries a CSRF token that lasts as long as the session.
- The CSP only allows the site's own scripts, without `unsafe-inline`. Served files cannot load anything.
- Each file's type is decided on the server from its name, never from what the browser says.
- Passwords are stored hashed.
- The application runs as an unprivileged user, and Caddy's API never leaves the Docker network.

## Updating

`./docker-update.sh` does the following:

1. Stops if the repository has local changes, including `config.ini`.
2. Tags the running image, so it can go back to it.
3. Copies the database to the volume and to `backups/`, and Caddy's CA to `backups/caddy-pki`.
4. Runs `git pull` and builds the image. In a release package, it downloads the latest release and its image, and saves your `config.ini` to `backups/`.
5. Starts the new version and waits up to 90 seconds for `/api/health` to respond through Caddy.
6. If it does not respond, shows the log and goes back to the previous image.

`./docker-update.sh --sin-pull` rebuilds without fetching changes.

Rolling back does not undo database changes. That is what the copy from step 3 is for; its path is printed:

```bash
docker compose stop
docker compose cp backups/COPY.db httpwebserver:/data/app.db
docker compose start
```

In a release package you can choose a version with `APP_VERSION=2.3.1 ./docker-up.sh`.

### From the web

The version menu shows a dot when there is a newer one. **Comprobar versiones** compares the installed version with the one published on `main` and shows the changes from `CHANGELOG.md`. **Actualizar** shows the progress step by step, and you can close the window without interrupting it.

The web only leaves a request in the data volume. It is picked up by `tools/actualizador/vigilante.sh`, which runs every minute from your user's `crontab` and executes `docker-update.sh`.

| Action | Command |
|---|---|
| Install the watcher | `sh tools/actualizador/instalar.sh` |
| Remove it | `sh tools/actualizador/instalar.sh --quitar` |

`docker-up.sh` and `docker-update.sh` install it on their own, without `sudo`. It needs `cron` running and a `git pull` that works without asking for a password. The result is stored in `logs/actualizacion.log`. If the watcher gives no signal for 5 minutes, the web shows the command instead of the button.

## Routes and API

This is not a public API: the web itself uses it, with the browser session. Requests that change something need the CSRF token, in the `csrf_token` field or the `X-CSRFToken` header.

| Route | Method | Access | What it does |
|---|---|---|---|
| `/api/health` | GET | Public | Database and upload status. 200 or 503 |
| `/api/ping` | GET | Public | Empty response to measure latency |
| `/api/estado` | GET | Session | Uptime, free disk space and HTTPS |
| `/api/velocidad/descarga` | GET | Session | Test data, up to 64 MB per request |
| `/api/velocidad/subida` | POST | Session | Receives and discards test data |
| `/api/version` | GET | Administrator | Installed and published version, and what's new |
| `/api/actualizacion` | GET, POST | Administrator | Update status, or request one |
| `/download/<id>` | GET | By permissions | Download |
| `/preview/<id>` | GET | By permissions | Preview |
| `/metadata/<id>` | GET | By permissions | Metadata as JSON |
| `/folder/<id>/zip` | GET | By permissions | Folder as a ZIP |
| `/zip` | POST | By permissions | Selection as a ZIP |
| `/s/<token>` | GET | With the link | File link |
| `/c/<token>` | GET | With the link | Folder link |
| `/ca.crt` | GET | Public | CA certificate |

Response from `/api/health`:

```json
{
  "status": "ok",
  "version": "2.4.0",
  "https": false,
  "checks": {"database": "ok", "uploads": "ok"}
}
```

### Chunked uploads

| Step | Request | Response |
|---|---|---|
| Open or resume | `POST /api/subidas` with `nombre`, `tamano`, `huella`, `visibilidad`, `compartidos` and `carpeta` as JSON | `id`, `recibido` and `trozo` (maximum size) |
| Send a chunk | `PATCH /api/subidas/<id>?desde=<byte>` with the raw data | `recibido` |
| Check | `GET /api/subidas/<id>` | `estado` and `recibido` |
| Finish | `POST /api/subidas/<id>/terminar` | `estado` and `url`; 202 if it is still finishing |

`visibilidad` is `private_me`, `private_select` or `public`. Errors arrive as `{"error": "…"}`. Repeating a chunk or the final step is safe.

### Speed test

It takes 20 latency measurements, then 10 seconds of download and 10 of upload. The first two seconds of each phase do not count. It writes nothing to disk and respects the upload limit. Closing the window stops it.

## Development and testing

```bash
python -m venv .venv
source .venv/bin/activate        # on Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python app.py
```

Tests:

```bash
python -m pytest -q
```

Each test uses its own temporary data folder. Those that need ExifTool or a real Caddy are skipped if unavailable. For the Caddy ones, with an instance running and its API reachable:

```bash
CADDY_PRUEBAS_ADMIN=http://127.0.0.1:2019 python -m pytest -q tests/test_tls_caddy_real.py
```

| CI job | What it checks |
|---|---|
| `tests` | pytest with Python 3.12 |
| `scripts` | Script syntax and `shellcheck`, and reading the version |
| `docker` | Compose, image, startup, absence of secrets, license notices, installing the package and updating from the latest release |
| `caddy` | `Caddyfile` and the full HTTPS cycle with the project's Caddy image |

It runs on every push to `main`, on Pull Requests and before publishing.

Local image, without the scripts:

```bash
docker build -t httpwebserver:dev .
```

## Publishing

The steps are in the [README](README.en.md#publishing-a-version). When the `vX.Y.Z` tag is pushed, [`release.yml`](.github/workflows/release.yml):

1. Runs the whole CI.
2. Checks that the tag matches `__version__` and that `CHANGELOG.md` has its section.
3. Creates the `.tar.gz` package with its `SHA256SUMS` and checks that the ARM image starts.
4. Pushes the image for x64 and ARM64 to `ghcr.io/franciscofdez05/httpwebserver`, as `X.Y.Z`.
5. Creates the release as a draft with the package and the CHANGELOG text.

When the draft is published, [`latest.yml`](.github/workflows/latest.yml) moves `latest` to that version. If anything fails, there is no release.

- Push the tag and publish right after the change reaches `main`: the web announces the version as soon as it is there, but the package does not get it until the release is published.
- If code has to change after the tag is pushed, do not move the tag: use the next version.

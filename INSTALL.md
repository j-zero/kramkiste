# Installing Kramkiste

Kramkiste is one container: a Python web app with an SQLite database. Everything it keeps (database,
photos, attached files, daily backups, log) lies in one folder, `data/`. There is no published image;
you build it from this repository, which takes a minute.

Contents:
1. [Requirements](#1-requirements)
2. [Quick start with Podman Compose](#2-quick-start-with-podman-compose)
3. [Settings](#3-settings)
4. [As a systemd service (rootless Podman, Quadlet)](#4-as-a-systemd-service-rootless-podman-quadlet)
5. [HTTPS with a reverse proxy](#5-https-with-a-reverse-proxy)
6. [First steps](#6-first-steps)
7. [Updating](#7-updating)
8. [Backup and restore](#8-backup-and-restore)
9. [Android app](#9-android-app)
10. [Other programs: API and access keys](#10-other-programs-api-and-access-keys)
11. [Without a container](#11-without-a-container)
12. [Troubleshooting](#12-troubleshooting)

## 1. Requirements

- **Podman** with `podman compose` (Podman 4.7+; it runs `podman-compose` or `docker-compose`
  underneath) or plain `podman-compose`. Docker with Docker Compose works the same way; replace
  `podman` with `docker` below. For the systemd service (step 4): Podman 4.4+.
- **git**, to get the source.
- About 300 MB of disk for the image, plus your photos.
- For the camera on a phone (scanning and photos in the browser): **HTTPS**, see step 5. The Android
  app also works over plain `http://` in your home network.
- Optional, for the AI features (recognise photos, structure descriptions, answer questions): an
  Anthropic API key (Claude), a Google Gemini key (free tier) or your own OpenAI-compatible server
  (LocalAI, Ollama, OpenClaw). Everything else works without it.

## 2. Quick start with Podman Compose

```sh
git clone https://github.com/j-zero/kramkiste.git
cd kramkiste
cp .env.example .env          # edit it: BASE_URL, and BIND=0.0.0.0 for a first test in the LAN
podman compose up -d --build
```

Open `http://<server>:8000`. The first account you create becomes the administrator.

Check that it runs:

```sh
podman compose ps                     # STATUS should turn "healthy" after about 30 seconds
curl http://127.0.0.1:8000/health     # {"status":"ok"}
podman compose logs -f                # the log; also in data/kramkiste.log
```

## 3. Settings

All settings go into `.env` next to `compose.yaml`. `.env.example` is the template.

| Variable | Default | Meaning |
|---|---|---|
| `BASE_URL` | empty | The address people open, e.g. `https://kramkiste.example.org`. Used for the links the API returns. Empty: the address of each request. |
| `BIND` | `127.0.0.1` | Interface the port is published on. `127.0.0.1`: only a reverse proxy on this host. `0.0.0.0`: the whole network. |
| `PORT` | `8000` | Port on the host. |
| `ANTHROPIC_API_KEY` | empty | AI with Claude. |
| `GEMINI_API_KEY` | empty | AI with Google Gemini (key from Google AI Studio; has a free tier). |
| `AI_BASE_URL` | empty | AI with an OpenAI-compatible server, e.g. `http://localai:8080/v1` (LocalAI), `http://ollama:11434/v1` (Ollama), the OpenClaw gateway `…/v1`. |
| `AI_API_KEY` | empty | Key for `AI_BASE_URL`, if the server wants one (OpenClaw: the gateway token). |
| `AI_MODEL` | by provider | Claude: `claude-opus-5-5`, Gemini: `gemini-3.6-flash`; required with `AI_BASE_URL`. |
| `TZ` | `Europe/Berlin` | Time zone, for draft names and the history. |
| `APP_NAME` | `Kramkiste` | Name in the title bar. |
| `CF_ACCESS_TEAM`, `CF_ACCESS_AUD` | empty | Sign-in by Cloudflare Access, see [docs/SIGN-IN-BY-PROXY.md](docs/SIGN-IN-BY-PROXY.md). |
| `AUTH_HEADER`, `AUTH_PROXY_SECRET` | empty | Sign-in by another proxy (Authelia, authentik, oauth2-proxy …), same guide. |
| `AUTH_CREATE_USERS`, `AUTH_LOGOUT_URL` | empty | Create unknown proxy users; where *Sign out* leads. |
| `APP_VERSION` | empty | Shown in the footer, e.g. `APP_VERSION=$(git rev-parse --short HEAD) podman compose up -d --build`. |

After changing `.env`: `podman compose up -d` (it recreates the container; the data stays).

Within the app, the admin sets the instance ID, the code length and the users under *Settings*.

## 4. As a systemd service (rootless Podman, Quadlet)

Instead of Compose, systemd can run the container. It then starts on boot and restarts after a crash.
This needs Podman 4.4+ (Quadlet).

```sh
# build the image from the source
git clone https://github.com/j-zero/kramkiste.git ~/kramkiste/src
cd ~/kramkiste/src
podman build --build-arg APP_VERSION=$(git rev-parse --short HEAD) -t localhost/kramkiste:latest .

# data folder and settings
mkdir -p ~/kramkiste/data
touch ~/kramkiste/kramkiste.env && chmod 600 ~/kramkiste/kramkiste.env
echo 'GEMINI_API_KEY=…' >> ~/kramkiste/kramkiste.env      # optional AI, see step 3

# the service
mkdir -p ~/.config/containers/systemd
cp contrib/podman/kramkiste.container ~/.config/containers/systemd/
$EDITOR ~/.config/containers/systemd/kramkiste.container           # BASE_URL, port, paths
systemctl --user daemon-reload
systemctl --user start kramkiste
loginctl enable-linger "$USER"          # keep it running without anyone logged in
```

Status and log: `systemctl --user status kramkiste`, `journalctl --user -u kramkiste -f`.

## 5. HTTPS with a reverse proxy

Browsers give the camera to web pages only over HTTPS. Put Kramkiste behind the web server you already
have and keep the container on `127.0.0.1`. The proxy must pass the usual forwarded headers. Photos can
be large, so allow 20 MB requests. AI answers can take a while, so allow 120 s.

**Caddy** (gets the certificate by itself):

```
kramkiste.example.org {
    reverse_proxy 127.0.0.1:8000
    request_body {
        max_size 20MB
    }
}
```

**nginx:**

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 20m;
    proxy_read_timeout 120s;
}
```

**Apache** (`mod_proxy`, `mod_proxy_http`, `mod_headers`):

```apache
ProxyPreserveHost On
RequestHeader set X-Forwarded-Proto "https"
ProxyPass / http://127.0.0.1:8000/
ProxyPassReverse / http://127.0.0.1:8000/
LimitRequestBody 20971520
ProxyTimeout 120
```

Then set `BASE_URL=https://kramkiste.example.org` and recreate the container.

If the proxy also signs people in (Cloudflare Access, Authelia, authentik, oauth2-proxy), Kramkiste
can take the user from it: [docs/SIGN-IN-BY-PROXY.md](docs/SIGN-IN-BY-PROXY.md).

## 6. First steps

1. **Create the admin account** on the first visit.
2. **Settings:**
   - Check the instance ID **before printing labels**: it is in every QR code
     (`kramkiste://INSTANCE/CODE`).
   - Add users and switch on the AI if you have a key.
3. **Collections** (*Settings › Collections*): areas such as *Electronics* and *Food*. Each has its own
   boxes, things, tags, templates and shopping list; rooms and shelves are shared.
4. **Places:** *Inventory › By place* builds the tree of rooms and shelves.
5. **Labels:** print a sheet of blank labels (*Settings › Labels*), stick them on boxes and scan one to
   create the box.

## 7. Updating

The database is converted automatically on the first start of a new version. Make a backup first
(step 8).

With Compose:

```sh
cd kramkiste
git pull
APP_VERSION=$(git rev-parse --short HEAD) podman compose up -d --build
```

With Quadlet:

```sh
cd ~/kramkiste/src && git pull
podman build --build-arg APP_VERSION=$(git rev-parse --short HEAD) -t localhost/kramkiste:latest .
systemctl --user restart kramkiste
```

The footer shows the running version (release and commit). What changed is in
[CHANGELOG.md](CHANGELOG.md).

## 8. Backup and restore

- **Automatically:** Kramkiste writes a consistent copy of the database to `data/backups/` once a
  day and keeps the last 14.
- **Full backup:** *Settings › Data › Download a full backup* (admin) gives one zip file with the
  database, photos and files.
- **From outside:** stop the container and copy the whole `data/` folder:

  ```sh
  podman compose stop          # or: systemctl --user stop kramkiste
  cp -a data data-backup-$(date +%F)
  podman compose start
  ```

- **Restore:** stop the container, put the saved `data/` folder back (or unpack the zip into an empty
  `data/`), start it again.

## 9. Android app

`android/` contains a small app (Android 10+). It wraps the web app and adds:
- the native code scanner, which also works over plain `http://`,
- `kramkiste://` links from any camera app,
- a list of several instances.

Build it with the Android SDK:

```sh
cd android && echo "sdk.dir=$HOME/Android/Sdk" > local.properties
gradle assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

On first start enter the address of your server; the app reads the instance ID itself.

## 10. Other programs: API and access keys

Home Assistant, scripts and other programs use the JSON API under `/api/v1`. Each user makes access
keys under *Settings › Access keys*. A key is shown once and can be bound to a collection.

```sh
curl -H "Authorization: Bearer kk_…" "https://kramkiste.example.org/api/v1/search?q=pot%2010k"
```

The endpoints are listed in the [README](README.md#api) and on the access keys page.

## 11. Without a container

Python 3.13 (as in the container):

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
DATA_DIR=./data uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## 12. Troubleshooting

| Problem | Cause and fix |
|---|---|
| The camera does not start in the browser | The page is not served over HTTPS. Use a reverse proxy (step 5) or the Android app. |
| `Permission denied` on `data/` | SELinux or user mapping. Keep the `:Z` on the volume. With rootless Podman the folder must belong to your user. |
| Old labels open nothing after a new installation | The new instance has another ID. Take the old ID over under *Settings* (admin: "IDs taken over"). |
| The footer shows an old version after an update | The image was not rebuilt. Use `--build` (Compose) or `podman build` again. |
| AI features are missing | No AI key reaches the container. Check with `podman exec kramkiste env \| grep -E "ANTHROPIC\|GEMINI\|AI_"`; *Settings* shows which provider is used. |
| A local model answers nonsense or "no usable answer" | Small models struggle with the JSON answers; try a larger one. For photos it must be a vision model. Raise `AI_TIMEOUT` if it times out. |
| `podman compose` is not found | Install `podman-compose`, or Docker Compose as the provider. |

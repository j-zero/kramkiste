"""Kramkiste web application: routes, sessions and page rendering."""
from __future__ import annotations

import csv
import hashlib
import io
import logging
import logging.handlers
import tempfile
import threading
import zipfile
import hmac
import json
import os
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from . import ai, db, drawing, drawing_examples, i18n, labels, outline, template_library, units, version

HERE = Path(__file__).parent
APP_NAME = os.environ.get("APP_NAME", "Kramkiste")
SESSION_DAYS = 60
MAX_PHOTO = 15 * 1024 * 1024
PHOTO_NAME = re.compile(r"^[0-9a-f]{32}\.(jpg|png|webp)$")
from urllib.parse import urlencode

KIND_LABEL = {"place": "Place", "container": "Container", "compartment": "Compartment", "thing": "Thing"}
LOG_LABEL = {"created": "created", "edited": "changed", "quantity": "quantity", "moved": "moved", "deleted": "deleted",
             "restored": "restored", "shopping": "put on the shopping list"}
def _svg(body: str) -> Markup:
    return Markup('<svg class="ico kico" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" '
                  'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + body + "</svg>")


HEX = '<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/>'
KIND_ICON = {
    "place": _svg('<path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>'),
    "container": _svg(HEX + '<polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/>'),
    "compartment": _svg('<rect x="3" y="3" width="18" height="18" rx="2"/><line x1="12" y1="3" x2="12" y2="21"/><line x1="3" y1="12" x2="21" y2="12"/>'),
    "thing": _svg(HEX + '<circle cx="12" cy="12" r="3"/>'),      # a nut
}


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    _remove_stale_photos()
    if not LOG.handlers:        # errors and every change are written to data/kramkiste.log
        handler = logging.handlers.RotatingFileHandler(db.DATA_DIR / "kramkiste.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOG.addHandler(handler)
        LOG.setLevel(logging.INFO)
    LOG.info("started, version %s", version.VERSION)
    threading.Thread(target=_backup_loop, daemon=True).start()
    yield


LOG = logging.getLogger("kramkiste")


def _backup_loop() -> None:
    while True:
        try:
            made = db.backup_database()
            if made:
                LOG.info("backup written: %s", made.name)
        except Exception:                       # a failed backup must never stop the app
            LOG.exception("backup failed")
        time.sleep(6 * 3600)


app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Changes and failures go to the log file, so a problem on the server can be traced afterwards."""
    try:
        response = await call_next(request)
    except Exception:
        LOG.exception("%s %s failed", request.method, request.url.path)
        return Response("Internal error. It was written to the log (data/kramkiste.log).", status_code=500, media_type="text/plain")
    if request.method != "GET" or response.status_code >= 400:
        LOG.info("%s %s -> %s %s", request.method, request.url.path, response.status_code, response.headers.get("location", ""))
    return response

templates = Jinja2Templates(directory=HERE / "templates")


def _url_short(value: str) -> str:
    """A web address as short link text: host and the end of the path."""
    from urllib.parse import urlsplit
    parts = urlsplit(value)
    tail = parts.path.rstrip("/").rsplit("/", 1)[-1]
    return (parts.netloc.removeprefix("www.") + ("/…/" + tail if tail and "/" in parts.path.strip("/") else "/" + tail if tail else ""))[:48]


templates.env.filters["urlshort"] = _url_short


def _approx(value: str) -> str:
    """Next to a value in a converted unit its main unit: "1/4 Zoll" -> "≈ 6.35 mm"."""
    amount = units.parse(value or "")
    return units.approx(amount.value, amount.unit) if amount and amount.converted else ""


templates.env.filters["approx"] = _approx
templates.env.filters["filesize"] = lambda n: (f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB").replace(".", ",")
templates.env.tests["match_url"] = lambda v: bool(db.URL.match(str(v or "").strip()))

# Colour themes, chosen per user (Settings): name shown, background for the browser bar. The colours are in app.css.
THEMES = {"gruvbox": ("Gruvbox Dark", "#282828"), "monokai": ("Monokai", "#272822"), "dracula": ("Dracula", "#282a36"),
          "catppuccin": ("Catppuccin Mocha", "#1e1e2e"), "nord": ("Nord", "#2e3440")}
templates.env.filters["num"] = lambda x: f"{float(x):.10g}" if x not in (None, "") else ""     # exact enough to save again
templates.env.tests["url"] = lambda value: bool(db.URL.match(str(value or "")))


# ------------------------------------------------------------- request context

class Redirect(Exception):
    def __init__(self, url: str):
        self.url = url


@app.exception_handler(Redirect)
async def _redirect_handler(_: Request, exc: Redirect):
    return RedirectResponse(exc.url, status_code=303)


class Ctx:
    """Per-request state: database connection, signed-in user and translator."""

    def __init__(self, request: Request, con, user):
        self.request, self.con, self.user = request, con, user
        locale = user["locale"] if user else _browser_locale(request)
        self.locale = locale
        self.t = i18n.translator(locale)

    def seed_templates(self) -> None:
        """Two example value templates, once, in the user's language."""
        if not self.user or db.setting(self.con, "templates_seeded"):
            return
        db.set_setting(self.con, "templates_seeded", "1")
        if db.templates(self.con):
            return
        t = self.t
        for name, pattern, lines in (
            (t("Potentiometer"), "{p} {r} {c} {d} {m}".format(p=t("Potentiometer"), r="{" + t("Resistance") + "}", c="{" + t("Curve") + "}",
                                                             d="{" + t("Diameter") + "}", m="{" + t("Mounting") + "}"),
             [t("Resistance") + " [Ω]: 1k | 5k | 10k | 50k | 100k | 500k | 1M | …", t("Curve") + ": A (log) | B (lin) | C (rev log) | W",
              t("Diameter") + " [mm]: 9 | 16 | 24", t("Shaft") + ": " + t("straight") + " | " + t("knurled"),
              t("Mounting") + ": " + t("PCB (straight)") + " | " + t("PCB (angled)") + " | " + t("Solder lug"),
              t("Channels") + ": Mono | Stereo | Multi"]),
            (t("Resistor"), "{p} {v} {m} {w}".format(p=t("Resistor"), v="{" + t("Value") + "}", m="{" + t("Material") + "}", w="{" + t("Power") + "}"),
             [t("Value") + " [Ω]: 100 | 1k | 10k | 100k | 1M | …", t("Material") + ": " + t("Carbon") + " | " + t("Metal film") + " | " + t("Wire wound"),
              t("Power") + " [W]: 1/8 | 1/4 | 1/2 | 1", t("Tolerance") + " [%]: 1 | 5"]),
        ):
            self.con.execute("INSERT INTO vtemplate(name,fields,pattern) VALUES(?,?,?)", (name, "\n".join(lines), pattern))

    def series(self) -> dict | None:
        """Series mode: every new photo lands as a draft in this place until it is stopped."""
        value = self.request.cookies.get("series", "")
        it = db.item(self.con, int(value)) if value.isdigit() else None
        if not it or it["kind"] == "thing":
            return None
        return {"id": it["id"], "name": it["name"], "path": db.path_text(self.con, it["id"], True)}

    def unit_label(self, name: str, labels: dict[str, str] | None = None) -> str:
        """The spoken name of a unit, prefixes included: kΩ -> Kiloohm."""
        labels = labels if labels is not None else self.unit_labels()
        if name in labels:
            return labels[name]
        if len(name) > 1 and name[0] in units.PREFIX_NAMES and name[1:] in units.UNITS and name[1:] in labels:
            return self.t(units.PREFIX_NAMES[name[0]]).capitalize() + labels[name[1:]].lower()
        return ""

    def unit_labels(self) -> dict[str, str]:
        if not hasattr(self, "_unit_labels"):
            self._unit_labels = {r["name"]: r["label"] or (self.t(units.DEFAULT_LABELS[r["name"]]) if r["name"] in units.DEFAULT_LABELS else "")
                                 for r in self.con.execute("SELECT name, label FROM unit_def")}
        return self._unit_labels

    def unit_options(self) -> list[list[str]]:
        """Units for the suggestion lists: [unit, spoken name]."""
        labels = self.unit_labels()
        names = list(dict.fromkeys([*units.unit_list(), *[p for p in units.COMMON_PREFIXED if p[1:] in units.UNITS]]))
        return [[n, self.unit_label(n, labels)] for n in names]

    def render(self, template: str, **data) -> Response:
        self.seed_templates()
        self.con.commit()
        return templates.TemplateResponse(self.request, template, {
            "_": self.t, "user": self.user, "app_name": APP_NAME, "ai": ai.enabled(),
            "version": version.VERSION, "release": version.RELEASE, "ai_model": ai.MODEL, "instance_id": db.instance_id(self.con),
            "instance_ids": ",".join([db.instance_id(self.con), *db.instance_aliases(self.con)]),
            "category_names": [r[0] for r in self.con.execute("SELECT name FROM category ORDER BY name COLLATE NOCASE")] if self.user else [],
            "si_units": list(units.UNITS), "all_units": self.unit_options(), "themes": THEMES, "who": db.shown_names(self.con),
            "drawing_tpls": {r[0] for r in self.con.execute("SELECT id FROM vtemplate WHERE drawing!=''")} if self.user else set(),
            "bulk_collections": self.con.execute("SELECT id, name FROM collection ORDER BY name COLLATE NOCASE").fetchall() if self.user else [],
            "theme": (self.user["theme"] if self.user and self.user["theme"] in THEMES else "gruvbox"),
            "kind_label": KIND_LABEL, "log_label": LOG_LABEL, "kind_icon": KIND_ICON, "kinds": db.KINDS,
            "msg": self.request.query_params.get("msg", ""),
            "vtemplates": db.templates(self.con),
            "series": self.series() if self.user else None, **data,
        })

    def redirect(self, url: str, msg: str = "") -> Response:
        self.con.commit()
        if msg:
            url, _hash, fragment = url.partition("#")           # the message belongs before a #fragment
            url += ("&" if "?" in url else "?") + "msg=" + quote(msg) + (f"#{fragment}" if fragment else "")
        return RedirectResponse(url, status_code=303)

    def base_url(self) -> str:
        return (db.setting(self.con, "base_url") or os.environ.get("BASE_URL")
                or str(self.request.base_url)).rstrip("/")


def _browser_locale(request: Request) -> str:
    return "de" if request.headers.get("accept-language", "").lower().startswith("de") else "en"


def open_ctx(request: Request):
    con = db.connect()
    try:
        user = None
        token = request.cookies.get("session")
        if token:
            user = con.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
                "WHERE s.token=? AND s.expires > datetime('now')", (token,)).fetchone()
        con.user = user["name"] if user else ""
        yield Ctx(request, con, user)
    finally:
        con.close()


def ctx(c: Ctx = Depends(open_ctx)) -> Ctx:
    if not c.user:
        has_users = c.con.execute("SELECT 1 FROM users").fetchone()
        raise Redirect("/login" if has_users else "/setup")
    return c


def admin_ctx(c: Ctx = Depends(ctx)) -> Ctx:
    if not c.user["admin"]:
        raise Redirect("/")
    return c


# ------------------------------------------------------------------------ auth

def hash_pw(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return salt.hex() + ":" + key.hex()


def check_pw(password: str, stored: str) -> bool:
    try:
        salt, key = stored.split(":")
        test = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    except ValueError:
        return False
    return hmac.compare_digest(test.hex(), key)


def _sign_in(c: Ctx, user_id: int) -> Response:
    token = secrets.token_urlsafe(32)
    c.con.execute("DELETE FROM sessions WHERE expires <= datetime('now')")
    c.con.execute("INSERT INTO sessions(token,user_id,expires) VALUES(?,?,datetime('now',?))",
                  (token, user_id, f"+{SESSION_DAYS} days"))
    response = c.redirect("/")
    response.set_cookie("session", token, max_age=SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=c.request.url.scheme == "https")
    return response


@app.get("/setup")
def setup_page(c: Ctx = Depends(open_ctx)):
    if c.con.execute("SELECT 1 FROM users").fetchone():
        return c.redirect("/login")
    return c.render("setup.html", locales=i18n.locales(), locale=c.locale)


@app.post("/setup")
def setup(c: Ctx = Depends(open_ctx), name: str = Form(), password: str = Form(),
          locale: str = Form("en")):
    if c.con.execute("SELECT 1 FROM users").fetchone():
        return c.redirect("/login")
    if not name.strip() or len(password) < 6:
        return c.redirect("/setup", "Name and a password of at least 6 characters are required.")
    cur = c.con.execute("INSERT INTO users(name,pw,admin,locale) VALUES(?,?,1,?)",
                        (name.strip(), hash_pw(password), locale))
    return _sign_in(c, cur.lastrowid)


@app.get("/login")
def login_page(c: Ctx = Depends(open_ctx)):
    return c.render("login.html")


@app.post("/login")
def login(c: Ctx = Depends(open_ctx), name: str = Form(), password: str = Form()):
    user = c.con.execute("SELECT * FROM users WHERE name=? COLLATE NOCASE", (name.strip(),)).fetchone()
    if not user or not check_pw(password, user["pw"]):
        time.sleep(1)
        return c.redirect("/login", "Wrong name or password.")
    return _sign_in(c, user["id"])


@app.post("/logout")
def logout(c: Ctx = Depends(open_ctx)):
    c.con.execute("DELETE FROM sessions WHERE token=?", (c.request.cookies.get("session", ""),))
    response = c.redirect("/login")
    response.delete_cookie("session")
    return response


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/instance.json")
def instance_info():
    """Public on purpose: the Android app reads the instance ID from the address (and could find
    servers on the network later). It reveals nothing that is not in every printed QR code."""
    con = db.connect()
    try:
        value = db.instance_id(con)
        aliases = db.instance_aliases(con)
        con.commit()
    finally:
        con.close()
    return {"app": "kramkiste", "id": value, "aliases": aliases, "version": version.VERSION, "release": version.RELEASE}


@app.get("/manifest.webmanifest")
def manifest():
    return JSONResponse({
        "name": APP_NAME, "short_name": APP_NAME, "start_url": "/", "display": "standalone",
        "background_color": "#282828", "theme_color": "#282828",
        "icons": [
            {"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
            {"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
    }, media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    # Served from the root so its scope covers the whole app.
    return FileResponse(HERE / "static" / "sw.js", media_type="text/javascript")


# ----------------------------------------------------------------------- photos

def _sniff(data: bytes) -> tuple[str, str] | None:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


def _store_photo(upload: UploadFile | None) -> tuple[str, bytes, str] | None:
    """Save an uploaded image. Returns (file name, bytes, media type) or None."""
    if upload is None or not upload.filename:
        return None
    data = upload.file.read(MAX_PHOTO + 1)
    kind = _sniff(data)
    if not data or len(data) > MAX_PHOTO or not kind:
        return None
    name = f"{uuid.uuid4().hex}.{kind[0]}"
    (db.PHOTO_DIR / name).write_bytes(data)
    return name, data, kind[1]


def _store_photos(uploads: list[UploadFile] | None) -> list[tuple[str, bytes, str]]:
    return [s for s in (_store_photo(u) for u in (uploads or [])[:ai.MAX_PHOTOS]) if s]


def _value_names(c: Ctx) -> list[str]:
    """Value names of the templates and of existing things, so the AI reuses them."""
    names: list[str] = []
    for t in db.templates(c.con):
        names += [f["name"] for f in t["fields"]]
    for n in db.all_prop_names(c.con):
        if n not in names:
            names.append(n)
    return names


def _attach_pending(con, item_id: int, names: str) -> None:
    """Attach photos (comma separated file names) that were uploaded during recognition."""
    for name in names.split(","):
        name = name.strip()
        if (PHOTO_NAME.match(name) and (db.PHOTO_DIR / name).is_file()
                and not con.execute("SELECT 1 FROM photo WHERE file=?", (name,)).fetchone()):
            con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (item_id, name))


def _remove_stale_photos() -> None:
    con = db.connect()
    known = db.photo_files(con) | db.trash_files(con)
    con.close()
    for f in db.PHOTO_DIR.iterdir():
        if f.name not in known and time.time() - f.stat().st_mtime > 86400:
            f.unlink(missing_ok=True)


# Attachments: PDF, pictures and archives, recognised by their first bytes (not by the name).
MAX_FILE = 100 * 1024 * 1024
FILE_KINDS = (  # (magic test, extension, media type, shown in the browser)
    (lambda b: b[:5] == b"%PDF-", "pdf", "application/pdf", True),
    (lambda b: b[:3] == b"\xff\xd8\xff", "jpg", "image/jpeg", True),
    (lambda b: b[:8] == b"\x89PNG\r\n\x1a\n", "png", "image/png", True),
    (lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP", "webp", "image/webp", True),
    (lambda b: b[:6] in (b"GIF87a", b"GIF89a"), "gif", "image/gif", True),
    (lambda b: b[:4] == b"PK\x03\x04" or b[:4] == b"PK\x05\x06", "zip", "application/zip", False),
    (lambda b: b[:6] == b"7z\xbc\xaf\x27\x1c", "7z", "application/x-7z-compressed", False),
    (lambda b: b[:7] == b"Rar!\x1a\x07", "rar", "application/vnd.rar", False),
    (lambda b: b[:2] == b"\x1f\x8b", "gz", "application/gzip", False),
    (lambda b: b[:3] == b"BZh", "bz2", "application/x-bzip2", False),
    (lambda b: b[:6] == b"\xfd7zXZ\x00", "xz", "application/x-xz", False),
    (lambda b: b[:4] == b"\x28\xb5\x2f\xfd", "zst", "application/zstd", False),
    (lambda b: b[257:262] == b"ustar", "tar", "application/x-tar", False),
)
FILE_NAME = re.compile(r"^[0-9a-f]{32}\.[a-z0-9]{1,4}$")


def _file_kind(head: bytes):
    return next((k for k in FILE_KINDS if k[0](head)), None)


@app.post("/i/{item_id}/files")
def files_add(item_id: int, c: Ctx = Depends(ctx), file: list[UploadFile] = File(default=[])):
    """Attach files to an item: datasheets, manuals, drawings, archives."""
    _get_item(c, item_id)
    added, refused = 0, []
    for up in file[:20]:
        if not up or not up.filename:
            continue
        head = up.file.read(512)
        kind = _file_kind(head)
        if not kind:
            refused.append(up.filename)
            continue
        stored = f"{uuid.uuid4().hex}.{kind[1]}"
        target = db.FILE_DIR / stored
        size = len(head)
        with open(target, "wb") as out:              # written in pieces: archives can be large
            out.write(head)
            while chunk := up.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE:
                    break
                out.write(chunk)
        if size > MAX_FILE:
            target.unlink(missing_ok=True)
            refused.append(up.filename)
            continue
        name = Path(up.filename).name.strip()[:200] or stored
        c.con.execute("INSERT INTO attachment(item_id,name,stored,size,type) VALUES(?,?,?,?,?)", (item_id, name, stored, size, kind[2]))
        db.log(c.con, item_id, "file", name)
        added += 1
    if refused:
        return c.redirect(f"/i/{item_id}", c.t("Not attached (only PDF, pictures and archives up to 100 MB): {names}", names=", ".join(refused)))
    return c.redirect(f"/i/{item_id}", c.t("Files attached: {n}", n=added) if added else "Nothing selected.")


@app.get("/file/{file_id}/{name}")
def file_get(file_id: int, name: str, c: Ctx = Depends(ctx)):
    r = c.con.execute("SELECT * FROM attachment WHERE id=?", (file_id,)).fetchone()
    if not r or not FILE_NAME.match(r["stored"]) or not (db.FILE_DIR / r["stored"]).is_file():
        return Response(status_code=404)
    inline = any(k[2] == r["type"] and k[3] for k in FILE_KINDS)
    return FileResponse(db.FILE_DIR / r["stored"], media_type=r["type"], filename=r["name"],
                        content_disposition_type="inline" if inline else "attachment",
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
                                 "Cache-Control": "private, max-age=86400"})


@app.post("/file/{file_id}/delete")
def file_delete(file_id: int, c: Ctx = Depends(ctx)):
    r = c.con.execute("SELECT * FROM attachment WHERE id=?", (file_id,)).fetchone()
    if not r:
        return c.redirect("/", "Not found.")
    c.con.execute("DELETE FROM attachment WHERE id=?", (file_id,))
    db.log(c.con, r["item_id"], "file removed", r["name"])
    if FILE_NAME.match(r["stored"]):
        (db.FILE_DIR / r["stored"]).unlink(missing_ok=True)
    return c.redirect(f"/i/{r['item_id']}")


@app.get("/media/{name}")
def media(name: str, c: Ctx = Depends(ctx)):
    if not PHOTO_NAME.match(name) or not (db.PHOTO_DIR / name).is_file():
        return Response(status_code=404)
    return FileResponse(db.PHOTO_DIR / name, headers={"Cache-Control": "private, max-age=31536000"})


# ------------------------------------------------------------- home and search

@app.get("/")
def home(c: Ctx = Depends(ctx)):
    uid = c.user["id"]
    vis_sql, vis_args = db.visible(uid)
    roots = db.children(c.con, None, vis_sql, vis_args)
    collections = c.con.execute(
        "SELECT * FROM collection WHERE id NOT IN (SELECT collection_id FROM hidden WHERE user_id=?) "
        "ORDER BY name", (uid,)).fetchall()
    favorites = c.con.execute(
        "SELECT i.* FROM favorite f JOIN item i ON i.id=f.item_id WHERE f.user_id=? ORDER BY i.name",
        (uid,)).fetchall()
    drafts = c.con.execute("SELECT * FROM item WHERE draft=1 ORDER BY id DESC LIMIT 20").fetchall()
    # per collection the highest items that belong to it, at any depth (a freezer in the cellar of the house)
    heads: dict[int, list] = {}
    for r in c.con.execute(
            "SELECT i.*, (SELECT file FROM photo p WHERE p.item_id=i.id ORDER BY p.main DESC, p.id LIMIT 1) AS image "
            "FROM item i LEFT JOIN item up ON up.id=i.parent_id WHERE i.collection_id IS NOT NULL AND i.draft=0 "
            "AND (up.id IS NULL OR up.collection_id IS NOT i.collection_id) ORDER BY i.kind != 'place', i.name COLLATE NOCASE"):
        d = dict(r)
        d["path"] = db.path_text(c.con, r["parent_id"], True) if r["parent_id"] else ""
        heads.setdefault(r["collection_id"], []).append(d)
    return c.render("home.html", roots=roots, collections=collections, heads=heads,
                    favorites=[db._hit(c.con, f) for f in favorites],
                    drafts=[db._hit(c.con, r) for r in drafts], low=db.low_stock(c.con)[:10])


def _tree(c: Ctx, everything: int, places_only: bool) -> dict:
    rows = c.con.execute("SELECT id,parent_id,kind,name,quantity,collection_id FROM item ORDER BY pos,id").fetchall()
    hidden = {r[0] for r in c.con.execute("SELECT collection_id FROM hidden WHERE user_id=?", (c.user["id"],))}
    by_parent: dict = {}
    by_id = {r["id"]: r for r in rows}
    for r in rows:
        by_parent.setdefault(r["parent_id"], []).append(r)
    for s in c.con.execute("SELECT item_id, parent_id, quantity FROM stock"):    # also lies here
        if s["item_id"] in by_id:
            by_parent.setdefault(s["parent_id"], []).append({**dict(by_id[s["item_id"]]), "quantity": s["quantity"], "extra": True})

    def build(r, depth=0):
        kids = [build(k, depth + 1) for k in by_parent.get(r["id"], [])] if depth < 30 else []
        return {"id": r["id"], "name": r["name"], "kind": r["kind"], "quantity": r["quantity"], "extra": bool(dict(r).get("extra")),
                "children": kids, "count": sum(1 + k["count"] for k in kids)}

    def only_places(n):
        # keep the count of everything inside, show only the places themselves
        return {**n, "children": [only_places(k) for k in n["children"] if k["kind"] == "place"]}

    roots = by_parent.get(None, [])
    shown = [r for r in roots if everything or r["collection_id"] not in hidden]
    tree = [build(r) for r in shown]
    if places_only:
        tree = [only_places(n) for n in tree if n["kind"] == "place"]
    return {"tree": tree, "everything": everything, "hidden_roots": len(roots) - len(shown),
            "places_only": places_only}


@app.get("/inventory")
def inventory(c: Ctx = Depends(ctx), everything: int = 0, by: str = "", tag: str = "", col: str = ""):
    """The whole tree of places, boxes and things (by place), or a flat list of things (by thing); col narrows
    the lists and the search to one collection (0: without collection)."""
    if by == "place":
        return c.render("inventory.html", counts=_inv_counts(c), **_tree(c, everything, False))
    if by == "container":
        return containers(c, everything, col)
    return things(c, everything, tag, col)          # the list of things is the default view


def _col_filter(c: Ctx, rows: list, col: str, everything: int) -> tuple[list, dict]:
    """Rows of one collection (col: its id, "0" without one) or, without col, those not hidden; and the chips."""
    hidden = {r[0] for r in c.con.execute("SELECT collection_id FROM hidden WHERE user_id=?", (c.user["id"],))}
    if col.isdigit():
        wanted = int(col) or None
        rows = [r for r in rows if r["collection_id"] == wanted]
    elif not everything:
        rows = [r for r in rows if r["collection_id"] not in hidden]
    cols = [dict(r) for r in c.con.execute("SELECT id, name FROM collection ORDER BY name COLLATE NOCASE")]
    return rows, {"cols": cols, "col": col if col.isdigit() else ""}


def _inv_counts(c: Ctx) -> dict:
    return {k: c.con.execute("SELECT COUNT(*) FROM item WHERE kind=?", (k,)).fetchone()[0] for k in ("container", "thing")}


def containers(c: Ctx, everything: int = 0, col: str = ""):
    """Flat list of every container with its place and a line of what is inside."""
    rows = c.con.execute("SELECT i.*, (SELECT file FROM photo p WHERE p.item_id=i.id ORDER BY p.main DESC, p.id LIMIT 1) AS image "
                         "FROM item i WHERE kind='container' ORDER BY name COLLATE NOCASE").fetchall()
    rows, colbar = _col_filter(c, rows, col, everything)
    items = []
    for r in rows:
        d = db._hit(c.con, r)
        inside = [r["id"], *db.descendant_ids(c.con, r["id"])]
        marks = ",".join("?" * len(inside))
        names = [x[0] for x in c.con.execute(
            f"SELECT DISTINCT name FROM item WHERE kind='thing' AND (parent_id IN ({marks}) OR id IN "
            f"(SELECT item_id FROM stock WHERE parent_id IN ({marks}))) ORDER BY name COLLATE NOCASE", inside + inside)]
        d["inside"] = names
        d["codes"] = db.codes_of(c.con, r["id"])
        d["compartments"] = c.con.execute("SELECT COUNT(*) FROM item WHERE parent_id=? AND kind='compartment'", (r["id"],)).fetchone()[0]
        items.append(d)
    return c.render("containers.html", items=items, counts=_inv_counts(c), **colbar)


def things(c: Ctx = Depends(ctx), everything: int = 0, tag: str = "", col: str = ""):
    """Flat list of every thing with its place, filtered on the page."""
    # a tag from the address only preselects the tag filter of the page
    rows = c.con.execute("SELECT * FROM item WHERE kind='thing' ORDER BY name COLLATE NOCASE").fetchall()
    rows, colbar = _col_filter(c, rows, col, everything)
    items = []
    for r in rows:
        d = db._hit(c.con, r)
        d["image"] = None
        items.append(d)
    return c.render("things.html", items=items, tag=tag, tags=db.all_tags(c.con), counts=_inv_counts(c), **colbar, **_template_bar(c, items))


@app.get("/things")
def things_redirect(c: Ctx = Depends(ctx)):
    return c.redirect("/inventory?by=thing")


@app.get("/places")
def places(c: Ctx = Depends(ctx), everything: int = 0):
    """Everything by place, as a tree in which entries are moved directly: pick one, then tap where it belongs."""
    return c.render("inventory.html", **{**_tree(c, everything, False), "places_only": True, "mover": True})


def _all_places(nodes: list[dict]) -> list[dict]:
    for n in nodes:
        n["kind"], n["quantity"] = "place", ""
        n["children"] = _all_places(n["children"])
    return nodes


@app.post("/places/add")
def add_places(c: Ctx = Depends(ctx), names: str = Form(""), parent_id: str = Form(""), parent_text: str = Form("")):
    """One place per line, indented lines are inside the line above. Everything created here is a place."""
    parent = _resolve_target(c, parent_id, parent_text)
    if parent_text.strip() and not parent:
        return c.redirect("/places", "The storage location was not found or is ambiguous.")
    nodes = _all_places(outline.parse(names))
    if not nodes:
        return c.redirect("/places", "A name or description is required.")
    db.create_tree(c.con, nodes, parent)
    return c.redirect(f"/i/{parent}" if parent else "/places", c.t("Places created."))


def _template_bar(c: Ctx, hits: list[dict], tpl: str = "", scoped: bool = False) -> dict:
    """What the "By template" filter needs: the templates that have things (among the hits when scoped), the
    chosen one with its field names, and the values of every listed thing for the value buttons."""
    counts: dict[int, int] = {}
    if scoped:
        for h in hits:
            if h["kind"] == "thing" and h["vtemplate_id"]:
                counts[h["vtemplate_id"]] = counts.get(h["vtemplate_id"], 0) + 1
    else:
        counts = {r[0]: r[1] for r in c.con.execute(
            "SELECT vtemplate_id, COUNT(*) FROM item WHERE kind='thing' AND vtemplate_id IS NOT NULL GROUP BY vtemplate_id")}
    all_templates = db.templates(c.con)
    chosen = next((t for t in all_templates if tpl.isdigit() and t["id"] == int(tpl)), None)
    for h in hits:
        h["props"] = {p["name"]: p["value"] for p in db.props_of(c.con, h["id"])} if chosen and h["kind"] == "thing" else {}
    return {"tpls": [{"id": t["id"], "name": t["name"], "n": counts.get(t["id"], 0)} for t in all_templates
                     if counts.get(t["id"]) or t is chosen],
            "tpl": chosen, "tpl_fields": [f["name"] for f in chosen["fields"]] if chosen else []}


@app.get("/search")
def search_page(c: Ctx = Depends(ctx), q: str = "", everything: int = 0, kind: str = "", tpl: str = "", cat: str = "", col: str = ""):
    code = db.norm_code(q)
    if db.code_valid(code) and " " not in q.strip():
        row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
        if row and row["item_id"]:
            return c.redirect(f"/i/{row['item_id']}")
    # kind only preselects a check button on the page (thing, container, place); the list holds everything
    hits = db.search(c.con, q, c.user["id"], bool(everything), limit=1000 if tpl.isdigit() else 60)
    hidden_hits = 0
    if not everything and not tpl.isdigit():
        hidden_hits = len(db.search(c.con, q, None, True)) - len(hits)
    all_hits = hits
    if tpl.isdigit():
        # "By template": the things made from this template; with words only those that also match them
        if q.strip():
            hits = [h for h in hits if h["kind"] == "thing" and h["vtemplate_id"] == int(tpl)]
        else:
            hidden = set() if everything else {r[0] for r in c.con.execute("SELECT collection_id FROM hidden WHERE user_id=?", (c.user["id"],))}
            hits = [db._hit(c.con, r) for r in c.con.execute(
                "SELECT * FROM item WHERE kind='thing' AND vtemplate_id=? ORDER BY name COLLATE NOCASE", (int(tpl),))
                if r["collection_id"] not in hidden]
    cat_name = ""
    if cat.isdigit():
        # one category (0: things without one); without words all its things
        cid = int(cat) or None
        row = c.con.execute("SELECT name FROM category WHERE id=?", (cid,)).fetchone() if cid else None
        cat_name = row["name"] if row else c.t("Without category")
        if q.strip():
            ids = {r[0] for r in c.con.execute("SELECT id FROM item WHERE category_id IS ?", (cid,))}
            hits = [h for h in hits if h["id"] in ids]
        else:
            hidden = set() if everything else {r[0] for r in c.con.execute("SELECT collection_id FROM hidden WHERE user_id=?", (c.user["id"],))}
            hits = [db._hit(c.con, r) for r in c.con.execute(
                "SELECT * FROM item WHERE kind='thing' AND draft=0 AND category_id IS ? ORDER BY name COLLATE NOCASE", (cid,))
                if r["collection_id"] not in hidden]
    if col.isdigit():                               # one collection: search everything in it, hidden or not
        if q.strip():
            hits = [h for h in db.search(c.con, q, c.user["id"], True, limit=1000) if h["collection_id"] == (int(col) or None)]
        elif not tpl.isdigit() and not cat.isdigit():
            hits = [db._hit(c.con, r) for r in c.con.execute(
                "SELECT * FROM item WHERE kind='thing' AND draft=0 AND collection_id IS ? ORDER BY name COLLATE NOCASE", (int(col) or None,))]
        else:
            hits = [h for h in hits if h["collection_id"] == (int(col) or None)]
        hidden_hits = 0
    _rows, colbar = _col_filter(c, [], col, 1)
    bar = _template_bar(c, hits, tpl, False)
    if q.strip():                                   # with words: only templates that have a match
        bar["tpls"] = [t for t in _template_bar(c, all_hits, "", True)["tpls"]] + [t for t in bar["tpls"] if bar["tpl"] and t["id"] == bar["tpl"]["id"]
                                                                                   and not any(h["vtemplate_id"] == t["id"] for h in all_hits)]
    return c.render("search.html", q=q, hits=hits, everything=everything, hidden_hits=hidden_hits, kind=kind, cat=cat, cat_name=cat_name, **colbar, **bar)


@app.get("/api/code-free")
def api_code_free(c: Ctx = Depends(ctx), code: str = "", item_id: int = 0):
    """May this code go onto an item? Free or printed and unused: yes; malformed or on another item: no."""
    code = db.norm_code(code)
    if not db.code_valid(code):
        return {"ok": False, "code": code, "error": c.t("This code is invalid or already in use.")}
    row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
    taken = bool(row and row["item_id"] and row["item_id"] != item_id)
    return {"ok": not taken, "code": code, "error": c.t("This code is invalid or already in use.") if taken else ""}


@app.get("/api/thing-names")
def api_thing_names(c: Ctx = Depends(ctx)):
    """Names of all things, to suggest while objects are added to a container."""
    return [r[0] for r in c.con.execute("SELECT DISTINCT name FROM item WHERE kind='thing' ORDER BY name COLLATE NOCASE LIMIT 3000")]


@app.get("/api/thing-choices")
def api_thing_choices(c: Ctx = Depends(ctx)):
    """Things for the "existing thing" chooser: name, category, collections and words to filter by (tags, values).
    Things of the same name are one entry (they are one sort)."""
    out: dict[str, dict] = {}
    for r in c.con.execute("SELECT id, name, category_id, collection_id FROM item WHERE kind='thing' AND draft=0 "
                           "ORDER BY name COLLATE NOCASE LIMIT 5000"):
        e = out.setdefault(r["name"], {"name": r["name"], "category": "", "collections": [], "words": ""})
        e["category"] = e["category"] or db.category_of(c.con, r["id"])
        if r["collection_id"] not in e["collections"]:
            e["collections"].append(r["collection_id"])
        extra = " ".join(db.tags_of(c.con, r["id"]) + [p["value"] for p in db.props_of(c.con, r["id"])])
        e["words"] = (e["words"] + " " + extra).strip()
    collections = [{"id": r["id"], "name": r["name"]} for r in c.con.execute("SELECT id, name FROM collection ORDER BY name COLLATE NOCASE")]
    return {"things": list(out.values()), "collections": collections, "categories": [x["name"] for x in db.categories(c.con)]}


@app.post("/bulk")
def bulk_edit(c: Ctx = Depends(ctx), ids: str = Form(""), collection: str = Form(""), category: str = Form(""),
              clear_category: str = Form(""), tags: str = Form(""), target_text: str = Form(""), target_id: str = Form(""),
              back: str = Form("/inventory")):
    """Change many entries at once: only what was filled in changes (collection, category, tags, place)."""
    back = back if back.startswith("/") and not back.startswith("//") else "/inventory"
    chosen = [int(i) for i in dict.fromkeys(ids.split(",")) if i.strip().isdigit()]
    chosen = [i for i in chosen if db.item(c.con, i)]
    if not chosen:
        return c.redirect(back, "Nothing selected.")
    target = None
    if target_text.strip() or target_id.strip():
        target = _resolve_target(c, target_id, target_text)
        if not target:
            return c.redirect(back, "The storage location was not found or is ambiguous.")
    moved = 0
    for i in chosen:
        if target and i != target:
            if db.move(c.con, i, target) is None:
                moved += 1
        if collection.isdigit():                 # after moving: the choice here wins over the new place's
            db.set_collection(c.con, i, int(collection) or None)
        if db.item(c.con, i)["kind"] == "thing":
            if clear_category:
                db.set_category(c.con, i, "")
            elif category.strip():
                db.set_category(c.con, i, category)
        if tags.strip():
            db.add_tags(c.con, i, db.parse_tags(tags))
            db.refresh_search(c.con, i)
    return c.redirect(back, c.t("{n} entries changed.", n=len(chosen)))


@app.get("/api/storage")
def api_storage(c: Ctx = Depends(ctx)):
    """All places, boxes and compartments in tree order, for the location chooser."""
    rows = c.con.execute("SELECT id,parent_id,kind,name,collection_id FROM item WHERE kind != 'thing' ORDER BY pos,id").fetchall()
    hidden = {r[0] for r in c.con.execute("SELECT collection_id FROM hidden WHERE user_id=?", (c.user["id"],))}
    known = {r["id"] for r in rows}
    by_parent: dict = {}
    for r in rows:
        by_parent.setdefault(r["parent_id"] if r["parent_id"] in known else None, []).append(r)
    out: list[dict] = []

    def walk(parent, depth, trail):
        for r in by_parent.get(parent, []):
            if r["collection_id"] in hidden:
                continue
            out.append({"id": r["id"], "name": r["name"], "depth": depth, "icon": KIND_ICON[r["kind"]],
                        "path": " › ".join(trail + [r["name"]])})
            if depth < 30:
                walk(r["id"], depth + 1, trail + [r["name"]])

    walk(None, 0, [])
    return out


@app.get("/api/search")
def api_search(c: Ctx = Depends(ctx), q: str = "", storage: int = 0):
    hits = db.search(c.con, q, c.user["id"], True, bool(storage), limit=12)
    return [{"id": h["id"], "name": h["name"], "path": h["path"], "kind": h["kind"]} for h in hits]


@app.get("/api/suggest")
def api_suggest(c: Ctx = Depends(ctx), q: str = ""):
    """Suggestions while typing in the search: the best hits with photo, place and quantity (hidden collections
    stay hidden, like on the result page)."""
    if len(q.strip()) < 2:
        return []
    out = []
    for h in db.search(c.con, q, c.user["id"], False, limit=8):
        photo = c.con.execute("SELECT file FROM photo WHERE item_id=? ORDER BY main DESC, id LIMIT 1", (h["id"],)).fetchone()
        out.append({"id": h["id"], "name": h["name"], "kind": h["kind"], "path": h["path"].rsplit(" › ", 1)[0] if " › " in h["path"] else "",
                    "quantity": h.get("quantity") or "", "photo": f"/media/{photo['file']}" if photo else "",
                    "code": h.get("ident") or ""})
    return out


# ------------------------------------------------------------------------ items

def _resolve_target(c: Ctx, target_id: str, target_text: str) -> int | None:
    """Find the storage item a picker refers to: explicit id, a code, or a unique search hit."""
    if target_id.isdigit() and db.item(c.con, int(target_id)):
        return int(target_id)
    text = target_text.strip()
    if not text:
        return None
    code = db.norm_code(text)
    if db.code_valid(code):
        row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
        if row and row["item_id"]:
            return row["item_id"]
    # An exact name wins over the word search ("Box A" next to "Box B"), so does a full path "Room › Shelf".
    exact = c.con.execute("SELECT id FROM item WHERE kind!='thing' AND name=? COLLATE NOCASE LIMIT 2", (text,)).fetchall()
    if len(exact) == 1:
        return exact[0]["id"]
    if "›" in text:
        wanted = " › ".join(p.strip() for p in text.split("›")).lower()
        same = [r["id"] for r in c.con.execute("SELECT id FROM item WHERE kind!='thing'")
                if db.path_text(c.con, r["id"], True).lower() == wanted]
        if len(same) == 1:
            return same[0]
    hit = db.unique_hit(c.con, db.search(c.con, text, None, True, storage_only=True, limit=40))
    return hit["id"] if hit else None


def _get_item(c: Ctx, item_id: int):
    it = db.item(c.con, item_id)
    if not it:
        raise Redirect("/?msg=" + quote("This item does not exist."))
    return it


@app.get("/i/{item_id}")
def item_page(item_id: int, c: Ctx = Depends(ctx)):
    it = _get_item(c, item_id)
    stocks = db.stocks(c.con, item_id) if it["kind"] == "thing" else []
    category = db.category_of(c.con, item_id) if it["kind"] == "thing" else ""
    col_name, col_fields = db.collection_fields(c.con, item_id) if it["kind"] == "thing" else ("", [])
    col_groups = db.collection_rows(c.con, item_id) if it["kind"] == "thing" else []
    in_groups = {f["name"].casefold() for g in col_groups for f in g["fields"]}
    col_fields = [f for f in col_fields if f["name"].casefold() not in in_groups]     # a value of a source wins
    kids = db.children(c.con, item_id)
    grandkids = {k["id"]: db.children(c.con, k["id"]) for k in kids if k["kind"] != "thing"}
    return c.render(
        "item.html", item=it, path=db.path(c.con, item_id)[:-1], on_list=db.shop_open(c.con) if it["kind"] == "thing" else {}, children=kids, grandkids=grandkids, category=category, col_name=col_name, col_fields=col_fields, files=db.attachments_of(c.con, item_id), col_groups=col_groups, tables_filled=any(f["value"] for g in col_groups for r in g["rows"] for f in r),
        compartment_count=sum(1 for k in kids if k["kind"] == "compartment"),
        layout=db.grid_layout(it, [k for k in kids if k["kind"] == "compartment"]) if it["kind"] != "place" else None,
        shelf=db.shelf_layout(it, [k for k in kids if k["kind"] != "thing" and not k.get("extra")]),
        proposal=_proposal(it), place_hints=db.place_hints(c.con, item_id), ident=db.ident(c.con, item_id) if it["kind"] == "thing" else "",
        copyprops={t["id"]: {p["name"]: p["value"] for p in db.props_of(c.con, t["id"])}
                   for t in [*kids, *(g for gs in grandkids.values() for g in gs)] if t["kind"] == "thing" and t["vtemplate_id"]},
        pieces={kid: db.piece_count([g["quantity"] for g in gs]) for kid, gs in grandkids.items()},
        photos=c.con.execute("SELECT * FROM photo WHERE item_id=? ORDER BY main DESC, id", (item_id,)).fetchall(),
        marks=db.marks_for(c.con, item_id),
        codes=db.codes_of(c.con, item_id), tags=db.tags_of(c.con, item_id), props=db.props_of(c.con, item_id), propdict={p['name']: p['value'] for p in db.props_of(c.con, item_id)}, known_props=db.all_prop_names(c.con), known_tags=[t for t, _n in db.all_tags(c.con)],
        stocks=stocks, total=db.total_quantity([s["quantity"] for s in stocks]) if len(stocks) > 1 else it["quantity"],
        favorite=c.con.execute("SELECT 1 FROM favorite WHERE user_id=? AND item_id=?",
                               (c.user["id"], item_id)).fetchone() is not None,
        collections=c.con.execute("SELECT * FROM collection ORDER BY name").fetchall(),
        descendants=len(db.descendant_ids(c.con, item_id)), links=db.links_of(c.con, item_id),
        history=c.con.execute("SELECT datetime(ts,'localtime') AS at, user, action, detail FROM log WHERE item_id=? "
                              "ORDER BY id DESC LIMIT 15", (item_id,)).fetchall(),
    )


def _new_form(c: Ctx, kind: str, parent, code: str, form: dict, pending_photo: str = "", error: str = "",
              parent_text: str = "", status: int = 200) -> Response:
    response = c.render(
        "new.html", parent=parent, parent_path=db.path_text(c.con, parent["id"], True) if parent else parent_text,
        code=code, kind=kind, collections=c.con.execute("SELECT * FROM collection ORDER BY name").fetchall(),
        form=form, pending_photo=pending_photo, candidates=[], verdict=None, error=error)
    response.status_code = status
    return response


@app.get("/new")
def new_page(c: Ctx = Depends(ctx), parent: int = 0, code: str = "", kind: str = "", nocode: str = "",
             barcode: str = "", text: str = "", photo: str = "", name: str = "", quantity: str = "",
             tags: str = "", values: str = "", contents: str = "", compartments: str = "", tpl: int = 0):
    code = db.norm_code(code) if code else ""
    if not (kind or code or nocode or parent or name or barcode or text or photo):
        return c.render("new_what.html")          # "New" asks what it is going to be
    parent_item = db.item(c.con, parent) if parent else None
    if not parent_item:
        last = c.request.cookies.get("lastplace", "")      # the place used last, inventorying goes faster
        parent_item = db.item(c.con, int(last)) if last.isdigit() else None
        if parent_item and parent_item["kind"] == "thing":
            parent_item = None
    form = {k: v for k, v in (
        ("values", "\n".join(x for x in (values.strip(), f"{c.t('Barcode')}: {barcode.strip()}" if barcode.strip() else "") if x)),
        ("description", text.strip()), ("name", name.strip()), ("quantity", quantity.strip()), ("tags", tags.strip()),
        ("contents", contents.strip()), ("compartments", compartments.strip()), ("tplid", tpl), ("tplapply", bool(tpl))) if v}
    return _new_form(c, kind or ("container" if code else "thing"), parent_item, code, form,
                     photo if PHOTO_NAME.match(photo) and (db.PHOTO_DIR / photo).is_file() else "")


@app.post("/new")
def new_item(c: Ctx = Depends(ctx), kind: str = Form("thing"), name: str = Form(""),
             description: str = Form(""), quantity: str = Form(""), contents: str = Form(""),
             compartments: str = Form(""), parent_id: str = Form(""), parent_text: str = Form(""),
             collection_id: str = Form(""), code: str = Form(""), pending_photo: str = Form(""),
             again: str = Form(""), draft: str = Form(""), rows_mode: str = Form(""), objects: str = Form(""), grid: str = Form(""), parent_code: str = Form(""), tags: str = Form(""), values: str = Form(""), tplvalues: str = Form(""), tplname: str = Form(""), tplid: str = Form(""), photo: list[UploadFile] = File(default=[]), category: str = Form("")):
    kind = kind if kind in db.KINDS else "thing"
    parent = _resolve_target(c, parent_id, parent_text)
    # A scanned label as the place: a code in use is that item; a free one becomes a new container with this
    # code, so sorting things into fresh, labelled boxes needs no detour. A typed code counts only if the label
    # was printed (the code is known), so a typing mistake never creates a container.
    new_place_code = ""
    scanned = db.norm_code(parent_code) if parent_code.strip() else ""
    typed_code = db.norm_code(parent_text) if parent_text.strip() and not parent else ""
    for candidate, known_only in ((scanned, False), (typed_code, True)):
        if not candidate or not db.code_valid(candidate) or new_place_code:
            continue
        row = c.con.execute("SELECT item_id FROM code WHERE code=?", (candidate,)).fetchone()
        if row and row["item_id"]:
            parent = parent or row["item_id"]
        elif row or not known_only:
            new_place_code = candidate
    if parent:
        new_place_code = ""
    typed = {"name": name, "description": description, "quantity": quantity, "contents": contents, "compartments": compartments, "grid": grid,
             "tags": tags, "category": category, "collection_id": collection_id, "objects": objects, "tplid": int(tplid) if tplid.isdigit() else 0,
             "values": values, "tplcurrent": dict(db.parse_props(tplvalues))}

    def fail(message: str) -> Response:
        """Show the form again with everything that was typed; photos already uploaded are kept."""
        names = [n for n in pending_photo.split(",") if n.strip()] + [n for n, _d, _t in _store_photos(photo)]
        return _new_form(c, kind, db.item(c.con, parent) if parent else None, code, typed, ",".join(names),
                         c.t(message), parent_text, 422)

    if parent_text.strip() and not parent and not new_place_code:
        return fail("The storage location was not found or is ambiguous.")
    if new_place_code and code.strip() and db.norm_code(code) == new_place_code:
        return fail("This code is invalid or already in use.")
    auto_named = not name.strip()
    if not name.strip() and tplvalues.strip() and not description.strip():
        # Template chosen, no name: "Potentiometer B 10k 16mm" from the template and its values.
        name = " ".join([tplname.strip(), *[v for _n, v in db.parse_props(tplvalues)]]).strip()
    if not name.strip():
        # The name is optional: the first line of the description becomes the name (a long first
        # line is shortened and the description stays complete).
        first, _sep, rest = description.strip().partition("\n")
        first = first.strip()
        if len(first) > 60:
            name = first[:57].rstrip() + "…"
        else:
            name, description = first, rest
    if not name.strip() and (kind != "thing" or code.strip()):
        # Boxes, places and compartments can be nameless: the label code (or the kind) names them.
        name = (db.norm_code(code) if code.strip() else c.t(KIND_LABEL[kind]))
    if not name.strip() and draft:
        name = f"{c.t('Draft')} {time.strftime('%d.%m. %H:%M')}"
    if not name.strip():
        return fail("A name or description is required.")
    code = db.norm_code(code) if code.strip() else ""
    if code:
        taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
        if not db.code_valid(code) or (taken and taken["item_id"]):
            return fail("This code is invalid or already in use.")
    if new_place_code:
        parent = db.create(c.con, "container", f"{c.t('Container')} {new_place_code}", None)
        db.assign_code(c.con, new_place_code, parent)
    new_id = db.create(c.con, kind, name, parent, description, quantity,
                       int(collection_id) if collection_id.isdigit() else None)
    if compartments.isdigit():
        db.create_tree(c.con, outline.empty_compartments(int(compartments), c.t("Compartment")), new_id)
    if kind != "thing":
        db.set_grid(c.con, new_id, grid)
    db.create_tree(c.con, outline.parse_rows(contents) if rows_mode else outline.parse(contents), new_id, bool(rows_mode))
    if objects.strip():
        db.create_tree(c.con, outline.parse_things(objects), new_id, True)
    if code:
        db.assign_code(c.con, code, new_id)
    if draft:
        c.con.execute("UPDATE item SET draft=1 WHERE id=?", (new_id,))
    db.add_tags(c.con, new_id, db.parse_tags(tags))
    if kind == "thing" and category.strip():
        db.set_category(c.con, new_id, category)
    db.set_props(c.con, new_id, db.parse_props(values) + db.parse_props(tplvalues))
    if tplid.isdigit() and c.con.execute("SELECT 1 FROM vtemplate WHERE id=?", (int(tplid),)).fetchone():
        db.link_template(c.con, new_id, int(tplid), auto_named)
        db.apply_pattern(c.con, new_id)
        db.learn_options(c.con, int(tplid), db.parse_props(tplvalues))
    for stored in _store_photos(photo):
        c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (new_id, stored[0]))
    if pending_photo:
        _attach_pending(c.con, new_id, pending_photo)
    if again:
        # Save and go on: same place, same kind, ready for the next one.
        target = f"/new?kind={kind}" + (f"&parent={parent}" if parent else "")
        response = c.redirect(target, c.t("Saved: {name}", name=name))
    else:
        response = c.redirect(f"/i/{new_id}")
    if parent:
        response.set_cookie("lastplace", str(parent), max_age=30 * 86400, samesite="lax")
    return response


@app.post("/i/{item_id}/adjust")
def adjust_item(item_id: int, c: Ctx = Depends(ctx), amount: str = Form("1"), direction: str = Form("+"), place: str = Form(""),
                back: str = Form("")):
    it = _get_item(c, item_id)
    quick = c.request.headers.get("x-fetch") == "1"
    try:
        value = abs(float(amount.strip().replace(",", ".")))
    except ValueError:
        value = 0.0
    if value <= 0:
        return c.redirect(f"/i/{item_id}", "Enter a number greater than zero.")
    sp = int(place) if place.isdigit() and int(place) != (it["parent_id"] or 0) else None
    result = db.adjust_quantity(c.con, item_id, value if direction == "+" else -value, sp)
    target = f"/i/{back}" if back.isdigit() else f"/i/{item_id}"
    if result is None:
        if quick:
            return JSONResponse({"error": c.t("The quantity of this item is not a number. Change it with Edit.")})
        return c.redirect(target, "The quantity of this item is not a number. Change it with Edit.")
    old, new = result
    if quick:
        c.con.commit()
        return JSONResponse({"quantity": new})
    return c.redirect(target, c.t("{name}: {old} → {new}", name=it["name"], old=old or "0", new=new))


@app.get("/i/{item_id}/edit")
def edit_page(item_id: int, c: Ctx = Depends(ctx)):
    it = _get_item(c, item_id)
    return c.render("edit.html", item=it, parent_path=db.path_text(c.con, it["parent_id"], True) if it["parent_id"] else "")


@app.post("/i/{item_id}/edit")
def edit_item(item_id: int, c: Ctx = Depends(ctx), kind: str = Form("thing"), name: str = Form(""),
              description: str = Form(""), quantity: str = Form(""), finish: str = Form(""),
              parent_id: str = Form(""), parent_text: str = Form(""), has_place: str = Form("")):
    old = _get_item(c, item_id)
    if has_place:                                   # the place is part of the form: saving also moves
        target = _resolve_target(c, parent_id, parent_text) if parent_text.strip() else None
        if parent_text.strip() and not target:
            return c.redirect(f"/i/{item_id}/edit", "The storage location was not found or is ambiguous.")
        if target != old["parent_id"]:
            error = db.move(c.con, item_id, target)
            if error:
                return c.redirect(f"/i/{item_id}/edit", error)
    db.update(c.con, item_id, kind, name, description, quantity)
    if name.strip() != old["name"]:
        c.con.execute("UPDATE item SET autoname=0 WHERE id=?", (item_id,))
    if finish:
        c.con.execute("UPDATE item SET draft=0 WHERE id=?", (item_id,))
    return c.redirect(f"/i/{item_id}", "Draft finished." if finish and old["draft"] else "")


@app.post("/i/{item_id}/add")
def add_contents(item_id: int, c: Ctx = Depends(ctx), contents: str = Form(""),
                 compartments: str = Form(""), rows_mode: str = Form(""), objects: str = Form("")):
    _get_item(c, item_id)
    if compartments.isdigit():
        existing = c.con.execute(
            "SELECT COUNT(*) FROM item WHERE parent_id=? AND kind='compartment'", (item_id,)).fetchone()[0]
        nodes = outline.empty_compartments(existing + int(compartments), c.t("Compartment"))[existing:]
        db.create_tree(c.con, nodes, item_id)
    db.create_tree(c.con, outline.parse_rows(contents) if rows_mode else outline.parse(contents), item_id, bool(rows_mode))
    if objects.strip():
        db.create_tree(c.con, outline.parse_things(objects), item_id, True)
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/recognize")
def recognize_item(item_id: int, c: Ctx = Depends(ctx), photo: list[UploadFile] = File(default=[]),
                   text: str = Form(""), finish: str = Form(""), code: str = Form("")):
    """Photos of an item or of what is in a box: the AI names it (if it still has a generic name or is a
    draft), fills what is empty, adds contents and keeps the photos. With finish=1 all photos of the
    item are looked at together with the hint text and a draft opens in the edit form."""
    it = _get_item(c, item_id)
    stored = _store_photos(photo)
    for n, _d, _t in stored:
        c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (item_id, n))
    code = db.norm_code(code) if code.strip() else ""
    if code and db.code_valid(code) and not db.codes_of(c.con, item_id):
        taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
        if not (taken and taken["item_id"]):
            db.assign_code(c.con, code, item_id)
    images: list[tuple[bytes, str]] = []
    if finish:
        for r in c.con.execute("SELECT file FROM photo WHERE item_id=? ORDER BY id", (item_id,)):
            f = db.PHOTO_DIR / r["file"]
            sniffed = _sniff(f.read_bytes()) if f.is_file() else None
            if sniffed:
                images.append((f.read_bytes(), sniffed[1]))
    else:
        images = [(d, t) for _n, d, t in stored]
    if finish and it["draft"] and not text.strip():
        text = it["description"]                          # words typed at the start are the hint
    if not stored and not images and not text.strip():
        return c.redirect(f"/i/{item_id}", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    after = f"/i/{item_id}"          # the item page has everything: place, values, tags, photos and "Finish draft"
    if not ai.enabled():
        if text.strip() and not it["description"]:
            db.update(c.con, item_id, it["kind"], it["name"], text, it["quantity"])
        return c.redirect(after, "Photo added." if stored else "Note saved.")
    language = i18n.ai_language(c.locale)
    try:
        if images:
            hint = text.strip() or (f"This is the photo of the contents of the item '{it['name']}'."
                                    if not it["draft"] else "")
            found = ai.recognize(images[:ai.MAX_PHOTOS], language, hint, value_names=_value_names(c), templates=db.templates(c.con), categories=[x["name"] for x in db.categories(c.con)])
        else:
            found = ai.structure(text[:6000], language)
    except ai.AIError as e:
        return c.redirect(after, c.t(str(e)))
    draft_name = c.t("Draft").lower() + " "
    generic = {"", "?", *(db.norm_code(x).lower() for x in db.codes_of(c.con, item_id)),
               *(v.lower() for v in KIND_LABEL.values()), *(c.t(v).lower() for v in KIND_LABEL.values())}
    is_generic = it["name"].strip().lower() in generic or (it["draft"] and it["name"].lower().startswith(draft_name))
    # the AI decides the kind of a draft, unless the kind was chosen when it was started
    kind = found.kind if (it["kind"] == "thing" and it["draft"] and not it["kindset"]) else it["kind"]
    name = found.name if is_generic and found.name.strip() else it["name"]
    description = it["description"] or (found.description + (
        "\n" + found.visible_text if getattr(found, "visible_text", "") and found.visible_text.lower() not in found.description.lower() else "")).strip()
    quantity = it["quantity"] or (found.quantity if kind == "thing" else "")
    if kind == "thing":
        quantity = db.at_least_one(quantity)             # nobody inventories zero things
    parts = []
    if name != it["name"]:
        parts.append(c.t("Named: {name}", name=name))
    db.update(c.con, item_id, kind, name, description, quantity)
    if getattr(found, "tags", None):
        db.add_tags(c.con, item_id, db.parse_tags(", ".join(found.tags)))
    if getattr(found, "values", None):
        existing = {p["name"] for p in db.props_of(c.con, item_id)}
        db.set_props(c.con, item_id, [(n, v) for n, v in db.parse_props(found.values) if n not in existing])
    if kind == "thing" and getattr(found, "category", ""):
        db.set_category(c.con, item_id, found.category, only_if_empty=True)
    if kind == "thing" and getattr(found, "template", "") and not it["vtemplate_id"]:
        if _use_template(c, item_id, found.template, [], is_generic):
            parts.append(c.t("Template: {name}", name=found.template))
    if kind != "thing":
        existing = c.con.execute("SELECT COUNT(*) FROM item WHERE parent_id=?", (item_id,)).fetchone()[0]
        # Structure only: compartments and their labels. Things the AI believes to see are kept as a proposal
        # and are made with a button on the item page, so a wrong guess does not litter the inventory.
        nodes = outline.parse(outline.labels_only(found.contents))
        if found.compartments > 0 and not existing:
            nodes = outline.numbered_compartments(nodes, found.compartments, c.t("Compartment"))
            if _ai_grid(found) and not it["grid"]:
                db.set_grid(c.con, item_id, _ai_grid(found))
        if nodes:
            db.create_tree(c.con, nodes, item_id)
            parts.append(c.t("Compartments added."))
        seen = outline.count_things(outline.parse(found.contents))
        if seen:
            c.con.execute("UPDATE item SET proposal=? WHERE id=?", (json.dumps({
                "contents": found.contents, "things": seen,
                "parts": [{"name": p.name, "template": p.template, "values": list(p.values)} for p in getattr(found, "parts", None) or []],
            }, ensure_ascii=False), item_id))
            parts.append(c.t("{n} things recognised: check them below and add them with the button.", n=seen))
    return c.redirect(after, " ".join(parts) or c.t("Photo added." if stored else "Saved."))


@app.post("/i/{item_id}/count")
def set_count(item_id: int, c: Ctx = Depends(ctx), value: str = Form(""), place: str = Form("")):
    """The stepper shows the total in the middle; +/- and typing set the new total for one place."""
    it = _get_item(c, item_id)
    if re.match(r"^\s*-\s*\d", value):                 # never below zero
        value = "0"
    typed = db.parse_qty(value)
    if not typed or typed[3].strip():
        return c.redirect(f"/i/{item_id}", "Enter a number greater than zero.")
    sp = int(place) if place.isdigit() and int(place) != (it["parent_id"] or 0) else None
    q = (c.con.execute("SELECT quantity FROM stock WHERE item_id=? AND parent_id=?", (item_id, sp)).fetchone()["quantity"]
         if sp else it["quantity"]) or ""
    if db.qty_number(q) == db.qty_number(value) or (not q.strip() and value.strip() in ("0", "")):
        return c.redirect(f"/i/{item_id}")
    current = db.parse_qty(q)
    if current is None and q.strip():
        result = None
    else:                                           # the typed number (or range, "ca. 10") with the unit kept
        rest = current[3] if current else ""
        result = db.write_quantity(c.con, item_id, q.strip(), db.qty_number(value) + rest, sp)
    if result is None:
        return c.redirect(f"/i/{item_id}", "The quantity of this item is not a number. Change it with Edit.")
    return c.redirect(f"/i/{item_id}", c.t("{name}: {old} → {new}", name=it["name"], old=result[0] or "0", new=result[1]))


@app.post("/i/{item_id}/stock/move")
def stock_move(item_id: int, c: Ctx = Depends(ctx), parent_id: int = Form(0), target_id: str = Form(""),
               target_text: str = Form(""), to_top: str = Form("")):
    """Change one of the places a thing lies in (the quantity there goes with it)."""
    it = _get_item(c, item_id)
    target = None if to_top else _resolve_target(c, target_id, target_text)
    if not to_top and not target:
        return c.redirect(f"/i/{item_id}", "The storage location was not found or is ambiguous.")
    if target and (target == it["parent_id"] or c.con.execute(
            "SELECT 1 FROM stock WHERE item_id=? AND parent_id=?", (item_id, target)).fetchone()):
        return c.redirect(f"/i/{item_id}", "The thing is already in this place.")
    if parent_id == (it["parent_id"] or 0):
        error = db.move(c.con, item_id, target)
        return c.redirect(f"/i/{item_id}", error or "Moved.")
    if not target:
        return c.redirect(f"/i/{item_id}", "A thing needs at least one place. Use Move to change it.")
    c.con.execute("UPDATE stock SET parent_id=? WHERE item_id=? AND parent_id=?", (target, item_id, parent_id))
    return c.redirect(f"/i/{item_id}", "Moved.")


@app.post("/i/{item_id}/stock/add")
def stock_add(item_id: int, c: Ctx = Depends(ctx), target_id: str = Form(""), target_text: str = Form(""),
              quantity: str = Form("")):
    """The same thing also lies in another place (with its own quantity)."""
    _get_item(c, item_id)
    target = _resolve_target(c, target_id, target_text)
    if not target:
        return c.redirect(f"/i/{item_id}", "The storage location was not found or is ambiguous.")
    error = db.add_stock(c.con, item_id, target, quantity)
    return c.redirect(f"/i/{item_id}", error or "Place added.")


@app.post("/i/{item_id}/stock/{parent_id}/set")
def stock_set(item_id: int, parent_id: int, c: Ctx = Depends(ctx), quantity: str = Form("")):
    it = _get_item(c, item_id)
    if parent_id == it["parent_id"]:
        db.update(c.con, item_id, it["kind"], it["name"], it["description"], quantity)
    else:
        c.con.execute("UPDATE stock SET quantity=? WHERE item_id=? AND parent_id=?", (quantity.strip(), item_id, parent_id))
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/addobject")
def add_object(item_id: int, c: Ctx = Depends(ctx), qty: str = Form(""), name: str = Form(""), back: str = Form(""),
               tplid: str = Form(""), tplvalues: str = Form("")):
    """One object into this place or compartment: picked by name, or described by a template and its values.
    A thing that exists already is not made twice, it also lies here."""
    _get_item(c, item_id)
    target = f"/i/{back}" if back.isdigit() else f"/i/{item_id}"
    if tplid.isdigit():
        new_id = db.thing_from_template(c.con, int(tplid), db.parse_props(tplvalues), item_id, qty.strip())
        if new_id:
            db.apply_pattern(c.con, new_id)
        return c.redirect(target)
    name = name.strip()
    known = c.con.execute("SELECT id, parent_id FROM item WHERE kind='thing' AND name=? COLLATE NOCASE " + db.SORT_ONLY + "ORDER BY id LIMIT 1", (name,)).fetchone() if name else None
    text = (f"{qty.strip()}x " if qty.strip() and name else "") + name
    nodes = outline.parse_things(text)
    if nodes:
        db.create_tree(c.con, nodes, item_id, True)
    if known and known["parent_id"] and known["parent_id"] != item_id:
        return c.redirect(target, c.t("{name} exists already in {place}; it now also lies here.", name=name,
                                      place=db.path_text(c.con, known["parent_id"], True)))
    return c.redirect(target)


@app.post("/i/{item_id}/leave")
def leave_place(item_id: int, c: Ctx = Depends(ctx), parent_id: int = Form(0), back: str = Form("")):
    """Take a thing out of one place: it stays where else it lies, and is deleted if this was its only place."""
    it = _get_item(c, item_id)
    extra = c.con.execute("SELECT parent_id, quantity FROM stock WHERE item_id=? ORDER BY rowid", (item_id,)).fetchall()
    if parent_id == it["parent_id"]:
        if extra:
            c.con.execute("UPDATE item SET parent_id=?, quantity=? WHERE id=?", (extra[0]["parent_id"], extra[0]["quantity"], item_id))
            c.con.execute("DELETE FROM stock WHERE item_id=? AND parent_id=?", (item_id, extra[0]["parent_id"]))
        else:
            db.delete(c.con, item_id)
    else:
        c.con.execute("DELETE FROM stock WHERE item_id=? AND parent_id=?", (item_id, parent_id))
    return c.redirect(f"/i/{back}" if back.isdigit() else f"/i/{parent_id}")


@app.post("/i/{item_id}/stock/{parent_id}/remove")
def stock_remove(item_id: int, parent_id: int, c: Ctx = Depends(ctx)):
    it = _get_item(c, item_id)
    if parent_id == it["parent_id"]:
        # The first place goes away: the next one takes over.
        nxt = c.con.execute("SELECT parent_id, quantity FROM stock WHERE item_id=? ORDER BY rowid LIMIT 1", (item_id,)).fetchone()
        if not nxt:
            return c.redirect(f"/i/{item_id}", "A thing needs at least one place. Use Move to change it.")
        c.con.execute("UPDATE item SET parent_id=?, quantity=? WHERE id=?", (nxt["parent_id"], nxt["quantity"], item_id))
        parent_id = nxt["parent_id"]
    c.con.execute("DELETE FROM stock WHERE item_id=? AND parent_id=?", (item_id, parent_id))
    return c.redirect(f"/i/{item_id}")


@app.get("/templates")
def templates_page(c: Ctx = Depends(ctx), edit: int = 0, new: int = 0):
    """The list of templates; each one opens on a page of its own (older addresses lead there)."""
    if edit:
        return c.redirect(f"/templates/{edit}")
    if new:
        return c.redirect("/templates/new")
    return c.render("vtemplates.html", page="list")


# ------------------------------------------------- template files and catalogue
# One format for export, import and catalogues: {"format": "kramkiste-templates", "version": 1, "templates": [...]};
# a template: name, fields, pattern, drawing, data (kind, description, tags, category, compartments, contents).
TEMPLATE_FORMAT = "kramkiste-templates"
CATALOGUE_MAX = 2 * 1024 * 1024


def _template_entry(t: dict) -> dict:
    data = {k: t["data"].get(k, "") for k in ("kind", "description", "tags", "category", "compartments", "contents")}
    return {"name": t["name"], "fields": t["text"], "pattern": t["pattern"], "drawing": t.get("drawing", ""), "data": data}


def _clean_entries(doc) -> list[dict]:
    """Templates from a file or catalogue, checked: only known keys, only text, sensible lengths."""
    items = doc.get("templates") if isinstance(doc, dict) else doc
    out = []
    for e in items if isinstance(items, list) else []:
        if not isinstance(e, dict) or not isinstance(e.get("name"), str) or not e["name"].strip():
            continue
        text = lambda key, limit: str(e.get(key) or "")[:limit] if isinstance(e.get(key, ""), (str, int, float)) else ""
        data = e.get("data") if isinstance(e.get("data"), dict) else {}
        clean = {k: (str(data.get(k) or "")[:4000] if isinstance(data.get(k, ""), (str, int, float)) else "")
                 for k in ("kind", "description", "tags", "category", "compartments", "contents")}
        clean["kind"] = clean["kind"] if clean["kind"] in db.KINDS else "thing"
        out.append({"name": " ".join(e["name"].split())[:80], "fields": text("fields", 8000), "pattern": text("pattern", 300),
                    "drawing": text("drawing", 60000), "data": clean, "group": text("group", 80)})
        if len(out) >= 500:
            break
    return out


def _import_templates(c: Ctx, entries: list[dict], replace: bool) -> tuple[int, int, int]:
    """Add templates; one with a name that exists is skipped, or replaced when asked. (added, replaced, skipped)"""
    added = replaced = skipped = 0
    for e in entries:
        data = dict(e["data"])
        data["compartments"] = int(data["compartments"]) if str(data["compartments"]).isdigit() else ""
        data["collection_id"] = ""
        stored = json.dumps(data, ensure_ascii=False)
        old = c.con.execute("SELECT id FROM vtemplate WHERE name=? COLLATE NOCASE", (e["name"],)).fetchone()
        if old and not replace:
            skipped += 1
            continue
        if old:
            c.con.execute("UPDATE vtemplate SET fields=?, pattern=?, data=?, drawing=? WHERE id=?",
                          (e["fields"], e["pattern"], stored, e["drawing"], old["id"]))
            db.apply_template_everywhere(c.con, old["id"])
            replaced += 1
        else:
            c.con.execute("INSERT INTO vtemplate(name,fields,pattern,data,drawing) VALUES(?,?,?,?,?)",
                          (e["name"], e["fields"], e["pattern"], stored, e["drawing"]))
            added += 1
    return added, replaced, skipped


def _imported_message(c: Ctx, result: tuple[int, int, int]) -> str:
    added, replaced, skipped = result
    return c.t("Templates added: {a}, replaced: {r}, skipped (name exists): {s}", a=added, r=replaced, s=skipped)


@app.get("/templates/export.json")
def templates_export(c: Ctx = Depends(ctx), id: int = 0):
    """All templates (or one) as a file that can be imported elsewhere or put on the web as a catalogue."""
    tpls = [t for t in db.templates(c.con) if not id or t["id"] == id]
    doc = {"format": TEMPLATE_FORMAT, "version": 1, "templates": [_template_entry(t) for t in tpls]}
    name = "kramkiste-templates" if not id or not tpls else "kramkiste-template-" + re.sub(r"[^A-Za-z0-9_-]+", "-", tpls[0]["name"]).strip("-")
    return Response(json.dumps(doc, ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}.json"'})


@app.post("/templates/import")
def templates_import(c: Ctx = Depends(ctx), file: UploadFile | None = File(None), replace: str = Form("")):
    raw = file.file.read(CATALOGUE_MAX + 1) if file and file.filename else b""
    try:
        entries = _clean_entries(json.loads(raw.decode("utf-8"))) if raw and len(raw) <= CATALOGUE_MAX else []
    except (ValueError, UnicodeDecodeError):
        entries = []
    if not entries:
        return c.redirect("/templates", "No templates found in the file.")
    return c.redirect("/templates", _imported_message(c, _import_templates(c, entries, bool(replace))))


def _catalogue(c: Ctx, url: str) -> tuple[list[dict], str]:
    """The templates of a catalogue: the one that comes along, or a file on the web. (templates, error)"""
    if not url:
        return _clean_entries({"templates": template_library.library(c.t)}), ""
    if not re.match(r"^https?://", url, re.I):
        return [], c.t("The address must start with http:// or https://.")
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "kramkiste", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read(CATALOGUE_MAX + 1)
        if len(raw) > CATALOGUE_MAX:
            return [], c.t("The catalogue is too large.")
        entries = _clean_entries(json.loads(raw.decode("utf-8")))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        return [], c.t("The catalogue could not be loaded: {error}", error=str(e)[:200])
    return entries, "" if entries else c.t("No templates found in the file.")


def _preview_svg(e: dict) -> str:
    """A data address with the drawing of a catalogue template, filled with its first suggestions."""
    if not e["drawing"].strip():
        return ""
    fields = db.parse_fields(e["fields"])
    hints = {f["name"].casefold(): f["unit"] for f in fields if f["unit"]}
    pairs = [(f["name"], f["options"][0] if f["options"] and f["options"][0] != db.EMPTY_MARK else "") for f in fields]
    values = [{"name": n, "value": v, "num": num} for n, v, num, _b in db.norm_pairs([p for p in pairs if p[1]], hints)]
    try:
        svg = drawing.render(e["drawing"], values)
    except drawing.DrawingError:
        return ""
    import base64
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


@app.get("/templates/catalog")
def templates_catalog(c: Ctx = Depends(ctx), url: str = ""):
    """Templates to take over: the catalogue that comes along or one from a web address."""
    url = url.strip()
    entries, error = _catalogue(c, url)
    have = {t["name"].casefold() for t in db.templates(c.con)}
    for e in entries:
        e["exists"] = e["name"].casefold() in have
        e["preview"] = _preview_svg(e)
        e["field_names"] = [f["name"] for f in db.parse_fields(e["fields"])]
    return c.render("catalog.html", entries=entries, url=url, error=error)


@app.post("/templates/catalog")
def templates_catalog_add(c: Ctx = Depends(ctx), url: str = Form(""), names: list[str] = Form(default=[]), replace: str = Form("")):
    entries, error = _catalogue(c, url.strip())
    back = "/templates/catalog" + (f"?url={quote(url.strip())}" if url.strip() else "")
    if error:
        return c.redirect(back, error)
    chosen = {n.casefold() for n in names}
    picked = [e for e in entries if e["name"].casefold() in chosen]
    if not picked:
        return c.redirect(back, "Nothing selected.")
    return c.redirect("/templates", _imported_message(c, _import_templates(c, picked, bool(replace))))


@app.get("/templates/new")
def template_new_page(c: Ctx = Depends(ctx)):
    return c.render("vtemplates.html", page="edit", edit=None, new=1,
                    collections=c.con.execute("SELECT id, name FROM collection ORDER BY name COLLATE NOCASE").fetchall())


@app.get("/templates/{tid}")
def template_page(tid: int, c: Ctx = Depends(ctx)):
    """One template on its own page: its form, the things made from it, new from it, delete."""
    tpl = next((t for t in db.templates(c.con) if t["id"] == tid), None)
    if not tpl:
        return c.redirect("/templates", "Not found.")
    # sample values for the drawing preview: the values of a thing made from it, otherwise the first suggestions
    sample = c.con.execute("SELECT id FROM item WHERE vtemplate_id=? AND kind='thing' ORDER BY updated DESC LIMIT 1", (tid,)).fetchone()
    if sample:
        lines = [f"{p['name']}: {p['value']}" for p in db.props_of(c.con, sample["id"])]
    else:
        lines = [f"{f['name']}: {f['shown'][0] if f['shown'] else ''}".rstrip(": ") for f in tpl["fields"]]
    return c.render("vtemplates.html", page="edit", edit=tpl, new=0, drawing_examples=drawing_examples.EXAMPLES,
                    drawing_sample="\n".join(lines),
                    collections=c.con.execute("SELECT id, name FROM collection ORDER BY name COLLATE NOCASE").fetchall())


def _svg(text: str) -> Response:
    """A drawing as a picture of its own: no scripts, nothing loaded from elsewhere."""
    return Response(text, media_type="image/svg+xml",
                    headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:",
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})


def _drawing_values(c: Ctx, item_id: int) -> list[dict]:
    return [dict(r) for r in c.con.execute("SELECT name, value, num FROM prop WHERE item_id=?", (item_id,))]


@app.get("/i/{item_id}/drawing.svg")
def item_drawing(item_id: int, c: Ctx = Depends(ctx)):
    """The drawing of a thing, made from its template's drawing and its values."""
    row = c.con.execute("SELECT t.drawing FROM item i JOIN vtemplate t ON t.id=i.vtemplate_id WHERE i.id=?", (item_id,)).fetchone()
    if not row or not row["drawing"].strip():
        return Response(status_code=404)
    try:
        return _svg(drawing.render(row["drawing"], _drawing_values(c, item_id)))
    except drawing.DrawingError as e:
        return _svg(drawing.error_svg(str(e)))


@app.post("/templates/drawing-preview")
def drawing_preview(c: Ctx = Depends(ctx), code: str = Form(""), sample: str = Form(""), fields: str = Form("")):
    """Live preview in the template editor: the drawing with the sample values typed there."""
    hints = {f["name"].casefold(): f["unit"] for f in db.parse_fields(fields) if f["unit"]}
    values = [{"name": n, "value": v, "num": num} for n, v, num, _base in db.norm_pairs(db.parse_props(sample), hints)]
    try:
        return _svg(drawing.render(code, values))
    except drawing.DrawingError as e:
        return _svg(drawing.error_svg(str(e)))


@app.post("/templates")
def templates_save(c: Ctx = Depends(ctx), tid: str = Form(""), name: str = Form(""), fields: str = Form(""), pattern: str = Form(""),
                   kind: str = Form("thing"), description: str = Form(""), tags: str = Form(""), compartments: str = Form(""),
                   contents: str = Form(""), category: str = Form(""), collection_id: str = Form(""),
                   drawing_code: str | None = Form(None)):
    """One template: value fields with suggestions, a name pattern and what a new item starts with."""
    name = name.strip()
    if not name:
        return c.redirect("/templates", "A name is required.")
    data = json.dumps({"kind": kind if kind in db.KINDS else "thing", "description": description.strip(),
                       "tags": ", ".join(db.parse_tags(tags)), "category": " ".join(category.split())[:60],
                       "collection_id": int(collection_id) if collection_id.isdigit() else "",
                       "compartments": int(compartments) if compartments.isdigit() and int(compartments) else "",
                       "contents": contents.strip()}, ensure_ascii=False)
    other = c.con.execute("SELECT id FROM vtemplate WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    before = int(tid) if tid.isdigit() else (other["id"] if other else 0)
    old_category = db.template_category(c.con, before) if before else ""
    if tid.isdigit() and c.con.execute("SELECT 1 FROM vtemplate WHERE id=?", (int(tid),)).fetchone():
        if other and other["id"] != int(tid):
            return c.redirect(f"/templates/{tid}", "A template with this name exists already.")
        c.con.execute("UPDATE vtemplate SET name=?, fields=?, pattern=?, data=? WHERE id=?", (name, fields.strip(), pattern.strip(), data, int(tid)))
        template_id = int(tid)
    elif other:
        c.con.execute("UPDATE vtemplate SET fields=?, pattern=?, data=? WHERE id=?", (fields.strip(), pattern.strip(), data, other["id"]))
        template_id = other["id"]
    else:
        template_id = c.con.execute("INSERT INTO vtemplate(name,fields,pattern,data) VALUES(?,?,?,?)",
                                    (name, fields.strip(), pattern.strip(), data)).lastrowid
    if drawing_code is not None:
        c.con.execute("UPDATE vtemplate SET drawing=? WHERE id=?", (drawing_code.strip()[:60000], template_id))
    new_category = db.template_category(c.con, template_id)
    if new_category.casefold() != old_category.casefold():
        # a new category in the template: all its things get it (cleared: those that still had the old one lose it)
        for r in c.con.execute("SELECT id FROM item WHERE vtemplate_id=? AND kind='thing'", (template_id,)).fetchall():
            if new_category or db.category_of(c.con, r["id"]).casefold() == old_category.casefold():
                db.set_category(c.con, r["id"], new_category)
    n = db.apply_template_everywhere(c.con, template_id)
    return c.redirect(f"/templates/{template_id}", c.t("Saved, {n} items renamed.", n=n) if n else "Saved.")


@app.post("/i/{item_id}/savetpl")
def save_item_template(item_id: int, c: Ctx = Depends(ctx), name: str = Form("")):
    """Keep this item as a template: its values become the fields (the current value as a suggestion), kind,
    description, tags, compartments and contents are what a new item starts with."""
    it = _get_item(c, item_id)
    name = name.strip() or it["name"]
    contents, count = db.outline_of(c.con, item_id)
    data = json.dumps({"kind": it["kind"], "description": it["description"], "tags": ", ".join(db.tags_of(c.con, item_id)),
                       "category": db.category_of(c.con, item_id),
                       "compartments": count or "", "contents": contents}, ensure_ascii=False)
    base = next((t for t in db.templates(c.con) if t["id"] == it["vtemplate_id"]), None)
    known = {f["name"].casefold() for f in base["fields"]} if base else set()
    lines = ([base["text"]] if base and base["text"] else []) + [
        f"{p['name']}: {p['value']}" for p in db.props_of(c.con, item_id) if p["name"].casefold() not in known]
    c.con.execute("INSERT INTO vtemplate(name,fields,pattern,data) VALUES(?,?,?,?) "
                  "ON CONFLICT(name) DO UPDATE SET fields=excluded.fields, data=excluded.data",
                  (name, "\n".join(lines), base["pattern"] if base else "", data))
    return c.redirect(f"/i/{item_id}", c.t("Saved as template: {name}", name=name))


@app.post("/templates/{tid}/delete")
def templates_delete(tid: int, c: Ctx = Depends(ctx)):
    c.con.execute("UPDATE item SET vtemplate_id=NULL, autoname=0 WHERE vtemplate_id=?", (tid,))
    c.con.execute("DELETE FROM vtemplate WHERE id=?", (tid,))
    return c.redirect("/templates")


@app.post("/i/{item_id}/link")
def link_add(item_id: int, c: Ctx = Depends(ctx), target_id: str = Form(""), target_text: str = Form("")):
    """Free link between two objects ("belongs to"): accessory, spare part, counterpart, project."""
    _get_item(c, item_id)
    other = int(target_id) if target_id.isdigit() and db.item(c.con, int(target_id)) else None
    if not other and target_text.strip():
        hit = db.unique_hit(c.con, db.search(c.con, target_text, None, True, limit=40))
        exact = c.con.execute("SELECT id FROM item WHERE name=? COLLATE NOCASE LIMIT 2", (target_text.strip(),)).fetchall()
        other = exact[0]["id"] if len(exact) == 1 else (hit["id"] if hit else None)
    if not other or other == item_id:
        return c.redirect(f"/i/{item_id}", "The item was not found or is ambiguous.")
    db.add_link(c.con, item_id, other)
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/unlink")
def link_remove(item_id: int, c: Ctx = Depends(ctx), other: int = Form(0)):
    db.remove_link(c.con, item_id, other)
    return c.redirect(f"/i/{item_id}")


def _use_template(c: Ctx, item_id: int, template_name: str, values: list[str], follow_pattern: bool) -> bool:
    """The AI named a template for a thing: link it, keep the values under the template's names."""
    tpl = db.template_by_name(c.con, template_name)
    if not tpl:
        return False
    existing = {p["name"].casefold() for p in db.props_of(c.con, item_id)}
    db.set_props(c.con, item_id, [(n, v) for n, v in db.parse_props(values) if n.casefold() not in existing])
    db.link_template(c.con, item_id, tpl["id"], follow_pattern)
    db.apply_pattern(c.con, item_id)
    return True


@app.post("/i/{item_id}/props")
def props_add(item_id: int, c: Ctx = Depends(ctx), name: str = Form(""), value: str = Form(""), values: str = Form(""),
              tplvalues: str = Form(""), tplid: str = Form(""), unit: str = Form(""), clear: str = Form("")):
    for gone in [n.strip() for n in clear.split("\n") if n.strip()]:      # fields emptied on the page
        db.remove_prop(c.con, item_id, gone)
    link = db.URL.match(value.strip()) or (db.URL.match(name.strip()) and not value.strip())
    if link:                                    # a web address as a value: datasheet, shop, recipe
        if not value.strip():
            name, value = "", name
        taken = {p["name"].casefold() for p in db.props_of(c.con, item_id)}
        typed = " ".join(name.split())
        name, n = typed or c.t("Web link"), 1
        while not typed and name.casefold() in taken:          # several links without a name: Link, Link 2, …
            n += 1
            name = f"{c.t('Web link')} {n}"
    elif unit.strip() and value.strip() and not value.strip().endswith(unit.strip()):
        value = f"{value.strip()} {unit.strip()}"
    it = _get_item(c, item_id)
    if tplid.isdigit() and c.con.execute("SELECT 1 FROM vtemplate WHERE id=?", (int(tplid),)).fetchone():
        db.link_template(c.con, item_id, int(tplid), True if it["vtemplate_id"] != int(tplid) else bool(it["autoname"]))
    pairs = db.parse_props(values) + db.parse_props(tplvalues) + ([(" ".join(name.split()), value.strip())] if name.strip() and value.strip() else [])
    db.set_props(c.con, item_id, pairs)
    db.apply_pattern(c.con, item_id)
    if tplid.isdigit():
        db.learn_options(c.con, int(tplid), db.parse_props(tplvalues))
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/props/remove")
def props_remove(item_id: int, c: Ctx = Depends(ctx), name: str = Form("")):
    _get_item(c, item_id)
    db.remove_prop(c.con, item_id, name)
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/tags")
def tags_add(item_id: int, c: Ctx = Depends(ctx), tags: str = Form("")):
    _get_item(c, item_id)
    db.add_tags(c.con, item_id, db.parse_tags(tags))
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/tags/remove")
def tags_remove(item_id: int, c: Ctx = Depends(ctx), tag: str = Form("")):
    _get_item(c, item_id)
    db.remove_tag(c.con, item_id, tag)
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/description")
def describe_item(item_id: int, c: Ctx = Depends(ctx), description: str = Form("")):
    """The description, edited in place on the item's page."""
    it = _get_item(c, item_id)
    description = description.replace("\r\n", "\n")
    if description.strip() != (it["description"] or "").strip():
        db.update(c.con, item_id, it["kind"], it["name"], description.strip(), it["quantity"])
    if c.request.headers.get("x-fetch") == "1":
        c.con.commit()
        return JSONResponse({"ok": True})
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/rename")
def rename_item(item_id: int, c: Ctx = Depends(ctx), name: str = Form(""), stay: str = Form("")):
    it = _get_item(c, item_id)
    if name.strip():
        db.update(c.con, item_id, it["kind"], name, it["description"], it["quantity"])
        if name.strip() != it["name"]:
            c.con.execute("UPDATE item SET autoname=0 WHERE id=?", (item_id,))
    if c.request.headers.get("x-fetch") == "1":          # renamed in place: no page to load
        c.con.commit()
        return JSONResponse({"ok": True})
    return c.redirect(f"/i/{it['parent_id']}" if it["parent_id"] and not stay else f"/i/{item_id}")


def _proposal(it) -> dict | None:
    try:
        data = json.loads(it["proposal"] or "{}")
    except ValueError:
        return None
    return data if data.get("contents") else None


@app.post("/i/{item_id}/proposal")
def use_proposal(item_id: int, c: Ctx = Depends(ctx), action: str = Form("")):
    """The things the AI recognised in a container: "apply" makes them (in their compartments), anything else drops them."""
    it = _get_item(c, item_id)
    try:
        data = json.loads(it["proposal"] or "{}")
    except ValueError:
        data = {}
    c.con.execute("UPDATE item SET proposal='' WHERE id=?", (item_id,))
    if action != "apply" or not data.get("contents"):
        return c.redirect(f"/i/{item_id}")
    comps = [k for k in db.children(c.con, item_id) if k["kind"] == "compartment"]
    for n in outline.parse(data["contents"]):
        target = None
        if n["kind"] != "thing":
            m = re.match(r"^\D*(\d+)$", n["name"].strip())
            number = n.get("number") or (int(m.group(1)) if m else 0)
            target = (next((k for k in comps if k["name"].casefold() == n["name"].casefold()), None)
                      or (comps[number - 1] if 1 <= number <= len(comps) else None))
        if target:
            db.create_tree(c.con, n["children"], target["id"], True)
        else:
            db.create_tree(c.con, [n], item_id, True)
    inside = db.descendant_ids(c.con, item_id)
    for part in data.get("parts") or []:
        marks = ",".join("?" * len(inside))
        for row in c.con.execute(f"SELECT id FROM item WHERE kind='thing' AND vtemplate_id IS NULL AND name=? COLLATE NOCASE "
                                 f"AND id IN ({marks})", (str(part.get("name", "")).strip(), *inside)).fetchall():
            _use_template(c, row["id"], part.get("template", ""), part.get("values") or [], True)
    return c.redirect(f"/i/{item_id}", c.t("Things added."))


def _ai_grid(found) -> str:
    """The grid the AI saw ("8x4"), only when it matches the number of compartments."""
    cols, rows = getattr(found, "columns", 0) or 0, getattr(found, "rows", 0) or 0
    return db.norm_grid(f"{cols}x{rows}") if cols > 0 and rows > 0 and cols * rows == found.compartments else ""


@app.post("/i/{item_id}/grid")
def set_grid(item_id: int, c: Ctx = Depends(ctx), grid: str = Form(""), rotate: str = Form("")):
    """Columns x rows of the compartments ("8x4"); empty removes the grid view. A new size starts a fresh
    layout (merged compartments stay, but everything is placed in order again); rotate keeps the layout."""
    it = _get_item(c, item_id)
    if it["kind"] == "place":                       # a shelf: slots for boxes; a new size places them in order again
        db.set_grid(c.con, item_id, grid)
        c.con.execute("UPDATE item SET cell='' WHERE parent_id=? AND kind != 'thing'", (item_id,))
        return c.redirect(f"/i/{item_id}")
    comps = [k for k in db.children(c.con, item_id) if k["kind"] == "compartment"]
    lay = db.grid_layout(it, comps)
    if rotate and lay:
        db.save_layout(c.con, item_id, lay["rows"], lay["cols"], {i: (r, col, h, w) for i, (col, r, w, h) in lay["cells"].items()})
    else:
        db.set_grid(c.con, item_id, grid)
        c.con.execute("UPDATE item SET cell='' WHERE parent_id=? AND kind='compartment'", (item_id,))
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/layout")
def edit_layout(item_id: int, c: Ctx = Depends(ctx), action: str = Form(""), a: str = Form(""), b: str = Form("")):
    """Change the grid of a container: merge two compartments that together form a rectangle, split a merged
    one into single compartments again, or let two compartments of the same size change places."""
    it = _get_item(c, item_id)
    back = f"/i/{item_id}?layout=1#grid"
    comps = [k for k in db.children(c.con, item_id) if k["kind"] == "compartment"]
    lay = db.grid_layout(it, comps)
    if not lay:
        return c.redirect(f"/i/{item_id}")
    cells = lay["cells"]
    names = {k["id"]: k["name"] for k in comps}
    first = int(a) if a.isdigit() and int(a) in cells else None
    second = int(b) if b.isdigit() and int(b) in cells and b != a else None
    word = c.t("Compartment")
    if action == "split" and first:
        x, y, w, h = cells[first]
        if w * h == 1:
            return c.redirect(back, "This compartment is not merged, so there is nothing to split.")
        numbers = [int(m.group(1)) for m in (re.match(r"^\D*(\d+)$", n.strip()) for n in names.values()) if m]
        n = 0
        cells[first] = (x, y, 1, 1)
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                if (xx, yy) != (x, y):
                    n += 1
                    while n in numbers:             # numbers that became free by merging are used again
                        n += 1
                    cells[db.create(c.con, "compartment", f"{word} {n}", item_id)] = (xx, yy, 1, 1)
    elif action == "merge" and first and second:
        (ax, ay, aw, ah), (bx, by, bw, bh) = cells[first], cells[second]
        x0, y0, x1, y1 = min(ax, bx), min(ay, by), max(ax + aw, bx + bw), max(ay + ah, by + bh)
        if (x1 - x0) * (y1 - y0) != aw * ah + bw * bh:
            return c.redirect(back, "Only compartments that lie next to each other and together form a rectangle can be merged.")
        generic = re.compile(rf"^{re.escape(word)} \d+$", re.IGNORECASE)
        if generic.match(names[first]) and not generic.match(names[second]):       # keep the name that says something
            row = db.item(c.con, first)
            db.update(c.con, first, row["kind"], names[second], row["description"], row["quantity"])
        db.merge_into(c.con, first, second)
        del cells[second]
        cells[first] = (x0, y0, x1 - x0, y1 - y0)
    elif action == "swap" and first and second:
        if cells[first][2:] != cells[second][2:]:
            return c.redirect(back, "Only compartments of the same size can change places.")
        cells[first], cells[second] = cells[second][:2] + cells[first][2:], cells[first][:2] + cells[second][2:]
    else:
        return c.redirect(back)
    db.save_layout(c.con, item_id, lay["cols"], lay["rows"], cells)
    return c.redirect(back)


@app.post("/i/{item_id}/shelf")
def arrange_shelf(item_id: int, c: Ctx = Depends(ctx), a: str = Form(""), x: str = Form(""), y: str = Form("")):
    """Shelf view of a place: put box a into the slot (x, y). A box that stands there changes places with it."""
    it = _get_item(c, item_id)
    lay = db.shelf_layout(it, [k for k in db.children(c.con, item_id) if k["kind"] != "thing"])
    back = f"/i/{item_id}#shelf"
    if not lay or not (a.isdigit() and int(a) in lay["cells"] and x.isdigit() and y.isdigit()):
        return c.redirect(back)
    cells, slot = lay["cells"], (int(x), int(y))
    if not (1 <= slot[0] <= lay["cols"] and 1 <= slot[1] <= lay["rows"]):
        return c.redirect(back)
    other = next((i for i, cell in cells.items() if cell[:2] == slot), None)
    if other:
        cells[other] = cells[int(a)]
    cells[int(a)] = (*slot, 1, 1)
    db.save_layout(c.con, item_id, lay["cols"], max(lay["rows"], int(db.norm_grid(it["grid"]).split("x")[1])), cells)
    return c.redirect(back)


@app.post("/i/{item_id}/move")
def move_item(item_id: int, c: Ctx = Depends(ctx), target_id: str = Form(""),
              target_text: str = Form(""), to_top: str = Form("")):
    _get_item(c, item_id)
    target = None if to_top else _resolve_target(c, target_id, target_text)
    if not to_top and not target:
        if c.request.headers.get("x-fetch") == "1":
            return JSONResponse({"ok": False, "error": c.t("The storage location was not found or is ambiguous.")})
        return c.redirect(f"/i/{item_id}", "The storage location was not found or is ambiguous.")
    error = db.move(c.con, item_id, target)
    if c.request.headers.get("x-fetch") == "1":          # moved in the tree of places: the page reloads itself
        c.con.commit()
        return JSONResponse({"ok": not error, "error": c.t(error) if error else ""})
    return c.redirect(f"/i/{item_id}", error or "")


@app.post("/i/{item_id}/copy")
def copy_item(item_id: int, c: Ctx = Depends(ctx), contents: str = Form("")):
    """A copy of a container, compartment or place with its structure; see db.copy_item."""
    it = _get_item(c, item_id)
    new_id = db.copy_item(c.con, item_id, c.t("{name} (copy)", name=it["name"]), bool(contents))
    if not new_id:
        return c.redirect(f"/i/{item_id}")
    return c.redirect(f"/i/{new_id}", c.t("This is the copy. It has no code and no photos yet."))


@app.post("/i/{item_id}/delete")
def delete_item(item_id: int, c: Ctx = Depends(ctx)):
    it = _get_item(c, item_id)
    db.delete(c.con, item_id)
    return c.redirect(f"/i/{it['parent_id']}" if it["parent_id"] else "/",
                      c.t("{name} is in the trash and can be restored for {days} days.", name=it["name"], days=db.TRASH_DAYS))


@app.post("/i/{item_id}/favorite")
def toggle_favorite(item_id: int, c: Ctx = Depends(ctx)):
    _get_item(c, item_id)
    key = (c.user["id"], item_id)
    if c.con.execute("DELETE FROM favorite WHERE user_id=? AND item_id=?", key).rowcount == 0:
        c.con.execute("INSERT INTO favorite(user_id,item_id) VALUES(?,?)", key)
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/category")
def set_item_category(item_id: int, c: Ctx = Depends(ctx), category: str = Form("")):
    """The category of a thing: one of the list or a new name (it is created)."""
    _get_item(c, item_id)
    db.set_category(c.con, item_id, category)
    return c.redirect(f"/i/{item_id}")


@app.get("/units")
def units_page(c: Ctx = Depends(ctx)):
    defs = db.unit_defs(c.con)
    for d in defs:
        d["default_label"] = c.t(units.DEFAULT_LABELS[d["name"]]) if d["name"] in units.DEFAULT_LABELS else ""
    return c.render("units.html", defs=defs)


@app.post("/units")
def units_save(c: Ctx = Depends(ctx), uid: str = Form(""), name: str = Form(""), si: str = Form(""), aliases: str = Form(""),
               factor: str = Form(""), of_unit: str = Form(""), offset: str = Form(""), label: str = Form("")):
    """Add or change a unit; values are read again, so "20 Stück" becomes "20 Stk" once Stück is a spelling of Stk.
    With "equals" (factor and unit) it is converted: 1 Zoll = 2.54 cm."""
    name = name.strip()[:20]
    if not name:
        return c.redirect("/units", "A name is required.")
    def number(text: str) -> float | None:
        amount = units.parse(text.strip()) if text.strip() else None
        try:
            return float(text.replace(",", ".")) if text.strip() else None
        except ValueError:
            return amount.value if amount and not amount.unit else None
    factor_num, of_unit = number(factor), of_unit.strip()[:20]
    if (factor.strip() or of_unit) and (not factor_num or not of_unit or of_unit == name):
        return c.redirect("/units", "For a conversion give a number and a unit, e.g. 2.54 cm.")
    conv = (factor_num, of_unit, number(offset) or 0.0) if factor_num else (None, "", 0.0)
    aliases = ", ".join(dict.fromkeys(a for a in units.split_aliases(aliases) if a != name))
    other = c.con.execute("SELECT id FROM unit_def WHERE name=?", (name,)).fetchone()
    if uid.isdigit():
        old = c.con.execute("SELECT * FROM unit_def WHERE id=?", (int(uid),)).fetchone()
        if not old:
            return c.redirect("/units")
        if other and other["id"] != old["id"]:
            return c.redirect("/units", "This unit exists already.")
        if old["name"] != name:                   # the old name stays readable, so its values follow
            aliases = ", ".join(dict.fromkeys([*units.split_aliases(aliases), old["name"]]))
        c.con.execute("UPDATE unit_def SET name=?, si=?, aliases=?, factor=?, of_unit=?, offset=?, label=? WHERE id=?",
                      (name, 1 if si and not conv[0] else 0, aliases, *conv, " ".join(label.split())[:60], old["id"]))
    elif other:
        return c.redirect("/units", "This unit exists already.")
    else:
        pos = c.con.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM unit_def").fetchone()[0]
        c.con.execute("INSERT INTO unit_def(name, si, aliases, factor, of_unit, offset, pos, label) VALUES(?,?,?,?,?,?,?,?)",
                      (name, 1 if si and not conv[0] else 0, aliases, *conv, pos, " ".join(label.split())[:60]))
    db.load_units(c.con)
    if conv[0] and name not in units.CONVERTED:
        c.con.rollback()
        db.load_units(c.con)
        return c.redirect("/units", "For a conversion give a number and a unit, e.g. 2.54 cm.")
    db.renormalize(c.con)
    return c.redirect("/units", "Saved.")


@app.post("/units/{uid}/delete")
def units_delete(uid: int, c: Ctx = Depends(ctx)):
    c.con.execute("DELETE FROM unit_def WHERE id=?", (uid,))
    db.load_units(c.con)
    db.renormalize(c.con)
    return c.redirect("/units", "Deleted.")


@app.get("/categories")
def categories_page(c: Ctx = Depends(ctx)):
    without = c.con.execute("SELECT COUNT(*) FROM item WHERE kind='thing' AND draft=0 AND category_id IS NULL").fetchone()[0]
    return c.render("categories.html", cats=db.categories(c.con), without=without)


@app.post("/categories")
def categories_create(c: Ctx = Depends(ctx), name: str = Form("")):
    db.category_id(c.con, name)
    return c.redirect("/categories")


@app.post("/categories/{cid}/rename")
def categories_rename(cid: int, c: Ctx = Depends(ctx), name: str = Form("")):
    name = " ".join(name.split())[:60]
    other = c.con.execute("SELECT id FROM category WHERE name=? AND id!=?", (name, cid)).fetchone()
    if name and other:                     # the name exists: both become one category
        c.con.execute("UPDATE item SET category_id=? WHERE category_id=?", (other["id"], cid))
        c.con.execute("DELETE FROM category WHERE id=?", (cid,))
    elif name:
        c.con.execute("UPDATE category SET name=? WHERE id=?", (name, cid))
    for r in c.con.execute("SELECT id FROM item WHERE category_id IN (?, ?)", (cid, other["id"] if other else cid)).fetchall():
        db.refresh_search(c.con, r["id"])
    return c.redirect("/categories")


@app.post("/categories/{cid}/delete")
def categories_delete(cid: int, c: Ctx = Depends(ctx)):
    ids = [r[0] for r in c.con.execute("SELECT id FROM item WHERE category_id=?", (cid,))]
    c.con.execute("UPDATE item SET category_id=NULL WHERE category_id=?", (cid,))
    c.con.execute("DELETE FROM category WHERE id=?", (cid,))
    for i in ids:
        db.refresh_search(c.con, i)
    return c.redirect("/categories")


@app.post("/i/{item_id}/collection")
def set_item_collection(item_id: int, c: Ctx = Depends(ctx), collection_id: str = Form("")):
    """The collection of an item and everything in it; things put in later take it over."""
    _get_item(c, item_id)
    db.set_collection(c.con, item_id, int(collection_id) if collection_id.isdigit() else None)
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/photo")
def add_photo(item_id: int, c: Ctx = Depends(ctx), photo: list[UploadFile] = File(default=[])):
    _get_item(c, item_id)
    stored = _store_photos(photo)
    if not stored:
        return c.redirect(f"/i/{item_id}", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    for s_ in stored:
        c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (item_id, s_[0]))
    return c.redirect(f"/i/{item_id}")


@app.post("/photo/{photo_id}/main")
def main_photo(photo_id: int, c: Ctx = Depends(ctx)):
    """This photo represents the item in lists and comes first on its page."""
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    c.con.execute("UPDATE photo SET main=(id=?) WHERE item_id=?", (photo_id, p["item_id"]))
    return c.redirect(f"/i/{p['item_id']}")


def _contents_tree(c: Ctx, root: int) -> list[dict]:
    """Everything inside an item in tree order, for "what is here on the photo": [{id, name, kind, depth}]."""
    rows = c.con.execute("SELECT id, parent_id, kind, name FROM item WHERE draft=0 ORDER BY pos, id").fetchall()
    by_parent: dict = {}
    for r in rows:
        by_parent.setdefault(r["parent_id"], []).append(r)
    names = {r["id"]: r for r in rows}
    for s in c.con.execute("SELECT item_id, parent_id FROM stock"):            # things that also lie here
        if s["item_id"] in names:
            by_parent.setdefault(s["parent_id"], []).append(names[s["item_id"]])
    out: list[dict] = []

    def walk(parent, depth):
        for r in by_parent.get(parent, []):
            if len(out) >= 600:
                return
            out.append({"id": r["id"], "name": r["name"], "kind": r["kind"], "depth": depth})
            if depth < 30 and r["kind"] != "thing":
                walk(r["id"], depth + 1)

    walk(root, 0)
    return out


@app.get("/photo/{photo_id}/marks")
def photo_marks_page(photo_id: int, c: Ctx = Depends(ctx)):
    """Mark on a photo where the boxes and things in it are: tap the spot, pick what is there."""
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    return c.render("photo_marks.html", photo=p, owner=db.item(c.con, p["item_id"]),
                    marks=db.marks_on(c.con, photo_id), contents=_contents_tree(c, p["item_id"]))


@app.post("/photo/{photo_id}/marks")
def photo_mark_add(photo_id: int, c: Ctx = Depends(ctx), pick: str = Form(""), item_id: str = Form(""),
                   item_text: str = Form(""), x: str = Form(""), y: str = Form("")):
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    back = f"/photo/{photo_id}/marks"
    target = next((int(v) for v in (pick, item_id) if v.isdigit() and db.item(c.con, int(v))), None)
    if not target and item_text.strip():
        code = db.norm_code(item_text)
        row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone() if db.code_valid(code) else None
        hits = [h for h in db.search(c.con, item_text, None, True, limit=5)
                if h["name"].casefold() == item_text.strip().casefold()] if not (row and row["item_id"]) else []
        target = row["item_id"] if row and row["item_id"] else (hits[0]["id"] if len(hits) == 1 else None)
    try:
        fx, fy = float(x), float(y)
    except ValueError:
        return c.redirect(back)
    if not target:
        return c.redirect(back, "Nothing found.")
    db.set_mark(c.con, photo_id, target, fx, fy)
    return c.redirect(back)


@app.post("/photo/mark/{mark_id}/delete")
def photo_mark_delete(mark_id: int, c: Ctx = Depends(ctx)):
    row = c.con.execute("SELECT photo_id FROM photo_mark WHERE id=?", (mark_id,)).fetchone()
    c.con.execute("DELETE FROM photo_mark WHERE id=?", (mark_id,))
    return c.redirect(f"/photo/{row['photo_id']}/marks" if row else "/")


@app.post("/photo/{photo_id}/rotate")
def rotate_photo(photo_id: int, c: Ctx = Depends(ctx), direction: str = Form("right")):
    """Turn a photo by a quarter. The turned picture gets a new file name, so no browser shows the old one."""
    from PIL import Image, ImageOps
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    back = f"/i/{p['item_id']}"
    old = db.PHOTO_DIR / p["file"]
    try:
        with Image.open(old) as img:
            fmt = img.format
            img = ImageOps.exif_transpose(img)           # a phone's "this side up" note becomes real pixels first
            img = img.transpose(Image.Transpose.ROTATE_90 if direction == "left" else Image.Transpose.ROTATE_270)
            name = f"{uuid.uuid4().hex}.{old.suffix.lstrip('.')}"
            img.save(db.PHOTO_DIR / name, format=fmt, **({"quality": 92} if fmt in ("JPEG", "WEBP") else {}))
    except (OSError, ValueError):
        return c.redirect(back, "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    c.con.execute("UPDATE photo SET file=?, original='', crop='' WHERE id=?", (name, photo_id))
    db.turn_marks(c.con, photo_id, direction)
    c.con.commit()
    keep = db.trash_files(c.con) | db.photo_files(c.con)
    for f in (p["file"], p["original"]):
        if f and f not in keep:
            (db.PHOTO_DIR / f).unlink(missing_ok=True)
    return c.redirect(back)


def _crop_rect(text: str) -> tuple[float, float, float, float]:
    try:
        x, y, w, h = (float(v) for v in text.split(","))
        return x, y, w, h
    except ValueError:
        return 0.0, 0.0, 1.0, 1.0


@app.get("/photo/{photo_id}/crop")
def crop_page(photo_id: int, c: Ctx = Depends(ctx)):
    """Choose the part of a photo to show; the whole picture is kept."""
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    return c.render("photo_crop.html", photo=p, owner=db.item(c.con, p["item_id"]),
                    whole=p["original"] or p["file"], rect=_crop_rect(p["crop"]) if p["original"] else (0, 0, 1, 1))


@app.post("/photo/{photo_id}/crop")
def crop_photo(photo_id: int, c: Ctx = Depends(ctx), x: float = Form(0), y: float = Form(0), w: float = Form(1), h: float = Form(1),
               whole: str = Form("")):
    """Show only a part of the photo (x, y, w, h as parts of the whole picture), or the whole picture again."""
    from PIL import Image, ImageOps
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    back = f"/i/{p['item_id']}"
    source = p["original"] or p["file"]
    old_rect = _crop_rect(p["crop"]) if p["original"] else (0.0, 0.0, 1.0, 1.0)
    x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
    w, h = min(max(w, 0.0), 1.0 - x), min(max(h, 0.0), 1.0 - y)
    if whole or w < 0.02 or h < 0.02 or (w > 0.995 and h > 0.995):          # the whole photo again
        if p["original"]:
            c.con.execute("UPDATE photo SET file=?, original='', crop='' WHERE id=?", (p["original"], photo_id))
            db.crop_marks(c.con, photo_id, old_rect, (0.0, 0.0, 1.0, 1.0))
            c.con.commit()
            if p["file"] not in db.trash_files(c.con) | db.photo_files(c.con):
                (db.PHOTO_DIR / p["file"]).unlink(missing_ok=True)
        return c.redirect(back)
    try:
        with Image.open(db.PHOTO_DIR / source) as img:
            fmt = img.format
            img = ImageOps.exif_transpose(img)
            box = (round(x * img.width), round(y * img.height), round((x + w) * img.width), round((y + h) * img.height))
            part = img.crop(box)
            name = f"{uuid.uuid4().hex}.{Path(source).suffix.lstrip('.')}"
            part.save(db.PHOTO_DIR / name, format=fmt, **({"quality": 92} if fmt in ("JPEG", "WEBP") else {}))
    except (OSError, ValueError):
        return c.redirect(back, "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    c.con.execute("UPDATE photo SET file=?, original=?, crop=? WHERE id=?", (name, source, f"{x:.5f},{y:.5f},{w:.5f},{h:.5f}", photo_id))
    db.crop_marks(c.con, photo_id, old_rect, (x, y, w, h))
    c.con.commit()
    if p["original"] and p["file"] not in db.trash_files(c.con) | db.photo_files(c.con):
        (db.PHOTO_DIR / p["file"]).unlink(missing_ok=True)       # the previous part; the whole picture stays
    return c.redirect(back)


@app.post("/photo/{photo_id}/delete")
def delete_photo(photo_id: int, c: Ctx = Depends(ctx)):
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    c.con.execute("DELETE FROM photo WHERE id=?", (photo_id,))
    (db.PHOTO_DIR / p["file"]).unlink(missing_ok=True)
    return c.redirect(f"/i/{p['item_id']}")


@app.post("/i/{item_id}/code")
def add_code(item_id: int, c: Ctx = Depends(ctx), code: str = Form("")):
    _get_item(c, item_id)
    if not code.strip():
        new = db.new_codes(c.con, 1)[0]
        db.assign_code(c.con, new, item_id)
        return c.redirect(f"/i/{item_id}")
    code = db.norm_code(code)
    taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
    if not db.code_valid(code) or (taken and taken["item_id"] not in (None, item_id)):
        return c.redirect(f"/i/{item_id}", "This code is invalid or already in use.")
    db.assign_code(c.con, code, item_id)
    return c.redirect(f"/i/{item_id}")


@app.post("/i/{item_id}/code/{code}/remove")
def remove_code(item_id: int, code: str, c: Ctx = Depends(ctx)):
    c.con.execute("UPDATE code SET item_id=NULL WHERE code=? AND item_id=?", (code, item_id))
    return c.redirect(f"/i/{item_id}")


# ---------------------------------------------------------------- codes and QR

@app.get("/scan/result")
def scan_result(c: Ctx = Depends(ctx), value: str = "", kk: int = 0):
    """What a scan read: a Kramkiste code opens its item, a barcode the thing that carries it as a value;
    anything unknown is shown with ways to go on."""
    value = value.strip()
    if not value:
        return c.redirect("/scan")
    code = db.norm_code(value)
    if db.code_valid(code) and (kk or c.con.execute("SELECT 1 FROM code WHERE code=?", (code,)).fetchone()):
        return c.redirect(f"/c/{code}")
    rows = c.con.execute("SELECT DISTINCT i.* FROM item i JOIN prop p ON p.item_id=i.id WHERE p.value=? COLLATE NOCASE "
                         "ORDER BY i.name LIMIT 30", (value,)).fetchall()
    if len(rows) == 1:
        return c.redirect(f"/i/{rows[0]['id']}")
    hits = [db._hit(c.con, r) for r in rows] or db.search(c.con, value, c.user["id"], True, limit=20)
    return c.render("scan_result.html", value=value, hits=hits, mode="barcode", photo="", found=None, verdict=None, chr10="\n")


@app.post("/scan/assign")
def scan_assign(c: Ctx = Depends(ctx), value: str = Form(""), target_id: str = Form(""), target_text: str = Form("")):
    """Remember a scanned barcode on an existing item, so the next scan opens it."""
    target = _resolve_target(c, target_id, target_text)
    if not target or not value.strip():
        return c.redirect("/scan/result?value=" + quote(value), "The item was not found or is ambiguous.")
    db.set_props(c.con, target, [(c.t("Barcode"), value.strip())])
    return c.redirect(f"/i/{target}")


@app.post("/scan/analyze")
def scan_analyze(c: Ctx = Depends(ctx), photo: UploadFile = File(None)):
    """Photo of anything: the AI says what it is and reads the writing on it, then the inventory is
    checked for it. The result says whether it is already there and offers to create it otherwise."""
    stored = _store_photo(photo)
    if not stored:
        return c.redirect("/scan", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    if not ai.enabled():
        return c.redirect("/scan", "AI is not set up.")
    name, data, media = stored
    language = i18n.ai_language(c.locale)
    verdict = None
    try:
        found = ai.recognize([(data, media)], language, value_names=_value_names(c), templates=db.templates(c.con), categories=[x["name"] for x in db.categories(c.con)])
        text = found.visible_text.strip()
        hits = db.search(c.con, text, c.user["id"], True, limit=5) if text else []
        seen = {h["id"] for h in hits}
        hits += [h for h in db.similar(c.con, [found.name, *found.search_terms]) if h["id"] not in seen]
        if hits:
            m = ai.match(found, hits, language)
            verdict = {"verdict": m.verdict, "item_id": m.item_id, "reason": m.reason}
            hits.sort(key=lambda h: h["id"] != m.item_id)
    except ai.AIError as e:
        return c.redirect("/scan", c.t(str(e)))
    return c.render("scan_result.html", value=text, hits=hits[:20], mode="ai", photo=name, found=found, verdict=verdict, chr10="\n")


@app.get("/c/{code}")
def open_code(code: str, c: Ctx = Depends(ctx)):
    code = db.norm_code(code)
    if not db.code_valid(code):
        return c.redirect("/scan", "This is not a valid code.")
    row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
    if row and row["item_id"]:
        return c.redirect(f"/i/{row['item_id']}")
    return c.render("code_free.html", code=code, known=row is not None)


@app.post("/c/{code}/assign")
def assign_free_code(code: str, c: Ctx = Depends(ctx), target_id: str = Form(""),
                     target_text: str = Form("")):
    code = db.norm_code(code)
    target = _resolve_target(c, target_id, target_text)
    if not db.code_valid(code) or not target:
        return c.redirect(f"/c/{code}", "The item was not found or is ambiguous.")
    db.assign_code(c.con, code, target)
    return c.redirect(f"/i/{target}")


@app.get("/labels/preview.svg")
def label_preview(layout: str = "notes", mark: str = "k", c: Ctx = Depends(ctx)):
    return Response(labels.preview_svg(layout, mark == "k"), media_type="image/svg+xml")


@app.get("/qr/{code}.svg")
def qr_image(code: str, c: Ctx = Depends(ctx)):
    code = db.norm_code(code)
    if not db.code_valid(code):
        return Response(status_code=404)
    return Response(labels.qr_svg(labels.code_uri(db.instance_id(c.con), code)), media_type="image/svg+xml")


@app.get("/scan")
def scan_page(c: Ctx = Depends(ctx)):
    return c.render("scan.html", instance_id=db.instance_id(c.con))


# ----------------------------------------------------------------------- labels

@app.get("/labels")
def labels_page(c: Ctx = Depends(ctx), item: int = 0, children: int = 0, edit: int = 0):
    selected = []
    if item and db.item(c.con, item):
        selected = db.children(c.con, item) if children else [db.item(c.con, item)]
    return c.render(
        "labels.html", selected=selected,
        formats=c.con.execute("SELECT * FROM label_format ORDER BY id").fetchall(),
        edit=c.con.execute("SELECT * FROM label_format WHERE id=?", (edit,)).fetchone(),
        free=c.con.execute("SELECT COUNT(*) FROM code WHERE item_id IS NULL").fetchone()[0],
        instance_id=db.instance_id(c.con),
    )


@app.post("/labels/pdf")
def labels_pdf(c: Ctx = Depends(ctx), format_id: int = Form(), count: str = Form(""), pages: str = Form("1"),
               skip: int = Form(0), items: str = Form(""), source: str = Form("new"),
               with_name: str = Form(""), layout: str = Form("notes"), mark: str = Form("k")):
    fmt = c.con.execute("SELECT * FROM label_format WHERE id=?", (format_id,)).fetchone()
    if not fmt:
        return c.redirect("/labels", "Unknown label format.")
    pairs: list[tuple[str, str]] = []
    ids = [int(i) for i in items.split(",") if i.isdigit()]
    if ids:
        for i in ids:
            it = db.item(c.con, i)
            if it:
                pairs.append((db.ensure_code(c.con, i), it["name"] if with_name else ""))
    else:
        # No exact number given: fill whole pages, taking the used positions on the first sheet into account.
        size = labels.per_page(fmt, layout)
        if count.strip().isdigit() and int(count) > 0:
            wanted = int(count)
        else:
            n_pages = int(pages) if pages.strip().isdigit() and int(pages) > 0 else 1
            wanted = max(1, n_pages * size - max(0, skip) % size)
        wanted = min(wanted, 5000)
        if source == "free":
            # Unused codes first (they were generated before but never attached), new ones fill up.
            pairs = [(r["code"], "") for r in c.con.execute(
                "SELECT code FROM code WHERE item_id IS NULL ORDER BY created, code LIMIT ?", (wanted,))]
        pairs += [(code, "") for code in db.new_codes(c.con, wanted - len(pairs))]
    if not pairs:
        return c.redirect("/labels", "There is nothing to print.")
    pdf = labels.sheet_pdf(fmt, pairs, db.instance_id(c.con), skip, layout, mark == "k")
    c.con.commit()
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="labels.pdf"'})


@app.post("/labels/unused/delete")
def delete_unused_codes(c: Ctx = Depends(ctx)):
    n = c.con.execute("DELETE FROM code WHERE item_id IS NULL").rowcount
    return c.redirect("/labels", c.t("{n} unused codes deleted.", n=n))


@app.post("/labels/format")
def save_format(c: Ctx = Depends(ctx), format_id: str = Form(""), name: str = Form(),
                page_w: float = Form(), page_h: float = Form(), margin_left: float = Form(),
                margin_top: float = Form(), cols: int = Form(), rows: int = Form(),
                width: float = Form(), height: float = Form(), gap_x: float = Form(0),
                gap_y: float = Form(0), cut_lines: str = Form("")):
    values = (name.strip() or "?", page_w, page_h, margin_left, margin_top, max(1, cols),
              max(1, rows), width, height, gap_x, gap_y, 1 if cut_lines else 0)
    if min(page_w, page_h, width, height) <= 0:
        return c.redirect("/labels", "Sizes must be greater than zero.")
    if format_id.isdigit():
        c.con.execute(
            "UPDATE label_format SET name=?,page_w=?,page_h=?,margin_left=?,margin_top=?,cols=?,"
            "rows=?,width=?,height=?,gap_x=?,gap_y=?,cut_lines=? WHERE id=?", (*values, int(format_id)))
    else:
        c.con.execute(
            "INSERT INTO label_format(name,page_w,page_h,margin_left,margin_top,cols,rows,width,"
            "height,gap_x,gap_y,cut_lines) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", values)
    return c.redirect("/labels")


@app.post("/labels/format/{format_id}/delete")
def delete_format(format_id: int, c: Ctx = Depends(ctx)):
    c.con.execute("DELETE FROM label_format WHERE id=?", (format_id,))
    return c.redirect("/labels")


# ------------------------------------------------------------------ collections

@app.get("/collections")
def collections_page(c: Ctx = Depends(ctx)):
    rows = c.con.execute(
        "SELECT c.*, COALESCE(NULLIF(u.display_name, ''), u.name) AS owner, "
        "(SELECT COUNT(*) FROM item i WHERE i.collection_id=c.id) AS items, "
        "EXISTS(SELECT 1 FROM hidden h WHERE h.collection_id=c.id AND h.user_id=?) AS is_hidden "
        "FROM collection c LEFT JOIN users u ON u.id=c.owner_id ORDER BY c.name",
        (c.user["id"],)).fetchall()
    return c.render("collections.html", collections=rows)


@app.post("/collections")
def create_collection(c: Ctx = Depends(ctx), name: str = Form()):
    if name.strip():
        c.con.execute("INSERT INTO collection(name,owner_id) VALUES(?,?)", (name.strip(), c.user["id"]))
    return c.redirect("/collections")


@app.post("/collections/{cid}/toggle")
def toggle_collection(cid: int, c: Ctx = Depends(ctx)):
    key = (c.user["id"], cid)
    if c.con.execute("DELETE FROM hidden WHERE user_id=? AND collection_id=?", key).rowcount == 0:
        c.con.execute("INSERT OR IGNORE INTO hidden(user_id,collection_id) VALUES(?,?)", key)
    return c.redirect("/collections")


@app.post("/collections/{cid}/rename")
def rename_collection(cid: int, c: Ctx = Depends(ctx), name: str = Form()):
    if name.strip():
        c.con.execute("UPDATE collection SET name=? WHERE id=?", (name.strip(), cid))
    return c.redirect("/collections")


@app.post("/collections/{cid}/fields")
def collection_fields_save(cid: int, c: Ctx = Depends(ctx), fields: str | None = Form(None), repeat_fields: str | None = Form(None)):
    """The fields every thing of this collection has (plug, battery …) and its tables (one row per supplier …)."""
    if fields is not None:
        c.con.execute("UPDATE collection SET fields=? WHERE id=?", (fields.strip(), cid))
    if repeat_fields is not None:
        c.con.execute("UPDATE collection SET repeat_fields=? WHERE id=?", (repeat_fields.strip(), cid))
    return c.redirect("/collections", "Saved.")


@app.post("/collections/{cid}/delete")
def delete_collection(cid: int, c: Ctx = Depends(ctx)):
    # Items stay; they just no longer belong to a collection.
    c.con.execute("DELETE FROM collection WHERE id=?", (cid,))
    return c.redirect("/collections")


# --------------------------------------------------------------------- settings

@app.get("/settings")
def settings_page(c: Ctx = Depends(ctx)):
    return c.render(
        "settings.html", locales=i18n.locales(),
        users=c.con.execute("SELECT id,name,display_name,admin,locale FROM users ORDER BY name").fetchall(),
        instance_id=db.instance_id(c.con), aliases=", ".join(db.instance_aliases(c.con)),
        code_length=db.setting(c.con, "code_length", "4"), ai_model=ai.MODEL,
    )


@app.post("/settings/profile")
def save_profile(c: Ctx = Depends(ctx), locale: str = Form("en"), password: str = Form(""), theme: str = Form(""),
                 display_name: str = Form("")):
    if display_name.strip():
        c.con.execute("UPDATE users SET display_name=? WHERE id=?", (" ".join(display_name.split())[:60], c.user["id"]))
    if locale in i18n.locales():
        c.con.execute("UPDATE users SET locale=? WHERE id=?", (locale, c.user["id"]))
    if theme in THEMES:
        c.con.execute("UPDATE users SET theme=? WHERE id=?", (theme, c.user["id"]))
    if password:
        if len(password) < 6:
            return c.redirect("/settings", "Name and a password of at least 6 characters are required.")
        c.con.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(password), c.user["id"]))
    return c.redirect("/settings", "Saved.")


@app.post("/settings/system")
def save_system(c: Ctx = Depends(admin_ctx), instance_id: str = Form(""), code_length: int = Form(4), aliases: str = Form("")):
    wanted = db.norm_code(instance_id)
    old = db.instance_id(c.con)
    if wanted and db.code_valid(wanted) and wanted != old:
        db.set_setting(c.con, "instance_id", wanted)
        aliases += " " + old            # labels printed with the old ID keep working
    db.set_setting(c.con, "instance_aliases", aliases)
    db.set_setting(c.con, "instance_aliases", ", ".join(db.instance_aliases(c.con)))
    db.set_setting(c.con, "code_length", str(max(3, min(code_length, 8))))
    return c.redirect("/settings", "Saved.")


@app.post("/settings/users")
def create_user(c: Ctx = Depends(admin_ctx), name: str = Form(), password: str = Form(),
                locale: str = Form("en"), admin: str = Form(""), display_name: str = Form("")):
    if not name.strip() or len(password) < 6:
        return c.redirect("/settings", "Name and a password of at least 6 characters are required.")
    if c.con.execute("SELECT 1 FROM users WHERE name=? COLLATE NOCASE", (name.strip(),)).fetchone():
        return c.redirect("/settings", "This name is already taken.")
    name = name.strip()
    shown = " ".join(display_name.split())[:60] or name[:1].upper() + name[1:]
    c.con.execute("INSERT INTO users(name,pw,admin,locale,display_name) VALUES(?,?,?,?,?)",
                  (name, hash_pw(password), 1 if admin else 0, locale, shown))
    return c.redirect("/settings", "Saved.")


@app.post("/settings/users/{uid}/password")
def reset_password(uid: int, c: Ctx = Depends(admin_ctx), password: str = Form()):
    if len(password) < 6:
        return c.redirect("/settings", "Name and a password of at least 6 characters are required.")
    c.con.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(password), uid))
    c.con.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    return c.redirect("/settings", "Saved.")


@app.post("/settings/users/{uid}/delete")
def delete_user(uid: int, c: Ctx = Depends(admin_ctx)):
    if uid != c.user["id"]:
        c.con.execute("DELETE FROM users WHERE id=?", (uid,))
    return c.redirect("/settings")


# --------------------------------------------------------------------------- AI

@app.post("/api/structure")
def api_structure(c: Ctx = Depends(ctx), text: str = Form(""), photo: list[UploadFile] = File(default=[])):
    """Free text and/or photos -> form fields. The browser fills the form; the photos are stored
    (returned as "photos") and attached when the form is saved."""
    if not ai.enabled():
        return JSONResponse({"error": c.t("AI is not set up.")}, status_code=503)
    stored = _store_photos(photo)
    if not text.strip() and not stored:
        return JSONResponse({"error": c.t("A name or description is required.")}, status_code=400)
    try:
        if stored:
            found = ai.recognize([(d, t) for _n, d, t in stored], i18n.ai_language(c.locale), text, value_names=_value_names(c), templates=db.templates(c.con), categories=[x["name"] for x in db.categories(c.con)])
            result = found.model_dump(exclude={"search_terms"})
            if found.visible_text and found.visible_text.lower() not in found.description.lower():
                result["description"] = (found.description + "\n" + found.visible_text).strip()
            result["photos"] = [n for n, _d, _t in stored]
            return result
        return ai.structure(text.strip()[:6000], i18n.ai_language(c.locale)).model_dump()
    except ai.AIError as e:
        return JSONResponse({"error": c.t(str(e))}, status_code=502)


@app.get("/assistant")
def assistant_start(c: Ctx = Depends(ctx), kind: str = "", code: str = "", parent_id: str = ""):
    """Start page: photo, gallery or text."""
    carry = {k: v for k, v in (("code", code), ("parent_id", parent_id)) if v.strip()}
    return c.render("assistant_start.html", carry=carry, kind=kind if kind in ("place", "container", "thing") else "")


@app.post("/assistant")
def assistant_step(c: Ctx = Depends(ctx), photo: list[UploadFile] = File(default=[]), text: str = Form(""),
                   kind: str = Form(""), code: str = Form(""), parent_id: str = Form(""), parent_text: str = Form("")):
    """The first photo creates a draft item at once (so it can be finished on another device). The page
    then asks for more photos and a hint; "Finish" lets the AI fill the draft (/i/{id}/recognize)."""
    stored = _store_photos(photo)
    if not stored and not text.strip():
        return c.redirect("/assistant", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    series = c.series()
    new_id = _create_draft(c, kind, code, _resolve_target(c, parent_id, parent_text) or (series["id"] if series else None))
    if kind in db.KINDS:                            # chosen on the start page: the AI keeps it
        c.con.execute("UPDATE item SET kindset=1 WHERE id=?", (new_id,))
    if text.strip():
        c.con.execute("UPDATE item SET description=? WHERE id=?", (text.strip(), new_id))
        db.refresh_search(c.con, new_id)
    for n, _d, _t in stored:
        c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (new_id, n))
    if series:      # no questions in between: straight on to the next one
        count = c.con.execute("SELECT COUNT(*) FROM item WHERE draft=1 AND parent_id=?", (series["id"],)).fetchone()[0]
        return c.redirect("/assistant", c.t("Saved as draft no. {n} in {place}. Next one.", n=count, place=series["name"]))
    return c.render("assistant.html", item=db.item(c.con, new_id), photos=[n for n, _d, _t in stored],
                    code=(db.codes_of(c.con, new_id) or [""])[0])


def _create_draft(c: Ctx, kind: str = "", code: str = "", parent: int | None = None) -> int:
    kind = kind if kind in db.KINDS else "thing"
    name = f"{c.t('Draft')} {time.strftime('%d.%m. %H:%M')}"
    new_id = db.create(c.con, kind, name, parent, "", "")
    c.con.execute("UPDATE item SET draft=1 WHERE id=?", (new_id,))
    code = db.norm_code(code) if code.strip() else ""
    if code and db.code_valid(code):
        taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
        if not (taken and taken["item_id"]):
            db.assign_code(c.con, code, new_id)
    return new_id


@app.get("/drafts")
def drafts_page(c: Ctx = Depends(ctx)):
    rows = c.con.execute("SELECT i.*, (SELECT file FROM photo p WHERE p.item_id=i.id ORDER BY p.main DESC, p.id LIMIT 1) AS image "
                         "FROM item i WHERE draft=1 ORDER BY id").fetchall()
    places = [db.path_text(c.con, r["id"], True) for r in c.con.execute("SELECT id FROM item WHERE kind!='thing' AND draft=0 ORDER BY id")]
    return c.render("drafts.html", drafts=[db._hit(c.con, r) for r in rows], places=sorted(places, key=str.lower))


@app.post("/drafts")
async def drafts_save(c: Ctx = Depends(ctx)):
    """The drafts table: name, kind, quantity, template and place of every row at once."""
    form = await c.request.form()
    finish_all = bool(form.get("finish_all"))
    saved = finished = 0
    problems: list[str] = []
    for raw in form.getlist("ids"):
        it = db.item(c.con, int(raw)) if str(raw).isdigit() else None
        if not it or not it["draft"]:
            continue
        get = lambda key: str(form.get(f"{key}_{it['id']}", "")).strip()
        name, kind, qty = get("name") or it["name"], get("kind") or it["kind"], get("qty")
        if (name, kind, qty) != (it["name"], it["kind"], it["quantity"]):
            db.update(c.con, it["id"], kind, name, it["description"], qty)
            if name != it["name"]:
                c.con.execute("UPDATE item SET autoname=0 WHERE id=?", (it["id"],))
            saved += 1
        tpl = get("tpl")
        if tpl.isdigit() and int(tpl) != (it["vtemplate_id"] or 0):
            db.link_template(c.con, it["id"], int(tpl), False)
        if get("place"):
            target = _resolve_target(c, "", get("place"))
            error = db.move(c.con, it["id"], target) if target else "?"
            if error:
                problems.append(name)
        if (finish_all or get("done")) and name not in problems:
            c.con.execute("UPDATE item SET draft=0 WHERE id=?", (it["id"],))
            finished += 1
    msg = c.t("{saved} changed, {finished} finished.", saved=saved, finished=finished)
    if problems:
        msg += " " + c.t("Place not found for: {names}", names=", ".join(problems))
    return c.redirect("/drafts" if c.con.execute("SELECT 1 FROM item WHERE draft=1").fetchone() else "/", msg)


@app.post("/series/start")
def series_start(c: Ctx = Depends(ctx), item_id: int = Form(0)):
    it = _get_item(c, item_id)
    if it["kind"] == "thing":
        return c.redirect(f"/i/{item_id}")
    response = c.redirect("/assistant")
    response.set_cookie("series", str(item_id), max_age=43200, samesite="lax")
    return response


@app.post("/series/stop")
def series_stop(c: Ctx = Depends(ctx)):
    series = c.series()
    response = c.redirect(f"/i/{series['id']}" if series else "/")
    response.delete_cookie("series")
    return response


@app.post("/i/{item_id}/min")
def set_minimum(item_id: int, c: Ctx = Depends(ctx), value: str = Form("")):
    _get_item(c, item_id)
    value = value.strip()
    if value and db.number(value) is None:
        return c.redirect(f"/i/{item_id}", "Enter a number greater than zero.")
    c.con.execute("UPDATE item SET min_quantity=? WHERE id=?", (value, item_id))
    return c.redirect(f"/i/{item_id}")


@app.get("/low")
def low_page(c: Ctx = Depends(ctx), tag: list[str] = Query(default=[]), tpl: list[int] = Query(default=[])):
    """The shopping list: per collection what is below its minimum and what will be soon; it can be narrowed
    to tags and templates (a thing from the template "Resistor" need not carry a tag)."""
    groups = db.shopping_list(c.con, user_id=c.user["id"])
    names = {t["id"]: t["name"] for t in db.templates(c.con)}
    tag_count: dict[str, int] = {}
    tpl_count: dict[int, int] = {}
    for g in groups:
        for d in g["low"] + g["soon"]:
            for t in d["tags"]:
                tag_count[t] = tag_count.get(t, 0) + 1
            if d.get("vtemplate_id") in names:
                tpl_count[d["vtemplate_id"]] = tpl_count.get(d["vtemplate_id"], 0) + 1
    picked_tags = {t.casefold() for t in tag}

    def wanted(d: dict) -> bool:
        if picked_tags and not picked_tags & {t.casefold() for t in d["tags"]}:
            return False
        return not tpl or d.get("vtemplate_id") in tpl

    shown = []
    for g in groups:
        g = dict(g, low=[d for d in g["low"] if wanted(d)], soon=[d for d in g["soon"] if wanted(d)])
        if g["low"] or g["soon"]:
            shown.append(g)

    def toggle(key: str, value, chosen: list) -> str:
        rest_tags = [t for t in tag if not (key == "tag" and t == value)] + ([value] if key == "tag" and value not in tag else [])
        rest_tpls = [t for t in tpl if not (key == "tpl" and t == value)] + ([value] if key == "tpl" and value not in tpl else [])
        query = urlencode([("tag", t) for t in rest_tags] + [("tpl", t) for t in rest_tpls])
        return "/low" + (f"?{query}" if query else "")

    tag_chips = [{"label": t, "n": n, "on": t in tag, "href": toggle("tag", t, tag)}
                 for t, n in sorted(tag_count.items(), key=lambda x: (-x[1], x[0].casefold()))]
    tpl_chips = [{"label": names[i], "n": n, "on": i in tpl, "href": toggle("tpl", i, tpl)}
                 for i, n in sorted(tpl_count.items(), key=lambda x: (-x[1], names[x[0]].casefold()))]
    return c.render("low.html", groups=shown, tag_chips=tag_chips, tpl_chips=tpl_chips, filtered=bool(tag or tpl),
                    on_list=db.shop_open(c.con), back=str(c.request.url.path) + (f"?{c.request.url.query}" if c.request.url.query else ""))


def _back(url: str, fallback: str) -> str:
    """Only addresses of this app."""
    return url if url.startswith("/") and not url.startswith("//") else fallback


@app.get("/shopping")
def shopping_page(c: Ctx = Depends(ctx), c_: int = Query(-1, alias="c")):
    """One shopping list per collection; the chosen one is shown (first with something open)."""
    lists = db.shop_lists(c.con, user_id=c.user["id"])
    current = next((l for l in lists if l["id"] == c_), None) or next((l for l in lists if l["open"]), None) \
        or next((l for l in lists if l["entries"]), None) or (lists[0] if lists else None)
    return c.render("shopping.html", lists=lists, current=current)


@app.post("/shopping/add")
def shopping_add(c: Ctx = Depends(ctx), name: str = Form(""), collection: int = Form(0), quantity: str = Form(""),
                 item_id: int = Form(0), back: str = Form("")):
    entry = db.shop_add(c.con, name, collection or None, quantity, item_id or None)
    if not entry:
        return c.redirect(_back(back, "/shopping"))
    row = c.con.execute("SELECT collection_id, name FROM shop WHERE id=?", (entry,)).fetchone()
    if item_id:
        db.log(c.con, item_id, "shopping", quantity, row["name"])
    if back:
        return c.redirect(_back(back, "/shopping"), "Put on the shopping list.")
    return c.redirect(f"/shopping?c={row['collection_id'] or 0}")


@app.post("/shopping/{entry_id}/done")
def shopping_done(entry_id: int, c: Ctx = Depends(ctx), done: str = Form("")):
    c.con.execute("UPDATE shop SET done=? WHERE id=?", (1 if done else 0, entry_id))
    c.con.commit()
    return {"ok": True}


@app.post("/shopping/{entry_id}/quantity")
def shopping_quantity(entry_id: int, c: Ctx = Depends(ctx), quantity: str = Form("")):
    c.con.execute("UPDATE shop SET quantity=? WHERE id=?", (quantity.strip()[:40], entry_id))
    c.con.commit()
    return {"ok": True}


@app.post("/shopping/{entry_id}/delete")
def shopping_delete(entry_id: int, c: Ctx = Depends(ctx)):
    row = c.con.execute("SELECT collection_id FROM shop WHERE id=?", (entry_id,)).fetchone()
    c.con.execute("DELETE FROM shop WHERE id=?", (entry_id,))
    return c.redirect(f"/shopping?c={(row['collection_id'] or 0) if row else 0}")


@app.post("/shopping/clear")
def shopping_clear(c: Ctx = Depends(ctx), collection: int = Form(0)):
    """Take the bought entries off a list."""
    if collection:
        c.con.execute("DELETE FROM shop WHERE done=1 AND collection_id=?", (collection,))
    else:
        c.con.execute("DELETE FROM shop WHERE done=1 AND collection_id IS NULL")
    return c.redirect(f"/shopping?c={collection}")


@app.get("/history")
def history_page(c: Ctx = Depends(ctx)):
    rows = c.con.execute("SELECT l.id, datetime(l.ts,'localtime') AS at, l.user, l.item_id, l.name, l.action, l.detail, "
                         "(SELECT 1 FROM item i WHERE i.id=l.item_id) AS alive FROM log l ORDER BY l.id DESC LIMIT 300").fetchall()
    return c.render("history.html", rows=rows)


@app.get("/trash")
def trash_page(c: Ctx = Depends(ctx)):
    rows = c.con.execute("SELECT id, datetime(ts,'localtime') AS at, user, name, kind, count FROM trash ORDER BY id DESC").fetchall()
    return c.render("trash.html", rows=rows, days=db.TRASH_DAYS)


@app.post("/trash/{trash_id}/restore")
def trash_restore(trash_id: int, c: Ctx = Depends(ctx)):
    new_id = db.restore(c.con, trash_id)
    return c.redirect(f"/i/{new_id}" if new_id else "/trash", "Restored." if new_id else "")


@app.post("/trash/{trash_id}/delete")
def trash_delete(trash_id: int, c: Ctx = Depends(ctx)):
    db.purge_trash(c.con, trash_id)
    return c.redirect("/trash")


def _export_rows(c: Ctx) -> list[dict]:
    out = []
    for r in c.con.execute("SELECT * FROM item ORDER BY id"):
        hit = db._hit(c.con, r)
        out.append({
            "id": r["id"], "kind": r["kind"], "name": r["name"], "quantity": hit["quantity"], "minimum": r["min_quantity"],
            "path": hit["path"], "also_in": hit.get("also", []), "parent_id": r["parent_id"], "draft": bool(r["draft"]),
            "description": r["description"], "tags": db.tags_of(c.con, r["id"]),
            "values": {p["name"]: p["value"] for p in db.props_of(c.con, r["id"])},
            "places": [{"parent_id": s["parent_id"], "path": s["path"], "quantity": s["quantity"]} for s in db.stocks(c.con, r["id"])]
            if r["kind"] == "thing" else [],
            "codes": db.codes_of(c.con, r["id"]), "belongs_to": [h["id"] for h in db.links_of(c.con, r["id"])],
            "template": r["vtemplate_id"],
            "photos": [p["file"] for p in c.con.execute("SELECT file FROM photo WHERE item_id=? ORDER BY main DESC, id", (r["id"],))],
            "created": r["created"], "updated": r["updated"],
        })
    return out


@app.get("/export.json")
def export_json(c: Ctx = Depends(ctx)):
    data = {"app": "kramkiste", "instance": db.instance_id(c.con), "exported": time.strftime("%Y-%m-%d %H:%M:%S"),
            "items": _export_rows(c), "templates": db.templates(c.con)}
    return Response(json.dumps(data, ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="kramkiste-{time.strftime("%Y%m%d")}.json"'})


@app.get("/export.csv")
def export_csv(c: Ctx = Depends(ctx)):
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["id", "kind", "name", "quantity", "minimum", "place", "also in", "tags", "values", "codes", "description"])
    for r in _export_rows(c):
        w.writerow([r["id"], r["kind"], r["name"], r["quantity"], r["minimum"], r["path"], " | ".join(r["also_in"]), ", ".join(r["tags"]),
                    "; ".join(f"{k}: {v}" for k, v in r["values"].items()), ", ".join(r["codes"]), r["description"]])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="kramkiste-{time.strftime("%Y%m%d")}.csv"'})


@app.get("/backup.zip")
def backup_zip(c: Ctx = Depends(admin_ctx)):
    """Everything in one file: a consistent copy of the database, all photos and attached files."""
    c.con.commit()
    snapshot = db.backup_database(force=True)
    handle = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    handle.close()
    with zipfile.ZipFile(handle.name, "w", zipfile.ZIP_STORED) as z:
        z.write(snapshot, "kramkiste.db")
        for f in sorted(db.PHOTO_DIR.iterdir()):
            if f.is_file():
                z.write(f, f"photos/{f.name}")
        for f in sorted(db.FILE_DIR.iterdir()):
            if f.is_file():
                z.write(f, f"files/{f.name}")
    return FileResponse(handle.name, media_type="application/zip", filename=f"kramkiste-backup-{time.strftime('%Y%m%d-%H%M')}.zip",
                        background=BackgroundTask(os.unlink, handle.name))


ASK_LINES = 400


@app.get("/ask")
def ask_page(c: Ctx = Depends(ctx), q: str = ""):
    """A question in plain words ("do I still have 10k pots?"), answered by the AI from the inventory."""
    q = q.strip()
    answer, hits, error, bookings = "", [], "", []
    if q and not ai.enabled():
        error = c.t("AI is not set up.")
    elif q:
        rows = c.con.execute("SELECT * FROM item WHERE draft=0 AND kind!='compartment' ORDER BY id").fetchall()
        if len(rows) > ASK_LINES:       # large inventory: only what the words of the question point to
            found = db.search(c.con, q, None, True, limit=150) + db.similar(c.con, [q], limit=ASK_LINES)
            ids = list(dict.fromkeys(h["id"] for h in found))[:ASK_LINES]
            rows = [db.item(c.con, i) for i in ids]
        lines = []
        for r in rows:
            h = db._hit(c.con, r)
            # where it lies, with ids, so the answer can link boxes, compartments and places
            parents = [r["parent_id"], *[s[0] for s in c.con.execute("SELECT parent_id FROM stock WHERE item_id=?", (r["id"],))]]
            where = " + ".join(" › ".join(f"{p['name']}#{p['id']}" for p in reversed(db.path(c.con, pid))) for pid in parents if pid)
            values = ", ".join(f"{p['name']} {p['value']}" for p in db.props_of(c.con, r["id"]))
            stock = "; ".join(f"{s['parent_id']}: {s['quantity'] or '?'} @ {s['path']}" for s in db.stocks(c.con, r["id"])) if r["kind"] == "thing" else ""
            lines.append(f"{r['id']} | {r['kind']} | {r['name']} | {h['quantity']} | {where} | {values} | {', '.join(db.tags_of(c.con, r['id']))} | {stock}")
        try:
            result = ai.answer(q, "\n".join(lines), i18n.ai_language(c.locale))
            answer = _linked_answer(c, result.answer)
            hits = [db._hit(c.con, it) for it in (db.item(c.con, i) for i in result.item_ids[:8]) if it]
            bookings = [b for b in (_booking(c, x.item_id, x.place_id, x.delta) for x in result.bookings[:10]) if b]
        except ai.AIError as e:
            error = c.t(str(e))
    return c.render("ask.html", q=q, answer=answer, hits=hits, error=error, bookings=bookings)


_ANSWER_LINK = re.compile(r"\[([^\]\n]{1,200})\]\(#(\d+)\)")


def _linked_answer(c: Ctx, text: str) -> Markup:
    """The AI's answer with "[name](#id)" made into links to the items; everything else stays plain text."""
    out, last = [], 0
    for m in _ANSWER_LINK.finditer(text):
        out.append(escape(text[last:m.start()]))
        if db.item(c.con, int(m.group(2))):
            out.append(Markup('<a href="/i/{}">{}</a>').format(int(m.group(2)), m.group(1)))
        else:
            out.append(escape(m.group(1)))
        last = m.end()
    out.append(escape(text[last:]))
    return Markup("").join(out)


def _booking(c: Ctx, item_id: int, place_id: int, delta: float) -> dict | None:
    """A proposed booking, checked against the inventory: the thing, its place, the quantity before and after."""
    it = db.item(c.con, item_id)
    if not it or it["kind"] != "thing" or not delta:
        return None
    places = db.stocks(c.con, item_id)
    s = next((p for p in places if place_id and p["parent_id"] == place_id), places[0])
    before = s["quantity"] or "0"
    q = db.parse_qty(before)
    if before.strip() and before != "0" and not q:
        return None                                     # "a few": no number to count with
    n = q[1] if q else 0.0
    after = db._fmt_number(max(0.0, n + delta)) + (q[3] if q else "")
    return {"item_id": item_id, "name": it["name"], "place_id": s["parent_id"], "primary": s["primary"],
            "path": s["path"], "delta": delta, "amount": db._fmt_number(abs(delta)), "before": before, "after": after}


@app.post("/ask/book")
def ask_book(c: Ctx = Depends(ctx), bookings: str = Form("")):
    """Carry out the bookings the AI proposed and the user confirmed."""
    done = []
    try:
        wanted = json.loads(bookings or "[]")
    except ValueError:
        wanted = []
    for w in wanted[:10]:
        try:
            item_id, place_id, delta, primary = int(w["item_id"]), int(w["place_id"]), float(w["delta"]), bool(w["primary"])
        except (KeyError, TypeError, ValueError):
            continue
        it = db.item(c.con, item_id)
        if not it or it["kind"] != "thing":
            continue
        if not primary and not c.con.execute("SELECT 1 FROM stock WHERE item_id=? AND parent_id=?", (item_id, place_id)).fetchone():
            continue
        if db.adjust_quantity(c.con, item_id, delta, None if primary else place_id):
            done.append(it["name"])
    if not done:
        return c.redirect("/ask", "Nothing was booked.")
    return c.redirect("/ask", c.t("Booked: {names}", names=", ".join(done)))


@app.post("/i/{item_id}/done")
def draft_done(item_id: int, c: Ctx = Depends(ctx)):
    _get_item(c, item_id)
    c.con.execute("UPDATE item SET draft=0 WHERE id=?", (item_id,))
    return c.redirect(f"/i/{item_id}", "Draft finished.")


@app.post("/identify")
def identify(c: Ctx = Depends(ctx), photo: list[UploadFile] = File(default=[]), text: str = Form(""),
             pending_photo: str = Form(""), kind: str = Form(""), name: str = Form(""),
             description: str = Form(""), quantity: str = Form(""), contents: str = Form(""),
             compartments: str = Form(""), parent_id: str = Form(""), parent_text: str = Form(""),
             collection_id: str = Form(""), code: str = Form(""), tags: str = Form(""), values: str = Form(""),
             tplid: str = Form(""), tplvalues: str = Form(""), grid: str = Form("")):
    """Photos and/or what the user has typed -> prefilled "new item" form plus matching items already
    in the inventory. The AI only fills what is still empty; the user's own entries stay."""
    stored = _store_photos(photo)
    names = [n.strip() for n in pending_photo.split(",")
             if PHOTO_NAME.match(n.strip()) and (db.PHOTO_DIR / n.strip()).is_file()]
    images: list[tuple[bytes, str]] = []
    for n in names:
        data = (db.PHOTO_DIR / n).read_bytes()
        sniffed = _sniff(data)
        if sniffed:
            images.append((data, sniffed[1]))
    names += [n for n, _d, _t in stored]
    images += [(d, t) for _n, d, t in stored]
    note = (text or description).strip()
    if not images and not note:
        return c.redirect("/new", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    form = {"name": name, "description": description, "quantity": quantity, "contents": contents, "tags": tags, "values": values,
            "compartments": compartments, "visible_text": "", "collection_id": collection_id, "grid": grid,
            "tplid": int(tplid) if tplid.isdigit() else 0, "tplcurrent": dict(db.parse_props(tplvalues))}
    new_kind = kind if kind in db.KINDS else "thing"
    candidates, verdict, error = [], None, ""

    def fill(key, value):
        if value and not str(form.get(key, "")).strip():
            form[key] = value

    if ai.enabled():
        try:
            language = i18n.ai_language(c.locale)
            if images:
                found = ai.recognize(images[:ai.MAX_PHOTOS], language, note, value_names=_value_names(c), templates=db.templates(c.con), categories=[x["name"] for x in db.categories(c.con)])
                if not kind or kind == "thing":
                    new_kind = found.kind
                fill("name", found.name)
                extra = found.visible_text if found.visible_text.lower() not in found.description.lower() else ""
                fill("description", (found.description + ("\n" + extra if extra else "")).strip())
                if new_kind == "thing":
                    fill("quantity", db.at_least_one(found.quantity))
                if not contents.strip() and not compartments.strip():
                    form["contents"], form["compartments"] = outline.labels_only(found.contents), found.compartments or ""
                    if outline.count_things(outline.parse(found.contents)):
                        form["proposal"], form["proposal_count"] = found.contents, outline.count_things(outline.parse(found.contents))
                    form["grid"] = form["grid"] or _ai_grid(found)
                form["visible_text"] = found.visible_text
                fill("tags", ", ".join(found.tags))
                fill("category", getattr(found, "category", ""))
                tpl = db.template_by_name(c.con, getattr(found, "template", "")) if new_kind == "thing" else None
                if tpl and not tplid.isdigit():
                    fields = {f["name"].casefold() for f in tpl["fields"]}
                    pairs = db.parse_props(found.values)
                    form["tplid"] = tpl["id"]
                    form["tplcurrent"] = {n: v for n, v in pairs if n.casefold() in fields}
                    fill("values", "\n".join(f"{n}: {v}" for n, v in pairs if n.casefold() not in fields))
                else:
                    fill("values", "\n".join(found.values))
                # Only things are checked against the inventory. Boxes, places and compartments are
                # often there many times over (15 identical boxes), asking would only be in the way.
                if new_kind == "thing":
                    # Text read from a label (e.g. "Chicken, 23.10.16") is the strongest hint.
                    exact = db.search(c.con, found.visible_text, None, True, limit=5) if found.visible_text else []
                    candidates = exact + [h for h in db.similar(c.con, [found.name, *found.search_terms])
                                          if h["id"] not in {e["id"] for e in exact}]
                if candidates:
                    m = ai.match(found, candidates, language)
                    verdict = {"verdict": m.verdict, "item_id": m.item_id, "reason": m.reason}
                    candidates.sort(key=lambda h: h["id"] != m.item_id)
            else:
                result = ai.structure(note[:6000], language)
                if not kind or kind == "thing":
                    new_kind = result.kind
                fill("name", result.name)
                if new_kind == "thing":
                    fill("quantity", db.at_least_one(result.quantity))
                if not contents.strip() and not compartments.strip():
                    form["contents"], form["compartments"] = outline.labels_only(result.contents), result.compartments or ""
                    if outline.count_things(outline.parse(result.contents)):
                        form["proposal"], form["proposal_count"] = result.contents, outline.count_things(outline.parse(result.contents))
                    form["grid"] = form["grid"] or _ai_grid(result)
                fill("description", result.description)
        except ai.AIError as e:
            error = c.t(str(e))
    parent = _resolve_target(c, parent_id, parent_text)
    suggested = db.item(c.con, parent) if parent else None
    best = next((h for h in candidates if verdict and h["id"] == verdict["item_id"]), None)
    # Only when the user has not chosen a place: "same" goes next to the match, "similar" into it.
    if best and not suggested:
        target = best["id"] if best["kind"] != "thing" else best["parent_id"]
        suggested = db.item(c.con, target) if target else None
    return c.render(
        "new.html", parent=suggested,
        parent_path=db.path_text(c.con, suggested["id"], True) if suggested else "",
        code=db.norm_code(code) if code.strip() else "", kind=new_kind, form=form,
        pending_photo=",".join(names), candidates=candidates, verdict=verdict, error=error,
        collections=c.con.execute("SELECT * FROM collection ORDER BY name").fetchall(),
    )

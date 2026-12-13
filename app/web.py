"""Shared parts of the web application: request context, rendering, sign-in checks and helpers."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from . import ai, db, i18n, proxyauth, units, version

HERE = Path(__file__).parent
APP_NAME = os.environ.get("APP_NAME", "Kramkiste")
SESSION_DAYS = 60
MAX_PHOTO = 15 * 1024 * 1024
PHOTO_NAME = re.compile(r"^[0-9a-f]{32}\.(jpg|png|webp)$")
KIND_LABEL = {"place": "Place", "container": "Container", "compartment": "Compartment", "thing": "Thing"}

LOG_LABEL = {"created": "created", "edited": "changed", "quantity": "quantity", "moved": "moved", "deleted": "deleted",
             "restored": "restored", "shopping": "put on the shopping list", "pinout": "pinout", "counted": "counted at another thing"}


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


LOG = logging.getLogger("kramkiste")
templates = Jinja2Templates(directory=HERE / "templates")


def _url_short(value: str) -> str:
    """A web address as short link text: host and the end of the path."""
    from urllib.parse import urlsplit
    parts = urlsplit(value)
    tail = parts.path.rstrip("/").rsplit("/", 1)[-1]
    return (parts.netloc.removeprefix("www.") + ("/…/" + tail if tail and "/" in parts.path.strip("/") else "/" + tail if tail else ""))[:48]


templates.env.filters["urlshort"] = _url_short

# A web address in running text: http(s)://… or www.…, without a closing bracket or full stop at its end.
LINK = re.compile(r"\b(?:https?://|www\.)[^\s<>\"']+[^\s<>\"'.,;:!?)\]}»“”]", re.IGNORECASE)


def _linkify(value) -> Markup:
    """Text with its web addresses as links that open in a new tab; everything else escaped."""
    text, out, last = str(value or ""), [], 0
    for m in LINK.finditer(text):
        url = m.group(0)
        href = url if url.lower().startswith("http") else "https://" + url
        label = _url_short(href) if len(url) > 40 else url          # a long address is shown as host and file
        out += [escape(text[last:m.start()]), Markup('<a href="{}" target="_blank" rel="noopener noreferrer" title="{}">{}</a>').format(href, url, label)]
        last = m.end()
    out.append(escape(text[last:]))
    return Markup("").join(out)


templates.env.filters["linkify"] = _linkify
templates.env.filters["links_in"] = lambda value: list(dict.fromkeys(m.group(0) for m in LINK.finditer(str(value or ""))))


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


class Ctx:
    """Per-request state: database connection, signed-in user and translator."""

    def __init__(self, request: Request, con, user):
        self.request, self.con, self.user = request, con, user
        locale = user["locale"] if user else _browser_locale(request)
        self.locale = locale
        self.t = i18n.translator(locale)
        self.collection = None
        if user:
            self.use_collection(user["collection_id"])

    def use_collection(self, collection_id) -> None:
        """Work in this collection (a missing one: the first; there is always one). Kept per user."""
        row = self.con.execute("SELECT id, name FROM collection WHERE id=?", (collection_id,)).fetchone() if collection_id else None
        if not row:
            row = self.con.execute("SELECT id, name FROM collection WHERE id=?", (db.default_collection(self.con, self.t("General")),)).fetchone()
        if row["id"] != (self.user["collection_id"] if self.user else None):
            self.con.execute("UPDATE users SET collection_id=? WHERE id=?", (row["id"], self.user["id"]))
            self.user = self.con.execute("SELECT * FROM users WHERE id=?", (self.user["id"],)).fetchone()
        self.collection = {"id": row["id"], "name": row["name"]}
        self.con.collection = row["id"]

    def work_in(self, collection_id: int) -> bool:
        """Work in this collection for this request only (the API); the user's choice in the header stays."""
        row = self.con.execute("SELECT id, name FROM collection WHERE id=?", (collection_id,)).fetchone()
        if not row:
            return False
        self.collection = {"id": row["id"], "name": row["name"]}
        self.con.collection = row["id"]
        return True

    # ---- what the containers of a collection are called (Collections › Container types)

    def container_types(self, collection_id: int | None = None) -> list[dict]:
        """The container types of a collection (default: the one worked in)."""
        cid = collection_id or (self.collection["id"] if self.collection else None)
        cache = self.__dict__.setdefault("_ctypes", {})
        if cid not in cache:
            cache[cid] = db.container_types(self.con, cid)
        return cache[cid]

    def kind_text(self, it) -> str:
        """The kind of an item in words: a container is named by its type, if its collection has types."""
        if it["kind"] == "container":
            found = db.container_type(self.container_types(it["collection_id"]), it["ctype"])
            if found:
                return found["name"]
        return self.t(KIND_LABEL.get(it["kind"], "Thing"))

    def kind_value(self, it) -> str:
        """The kind of an item as the choices below send it: "container:Set" for all but the first type."""
        if it["kind"] == "container":
            types = self.container_types(it["collection_id"])
            found = db.container_type(types, it["ctype"])
            if found and found is not types[0]:
                return "container:" + found["name"]
        return it["kind"]

    def kind_options(self, kinds=db.KINDS) -> list[tuple[str, str]]:
        """(value, label) of every kind to choose from; the containers as the types of the collection worked in."""
        out = []
        for k in kinds:
            types = self.container_types() if k == "container" else []
            out += [("container" if n == 0 else "container:" + t["name"], t["name"]) for n, t in enumerate(types)] or [(k, self.t(KIND_LABEL[k]))]
        return out

    def box_word(self, plural: bool = False) -> str:
        """"Container(s)", or the one type of the collection worked in; with several types the general word stays."""
        types = self.container_types()
        if len(types) == 1:
            return types[0]["plural" if plural else "name"]
        return self.t("Containers" if plural else "Container")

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
            self.con.execute("INSERT INTO vtemplate(collection_id,name,fields,pattern) VALUES(?,?,?,?)",
                             (db.current_collection(self.con), name, "\n".join(lines), pattern))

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
        cols = self.con.execute("SELECT id, name FROM collection ORDER BY name COLLATE NUMERIC").fetchall() if self.user else []
        # the switch in the header: without the collections the user hid (the one worked in always shows)
        hidden = db.hidden_collections(self.con, self.user["id"]) if self.user else set()
        shown = [r for r in cols if r["id"] not in hidden or (self.collection and r["id"] == self.collection["id"])]
        self.con.commit()
        return templates.TemplateResponse(self.request, template, {
            "_": self.t, "user": self.user, "app_name": APP_NAME, "ai": ai.enabled(),
            "version": version.VERSION, "release": version.RELEASE, "ai_model": ai.label(), "instance_id": db.instance_id(self.con),
            "instance_ids": ",".join([db.instance_id(self.con), *db.instance_aliases(self.con)]),
            "si_units": list(units.UNITS), "all_units": self.unit_options(), "themes": THEMES, "who": db.shown_names(self.con),
            "drawing_tpls": {r[0] for r in self.con.execute("SELECT id FROM vtemplate WHERE drawing!=''")} if self.user else set(),
            "bulk_collections": cols,
            "switch_collections": shown,
            "current_col": self.collection,
            "theme": (self.user["theme"] if self.user and self.user["theme"] in THEMES else "gruvbox"),
            "kind_label": KIND_LABEL, "log_label": LOG_LABEL, "kind_icon": KIND_ICON, "kinds": db.KINDS,
            "kind_options": self.kind_options() if self.user else [], "kind_text": self.kind_text, "kind_value": self.kind_value,
            "pick_kinds": self.kind_options(("place", "container", "thing")) if self.user else [],
            "container_types": self.container_types() if self.user else [],
            "box_word": self.box_word() if self.user else "", "box_words": self.box_word(True) if self.user else "",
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
        # signed in by a proxy in front (Cloudflare Access, Authelia …): its user wins over a session
        request.state.proxy_login = proxyauth.login_of(request) if proxyauth.enabled() else ""
        if request.state.proxy_login:
            user = proxyauth.user_for(con, request.state.proxy_login, _browser_locale(request))
        con.user = user["name"] if user else ""
        yield Ctx(request, con, user)
    finally:
        con.close()


def ctx(c: Ctx = Depends(open_ctx)) -> Ctx:
    if not c.user:
        has_users = c.con.execute("SELECT 1 FROM users").fetchone()
        raise Redirect("/login" if has_users else "/setup")
    return c


class ApiError(Exception):
    """An error of the API, answered as JSON {"error": message} with this status."""

    def __init__(self, status: int, message: str):
        self.status, self.message = status, message


def api_ctx(request: Request):
    """Context for /api/v1: signed in with "Authorization: Bearer kk_…" (a key from Settings › Access keys).
    The collection: ?collection= (id or name), else the one of the key, else the one the user works in."""
    con = db.connect()
    try:
        auth = request.headers.get("authorization", "")
        scheme, _sep, token = auth.partition(" ")
        row = db.token_user(con, token.strip()) if scheme.lower() == "bearer" else None
        if not row:
            raise ApiError(401, "A valid access key is needed: Authorization: Bearer kk_…")
        user = con.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
        con.user = user["name"]
        c = Ctx(request, con, user)
        wanted = request.query_params.get("collection", "").strip()
        if wanted:
            hit = con.execute("SELECT id FROM collection WHERE id=? OR name=? COLLATE NOCASE ORDER BY id LIMIT 1",
                              (int(wanted) if wanted.isdigit() else -1, wanted)).fetchone()
            if not hit:
                raise ApiError(404, f"No collection {wanted!r}.")
            c.work_in(hit["id"])
        elif row["token_collection"]:
            c.work_in(row["token_collection"])
        yield c
    finally:
        con.close()


def admin_ctx(c: Ctx = Depends(ctx)) -> Ctx:
    if not c.user["admin"]:
        raise Redirect("/")
    return c

# ------------------------------------------------------------------------ auth


def hash_pw(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return salt.hex() + ":" + key.hex()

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


THUMB_SIZE = 320


def file_thumb(stored: str, media_type: str) -> Path | None:
    """A small picture of an attachment (a picture made smaller, the first page of a PDF), made once and
    kept in files/thumbs. None if there is none: other kinds, a broken file, no PDF renderer installed."""
    if not FILE_NAME.match(stored) or not (media_type.startswith("image/") or media_type == "application/pdf"):
        return None
    target = db.THUMB_DIR / (stored.rsplit(".", 1)[0] + ".webp")
    if target.is_file():
        return target
    source = db.FILE_DIR / stored
    if not source.is_file():
        return None
    from PIL import Image, ImageOps
    try:
        if media_type == "application/pdf":
            try:
                import pypdfium2 as pdfium
            except ImportError:
                return None
            pdf = pdfium.PdfDocument(str(source))
            try:
                page = pdf[0]
                width, height = page.get_size()
                picture = page.render(scale=THUMB_SIZE / max(width, height, 1)).to_pil()
            finally:
                pdf.close()
        else:
            picture = Image.open(source)
            picture.draft("RGB", (THUMB_SIZE, THUMB_SIZE))          # JPEG: decoded small, fast for big photos
            picture = ImageOps.exif_transpose(picture)
            picture.thumbnail((THUMB_SIZE, THUMB_SIZE))
        if picture.mode not in ("RGB", "RGBA"):
            picture = picture.convert("RGBA" if "A" in picture.getbands() else "RGB")
        db.THUMB_DIR.mkdir(parents=True, exist_ok=True)
        picture.save(target, "WEBP", quality=80)
        return target
    except Exception:                               # a broken or unusual file only goes without a picture
        LOG.warning("no preview for %s", stored, exc_info=True)
        target.unlink(missing_ok=True)
        return None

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
    where, args = db.scope(c.con)
    exact = c.con.execute(f"SELECT id FROM item i WHERE kind!='thing' AND name=? COLLATE NOCASE{where} LIMIT 2", (text, *args)).fetchall()
    if len(exact) == 1:
        return exact[0]["id"]
    if "›" in text:
        wanted = " › ".join(p.strip() for p in text.split("›")).lower()
        same = [r["id"] for r in c.con.execute(f"SELECT id FROM item i WHERE kind!='thing'{where}", args)
                if db.path_text(c.con, r["id"], True).lower() == wanted]
        if len(same) == 1:
            return same[0]
    hit = db.unique_hit(c.con, db.search(c.con, text, None, False, storage_only=True, limit=40))
    return hit["id"] if hit else None


def _get_item(c: Ctx, item_id: int):
    it = db.item(c.con, item_id)
    if not it:
        # an old page (the browser's back button): a draft counted at another thing opens that one, a
        # deleted item the trash
        rows = c.con.execute("SELECT action, detail, name FROM log WHERE item_id=? ORDER BY id DESC LIMIT 2", (item_id,)).fetchall()
        last = rows[0] if rows else None
        counted = next((r for r in rows if r["action"] == "counted"), None)       # logged right before "deleted"
        m = re.match(r"#(\d+)", counted["detail"]) if counted else None
        if m and db.item(c.con, int(m.group(1))):
            raise Redirect(f"/i/{m.group(1)}?msg=" + quote(c.t("“{name}” was counted here.", name=counted["name"])))
        if last and last["action"] == "deleted":
            raise Redirect("/trash?msg=" + quote(c.t("“{name}” is in the trash.", name=last["name"])))
        raise Redirect("/?msg=" + quote(c.t("This item does not exist.")))
    return it


def _ai_grid(found) -> str:
    """The grid the AI saw ("8x4"), only when it matches the number of compartments."""
    cols, rows = getattr(found, "columns", 0) or 0, getattr(found, "rows", 0) or 0
    return db.norm_grid(f"{cols}x{rows}") if cols > 0 and rows > 0 and cols * rows == found.compartments else ""


def _new_start(c: Ctx, kind: str = "", code: str = "", parent_id: str = "") -> Response:
    """The start page of New: photo, gallery or a few words (a draft the AI fills), or the form by hand."""
    carry = {k: v for k, v in (("code", code), ("parent_id", parent_id)) if v.strip()}
    return c.render("new_what.html", carry=carry, kind=kind if db.split_kind(kind)[0] in ("place", "container", "thing") else "")

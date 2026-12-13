"""SQLite database: schema, connection and the domain logic around items."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from urllib.parse import quote
from pathlib import Path

from . import units

DATA_DIR = Path(os.environ.get("DATA_DIR", "./data")).resolve()
PHOTO_DIR = DATA_DIR / "photos"
FILE_DIR = DATA_DIR / "files"        # attachments: datasheets, manuals, archives
THUMB_DIR = FILE_DIR / "thumbs"      # small pictures of attachments, made again when missing
DB_PATH = DATA_DIR / "kramkiste.db"

# Everything is an item in one tree; the kind only changes how it is shown.
KINDS = ("place", "container", "compartment", "thing")
# No 0/O, 1/I/L, so codes can be read and typed by humans.
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, pw TEXT NOT NULL,
  admin INTEGER NOT NULL DEFAULT 0, locale TEXT NOT NULL DEFAULT 'en');
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS collection(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS shop(
  id INTEGER PRIMARY KEY,
  collection_id INTEGER REFERENCES collection(id) ON DELETE SET NULL,
  item_id INTEGER,
  name TEXT NOT NULL,
  quantity TEXT NOT NULL DEFAULT '',
  done INTEGER NOT NULL DEFAULT 0,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS item(
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK(kind IN ('place','container','compartment','thing')),
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  quantity TEXT NOT NULL DEFAULT '',
  search TEXT NOT NULL DEFAULT '',
  parent_id INTEGER REFERENCES item(id) ON DELETE CASCADE,
  collection_id INTEGER REFERENCES collection(id) ON DELETE SET NULL,
  pos INTEGER NOT NULL DEFAULT 0,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS item_parent ON item(parent_id);
CREATE TABLE IF NOT EXISTS stock(
  item_id INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  parent_id INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  quantity TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(item_id, parent_id));
CREATE INDEX IF NOT EXISTS stock_parent ON stock(parent_id);
CREATE TABLE IF NOT EXISTS vtemplate(
  id INTEGER PRIMARY KEY,
  collection_id INTEGER REFERENCES collection(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  fields TEXT NOT NULL DEFAULT '',
  pattern TEXT NOT NULL DEFAULT '',
  data TEXT NOT NULL DEFAULT '{}',
  drawing TEXT NOT NULL DEFAULT '',
  UNIQUE(collection_id, name));
CREATE TABLE IF NOT EXISTS itemtpl(
  id INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL,
  data TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS prop(
  item_id INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY(item_id, name));
CREATE TABLE IF NOT EXISTS tag(
  item_id INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  tag TEXT NOT NULL,
  PRIMARY KEY(item_id, tag));
CREATE INDEX IF NOT EXISTS tag_name ON tag(tag);
CREATE TABLE IF NOT EXISTS autotag(
  item_id INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  tag TEXT NOT NULL,
  off INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(item_id, tag));
CREATE TABLE IF NOT EXISTS code(
  code TEXT PRIMARY KEY,
  item_id INTEGER REFERENCES item(id) ON DELETE SET NULL,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS code_item ON code(item_id);
CREATE TABLE IF NOT EXISTS photo(
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  file TEXT NOT NULL,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS unit_def(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  si INTEGER NOT NULL DEFAULT 0,
  aliases TEXT NOT NULL DEFAULT '',
  factor REAL,
  of_unit TEXT NOT NULL DEFAULT '',
  offset REAL NOT NULL DEFAULT 0,
  pos INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS attachment(
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  name TEXT NOT NULL, stored TEXT NOT NULL, size INTEGER NOT NULL DEFAULT 0, type TEXT NOT NULL DEFAULT '',
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS attachment_item ON attachment(item_id);
CREATE TABLE IF NOT EXISTS photo_mark(
  id INTEGER PRIMARY KEY,
  photo_id INTEGER NOT NULL REFERENCES photo(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  x REAL NOT NULL, y REAL NOT NULL,
  UNIQUE(photo_id, item_id));
CREATE INDEX IF NOT EXISTS photo_mark_item ON photo_mark(item_id);
CREATE TABLE IF NOT EXISTS favorite(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  PRIMARY KEY(user_id, item_id));
CREATE TABLE IF NOT EXISTS label_format(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  page_w REAL NOT NULL, page_h REAL NOT NULL,
  margin_left REAL NOT NULL, margin_top REAL NOT NULL,
  cols INTEGER NOT NULL, rows INTEGER NOT NULL,
  width REAL NOT NULL, height REAL NOT NULL,
  gap_x REAL NOT NULL DEFAULT 0, gap_y REAL NOT NULL DEFAULT 0,
  cut_lines INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS setting(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS collection_source(
  collection_id INTEGER NOT NULL REFERENCES collection(id) ON DELETE CASCADE,
  source TEXT NOT NULL,
  settings TEXT NOT NULL DEFAULT '{}',
  pos INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(collection_id, source));
CREATE TABLE IF NOT EXISTS api_token(
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL DEFAULT '',
  hash TEXT NOT NULL UNIQUE,
  prefix TEXT NOT NULL DEFAULT '',
  collection_id INTEGER REFERENCES collection(id) ON DELETE SET NULL,
  created TEXT NOT NULL DEFAULT (datetime('now')),
  last_used TEXT);
CREATE TABLE IF NOT EXISTS col_hidden(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  collection_id INTEGER NOT NULL REFERENCES collection(id) ON DELETE CASCADE,
  PRIMARY KEY(user_id, collection_id));
CREATE TABLE IF NOT EXISTS choice_list(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS choice(
  id INTEGER PRIMARY KEY,
  list_id INTEGER NOT NULL REFERENCES choice_list(id) ON DELETE CASCADE,
  name TEXT NOT NULL, url TEXT NOT NULL DEFAULT '', pos INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS choice_list_id ON choice(list_id);
CREATE TABLE IF NOT EXISTS link(
  a INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  PRIMARY KEY(a, b));
CREATE TABLE IF NOT EXISTS log(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, user TEXT NOT NULL DEFAULT '',
  item_id INTEGER, name TEXT NOT NULL DEFAULT '', action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS log_item ON log(item_id);
CREATE TABLE IF NOT EXISTS trash(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, user TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL, kind TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 1, data TEXT NOT NULL);
"""

# name, page w/h, margin left/top, cols, rows, label w/h, gap x/y, cut lines (all mm)
FORMATS = [
    ("A4 cut sheet, 40 × 30 mm (4 × 8)", 210, 297, 25, 28.5, 4, 8, 40, 30, 0, 0, 1),
    ("A4 cut sheet, 60 × 30 mm (3 × 8)", 210, 297, 15, 28.5, 3, 8, 60, 30, 0, 0, 1),
    ("Avery L7651, 38.1 × 21.2 mm (5 × 13)", 210, 297, 4.67, 10.7, 5, 13, 38.1, 21.2, 2.54, 0, 0),
    ("Avery L4732, 35.6 × 16.9 mm (5 × 16)", 210, 297, 11, 13.3, 5, 16, 35.6, 16.9, 2.5, 0, 0),
    ("Avery L7160, 63.5 × 38.1 mm (3 × 7)", 210, 297, 7.21, 15.15, 3, 7, 63.5, 38.1, 2.54, 0, 0),
    ("Herma 4336 / Avery 3474, 70 × 37 mm (3 × 8)", 210, 297, 0, 0.5, 3, 8, 70, 37, 0, 0, 0),
    ("Label printer 62 × 29 mm (single label)", 62, 29, 0, 0, 1, 1, 62, 29, 0, 0, 0),
    ("Label printer 40 × 30 mm (single label)", 40, 30, 0, 0, 1, 1, 40, 30, 0, 0, 0),
    # two strips side by side, low enough that a row of Dymo tape still fits beside one on a drawer front
    ("A4 cut sheet, 90 × 15 mm (2 × 18)", 210, 297, 15, 13.5, 2, 18, 90, 15, 0, 0, 1),
]
# formats added after the first versions: an existing installation gets them once (a deleted one stays away)
LATER_FORMATS = ("A4 cut sheet, 90 × 15 mm (2 × 18)",)


class Con(sqlite3.Connection):
    """Connection that knows who is signed in (for the change log) and the collection worked in: with it,
    lists, search, tags and templates hold only what belongs to that collection, and the places (which all
    collections share). Without (None) everything is seen, as for maintenance and the tests."""
    user = ""
    collection: int | None = None
    _tagging = False

    def commit(self) -> None:
        """Before changes are kept: the tags of the boxes follow what is in them now (refresh_auto_tags)."""
        if self.in_transaction and not self._tagging:
            self._tagging = True
            try:
                refresh_auto_tags(self)
            finally:
                self._tagging = False
        super().commit()


_NUMBERS = re.compile(r"(\d+)")


def natural_key(text: str) -> list:
    """Sort key that reads numbers as numbers and ignores case: "Fach 2" before "Fach 10"."""
    # re.split with a group alternates text and digits, so each position always holds the same type
    return [int(part) if i % 2 else part.casefold() for i, part in enumerate(_NUMBERS.split(text or ""))]


def _natural(a: str, b: str) -> int:
    ka, kb = natural_key(a), natural_key(b)
    return (ka > kb) - (ka < kb) or (a > b) - (a < b)


def connect() -> sqlite3.Connection:
    # One connection per request; FastAPI may run dependency and endpoint on different threads.
    con = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False, factory=Con)
    con.create_collation("NUMERIC", _natural)          # ORDER BY name COLLATE NUMERIC
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init() -> None:
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    FILE_DIR.mkdir(parents=True, exist_ok=True)
    con = connect()
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    for table, column, ddl in (("item", "vtemplate_id", "INTEGER"), ("item", "autoname", "INTEGER NOT NULL DEFAULT 0"),
                               ("vtemplate", "pattern", "TEXT NOT NULL DEFAULT ''"),
                               ("item", "min_quantity", "TEXT NOT NULL DEFAULT ''"),
                               ("item", "grid", "TEXT NOT NULL DEFAULT ''"),
                               ("item", "proposal", "TEXT NOT NULL DEFAULT ''"),
                               ("item", "cell", "TEXT NOT NULL DEFAULT ''"),
                               ("item", "kindset", "INTEGER NOT NULL DEFAULT 0"),
                               ("item", "warning", "TEXT NOT NULL DEFAULT ''"),
                               ("item", "ctype", "TEXT NOT NULL DEFAULT ''"),
                               ("item", "pinout", "TEXT NOT NULL DEFAULT ''"),
                               ("collection", "container_types", "TEXT NOT NULL DEFAULT ''"),
                               ("photo", "main", "INTEGER NOT NULL DEFAULT 0"),
                               ("collection", "fields", "TEXT NOT NULL DEFAULT ''"),
                               ("photo", "original", "TEXT NOT NULL DEFAULT ''"),
                               ("vtemplate", "drawing", "TEXT NOT NULL DEFAULT ''"),
                               ("unit_def", "label", "TEXT NOT NULL DEFAULT ''"),
                               ("photo", "crop", "TEXT NOT NULL DEFAULT ''"),
                               ("collection", "repeat_fields", "TEXT NOT NULL DEFAULT ''"),
                               ("users", "theme", "TEXT NOT NULL DEFAULT 'gruvbox'"),
                               ("users", "display_name", "TEXT NOT NULL DEFAULT ''"),
                               ("users", "proxy_login", "TEXT NOT NULL DEFAULT ''"),
                               ("unit_def", "factor", "REAL"), ("unit_def", "of_unit", "TEXT NOT NULL DEFAULT ''"),
                               ("unit_def", "offset", "REAL NOT NULL DEFAULT 0"),
                               ("prop", "num", "REAL"), ("prop", "base", "TEXT NOT NULL DEFAULT ''"),
                               ("vtemplate", "data", "TEXT NOT NULL DEFAULT '{}'"),
                               ("users", "collection_id", "INTEGER")):
        if not any(r[1] == column for r in con.execute(f"PRAGMA table_info({table})")):
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    if not any(r[1] == "draft" for r in con.execute("PRAGMA table_info(item)")):
        con.execute("ALTER TABLE item ADD COLUMN draft INTEGER NOT NULL DEFAULT 0")
    if not con.execute("SELECT 1 FROM label_format").fetchone():
        con.executemany(
            "INSERT INTO label_format(name,page_w,page_h,margin_left,margin_top,cols,rows,"
            "width,height,gap_x,gap_y,cut_lines) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            FORMATS,
        )
    added = json.loads(setting(con, "label_formats_added", "[]") or "[]")
    for f in FORMATS:
        if f[0] in LATER_FORMATS and f[0] not in added:
            if not con.execute("SELECT 1 FROM label_format WHERE name=?", (f[0],)).fetchone():
                con.execute("INSERT INTO label_format(name,page_w,page_h,margin_left,margin_top,cols,rows,"
                            "width,height,gap_x,gap_y,cut_lines) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", f)
            added.append(f[0])
            set_setting(con, "label_formats_added", json.dumps(added, ensure_ascii=False))
    purge_trash(con)
    # the highest number an item ever had, deleted ones included (they are in the log)
    used = max(con.execute("SELECT COALESCE(MAX(id),0) FROM item").fetchone()[0],
               con.execute("SELECT COALESCE(MAX(item_id),0) FROM log").fetchone()[0])
    if used > int(setting(con, "item_id_max", "0") or 0):
        set_setting(con, "item_id_max", str(used))
    if not setting(con, "display_names"):
        # users get a name to be shown, from their login name with a capital letter ("johannes" -> "Johannes")
        for r in con.execute("SELECT id, name FROM users WHERE display_name=''").fetchall():
            con.execute("UPDATE users SET display_name=? WHERE id=?", (r["name"][:1].upper() + r["name"][1:], r["id"]))
        set_setting(con, "display_names", "1")
    if not setting(con, "units_seeded"):
        con.executemany("INSERT OR IGNORE INTO unit_def(name, si, aliases, pos) VALUES(?,?,?,?)",
                        [(n, 1 if si else 0, a, i) for i, (n, si, a) in enumerate(units.BUILTIN)])
        set_setting(con, "units_seeded", "1")
    if not setting(con, "units_converted_seeded"):
        start = con.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM unit_def").fetchone()[0]
        con.executemany("INSERT OR IGNORE INTO unit_def(name, si, aliases, factor, of_unit, offset, pos) VALUES(?,0,?,?,?,?,?)",
                        [(n, a, f, u, o, start + i) for i, (n, a, f, u, o) in enumerate(units.BUILTIN_CONVERTED)])
        set_setting(con, "units_converted_seeded", "1")
        load_units(con)
        renormalize(con)
    load_units(con)
    if not setting(con, "units_v1"):
        # Values get their number in the main unit and one way of writing ("10k Ω" -> "10 kΩ").
        renormalize(con)
        set_setting(con, "units_v1", "1")
    # Item templates of older versions become ordinary templates: there is only one kind of template.
    for r in con.execute("SELECT name, data FROM itemtpl").fetchall():
        try:
            data = json.loads(r["data"])
        except ValueError:
            data = {}
        fields = data.pop("values", "") or ""
        if con.execute("SELECT 1 FROM vtemplate WHERE name=?", (r["name"],)).fetchone():
            con.execute("UPDATE vtemplate SET data=? WHERE name=?", (json.dumps(data, ensure_ascii=False), r["name"]))
        else:
            con.execute("INSERT INTO vtemplate(name,fields,pattern,data) VALUES(?,?,'',?)", (r["name"], fields, json.dumps(data, ensure_ascii=False)))
    con.execute("DELETE FROM itemtpl")
    categories_to_tags(con)
    collections_as_tenants(con)
    con.execute("UPDATE item SET collection_id=NULL WHERE kind='place' AND collection_id IS NOT NULL")
    instance_id(con)          # fixed from the first start on: every printed label carries it
    con.commit()
    con.close()


# ------------------------------------------------- collections: one is worked in, places are shared

def scope(con, alias: str = "i") -> tuple[str, tuple]:
    """SQL condition (starting with AND) for the collection worked in: its items and every place."""
    if not getattr(con, "collection", None):
        return "", ()
    return f" AND ({alias}.kind='place' OR {alias}.collection_id=?)", (con.collection,)


def in_scope(con, row) -> bool:
    return not getattr(con, "collection", None) or row["kind"] == "place" or row["collection_id"] == con.collection


def default_collection(con, name: str = "General") -> int:
    """The first collection; one is made when there is none yet (every thing and box belongs to one)."""
    row = con.execute("SELECT id FROM collection ORDER BY id LIMIT 1").fetchone()
    return row["id"] if row else con.execute("INSERT INTO collection(name) VALUES(?)", (name,)).lastrowid


# ------------------------------------------------- access keys for other programs (Home Assistant …)
TOKEN_PREFIX = "kk_"


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ------------------------------------------------- container types of a collection (sets instead of boxes)

def parse_container_types(text: str) -> list[dict]:
    """One type per line, "Set | Sets" (singular | plural; without a plural the singular stands for both)."""
    clean = lambda part: " ".join(re.sub(r"[:|,]", " ", part).split())[:40]
    out: list[dict] = []
    for line in (text or "").splitlines():
        name, _, plural = line.partition("|")
        name = clean(name)
        if name and name.lower() not in {t["name"].lower() for t in out}:
            out.append({"name": name, "plural": clean(plural) or name})
    return out[:20]


def container_types(con, collection_id: int | None) -> list[dict]:
    """What the containers of a collection are called: [{name, plural}]; none: they are simply containers."""
    row = con.execute("SELECT container_types FROM collection WHERE id=?", (collection_id,)).fetchone() if collection_id else None
    return parse_container_types(row[0]) if row else []


def container_type(types: list[dict], ctype: str) -> dict | None:
    """The type of a container among those of its collection: its own, or the first one when it has none
    (so with one type every container is of it)."""
    return next((t for t in types if t["name"] == ctype), types[0]) if types else None


def set_container_types(con, collection_id: int, text: str) -> None:
    """Save the types. Containers follow: those without a type keep the first one they were shown as, and a
    type renamed in place (same number of lines) takes its containers along."""
    old, new = container_types(con, collection_id), parse_container_types(text)
    if old:
        con.execute("UPDATE item SET ctype=? WHERE collection_id=? AND kind='container' AND ctype=''", (old[0]["name"], collection_id))
    if len(old) == len(new):
        names = {t["name"] for t in new}
        for before, after in zip(old, new):
            if before["name"] != after["name"] and before["name"] not in names:
                con.execute("UPDATE item SET ctype=? WHERE collection_id=? AND ctype=?", (after["name"], collection_id, before["name"]))
    con.execute("UPDATE collection SET container_types=? WHERE id=?",
                ("\n".join(t["name"] if t["plural"] == t["name"] else f"{t['name']} | {t['plural']}" for t in new), collection_id))


def split_kind(value: str) -> tuple[str, str]:
    """A kind as the forms send it: "container:Set" is a container of the type Set -> (kind, type)."""
    kind, _, ctype = (value or "").partition(":")
    return kind, (ctype.strip() if kind == "container" else "")


def create_token(con, user_id: int, name: str, collection_id: int | None = None) -> str:
    """A new access key of a user; only its hash is kept, so it is shown once."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    con.execute("INSERT INTO api_token(user_id, name, hash, prefix, collection_id) VALUES(?,?,?,?,?)",
                (user_id, " ".join((name or "").split())[:60], _token_hash(token), token[:7], collection_id))
    return token


def token_user(con, token: str):
    """(user, collection_id of the key or None) for a valid key, else None. Notes when it was used."""
    if not token.startswith(TOKEN_PREFIX):
        return None
    row = con.execute("SELECT t.id AS token_id, t.collection_id AS token_collection, u.* FROM api_token t "
                      "JOIN users u ON u.id=t.user_id WHERE t.hash=?", (_token_hash(token),)).fetchone()
    if not row:
        return None
    con.execute("UPDATE api_token SET last_used=datetime('now') WHERE id=?", (row["token_id"],))
    con.commit()
    return row


def tokens_of(con, user_id: int) -> list:
    return con.execute("SELECT t.*, c.name AS collection_name FROM api_token t LEFT JOIN collection c ON c.id=t.collection_id "
                       "WHERE t.user_id=? ORDER BY t.created DESC, t.id DESC", (user_id,)).fetchall()


# ------------------------------------------------- fact sources of a collection (Open Food Facts …)

def collection_sources(con, collection_id: int | None) -> list[dict]:
    """The fact sources a collection uses, in order: [{source, settings}]."""
    if not collection_id:
        return []
    return [{"source": r["source"], "settings": json.loads(r["settings"] or "{}")}
            for r in con.execute("SELECT source, settings FROM collection_source WHERE collection_id=? ORDER BY pos, source", (collection_id,))]


def set_collection_sources(con, collection_id: int, chosen: list[tuple[str, dict]]) -> None:
    con.execute("DELETE FROM collection_source WHERE collection_id=?", (collection_id,))
    for pos, (source, settings) in enumerate(chosen):
        con.execute("INSERT INTO collection_source(collection_id, source, settings, pos) VALUES(?,?,?,?)",
                    (collection_id, source, json.dumps(settings), pos))


def hidden_collections(con, user_id: int) -> set[int]:
    """The collections a user has hidden from the switch in the header (each user for themselves)."""
    return {r[0] for r in con.execute("SELECT collection_id FROM col_hidden WHERE user_id=?", (user_id,))}


def current_collection(con) -> int:
    return getattr(con, "collection", None) or default_collection(con)


def collections_as_tenants(con) -> None:
    """Once: collections become separate areas. Places belong to none (all share them); every box, compartment
    and thing, every template and shopping list entry belongs to exactly one. What had none goes to a new
    collection "General" ("Allgemein" for a German administrator); a template used in several collections is
    copied into each of them. Hiding collections is gone: one works in one collection at a time."""
    if setting(con, "tenants_v1"):
        return
    admin = con.execute("SELECT locale FROM users ORDER BY admin DESC, id LIMIT 1").fetchone()
    general = "Allgemein" if admin and admin["locale"].startswith("de") else "General"
    loose = con.execute("SELECT 1 FROM item WHERE kind!='place' AND collection_id IS NULL UNION ALL "
                        "SELECT 1 FROM shop WHERE collection_id IS NULL UNION ALL SELECT 1 FROM vtemplate LIMIT 1").fetchone()
    con.execute("UPDATE item SET collection_id=NULL WHERE kind='place'")
    if loose:
        known = con.execute("SELECT id FROM collection").fetchall()
        target = None
        if con.execute("SELECT 1 FROM item WHERE kind!='place' AND collection_id IS NULL UNION ALL "
                       "SELECT 1 FROM shop WHERE collection_id IS NULL LIMIT 1").fetchone() or not known:
            target = con.execute("INSERT INTO collection(name) VALUES(?)", (general,)).lastrowid
        target = target or known[0]["id"]
        con.execute("UPDATE item SET collection_id=? WHERE kind!='place' AND collection_id IS NULL", (target,))
        con.execute("UPDATE shop SET collection_id=? WHERE collection_id IS NULL", (target,))
    rebuild = "UNIQUE(collection_id, name)" not in (con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='vtemplate'").fetchone()["sql"])
    if rebuild:
        con.execute("CREATE TABLE vtemplate_new(id INTEGER PRIMARY KEY, collection_id INTEGER REFERENCES collection(id) ON DELETE CASCADE, "
                    "name TEXT NOT NULL, fields TEXT NOT NULL DEFAULT '', pattern TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT '{}', "
                    "drawing TEXT NOT NULL DEFAULT '', UNIQUE(collection_id, name))")
        con.execute("INSERT INTO vtemplate_new(id,name,fields,pattern,data,drawing) SELECT id,name,fields,pattern,data,drawing FROM vtemplate")
        con.execute("DROP TABLE vtemplate")
        con.execute("ALTER TABLE vtemplate_new RENAME TO vtemplate")
    for t in con.execute("SELECT * FROM vtemplate WHERE collection_id IS NULL").fetchall():
        try:
            data = json.loads(t["data"] or "{}")
        except ValueError:
            data = {}
        wanted = data.pop("collection_id", "")
        used = [r[0] for r in con.execute("SELECT collection_id FROM item WHERE vtemplate_id=? GROUP BY collection_id "
                                          "ORDER BY COUNT(*) DESC", (t["id"],)) if r[0]]
        own = int(wanted) if str(wanted).isdigit() and con.execute("SELECT 1 FROM collection WHERE id=?", (int(wanted),)).fetchone() else None
        own = own or (used[0] if used else default_collection(con, general))
        con.execute("UPDATE vtemplate SET collection_id=?, data=? WHERE id=?", (own, json.dumps(data, ensure_ascii=False), t["id"]))
        for other in used:
            if other == own:
                continue
            copy = con.execute("INSERT INTO vtemplate(collection_id,name,fields,pattern,data,drawing) VALUES(?,?,?,?,?,?)",
                               (other, t["name"], t["fields"], t["pattern"], json.dumps(data, ensure_ascii=False), t["drawing"])).lastrowid
            con.execute("UPDATE item SET vtemplate_id=? WHERE vtemplate_id=? AND collection_id=?", (copy, t["id"], other))
    con.execute("DROP TABLE IF EXISTS hidden")
    set_setting(con, "tenants_v1", "1")


def tags_with_category(data: dict) -> dict:
    """Template data of older versions (and of catalogues) may carry a category: it becomes one of its tags."""
    data = dict(data)
    category = str(data.pop("category", "") or "")
    if category.strip():
        data["tags"] = ", ".join(parse_tags(", ".join([str(data.get("tags", "") or ""), category])))
    return data


def categories_to_tags(con) -> None:
    """Categories are gone: there are tags. Once, every category becomes a tag of its things and of its templates."""
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='category'").fetchone():
        if any(r[1] == "category_id" for r in con.execute("PRAGMA table_info(item)")):
            for r in con.execute("SELECT i.id, c.name FROM item i JOIN category c ON c.id=i.category_id").fetchall():
                for t in parse_tags(r["name"]):
                    con.execute("INSERT OR IGNORE INTO tag(item_id,tag) VALUES(?,?)", (r["id"], t))
                refresh_search(con, r["id"])
            con.execute("UPDATE item SET category_id=NULL")
        con.execute("DROP TABLE category")
    for r in con.execute("SELECT id, data FROM vtemplate WHERE data LIKE '%\"category\"%'").fetchall():
        try:
            data = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        if "category" in data:
            con.execute("UPDATE vtemplate SET data=? WHERE id=?", (json.dumps(tags_with_category(data), ensure_ascii=False), r["id"]))


# --------------------------------------------------------------------- settings

def setting(con, key: str, default: str = "") -> str:
    r = con.execute("SELECT value FROM setting WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def add_hints(con, item_id: int, **values) -> None:
    """Notes for the item's page kept with it (in the proposal field): the stored thing a draft probably is,
    the name the AI gave before a fact source renamed it. None removes one."""
    row = con.execute("SELECT proposal FROM item WHERE id=?", (item_id,)).fetchone()
    try:
        data = json.loads(row["proposal"] or "{}") if row else {}
    except ValueError:
        data = {}
    data.update(values)
    data = {k: v for k, v in data.items() if v is not None}
    con.execute("UPDATE item SET proposal=? WHERE id=?", (json.dumps(data, ensure_ascii=False) if data else "", item_id))


def next_item_id(con) -> int:
    """A number no item ever had: SQLite would give the number of a deleted last item again, and an old link
    (a page from before, a printed list, the log) would then open a different thing."""
    used = max(int(setting(con, "item_id_max", "0") or 0), con.execute("SELECT COALESCE(MAX(id),0) FROM item").fetchone()[0])
    set_setting(con, "item_id_max", str(used + 1))
    return used + 1


def set_setting(con, key: str, value: str) -> None:
    con.execute(
        "INSERT INTO setting(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


# ------------------------------------------------------------------------ codes

def instance_id(con) -> str:
    """ID of this Kramkiste instance; part of every QR code so apps can tell instances apart."""
    value = setting(con, "instance_id")
    if not value:
        value = "".join(secrets.choice(ALPHABET) for _ in range(6))
        set_setting(con, "instance_id", value)
    return value


def instance_aliases(con) -> list[str]:
    """IDs of other (old) instances this one has taken over: their printed labels are accepted here."""
    own = instance_id(con)
    out = []
    for part in re.split(r"[\s,;]+", setting(con, "instance_aliases")):
        value = norm_code(part) if part else ""
        if value and code_valid(value) and value != own and value not in out:
            out.append(value)
    return out


GRID = re.compile(r"(?<![\d.,])(\d{1,2})\s*[x×*]\s*(\d{1,2})(?![\d.,]|\s*mm|\s*cm)", re.IGNORECASE)


def norm_grid(text) -> str:
    """"8 x 4" -> "8x4" (columns x rows, at most 20 each); anything else -> ""."""
    m = GRID.fullmatch((text or "").strip())
    if not m or not (1 <= int(m.group(1)) <= 20 and 1 <= int(m.group(2)) <= 20):
        return ""
    return f"{int(m.group(1))}x{int(m.group(2))}"


def grid_of(item, compartments: int) -> tuple[int, int] | None:
    """Columns and rows of a container's compartments: what was stored, otherwise an "8x4" in its name or
    description that matches the number of compartments."""
    if compartments < 2:
        return None
    stored = norm_grid(item["grid"])
    if stored:
        cols, rows = map(int, stored.split("x"))
        return cols, max(rows, -(-compartments // cols))
    for m in GRID.finditer(f"{item['name']} {item['description']}"):
        if int(m.group(1)) * int(m.group(2)) == compartments:
            return int(m.group(1)), int(m.group(2))
    return None


def _cell(text) -> tuple[int, int, int, int] | None:
    try:
        c, r, w, h = (int(x) for x in (text or "").split(","))
    except ValueError:
        return None
    return (c, r, w, h) if min(c, r, w, h) >= 1 else None


def shelf_layout(item, boxes: list) -> dict | None:
    """A place as a shelf: its boxes and places in a grid of slots (columns x rows, set by hand). Free slots stay
    visible; more rows are added if the boxes do not fit."""
    stored = norm_grid(item["grid"])
    if item["kind"] != "place" or not stored:
        return None
    cols, rows = map(int, stored.split("x"))
    lay = grid_layout(item, boxes, (cols, max(rows, -(-len(boxes) // cols)))) or {"cols": cols, "rows": rows, "cells": {}}
    lay["rows"] = max(rows, lay["rows"])
    taken = {(c, r) for c, r, _w, _h in lay["cells"].values()}
    lay["free"] = [(c, r) for r in range(1, lay["rows"] + 1) for c in range(1, cols + 1) if (c, r) not in taken]
    return lay


def grid_layout(item, comps: list, size: tuple[int, int] | None = None) -> dict | None:
    """Where every compartment sits in the grid of its container: {cols, rows, cells: {id: (col, row, width, height)}}.
    A compartment keeps the cell stored for it (merged ones span several); all others fill the free cells in order."""
    size = size or grid_of(item, len(comps))
    if not size:
        return None
    cols, rows = size
    if size and not comps:
        return {"cols": cols, "rows": rows, "cells": {}}
    cells: dict[int, tuple[int, int, int, int]] = {}
    used: set[tuple[int, int]] = set()
    for k in comps:
        cell = _cell(k["cell"])
        if not cell or cell[0] + cell[2] - 1 > cols:
            continue
        area = {(x, y) for x in range(cell[0], cell[0] + cell[2]) for y in range(cell[1], cell[1] + cell[3])}
        if not area & used:
            cells[k["id"]] = cell
            used |= area
    x, y = 1, 1
    for k in comps:
        if k["id"] in cells:
            continue
        while (x, y) in used:
            x, y = (x + 1, y) if x < cols else (1, y + 1)
        cells[k["id"]] = (x, y, 1, 1)
        used.add((x, y))
    return {"cols": cols, "rows": max(y for _x, y in used) if used else rows, "cells": cells}


def save_layout(con, item_id: int, cols: int, rows: int, cells: dict) -> None:
    """Store the grid and every compartment's cell; the list order follows the grid (row by row)."""
    con.execute("UPDATE item SET grid=? WHERE id=?", (f"{cols}x{rows}", item_id))
    for pos, (cid, (c, r, w, h)) in enumerate(sorted(cells.items(), key=lambda kv: (kv[1][1], kv[1][0])), 1):
        con.execute("UPDATE item SET cell=?, pos=? WHERE id=?", (f"{c},{r},{w},{h}", pos, cid))


def merge_into(con, keep: int, gone: int) -> None:
    """Two compartments become one: everything in the second moves into the first, the second goes to the trash."""
    for r in con.execute("SELECT id FROM item WHERE parent_id=?", (gone,)).fetchall():
        move(con, r["id"], keep)
    for r in con.execute("SELECT item_id, quantity FROM stock WHERE parent_id=?", (gone,)).fetchall():
        con.execute("DELETE FROM stock WHERE item_id=? AND parent_id=?", (r["item_id"], gone))
        add_stock(con, r["item_id"], keep, r["quantity"])
    delete(con, gone)


def set_grid(con, item_id: int, text) -> None:
    con.execute("UPDATE item SET grid=? WHERE id=?", (norm_grid(text), item_id))


def norm_code(text: str) -> str:
    """Turn typed input or a scanned link into the bare code."""
    text = text.strip().rstrip("/")
    if "/" in text:
        text = text.rsplit("/", 1)[1]
    return text.upper().replace("-", "").replace(" ", "")


def code_valid(code: str) -> bool:
    return 3 <= len(code) <= 12 and code.isascii() and code.isalnum()


def new_codes(con, count: int) -> list[str]:
    length = int(setting(con, "code_length", "4"))
    codes: list[str] = []
    while len(codes) < count:
        c = "".join(secrets.choice(ALPHABET) for _ in range(length))
        try:
            con.execute("INSERT INTO code(code) VALUES(?)", (c,))
            codes.append(c)
        except sqlite3.IntegrityError:
            # Collision: once the space gets crowded, codes grow by one character.
            used = con.execute("SELECT COUNT(*) FROM code").fetchone()[0]
            if used > len(ALPHABET) ** length // 4:
                length += 1
                set_setting(con, "code_length", str(length))
    return codes


def codes_of(con, item_id: int) -> list[str]:
    return [r["code"] for r in con.execute(
        "SELECT code FROM code WHERE item_id=? ORDER BY created, code", (item_id,))]


def ensure_code(con, item_id: int) -> str:
    existing = codes_of(con, item_id)
    if existing:
        return existing[0]
    c = new_codes(con, 1)[0]
    con.execute("UPDATE code SET item_id=? WHERE code=?", (item_id, c))
    return c


def assign_code(con, code: str, item_id: int) -> None:
    con.execute(
        "INSERT INTO code(code,item_id) VALUES(?,?) "
        "ON CONFLICT(code) DO UPDATE SET item_id=excluded.item_id",
        (code, item_id),
    )


# ------------------------------------------------------------------------ items

def _search_text(name: str, description: str, quantity: str, tags: str = "") -> str:
    return f"{name}\n{description}\n{quantity}\n{tags}".casefold()


# ------------------------------------------------------------------------- tags

def tags_of(con, item_id: int) -> list[str]:
    return [r[0] for r in con.execute("SELECT tag FROM tag WHERE item_id=? ORDER BY tag", (item_id,))]


# ------------------------------------------------- tags of a box from what is in it

AUTO_TAGS_MAX = 5


def auto_tags_of(con, item_id: int) -> list[str]:
    """The tags a box has from its contents (not the ones turned off)."""
    return [r[0] for r in con.execute("SELECT tag FROM autotag WHERE item_id=? AND off=0 ORDER BY tag", (item_id,))]


def refresh_auto_tags(con) -> None:
    """A box (container) carries the tags that at least half of the things in it have, two at least: a box of
    microcontrollers is found by "mikrocontroller" itself, and after sorting things into other boxes the tags
    follow. Things in its compartments and in boxes inside it count too, and things that lie there as a
    second place. Its own tags are not repeated; a tag turned off (removed on its page) stays off."""
    rows = con.execute("""
        WITH RECURSIVE under(box, node) AS (
            SELECT id, id FROM item WHERE kind='container'
            UNION
            SELECT u.box, i.id FROM under u JOIN item i ON i.parent_id=u.node WHERE i.kind IN ('compartment', 'container')),
        placed(thing, parent) AS (
            SELECT id, parent_id FROM item WHERE kind='thing' AND parent_id IS NOT NULL
            UNION SELECT item_id, parent_id FROM stock),
        inside(box, thing) AS (SELECT DISTINCT u.box, p.thing FROM under u JOIN placed p ON p.parent=u.node),
        total(box, n) AS (SELECT box, COUNT(*) FROM inside GROUP BY box)
        SELECT i.box, t.tag, COUNT(*) AS c, total.n
        FROM inside i JOIN tag t ON t.item_id=i.thing JOIN total ON total.box=i.box
        GROUP BY i.box, t.tag""").fetchall()
    wanted: dict[int, list[tuple[int, str]]] = {}
    for r in rows:
        if r["c"] >= 2 and r["c"] * 2 >= r["n"]:
            wanted.setdefault(r["box"], []).append((r["c"], r["tag"]))
    want = {(box, tag) for box, tags in wanted.items()
            for _c, tag in sorted(tags, key=lambda x: (-x[0], x[1]))[:AUTO_TAGS_MAX]}
    own = {(r[0], r[1]) for r in con.execute("SELECT t.item_id, t.tag FROM tag t JOIN item i ON i.id=t.item_id WHERE i.kind='container'")}
    want -= own
    have = {(r[0], r[1]): r[2] for r in con.execute("SELECT item_id, tag, off FROM autotag")}
    changed = set()
    for key, off in have.items():
        if key not in want and not off:
            con.execute("DELETE FROM autotag WHERE item_id=? AND tag=?", key)
            changed.add(key[0])
    for key in want - set(have):
        con.execute("INSERT INTO autotag(item_id, tag) VALUES(?,?)", key)
        changed.add(key[0])
    for box in changed:
        refresh_search(con, box)


def turn_off_auto_tag(con, item_id: int, tag: str) -> bool:
    """Removed on the box's page: it does not come back by itself."""
    return con.execute("UPDATE autotag SET off=1 WHERE item_id=? AND tag=? AND off=0", (item_id, tag)).rowcount > 0


def all_tags(con) -> list[tuple[str, int]]:
    """The tags in use, most used first: of the collection worked in (a tag of another one is not offered)."""
    where, args = scope(con)
    return [(r[0], r[1]) for r in con.execute(
        f"SELECT t.tag, COUNT(*) FROM tag t JOIN item i ON i.id=t.item_id WHERE 1=1{where} GROUP BY t.tag ORDER BY COUNT(*) DESC, t.tag", args)]


def parse_tags(text: str) -> list[str]:
    out = []
    for t in re.split(r"[,;\n#]+", text or ""):
        t = " ".join(t.split()).lower()[:40]
        if t and t not in out:
            out.append(t)
    return out


def _extra_text(con, item_id: int) -> str:
    """Tags and values as search text."""
    return " ".join(tags_of(con, item_id) + auto_tags_of(con, item_id) + [f"{p['name']} {p['value']}" for p in props_of(con, item_id)])


def refresh_search(con, item_id: int) -> None:
    it = con.execute("SELECT name,description,quantity FROM item WHERE id=?", (item_id,)).fetchone()
    if it:
        con.execute("UPDATE item SET search=? WHERE id=?",
                    (_search_text(it["name"], it["description"], it["quantity"], _extra_text(con, item_id)), item_id))


# ----------------------------------------------------------------------- values

def attachments_of(con, item_id: int) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT * FROM attachment WHERE item_id=? ORDER BY name COLLATE NUMERIC", (item_id,))]


def props_of(con, item_id: int) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT name, value FROM prop WHERE item_id=? ORDER BY rowid", (item_id,))]


def all_prop_names(con) -> list[str]:
    return [r[0] for r in con.execute("SELECT name FROM prop GROUP BY name ORDER BY COUNT(*) DESC, name")]


URL = re.compile(r"^https?://\S+$", re.IGNORECASE)


def parse_props(text) -> list[tuple[str, str]]:
    """"Resistance: 10 kOhm" per line (or separated by ;). Lines without a colon are ignored."""
    if isinstance(text, (list, tuple)):
        text = "\n".join(text)
    out = []
    for line in re.split(r"[\n;]+", text or ""):
        if URL.match(line.strip()):                     # a bare address: a link without a name of its own
            out.append(("Link", line.strip()[:1000]))
            continue
        name, sep, value = line.partition(":")
        name, value = " ".join(name.split())[:60], " ".join(value.split())
        value = value[:1000 if URL.match(value) else 200]
        if sep and name and value:
            out.append((name, value))
    return out


def load_units(con) -> None:
    units.configure([(r["name"], bool(r["si"]), r["aliases"], r["factor"], r["of_unit"], r["offset"])
                     for r in con.execute("SELECT * FROM unit_def ORDER BY pos, id")])


def unit_defs(con) -> list[dict]:
    """The units with how many values use each."""
    used = {r[0]: r[1] for r in con.execute("SELECT base, COUNT(*) FROM prop WHERE base!='' GROUP BY base")}
    return [dict(r) | {"used": used.get(r["name"], 0)} for r in con.execute("SELECT * FROM unit_def ORDER BY pos, id")]


def renormalize(con) -> int:
    """Read every value again with the current units (after the units were changed); template names follow."""
    ids = [r[0] for r in con.execute("SELECT DISTINCT item_id FROM prop").fetchall()]
    for i in ids:
        set_props(con, i, [(p["name"], p["value"]) for p in props_of(con, i)])
        apply_pattern(con, i)
    return len(ids)


def shown_names(con) -> dict[str, str]:
    """Login name -> name to show (the change log keeps the login name)."""
    return {r["name"]: r["display_name"] or r["name"] for r in con.execute("SELECT name, display_name FROM users")}


def collection_fields(con, item_id: int) -> tuple[str, list[dict]]:
    """The fields every thing of the item's collection has (name of the collection, fields)."""
    row = con.execute("SELECT c.name, c.fields FROM item i JOIN collection c ON c.id=i.collection_id WHERE i.id=?",
                      (item_id,)).fetchone()
    return (row["name"], parse_fields(row["fields"])) if row else ("", [])


LIST_COLUMN = re.compile(r"^(.*?)\s*@\s*([^@]+?)\s*$")


def parse_groups(text: str) -> list[dict]:
    """Tables of a collection, one per line: "Source + = supplier, order number, URL" (the "+": as many rows as
    needed) or "Delivery = supplier, order number" (one row). A column may carry a unit like a template field,
    or "@List" for a choice from one of the lists of the settings: "Supplier @Suppliers"."""
    groups = []
    for line in (text or "").splitlines():
        name, _sep, parts = line.partition("=")
        name = name.strip()
        multiple = name.endswith("+")
        name = name.rstrip("+").strip()
        fields = []
        for part in (p.strip() for p in parts.split(",") if p.strip()):
            m = LIST_COLUMN.match(part)
            field = parse_fields(m.group(1) if m else part)
            if field:
                fields.append({**field[0], "list": m.group(2) if m else ""})
        if name and fields:
            groups.append({"name": name, "fields": fields, "multiple": multiple})
    return groups


# ----------------------------------------------- lists of choices (suppliers …) for table columns

def choice_lists(con) -> list[dict]:
    """Every list with its entries: [{id, name, entries: [{id, name, url}]}]."""
    lists = [{"id": r["id"], "name": r["name"], "entries": []} for r in con.execute("SELECT id, name FROM choice_list ORDER BY name COLLATE NUMERIC")]
    by_id = {l["id"]: l for l in lists}
    for r in con.execute("SELECT id, list_id, name, url FROM choice ORDER BY pos, name COLLATE NUMERIC"):
        if r["list_id"] in by_id:
            by_id[r["list_id"]]["entries"].append({"id": r["id"], "name": r["name"], "url": r["url"]})
    return lists


def choice_link(url: str, row: dict[str, str], after: str = "") -> str:
    """The address of an entry for one table row: {Column} is that column's value, {} the value of the column
    right after the list column ("…&SEARCH={}" with the order number). Empty while a value is missing."""
    if not url.strip():
        return ""
    folded = {k.casefold(): v for k, v in row.items()}
    missing = False

    def fill(m):
        nonlocal missing
        value = after if not m.group(1) else folded.get(m.group(1).strip().casefold(), "")
        missing = missing or not value.strip()
        return quote(value.strip(), safe="")
    link = re.sub(r"\{([^{}]*)\}", fill, url.strip())
    return "" if missing or not URL.match(link) else link


def collection_rows(con, item_id: int) -> list[dict]:
    """The repeatable fields of the item's collection with the rows filled in so far (one row per supplier …).
    Row 1 of a part is stored under its name, row n under "name n"."""
    row = con.execute("SELECT c.repeat_fields FROM item i JOIN collection c ON c.id=i.collection_id WHERE i.id=?",
                      (item_id,)).fetchone()
    groups = parse_groups(row["repeat_fields"]) if row else []
    values = {p["name"]: p["value"] for p in props_of(con, item_id)}
    for g in groups:
        count = 1
        for name in values:
            for f in g["fields"]:
                m = re.fullmatch(re.escape(f["name"]) + r" (\d+)", name)
                if m:
                    count = max(count, int(m.group(1)))
        count = count if g["multiple"] else 1
        g["rows"] = [[{**f, "key": f["name"] if n == 1 else f"{f['name']} {n}",
                       "value": values.get(f["name"] if n == 1 else f"{f['name']} {n}", "")} for f in g["fields"]]
                     for n in range(1, count + 1)]
    lists = {l["name"].casefold(): l["entries"] for l in choice_lists(con)} if any(f["list"] for g in groups for f in g["fields"]) else {}
    for g in groups:
        for f in g["fields"]:
            f["choices"] = lists.get(f["list"].casefold(), []) if f["list"] else []
        for r in g["rows"]:
            by_name = {cell["name"]: cell["value"] for cell in r}
            for i, cell in enumerate(r):
                choices = lists.get(cell["list"].casefold(), []) if cell["list"] else []
                entry = next((e for e in choices if e["name"] == cell["value"]), None)
                # a value that is not (or no longer) in the list stays choosable, so nothing is lost
                cell["choices"] = choices + ([] if entry or not cell["value"] or not cell["list"] else [{"id": 0, "name": cell["value"], "url": ""}])
                cell["link"] = choice_link(entry["url"], by_name, r[i + 1]["value"] if i + 1 < len(r) else "") if entry else ""
    return groups


def field_units(con, item_id: int) -> dict[str, str]:
    """Units of the value fields of an item's template and collection: {field name (casefolded): unit}."""
    row = con.execute("SELECT vtemplate_id FROM item WHERE id=?", (item_id,)).fetchone()
    tpl = next((t for t in templates(con) if row and t["id"] == row["vtemplate_id"]), None)
    out = {f["name"].casefold(): f["unit"] for f in collection_fields(con, item_id)[1] if f["unit"]}
    out.update({f["name"].casefold(): f["unit"] for f in tpl["fields"] if f["unit"]} if tpl else {})
    return out


def norm_pairs(pairs: list[tuple[str, str]], hints: dict[str, str]) -> list[tuple[str, str, float | None, str]]:
    """(name, value) -> (name, value as shown, number in the main unit or None, main unit)."""
    out = []
    for name, value in pairs:
        amount = units.parse(value, hints.get(name.casefold(), "")) if value and not URL.match(value.strip()) else None
        out.append((name, amount.shown if amount else value, amount.value if amount else None, amount.unit if amount else ""))
    return out


def set_props(con, item_id: int, pairs: list[tuple[str, str]], hints: dict[str, str] | None = None) -> None:
    """Store values; a value with a unit is written one way ("10 kΩ") and gets its number in the main unit."""
    hints = field_units(con, item_id) if hints is None else hints
    for name, value, num, base in norm_pairs(pairs, hints):
        con.execute("INSERT INTO prop(item_id,name,value,num,base) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(item_id,name) DO UPDATE SET value=excluded.value, num=excluded.num, base=excluded.base",
                    (item_id, name, value, num, base))
    refresh_search(con, item_id)


FREE_MARKS = ("…", "...")
EMPTY_MARK = "∅"
EMPTY_WORDS = ("∅", "(null)", "null", "(leer)", "(empty)")


def parse_fields(text: str) -> list[dict]:
    """Value fields, one per line: "Name", "Name [unit]", "Name [unit]: option | option | …" (templates, collections)."""
    fields = []
    for line in (text or "").splitlines():
        name, _sep, opts = line.partition(":")
        unit = ""
        name = name.replace("!", " ")
        m = re.match(r"^(.*?)\s*\[([^\]]*)\]\s*$", name)       # "Resistance [kΩ]: 1 | 10": the unit is optional
        if m:
            name, unit = m.group(1), m.group(2).strip()
        options = [o.strip() for o in opts.split("|") if o.strip()]
        # The listed values are fixed: only they can be chosen. "…" as an entry ("10k | 100k | …") also allows a
        # value typed by hand; a field without any values is always typed.
        # "∅" (also written "(null)") is the empty value: with a unit it stands for the unit alone,
        # e.g. "Resistance [Ω]: ∅ | k | M" offers Ω, kΩ and MΩ.
        options = [EMPTY_MARK if o.casefold() in EMPTY_WORDS else o for o in options]
        options = list(dict.fromkeys(options))
        free = any(o in FREE_MARKS for o in options)
        options = [o for o in options if o not in FREE_MARKS]
        if name.strip():
            shown = []
            for o in options:
                amount = units.parse(o, unit) if o != EMPTY_MARK else None
                shown.append(amount.shown if amount else (unit if o == EMPTY_MARK and unit else (f"{o} {unit}" if unit and re.search(r"\d", o) else f"{o}{unit}")))
            fields.append({"name": name.strip(), "unit": unit, "options": options, "shown": shown, "free": free or not options})
    return fields


def templates(con) -> list[dict]:
    """Templates: a name, a name pattern, value fields ("Name" or "Name: option | option") and what a new
    item made from it starts with (kind, description, tags, compartments, contents)."""
    out = []
    # those of the collection worked in (one without a collection, which only older data can have, is seen everywhere)
    where, args = ("WHERE collection_id=? OR collection_id IS NULL ", (con.collection,)) if getattr(con, "collection", None) else ("", ())
    for r in con.execute(f"SELECT id, name, fields, pattern, data, drawing, collection_id FROM vtemplate {where}ORDER BY name COLLATE NUMERIC", args):
        fields = parse_fields(r["fields"])
        try:
            data = json.loads(r["data"] or "{}")
        except ValueError:
            data = {}
        data = {"kind": data.get("kind") or "thing", "description": data.get("description", ""), "tags": data.get("tags", ""),
                "compartments": data.get("compartments") or "", "contents": data.get("contents", "")}
        out.append({"id": r["id"], "name": r["name"], "fields": fields, "text": r["fields"], "pattern": r["pattern"], "data": data,
                    "drawing": r["drawing"], "collection_id": r["collection_id"],
                    "used": con.execute("SELECT COUNT(*) FROM item WHERE vtemplate_id=?", (r["id"],)).fetchone()[0]})
    return out


def learn_options(con, template_id: int, pairs: list[tuple[str, str]]) -> None:
    """A value typed by hand that the template does not suggest yet becomes a suggestion for the next time."""
    tpl = next((t for t in templates(con) if t["id"] == template_id), None)
    if not tpl:
        return
    given = {n.casefold(): v.strip() for n, v in pairs if v.strip()}
    changed = False
    for f in tpl["fields"]:
        value = given.get(f["name"].casefold())
        if not value or not f["free"]:
            continue
        amount = units.parse(value, f["unit"])
        if amount and (amount.unit or (amount.prefixed and not value.replace(" ", "").isdigit())):   # "1 k" is "1k"
            numbers = [a.value for a in (units.parse(o, f["unit"]) for o in f["options"]) if a]
            if any(abs(n - amount.value) <= 1e-9 * max(abs(n), abs(amount.value)) for n in numbers):
                continue
            value = units.field_option(amount.value, f["unit"]) if f["unit"] else amount.shown
        elif f["unit"] and value.endswith(f["unit"]):
            value = value[:-len(f["unit"])].strip()
        known = {o.casefold() for o in f["options"]} | {f"{o} {f['unit']}".casefold() for o in f["options"]}
        if value and "|" not in value and value.casefold() not in known and value not in {o + f["unit"] for o in f["options"]}:
            f["options"].append(value)
            changed = True
    if changed:
        lines = [f["name"] + (f" [{f['unit']}]" if f["unit"] else "") + (": " + " | ".join(f["options"] + (["…"] if f["free"] else [])) if f["options"] else "")
                 for f in tpl["fields"]]
        con.execute("UPDATE vtemplate SET fields=? WHERE id=?", ("\n".join(lines), template_id))


def template_by_name(con, name: str) -> dict | None:
    wanted = (name or "").strip().casefold()
    return next((t for t in templates(con) if t["name"].casefold() == wanted), None) if wanted else None


def pattern_name(pattern: str, values: dict[str, str]) -> str:
    folded = {k.casefold(): v for k, v in values.items()}
    name = re.sub(r"\{([^}]*)\}", lambda m: folded.get(m.group(1).strip().casefold(), ""), pattern)
    return " ".join(name.replace(" ,", ",").split()).strip(" ,")


def thing_from_template(con, template_id: int, pairs: list[tuple[str, str]], parent_id: int | None, quantity: str = "") -> int | None:
    """A thing described by a template and its values. If exactly this thing exists already (same template,
    same values) it also lies in parent_id; otherwise it is created there."""
    tpl = next((t for t in templates(con) if t["id"] == template_id), None)
    if not tpl:
        return None
    hints = {f["name"].casefold(): f["unit"] for f in tpl["fields"] if f["unit"]}
    pairs = [(n, v) for n, v, _num, _base in norm_pairs(pairs, hints)]
    name = pattern_name(tpl["pattern"], dict(pairs)) if tpl["pattern"].strip() else ""
    name = name or " ".join([tpl["name"], *[v for _n, v in pairs]]).strip()
    given = {n.casefold(): v.strip().casefold() for n, v in pairs if v.strip()}
    fields = [f["name"].casefold() for f in tpl["fields"]]
    twins = con.execute("SELECT id, parent_id FROM item WHERE kind='thing' AND vtemplate_id=? AND name=? COLLATE NOCASE " + SORT_ONLY + "ORDER BY id",
                        (template_id, name)).fetchall()
    auto = True
    for same in twins:
        have = {p["name"].casefold(): p["value"].strip().casefold() for p in props_of(con, same["id"])}
        if all(given.get(f, "") == have.get(f, "") for f in fields):          # exactly this thing: it also lies here
            if parent_id and same["parent_id"] != parent_id:
                add_stock(con, same["id"], parent_id, quantity)
            return same["id"]
    if twins:
        # Same name but another value (one the name pattern leaves out, such as mono/stereo): a thing of its own,
        # told apart by the values that differ.
        have = {p["name"].casefold(): p["value"].strip().casefold() for p in props_of(con, twins[0]["id"])}
        extra = [v.strip() for n, v in pairs if v.strip() and n.casefold() in fields and given[n.casefold()] != have.get(n.casefold(), "")]
        name, auto = " ".join([name, *extra]), False
    new = create(con, "thing", name, parent_id, "", quantity)
    set_props(con, new, pairs, hints)
    link_template(con, new, template_id, auto)
    learn_options(con, template_id, pairs)
    if tpl["data"]["tags"]:
        add_tags(con, new, parse_tags(tpl["data"]["tags"]))
    return new


def links_of(con, item_id: int) -> list[dict]:
    """Items this one belongs to or that belong to it (a free link, seen from both sides)."""
    rows = con.execute("SELECT i.* FROM item i WHERE i.id IN (SELECT b FROM link WHERE a=? UNION SELECT a FROM link WHERE b=?) "
                       "ORDER BY i.name COLLATE NUMERIC", (item_id, item_id)).fetchall()
    return [_hit(con, r) for r in rows]


def add_link(con, a: int, b: int) -> None:
    if a != b:
        con.execute("INSERT OR IGNORE INTO link(a,b) VALUES(?,?)", (min(a, b), max(a, b)))


def remove_link(con, a: int, b: int) -> None:
    con.execute("DELETE FROM link WHERE a=? AND b=?", (min(a, b), max(a, b)))


def link_template(con, item_id: int, template_id: int, autoname: bool) -> None:
    """The item follows a value template: its fields are shown for it and, with autoname, its name follows the pattern."""
    con.execute("UPDATE item SET vtemplate_id=?, autoname=? WHERE id=?", (template_id, 1 if autoname else 0, item_id))
    add_tags(con, item_id, template_tags(con, template_id))


def template_tags(con, template_id: int) -> list[str]:
    """The tags of a template: everything that belongs to the template carries them."""
    row = con.execute("SELECT data FROM vtemplate WHERE id=?", (template_id,)).fetchone()
    try:
        return parse_tags((json.loads(row["data"] or "{}") if row else {}).get("tags", ""))
    except (ValueError, AttributeError):
        return []


def apply_pattern(con, item_id: int) -> None:
    """Name from the template pattern, "Potentiometer {Resistance} {Curve}" -> "Potentiometer 10 kOhm log"."""
    it = con.execute("SELECT vtemplate_id, autoname FROM item WHERE id=?", (item_id,)).fetchone()
    if not it or not it["vtemplate_id"] or not it["autoname"]:
        return
    tpl = con.execute("SELECT pattern FROM vtemplate WHERE id=?", (it["vtemplate_id"],)).fetchone()
    if not tpl or not tpl["pattern"].strip():
        return
    name = pattern_name(tpl["pattern"], {p["name"]: p["value"] for p in props_of(con, item_id)})
    if name:
        con.execute("UPDATE item SET name=?, updated=CURRENT_TIMESTAMP WHERE id=?", (name, item_id))
        refresh_search(con, item_id)


def apply_template_everywhere(con, template_id: int) -> int:
    ids = [r[0] for r in con.execute("SELECT id FROM item WHERE vtemplate_id=?", (template_id,))]
    tags = template_tags(con, template_id)
    for i in ids:
        apply_pattern(con, i)
        if tags:
            add_tags(con, i, tags)
    return len(ids)


def outline_of(con, item_id: int) -> tuple[str, int]:
    """Contents of an item as outline text for the form ("Compartment 2: a; 3x b") and its compartment count."""
    lines, count = [], 0
    for k in con.execute("SELECT id, kind, name, quantity FROM item WHERE parent_id=? ORDER BY pos, id", (item_id,)):
        inner = [(f"{c['quantity']}x " if c["quantity"] else "") + c["name"]
                 for c in con.execute("SELECT name, quantity FROM item WHERE parent_id=? ORDER BY pos, id", (k["id"],))]
        if k["kind"] == "compartment":
            count += 1
        lines.append(f"{k['name']}: {'; '.join(inner)}" if inner else k["name"])
    return "\n".join(lines), count


def remove_prop(con, item_id: int, name: str) -> None:
    con.execute("DELETE FROM prop WHERE item_id=? AND name=?", (item_id, name))
    refresh_search(con, item_id)


def add_tags(con, item_id: int, tags: list[str]) -> None:
    for t in tags:
        con.execute("INSERT OR IGNORE INTO tag(item_id,tag) VALUES(?,?)", (item_id, t))
    refresh_search(con, item_id)


def remove_tag(con, item_id: int, tag: str) -> None:
    con.execute("DELETE FROM tag WHERE item_id=? AND tag=?", (item_id, tag))
    refresh_search(con, item_id)


# ------------------------------------------------- one thing in several places

def stocks(con, item_id: int) -> list[dict]:
    """Every place a thing lies in: its own place first, then the additional ones, each with a quantity."""
    it = item(con, item_id)
    out = []
    out.append({"parent_id": it["parent_id"] or 0, "quantity": it["quantity"], "primary": True,
                "path": path_text(con, it["parent_id"], True) if it["parent_id"] else ""})
    for r in con.execute("SELECT parent_id, quantity FROM stock WHERE item_id=? ORDER BY rowid", (item_id,)):
        out.append({"parent_id": r["parent_id"], "quantity": r["quantity"], "primary": False,
                    "path": path_text(con, r["parent_id"], True)})
    for s in out:
        # Where to look: the container (with its compartment) and, apart from it, the place the container stands in.
        chain = path(con, s["parent_id"]) if s["parent_id"] else []
        first = next((n for n, i in enumerate(chain) if i["kind"] != "place"), len(chain))
        s["where"] = " › ".join(i["name"] for i in chain[:first])
        s["inside"] = " › ".join(i["name"] for i in chain[first:])
        s["container_id"] = chain[first]["id"] if first < len(chain) else 0
        # every container with its code: that is what the label on the box says
        s["inside_parts"] = [{"name": i["name"], "code": (codes_of(con, i["id"]) or [""])[0] if i["kind"] == "container" else ""}
                             for i in chain[first:]]
        q = parse_qty(s["quantity"] or "")
        s["num"] = qty_number(s["quantity"]) if q else ("" if (s["quantity"] or "").strip() else "0")
        s["unit"] = q[3].strip() if q else ""
    return out


def piece_count(quantities: list[str]) -> str:
    """Pieces in a compartment: the sum of the leading numbers; a thing without a number counts as one."""
    total = 0.0
    for q in quantities:
        m = _NUMBER.match((q or "").strip())
        total += float(m.group(1).replace(",", ".")) if m else 1
    return _fmt_number(total)


def total_quantity(quantities: list[str]) -> str:
    """Sum of the leading numbers ("40", "100 pcs"; ranges add up: "10-12" and "5" are "15-17"); the unit of
    the first one stays."""
    total, top, unit, any_number, ranged, about = 0.0, 0.0, "", False, False, ""
    for q in quantities:
        p = parse_qty((q or "").strip())
        if p:
            total += p[1]
            top += p[2] if p[2] is not None else p[1]
            ranged = ranged or p[2] is not None
            about = about or p[0]
            unit = unit or p[3]
            any_number = True
    if not any_number:
        return quantities[0] if quantities else ""
    return about + _fmt_number(total) + (f"-{_fmt_number(top)}" if ranged else "") + unit


# A thing with a code of its own or a serial number is one particular piece: two multimeters of the same name are two
# entries, each in exactly one place. All other things are a sort ("5k pots") that may lie in several places.
SERIAL_NAMES = ("seriennummer", "seriennr", "seriennr.", "serial number", "serial", "serial no", "serial no.", "sn", "s/n")
_SERIAL_SQL = "(SELECT item_id FROM prop WHERE lower(name) IN (" + ",".join("'" + n + "'" for n in SERIAL_NAMES) + "))"
SORT_ONLY = f" AND id NOT IN (SELECT item_id FROM code WHERE item_id IS NOT NULL) AND id NOT IN {_SERIAL_SQL} "


def ident(con, item_id: int) -> str:
    """What tells one particular piece apart: its serial number, otherwise its code; "" for a sort of thing."""
    row = con.execute(f"SELECT value FROM prop WHERE item_id=? AND lower(name) IN ({','.join('?' * len(SERIAL_NAMES))}) LIMIT 1",
                      (item_id, *SERIAL_NAMES)).fetchone()
    if row:
        return "SN " + row["value"]
    code = con.execute("SELECT code FROM code WHERE item_id=? ORDER BY code LIMIT 1", (item_id,)).fetchone()
    return code["code"] if code else ""


def add_stock(con, item_id: int, parent_id: int, quantity: str) -> str | None:
    it = item(con, item_id)
    if it["kind"] != "thing":
        return "Only things can lie in several places."
    if it["parent_id"] and ident(con, item_id):
        return "A thing with its own code or serial number is one piece and lies in one place only."
    if parent_id == it["parent_id"] or con.execute(
            "SELECT 1 FROM stock WHERE item_id=? AND parent_id=?", (item_id, parent_id)).fetchone():
        return "The thing is already in this place."
    if not it["parent_id"]:                        # no place yet: this becomes its place
        con.execute("UPDATE item SET parent_id=?, quantity=? WHERE id=?", (parent_id, quantity.strip(), item_id))
    else:
        con.execute("INSERT INTO stock(item_id,parent_id,quantity) VALUES(?,?,?)", (item_id, parent_id, quantity.strip()))
    return None


def item(con, item_id: int):
    return con.execute("SELECT * FROM item WHERE id=?", (item_id,)).fetchone()


def create(con, kind: str, name: str, parent_id: int | None = None, description: str = "",
           quantity: str = "", collection_id: int | None = None, follow_box: bool = True, ctype: str = "") -> int:
    """follow_box: in a box of another collection the new item belongs to the box's collection; False keeps
    the given (or current) collection, for a thing that lies in a box of another collection."""
    if kind not in KINDS:
        kind = "thing"
    if kind != "thing":
        quantity = ""          # only things are counted, boxes and places are not
    name = name.strip() or "?"
    parent = item(con, parent_id) if parent_id else None
    if kind == "place":
        collection_id = None                        # places are shared by every collection
    elif follow_box and parent and parent["kind"] != "place" and parent["collection_id"]:
        collection_id = parent["collection_id"]     # in a box: the box's collection
    else:
        collection_id = collection_id or current_collection(con)
    pos = con.execute(
        "SELECT COALESCE(MAX(pos),0)+1 FROM item WHERE parent_id IS ?", (parent_id,)
    ).fetchone()[0]
    cur = con.execute(
        "INSERT INTO item(id,kind,name,description,quantity,search,parent_id,collection_id,pos,ctype) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (next_item_id(con), kind, name, description.strip(), quantity.strip(),
         _search_text(name, description, quantity), parent_id or None, collection_id, pos, ctype if kind == "container" else ""),
    )
    log(con, cur.lastrowid, "created", path_text(con, parent_id, True) if parent_id else "", name)
    return cur.lastrowid


def create_tree(con, nodes: list[dict], parent_id: int | None, link_existing: bool = False) -> list[int]:
    """Create an outline (see outline.py) below parent_id. With link_existing a thing that already
    exists under the same name is not made twice: it also lies in this place (its own quantity there)."""
    ids = []
    for n in nodes:
        if link_existing and parent_id and n["kind"] == "thing" and not n.get("children"):
            same = con.execute("SELECT id, parent_id FROM item WHERE kind='thing' AND name=? COLLATE NOCASE " + SORT_ONLY +
                               "ORDER BY id LIMIT 1", (n["name"],)).fetchone()
            if same:
                if same["parent_id"] != parent_id and not con.execute(
                        "SELECT 1 FROM stock WHERE item_id=? AND parent_id=?", (same["id"], parent_id)).fetchone():
                    add_stock(con, same["id"], parent_id, n.get("quantity", ""))
                ids.append(same["id"])
                continue
        new = create(con, n["kind"], n["name"], parent_id, n.get("description", ""),
                     n.get("quantity", ""))
        ids.append(new)
        create_tree(con, n.get("children", []), new, link_existing)
    return ids


# A quantity is text: "40", "100 pcs", "2.5 kg", a range "10-12" or about "ca. 10". The leading (lowest) number counts.
_NUMBER = re.compile(r"^\s*(?:(?:ca\.?|approx\.?|~|≈)\s*)?(\d+(?:[.,]\d+)?)(?:\s*[-–]\s*\d+(?:[.,]\d+)?)?(.*)$", re.S | re.I)
_QTY = re.compile(r"^\s*((?:ca\.?|approx\.?|~|≈)\s*)?(\d+(?:[.,]\d+)?)(?:\s*[-–]\s*(\d+(?:[.,]\d+)?))?(.*)$", re.S | re.I)


def parse_qty(text: str) -> tuple[str, float, float | None, str] | None:
    """"ca. 10 Stk" -> ("ca. ", 10, None, " Stk"); "10-12" -> ("", 10, 12, ""); None without a number."""
    m = _QTY.match(text or "")
    if not m:
        return None
    about, low, high, rest = m.groups()
    return about or "", float(low.replace(",", ".")), float(high.replace(",", ".")) if high else None, rest


def qty_number(text: str) -> str:
    """The number part as shown in the stepper: "10", "10-12", "ca. 10"."""
    q = parse_qty(text)
    if not q:
        return ""
    about, low, high, _rest = q
    return about + _fmt_number(low) + (f"-{_fmt_number(high)}" if high is not None else "")


def _fmt_number(n: float) -> str:
    return str(int(n)) if n == int(n) else f"{n:.3f}".rstrip("0").rstrip(".")


def adjust_quantity(con, item_id: int, delta: float, stock_parent: int | None = None) -> tuple[str, str] | None:
    """Add (or, negative, take out) an amount. The quantity is text: a leading number is changed,
    anything after it ("pcs", "kg") stays. Never goes below zero. None: the quantity is not a number."""
    if stock_parent:
        row = con.execute("SELECT quantity FROM stock WHERE item_id=? AND parent_id=?", (item_id, stock_parent)).fetchone()
    else:
        row = con.execute("SELECT quantity FROM item WHERE id=?", (item_id,)).fetchone()
    old = row["quantity"].strip()
    if old:
        q = parse_qty(old)
        if not q:
            return None
        about, n, high, rest = q
    else:
        about, n, high, rest = "", 0.0, None, ""
    if high is not None:                                # a range moves as a whole: 10-12, one out: 9-11
        low, top = max(0.0, n + delta), max(0.0, high + delta)
        new = about + (_fmt_number(low) if low == top else f"{_fmt_number(low)}-{_fmt_number(top)}") + rest
    else:
        new = about + _fmt_number(max(0.0, n + delta)) + rest
    return write_quantity(con, item_id, old, new, stock_parent)


def remove_stock(con, item_id: int, parent_id: int | None) -> str | None:
    """One place of a thing goes; if it was the first place, the next one takes over. The last one stays."""
    it = item(con, item_id)
    if parent_id == it["parent_id"]:
        nxt = con.execute("SELECT parent_id, quantity FROM stock WHERE item_id=? ORDER BY rowid LIMIT 1", (item_id,)).fetchone()
        if not nxt:
            return "A thing needs at least one place. Use Move to change it."
        con.execute("UPDATE item SET parent_id=?, quantity=? WHERE id=?", (nxt["parent_id"], nxt["quantity"], item_id))
        parent_id = nxt["parent_id"]
    con.execute("DELETE FROM stock WHERE item_id=? AND parent_id=?", (item_id, parent_id))
    return None


def transfer_stock(con, item_id: int, source: int, target: int, amount: str) -> str | None:
    """Move an amount of a thing from one of its places to another (also a new one). No amount, or all of it:
    the whole place moves; if the thing lies there already, the two quantities are added up."""
    it = item(con, item_id)
    main = it["parent_id"]
    if source == target:
        return "The thing is already in this place."
    places = {main} | {r[0] for r in con.execute("SELECT parent_id FROM stock WHERE item_id=?", (item_id,))}
    if source not in places:
        return "The storage location was not found or is ambiguous."
    here = it["quantity"] if source == main else con.execute(
        "SELECT quantity FROM stock WHERE item_id=? AND parent_id=?", (item_id, source)).fetchone()[0]
    have, want = parse_qty(here), parse_qty(amount)
    if amount.strip() and not want:
        return "The amount to move is not a number."
    if want and (not have or have[2] is not None):
        return "The quantity there is not a plain number, so a part cannot be taken out."
    move_all = not want or want[1] >= have[1]
    slot = lambda p: None if p == main else p                    # adjust_quantity: the first place lives in item
    if target in places:                                         # add to a place it already has
        n = (have[1] if have and have[2] is None else None) if move_all else want[1]
        if n is not None and adjust_quantity(con, item_id, n, slot(target)) is None:
            return "The quantity there is not a plain number, so a part cannot be taken out."
        if move_all:                                             # nothing left where it was
            return remove_stock(con, item_id, source)
        adjust_quantity(con, item_id, -n, slot(source))
        return None
    if move_all:                                                 # the whole place moves to the new one
        if source == main:
            return move(con, item_id, target)
        con.execute("UPDATE stock SET parent_id=? WHERE item_id=? AND parent_id=?", (target, item_id, source))
        return None
    adjust_quantity(con, item_id, -want[1], slot(source))
    con.execute("INSERT INTO stock(item_id,parent_id,quantity) VALUES(?,?,?)", (item_id, target, _fmt_number(want[1]) + have[3]))
    log(con, item_id, "quantity", f"{_fmt_number(want[1])}{have[3]} → {path_text(con, target, True)}")
    return None


def write_quantity(con, item_id: int, old: str, new: str, stock_parent: int | None = None) -> tuple[str, str]:
    """Store a new quantity text and log the change."""
    log(con, item_id, "quantity", f"{old or '0'} → {new}" + (f" ({path_text(con, stock_parent, True)})" if stock_parent else ""))
    if stock_parent:
        con.execute("UPDATE stock SET quantity=? WHERE item_id=? AND parent_id=?", (new, item_id, stock_parent))
        return old, new
    con.execute("UPDATE item SET quantity=?, updated=CURRENT_TIMESTAMP WHERE id=?", (new, item_id))
    refresh_search(con, item_id)
    return old, new


def update(con, item_id: int, kind: str, name: str, description: str, quantity: str, ctype: str | None = None) -> None:
    """ctype: the type of a container (see container_types); None keeps the one it has."""
    name = name.strip() or "?"
    if kind != "thing":
        quantity = ""
    before = item(con, item_id)
    if before:
        changes = [f"{before[k]} → {v}" for k, v in (("name", name), ("quantity", quantity.strip())) if before[k] != v]
        log(con, item_id, "edited", "; ".join(changes), name)
    con.execute(
        "UPDATE item SET kind=?, name=?, description=?, quantity=?, search=?, "
        "updated=CURRENT_TIMESTAMP WHERE id=?",
        (kind if kind in KINDS else "thing", name, description.strip(), quantity.strip(),
         _search_text(name, description, quantity, _extra_text(con, item_id)), item_id),
    )
    if kind != "container":
        con.execute("UPDATE item SET ctype='' WHERE id=? AND ctype!=''", (item_id,))
    elif ctype is not None:
        con.execute("UPDATE item SET ctype=? WHERE id=?", (ctype, item_id))
    # places belong to no collection (all share them); a place turned into a box or thing gets the one worked in
    if kind == "place":
        con.execute("UPDATE item SET collection_id=NULL WHERE id=?", (item_id,))
    elif before and before["kind"] == "place" and not before["collection_id"]:
        con.execute("UPDATE item SET collection_id=? WHERE id=?", (current_collection(con), item_id))


def set_warning(con, item_id: int, text: str) -> None:
    """The important note of a thing or box (a danger, a wrong label ...), shown on top when it is opened."""
    text = text.strip()
    before = item(con, item_id)
    if before and before["warning"] != text:
        log(con, item_id, "edited", f"⚠ {text}" if text else f"⚠ {before['warning']} → –")
        con.execute("UPDATE item SET warning=?, updated=CURRENT_TIMESTAMP WHERE id=?", (text, item_id))


def follow_collection(con, item_id: int, target_id: int | None) -> None:
    """The item goes to the collection of the box it was put into (asked in the place chooser)."""
    target = item(con, target_id) if target_id else None
    it = item(con, item_id)
    if target and it and target["kind"] != "place" and target["collection_id"] and target["collection_id"] != it["collection_id"]:
        set_collection(con, item_id, target["collection_id"])


def descendant_ids(con, item_id: int) -> list[int]:
    return [r[0] for r in con.execute(
        "WITH RECURSIVE n(id) AS (SELECT id FROM item WHERE parent_id=? "
        "UNION ALL SELECT i.id FROM item i JOIN n ON i.parent_id=n.id) SELECT id FROM n",
        (item_id,))]


def set_collection(con, item_id: int, collection_id: int | None) -> None:
    """An item and everything in it go to another collection; places stay shared."""
    if not collection_id:
        return
    ids = [item_id, *descendant_ids(con, item_id)]
    con.executemany("UPDATE item SET collection_id=? WHERE id=? AND kind!='place'", [(collection_id, i) for i in ids])


def move(con, item_id: int, target_id: int | None, follow_box: bool = True) -> str | None:
    """Re-parent an item. Returns an error message (English source text) if impossible. Into a box of another
    collection the item goes to that collection too, unless follow_box is False (it stays where it belongs)."""
    if target_id:
        if target_id == item_id or target_id in descendant_ids(con, item_id):
            return "An item cannot be moved into itself."
        target = item(con, target_id)
        if not target:
            return "Target not found."
        if target["kind"] != "place" and follow_box:  # into a box: it belongs to the box's collection
            set_collection(con, item_id, target["collection_id"])
    con.execute("UPDATE item SET parent_id=?, updated=CURRENT_TIMESTAMP WHERE id=?",
                (target_id or None, item_id))
    log(con, item_id, "moved", path_text(con, target_id, True) if target_id else "")
    return None


def copy_item(con, item_id: int, name: str, with_contents: bool = False) -> int | None:
    """A second box like this one, next to it: compartments with their names and grid, description, tags and
    values. No code and no photos, those belong to the one piece. With contents the things inside also lie
    in the copy (same quantities); single pieces with a code or serial number stay where they are."""
    src = item(con, item_id)
    if not src or src["kind"] == "thing":
        return None

    def clone(s, parent, new_name):
        new = create(con, s["kind"], new_name, parent, s["description"], ctype=s["ctype"])
        con.execute("UPDATE item SET grid=?, cell=?, pos=? WHERE id=?", (s["grid"], s["cell"] if parent != src["parent_id"] else "", s["pos"], new))
        add_tags(con, new, tags_of(con, s["id"]))
        set_props(con, new, [(p["name"], p["value"]) for p in props_of(con, s["id"])])
        for k in con.execute("SELECT * FROM item WHERE parent_id=? AND draft=0 ORDER BY pos, id", (s["id"],)).fetchall():
            if k["kind"] != "thing":
                clone(k, new, k["name"])
            elif with_contents and not ident(con, k["id"]):
                add_stock(con, k["id"], new, k["quantity"])
        if with_contents:
            for r in con.execute("SELECT item_id, quantity FROM stock WHERE parent_id=?", (s["id"],)).fetchall():
                add_stock(con, r["item_id"], new, r["quantity"])
        return new

    new_id = clone(src, src["parent_id"], name)
    con.execute("UPDATE item SET pos=(SELECT COALESCE(MAX(pos),0)+1 FROM item WHERE parent_id IS ?) WHERE id=?", (src["parent_id"], new_id))
    return new_id


def log(con, item_id: int | None, action: str, detail: str = "", name: str | None = None) -> None:
    """One line in the change log: who did what to which item."""
    if name is None:
        row = item(con, item_id) if item_id else None
        name = row["name"] if row else ""
    con.execute("INSERT INTO log(user,item_id,name,action,detail) VALUES(?,?,?,?,?)",
                (getattr(con, "user", ""), item_id, name, action, detail))


TRASH_DAYS = 30


def delete(con, item_id: int) -> None:
    """Deleting moves the item and everything inside it to the trash (a snapshot); photos stay on disk
    until the trash entry expires."""
    root = item(con, item_id)
    if not root:
        return
    ids = [item_id, *descendant_ids(con, item_id)]
    marks = ",".join("?" * len(ids))
    rows = lambda sql, args=ids: [dict(r) for r in con.execute(sql.format(m=marks), args)]
    data = {
        "root": item_id,
        "items": rows("SELECT * FROM item WHERE id IN ({m})"),
        "props": rows("SELECT * FROM prop WHERE item_id IN ({m})"),
        "tags": rows("SELECT * FROM tag WHERE item_id IN ({m})"),
        "photos": rows("SELECT item_id, file, original, crop FROM photo WHERE item_id IN ({m})"),
        "files": rows("SELECT item_id, name, stored, size, type, created FROM attachment WHERE item_id IN ({m})"),
        "codes": rows("SELECT code, item_id FROM code WHERE item_id IN ({m})"),
        "stock": rows("SELECT * FROM stock WHERE item_id IN ({m}) OR parent_id IN ({m})", ids + ids),
    }
    con.execute("INSERT INTO trash(user,name,kind,count,data) VALUES(?,?,?,?,?)",
                (getattr(con, "user", ""), root["name"], root["kind"], len(ids), json.dumps(data)))
    log(con, item_id, "deleted", path_text(con, root["parent_id"], True) if root["parent_id"] else "")
    con.execute("DELETE FROM item WHERE id=?", (item_id,))


def restore(con, trash_id: int) -> int | None:
    """Bring a trash entry back (with new ids). Returns the id of the restored item."""
    row = con.execute("SELECT * FROM trash WHERE id=?", (trash_id,)).fetchone()
    if not row:
        return None
    data = json.loads(row["data"])
    cols = [r[1] for r in con.execute("PRAGMA table_info(item)") if r[1] != "id"]
    exists = lambda table, value: bool(value) and con.execute(f"SELECT 1 FROM {table} WHERE id=?", (value,)).fetchone() is not None
    new: dict[int, int] = {}
    pending = data["items"]
    while pending:
        rest = []
        for it in pending:
            parent = it["parent_id"]
            if it["id"] == data["root"]:
                parent = parent if exists("item", parent) else None
            elif parent in new:
                parent = new[parent]
            else:
                rest.append(it)
                continue
            values = {c: it[c] for c in cols if c in it}
            values["parent_id"] = parent
            for column, table in (("vtemplate_id", "vtemplate"), ("collection_id", "collection")):
                if values.get(column) and not exists(table, values[column]):
                    values[column] = None
            if values.get("kind") == "place":
                values["collection_id"] = None
            elif not values.get("collection_id"):
                values["collection_id"] = current_collection(con)
            values = {"id": next_item_id(con), **values}
            cur = con.execute(f"INSERT INTO item({','.join(values)}) VALUES({','.join('?' * len(values))})", list(values.values()))
            new[it["id"]] = cur.lastrowid
        if len(rest) == len(pending):
            break
        pending = rest
    for p in data["props"]:
        if p["item_id"] in new:
            con.execute("INSERT OR IGNORE INTO prop(item_id,name,value) VALUES(?,?,?)", (new[p["item_id"]], p["name"], p["value"]))
    for t in data["tags"]:
        if t["item_id"] in new:
            con.execute("INSERT OR IGNORE INTO tag(item_id,tag) VALUES(?,?)", (new[t["item_id"]], t["tag"]))
    for p in data["photos"]:
        if p["item_id"] in new and (PHOTO_DIR / p["file"]).is_file():
            original = p.get("original", "") if p.get("original") and (PHOTO_DIR / p["original"]).is_file() else ""
            con.execute("INSERT INTO photo(item_id,file,original,crop) VALUES(?,?,?,?)",
                        (new[p["item_id"]], p["file"], original, p.get("crop", "") if original else ""))
    for f in data.get("files", []):
        if f["item_id"] in new and (FILE_DIR / f["stored"]).is_file():
            con.execute("INSERT INTO attachment(item_id,name,stored,size,type,created) VALUES(?,?,?,?,?,?)",
                        (new[f["item_id"]], f["name"], f["stored"], f["size"], f["type"], f["created"]))
    for c in data["codes"]:
        if c["item_id"] in new:
            con.execute("INSERT OR IGNORE INTO code(code) VALUES(?)", (c["code"],))
            con.execute("UPDATE code SET item_id=? WHERE code=? AND item_id IS NULL", (new[c["item_id"]], c["code"]))
    for st in data["stock"]:
        thing = new.get(st["item_id"]) or (st["item_id"] if exists("item", st["item_id"]) else None)
        place = new.get(st["parent_id"]) or (st["parent_id"] if exists("item", st["parent_id"]) else None)
        if thing and place:
            con.execute("INSERT OR IGNORE INTO stock(item_id,parent_id,quantity) VALUES(?,?,?)", (thing, place, st["quantity"]))
    con.execute("DELETE FROM trash WHERE id=?", (trash_id,))
    root = new.get(data["root"])
    if root:
        log(con, root, "restored")
    return root


def trash_files(con) -> set[str]:
    return {f for r in con.execute("SELECT data FROM trash") for p in json.loads(r["data"])["photos"]
            for f in (p["file"], p.get("original", "")) if f}


def purge_trash(con, trash_id: int | None = None) -> None:
    """Remove expired trash entries (or one on request) for good, including their photos."""
    rows = con.execute("SELECT id, data FROM trash WHERE " + ("id=?" if trash_id else f"ts < datetime('now','-{TRASH_DAYS} days')"),
                       (trash_id,) if trash_id else ()).fetchall()
    for r in rows:
        con.execute("DELETE FROM trash WHERE id=?", (r["id"],))
    keep = trash_files(con) | photo_files(con)
    keep_files = {f["stored"] for t in con.execute("SELECT data FROM trash") for f in json.loads(t["data"]).get("files", [])} \
        | {r[0] for r in con.execute("SELECT stored FROM attachment")}
    for r in rows:
        data = json.loads(r["data"])
        for p in data["photos"]:
            for f in (p["file"], p.get("original", "")):
                if f and f not in keep:
                    (PHOTO_DIR / f).unlink(missing_ok=True)
        for f in data.get("files", []):
            if f["stored"] not in keep_files:
                (FILE_DIR / f["stored"]).unlink(missing_ok=True)
                drop_thumb(f["stored"])


def drop_thumb(stored: str) -> None:
    (THUMB_DIR / (stored.rsplit(".", 1)[0] + ".webp")).unlink(missing_ok=True)


def number(text: str) -> float | None:
    m = _NUMBER.match(text or "")
    return float(m.group(1).replace(",", ".")) if m else None


def low_stock(con) -> list[dict]:
    """Things whose total over all places is below their minimum."""
    out = []
    where, args = scope(con)
    for r in con.execute(f"SELECT * FROM item i WHERE kind='thing' AND min_quantity!='' AND draft=0{where} ORDER BY name COLLATE NUMERIC", args):
        limit = number(r["min_quantity"])
        if limit is None:
            continue
        parts = [r["quantity"], *[s[0] for s in con.execute("SELECT quantity FROM stock WHERE item_id=?", (r["id"],))]]
        if sum(number(q) or 0.0 for q in parts) < limit:
            d = _hit(con, r)
            d["quantity"] = f"{d['quantity'] or '0'} / {r['min_quantity']}"
            out.append(d)
    return out


_CHANGE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)[^→]*→\s*(\d+(?:[.,]\d+)?)")


def consumption(con, days: int = 90) -> dict[int, dict]:
    """How fast things are taken out, from the logged quantity changes (−/+ buttons, "took out") of the last
    days: {item_id: {taken, days, events}}. Additions are not counted; days run from the first change seen."""
    out: dict[int, dict] = {}
    rows = con.execute("SELECT item_id, detail, julianday('now') - julianday(ts) AS age FROM log "
                       "WHERE action='quantity' AND item_id IS NOT NULL AND ts >= datetime('now', ?) ORDER BY id",
                       (f"-{int(days)} days",)).fetchall()
    for r in rows:
        m = _CHANGE.match(r["detail"] or "")
        if not m:
            continue
        old, new = (float(g.replace(",", ".")) for g in m.groups())
        entry = out.setdefault(r["item_id"], {"taken": 0.0, "days": r["age"], "events": 0})
        entry["days"] = max(entry["days"], r["age"])
        if new < old:
            entry["taken"] += old - new
            entry["events"] += 1
    return out


# ------------------------------------------------- shopping lists, one per collection
# An entry is a thing (item_id; its name is kept should the thing go) or free text. Nothing lands on a list
# by itself: "Running low" and the page of a thing put it there.
def shop_add(con, name: str, collection_id: int | None = None, quantity: str = "", item_id: int | None = None) -> int:
    """Put something on the list of its collection; a thing that is already open there gets the new quantity."""
    if item_id:
        it = con.execute("SELECT name, collection_id FROM item WHERE id=?", (item_id,)).fetchone()
        if not it:
            return 0
        name, collection_id = it["name"], it["collection_id"]
        old = con.execute("SELECT id FROM shop WHERE item_id=? AND done=0", (item_id,)).fetchone()
        if old:
            if quantity:
                con.execute("UPDATE shop SET quantity=? WHERE id=?", (quantity, old["id"]))
            return old["id"]
    name = " ".join((name or "").split())[:200]
    if not name:
        return 0
    return con.execute("INSERT INTO shop(collection_id,item_id,name,quantity) VALUES(?,?,?,?)",
                       (collection_id or current_collection(con), item_id, name, (quantity or "").strip()[:40])).lastrowid


def shop_open(con) -> dict[int, int]:
    """{item_id: entry id} of the things that are on a list and not bought yet."""
    return {r[0]: r[1] for r in con.execute("SELECT item_id, id FROM shop WHERE done=0 AND item_id IS NOT NULL")}


def shop_list(con) -> dict:
    """The shopping list of the collection worked in: {id, name, entries (open ones first), open}."""
    cid = current_collection(con)
    row = con.execute("SELECT name FROM collection WHERE id=?", (cid,)).fetchone()
    out = {"id": cid, "name": row["name"] if row else "", "entries": [], "open": 0}
    alive = {r[0] for r in con.execute("SELECT id FROM item WHERE kind='thing'")}
    for r in con.execute("SELECT * FROM shop WHERE collection_id=? ORDER BY done, name COLLATE NUMERIC, id", (cid,)):
        e = dict(r)
        if e["item_id"] and e["item_id"] in alive:
            e["path"] = path_text(con, e["item_id"])
            e["have"] = total_quantity([q[0] for q in con.execute(
                "SELECT quantity FROM item WHERE id=? UNION ALL SELECT quantity FROM stock WHERE item_id=?", (e["item_id"], e["item_id"]))])
        else:
            e["item_id"] = None
        out["entries"].append(e)
        out["open"] += 0 if e["done"] else 1
    return out


def running_low(con, horizon: int = 30) -> dict:
    """What to buy in the collection worked in: things below their minimum (with how many are missing) and
    things that will get there within `horizon` days if they are taken out as fast as so far. {low, soon}"""
    rates = consumption(con)
    out: dict = {"low": [], "soon": []}
    where, args = scope(con)
    for r in con.execute(f"SELECT * FROM item i WHERE kind='thing' AND draft=0{where} ORDER BY name COLLATE NUMERIC", args):
        parts = [r["quantity"], *[s[0] for s in con.execute("SELECT quantity FROM stock WHERE item_id=?", (r["id"],))]]
        total = sum(number(q) or 0.0 for q in parts)
        limit = number(r["min_quantity"]) if r["min_quantity"] else None
        rate = rates.get(r["id"])
        per_day = rate["taken"] / max(rate["days"], 7.0) if rate and rate["events"] >= 2 and rate["taken"] > 0 else 0.0
        entry = None
        if limit is not None and total < limit:
            entry = ("low", {"missing": _fmt_number(limit - total)})
        elif per_day > 0:
            left = (total - (limit or 0.0)) / per_day
            if left <= horizon:
                entry = ("soon", {"days": max(0, round(left)), "until": "minimum" if limit else "empty",
                                  "taken": _fmt_number(rate["taken"]), "span": max(1, round(rate["days"]))})
        if not entry:
            continue
        d = _hit(con, r)
        d.update(entry[1], total=_fmt_number(total), minimum=r["min_quantity"])
        out[entry[0]].append(d)
    out["soon"].sort(key=lambda d: d["days"])
    return out


def set_mark(con, photo_id: int, item_id: int, x: float, y: float) -> None:
    """Where an item is on a photo (x, y from 0 to 1, from the top left). One mark per item and photo."""
    x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
    con.execute("INSERT INTO photo_mark(photo_id,item_id,x,y) VALUES(?,?,?,?) "
                "ON CONFLICT(photo_id,item_id) DO UPDATE SET x=excluded.x, y=excluded.y", (photo_id, item_id, x, y))


def marks_on(con, photo_id: int) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT m.id, m.item_id, m.x, m.y, i.name, i.kind FROM photo_mark m JOIN item i ON i.id=m.item_id "
        "WHERE m.photo_id=? ORDER BY m.y, m.x", (photo_id,))]


def photo_files(con) -> set[str]:
    """Every photo file in use, the kept originals of cropped photos included."""
    return {f for r in con.execute("SELECT file, original FROM photo") for f in r if f}


def crop_marks(con, photo_id: int, old: tuple[float, float, float, float], new: tuple[float, float, float, float]) -> None:
    """The visible part of a photo changed (both given as x, y, w, h of the original): marks move along;
    marks outside the new part are removed."""
    for m in con.execute("SELECT id, x, y FROM photo_mark WHERE photo_id=?", (photo_id,)).fetchall():
        ox, oy = old[0] + m["x"] * old[2], old[1] + m["y"] * old[3]          # on the original
        nx, ny = (ox - new[0]) / new[2], (oy - new[1]) / new[3]
        if 0 <= nx <= 1 and 0 <= ny <= 1:
            con.execute("UPDATE photo_mark SET x=?, y=? WHERE id=?", (nx, ny, m["id"]))
        else:
            con.execute("DELETE FROM photo_mark WHERE id=?", (m["id"],))


def turn_marks(con, photo_id: int, direction: str) -> None:
    """The photo was turned by a quarter: the marks turn with it."""
    if direction == "left":
        con.execute("UPDATE photo_mark SET x=y, y=1-x WHERE photo_id=?", (photo_id,))
    else:
        con.execute("UPDATE photo_mark SET x=1-y, y=x WHERE photo_id=?", (photo_id,))


def marks_for(con, item_id: int, limit: int = 4) -> list[dict]:
    """Photos that show where an item is: marks of the item itself, otherwise of the nearest box or place
    above it that is marked somewhere (for every place the item lies in). [{photo_id, file, x, y, marked_id,
    marked_name, own, photo_of, photo_of_name}]"""
    it = item(con, item_id)
    if not it:
        return []
    starts = [item_id]
    places = [it["parent_id"], *[r[0] for r in con.execute("SELECT parent_id FROM stock WHERE item_id=?", (item_id,))]]
    found: list[dict] = []
    seen: set[int] = set()

    def take(marked_id: int) -> bool:
        rows = con.execute(
            "SELECT m.id, m.photo_id, m.x, m.y, p.file, p.item_id AS photo_of, i.name AS marked_name, o.name AS photo_of_name "
            "FROM photo_mark m JOIN photo p ON p.id=m.photo_id JOIN item i ON i.id=m.item_id JOIN item o ON o.id=p.item_id "
            "WHERE m.item_id=? ORDER BY m.id DESC", (marked_id,)).fetchall()
        for r in rows:
            if r["id"] not in seen and len(found) < limit:
                seen.add(r["id"])
                found.append({**dict(r), "marked_id": marked_id, "own": marked_id == item_id})
        return bool(rows)

    for start in starts:
        if take(start):
            return found
    for place in places:
        for step in reversed(path(con, place)) if place else []:
            if take(step["id"]):
                break
    return found


def path(con, item_id: int | None) -> list[sqlite3.Row]:
    """Chain from the root down to the item (inclusive)."""
    chain = []
    while item_id:
        i = con.execute("SELECT id,name,kind,parent_id FROM item WHERE id=?", (item_id,)).fetchone()
        if not i or len(chain) > 50:
            break
        chain.append(i)
        item_id = i["parent_id"]
    return chain[::-1]


def path_text(con, item_id: int | None, include_self: bool = False) -> str:
    chain = path(con, item_id)
    if not include_self:
        chain = chain[:-1]
    return " › ".join(i["name"] for i in chain)


def children(con, item_id: int | None, extra_sql: str = "", args: tuple = (), all_things: bool = False):
    """What lies in an item (also as one of several places), of the collection worked in. all_things: also the
    things of other collections (in a box they lie there all the same)."""
    where, more = scope(con)
    if all_things and more:
        where = " AND (i.kind IN ('place', 'thing') OR i.collection_id=?)"
    extra_sql, args = extra_sql + where, (*args, *more)
    rows = con.execute(
        "SELECT i.*, (SELECT file FROM photo p WHERE p.item_id=i.id ORDER BY p.main DESC, p.id LIMIT 1) AS image, "
        "(SELECT COUNT(*) FROM item k WHERE k.parent_id=i.id) AS child_count "
        f"FROM item i WHERE (i.parent_id IS ? OR i.id IN (SELECT item_id FROM stock WHERE parent_id=?)) {extra_sql} "
        "ORDER BY i.pos, i.id", (item_id, item_id, *args)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["ident"] = ident(con, r["id"]) if r["kind"] == "thing" else ""
        if item_id and r["parent_id"] != item_id:          # lies here as an additional place: its quantity here
            s = con.execute("SELECT quantity FROM stock WHERE item_id=? AND parent_id=?", (r["id"], item_id)).fetchone()
            d["quantity"] = s["quantity"] if s else d["quantity"]
        out.append(d)
    return out


# ----------------------------------------------------------------------- search

def _amounts(con, text: str) -> tuple[list[set[int]], str]:
    """Values with a unit or prefix in a search ("1000 Ohm", "10k", "4k7", "100 nF"): for each the items whose
    value has this number (in the main unit), and the text that is left for the word search."""
    tokens = text.split()
    out: list[set[int]] = []
    rest: list[str] = []
    i = 0
    while i < len(tokens):
        token, used = tokens[i], 1
        if i + 1 < len(tokens) and re.fullmatch(r"[\d.,/]+", token):              # "1000 Ohm": number and unit apart
            pair = units.parse(token + tokens[i + 1])
            if pair and pair.unit:
                token, used = token + tokens[i + 1], 2
        amount = units.parse(token)
        if amount and amount.prefixed and (amount.unit or not token.isdigit()):
            value = amount.value
            # lengths, weights ... that can be written in a converted unit match within 1 % (6.3 mm finds 1/4")
            play = 0.01 if amount.converted or units.converted_with(amount.unit) else 1e-9
            ids = {r[0] for r in con.execute(
                "SELECT item_id FROM prop WHERE num IS NOT NULL AND abs(num - ?) <= ? AND (?='' OR base=?)",
                (value, play * max(abs(value), 1e-12), amount.unit, amount.unit))}
            ids |= {r[0] for r in con.execute("SELECT id FROM item WHERE search LIKE ? ESCAPE '\\'", (_like(token.casefold()),))}
            out.append(ids)
        else:
            rest.extend(tokens[i:i + used])
        i += used
    return out, " ".join(rest)


def _words(text: str) -> list[str]:
    raw = text.casefold().replace(",", " ").replace(";", " ").split()
    return list(dict.fromkeys(raw))[:12]


def _like(word: str) -> str:
    return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search(con, text: str, user_id: int | None = None, everything: bool = False,
           storage_only: bool = False, limit: int = 60, kinds: tuple | None = None) -> list[dict]:
    """Every word must occur in the item itself (name, description, quantity, tags, values) or in one of the
    places above it, and at least one in the item itself: "shelf 4 screws" finds the screws on shelf 4,
    "shelf 4" the shelf. Codes match too."""
    amounts, text = _amounts(con, text)
    words = _words(text)
    if not words and not amounts:
        return []
    ids: set[int] | None = None
    for found in amounts:
        ids = found if ids is None else ids & found
    for w in words:
        found = {r[0] for r in con.execute(
            "WITH RECURSIVE d(id) AS (SELECT id FROM item WHERE search LIKE ? ESCAPE '\\' "
            "UNION SELECT i.id FROM item i JOIN d ON i.parent_id=d.id "
            "UNION SELECT s.item_id FROM stock s JOIN d ON s.parent_id=d.id) SELECT id FROM d", (_like(w),))}
        ids = found if ids is None else ids & found
        if not ids:
            break
    if ids:
        # A place above may supply some of the words ("shelf 4 screws"), but at least one word has to be in
        # the item itself: otherwise a box whose description mentions "20k" would list everything inside it.
        own = set().union(*amounts) if amounts else set()
        for w in words:
            own |= {r[0] for r in con.execute("SELECT id FROM item WHERE search LIKE ? ESCAPE '\\'", (_like(w),))}
        ids &= own
    code = norm_code(text)
    if code_valid(code):
        ids = (ids or set()) | {r[0] for r in con.execute(
            "SELECT item_id FROM code WHERE code=? AND item_id IS NOT NULL", (code,))}
    if not ids:
        return []
    sql = "SELECT i.* FROM item i WHERE i.id IN (" + ",".join(str(int(i)) for i in ids) + ")"
    args: list = []
    if storage_only:
        sql += " AND i.kind != 'thing'"
    if kinds:
        sql += " AND i.kind IN (" + ",".join("?" for _ in kinds) + ")"
        args += list(kinds)
    if not everything:                              # the extended search looks into every collection
        v, a2 = scope(con)
        sql += v
        args += list(a2)
    # Items that contain all words themselves first, then the ones that only sit in a matching place.
    if words:
        own = " + ".join("(instr(i.search, ?) > 0)" for _ in words)
        sql += f" ORDER BY -({own}), (instr(i.search, ?) = 0), length(i.name), i.name LIMIT ?"
        args += [*words, words[0], limit]
    else:                                           # only values such as "10k": things first, shortest names first
        sql += " ORDER BY (i.kind != 'thing'), length(i.name), i.name LIMIT ?"
        args += [limit]
    out = []
    for r in con.execute(sql, args):
        h = _hit(con, r)
        h["own"] = all(w in r["search"] for w in words)   # the words are in the item itself, not only above it
        out.append(h)
    return out


def unique_hit(con, hits: list[dict]) -> dict | None:
    """The one item a search clearly means: a single own match, or a hit that all others are inside of
    (so "house" means the house, not the shelves in it)."""
    own = [h for h in hits if h.get("own")]
    if len(own) == 1:
        return own[0]
    pool = own or hits
    for cand in pool[:1]:
        if all(cand["id"] in {p["id"] for p in path(con, o["id"])} for o in hits if o["id"] != cand["id"]):
            return cand
    return None


def at_least_one(quantity: str) -> str:
    """Quantity of a thing that is being inventoried: nothing or zero makes no sense, so it is one."""
    q = (quantity or "").strip()
    m = _NUMBER.match(q)
    return "1" + (m.group(2) if m else "") if not q or (m and float(m.group(1).replace(",", ".")) == 0) else q


def place_hints(con, item_id: int, limit: int = 3) -> list[dict]:
    """Where a thing without a place probably belongs: the places of things from the same template and of
    things with a similar name. [{place_id, path, like}], best guess first."""
    it = item(con, item_id)
    if not it or it["kind"] != "thing" or it["parent_id"]:
        return []
    rows = []
    if it["vtemplate_id"]:
        rows += [dict(r) for r in con.execute("SELECT * FROM item WHERE kind='thing' AND vtemplate_id=? ORDER BY updated DESC LIMIT 40", (it["vtemplate_id"],))]
    rows += similar(con, [it["name"]], 40)
    out, seen = [], set()
    for r in rows:
        if r["kind"] != "thing" or r["id"] == item_id or r["draft"] or not r["parent_id"] or r["parent_id"] in seen:
            continue
        seen.add(r["parent_id"])
        out.append({"place_id": r["parent_id"], "path": path_text(con, r["parent_id"], True), "like": r["name"]})
        if len(out) == limit:
            break
    return out


def similar(con, terms: list[str], limit: int = 15) -> list[dict]:
    """Candidates for AI matching: the more terms match, the higher the rank."""
    words = [w for w in _words(" ".join(terms)) if len(w) >= 2]
    if not words:
        return []
    score = " + ".join("(i.search LIKE ? ESCAPE '\\')" for _ in words)
    where, args = scope(con)
    rows = con.execute(
        f"SELECT i.*, ({score}) AS score FROM item i WHERE score > 0{where} "
        "ORDER BY score DESC, i.updated DESC LIMIT ?", (*[_like(w) for w in words], *args, limit))
    return [_hit(con, r) for r in rows]


def _hit(con, r) -> dict:
    d = dict(r)
    d["path"] = path_text(con, r["id"])
    d["tags"] = tags_of(con, r["id"])
    d["ident"] = ident(con, r["id"]) if r["kind"] == "thing" else ""
    extra = con.execute("SELECT parent_id, quantity FROM stock WHERE item_id=? ORDER BY rowid", (r["id"],)).fetchall()
    if extra:
        d["also"] = [path_text(con, e["parent_id"], True) for e in extra]
        d["quantity"] = total_quantity([r["quantity"], *[e["quantity"] for e in extra]])
    return d


BACKUP_DIR = DATA_DIR / "backups"
BACKUP_KEEP = 14


def backup_database(force: bool = False) -> Path | None:
    """A consistent copy of the database per day in data/backups; the newest BACKUP_KEEP are kept."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"kramkiste-{time.strftime('%Y%m%d')}.db"
    if target.exists() and not force:
        return None
    source = connect()
    try:
        copy = sqlite3.connect(target)
        with copy:
            source.backup(copy)
        copy.close()
    finally:
        source.close()
    for old in sorted(BACKUP_DIR.glob("kramkiste-*.db"))[:-BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    return target

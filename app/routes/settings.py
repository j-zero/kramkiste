from __future__ import annotations

import re

import csv
import io
import json
import os
import tempfile
import time
import zipfile

from fastapi import APIRouter, Depends, Form
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

from .. import ai, db, i18n, proxyauth, sources, units
from ..web import THEMES, Ctx, admin_ctx, ctx, hash_pw

router = APIRouter()


@router.get("/units")
def units_page(c: Ctx = Depends(ctx)):
    defs = db.unit_defs(c.con)
    for d in defs:
        d["default_label"] = c.t(units.DEFAULT_LABELS[d["name"]]) if d["name"] in units.DEFAULT_LABELS else ""
    return c.render("units.html", defs=defs)


@router.post("/units")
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


@router.post("/units/{uid}/delete")
def units_delete(uid: int, c: Ctx = Depends(ctx)):
    c.con.execute("DELETE FROM unit_def WHERE id=?", (uid,))
    db.load_units(c.con)
    db.renormalize(c.con)
    return c.redirect("/units", "Deleted.")

# ------------------------------------------------------------------ collections


@router.get("/keys")
def keys_page(c: Ctx = Depends(ctx)):
    return _keys(c, None)


def _keys(c: Ctx, new_key: str | None):
    return c.render("keys.html", keys=db.tokens_of(c.con, c.user["id"]), new_key=new_key, base=c.base_url(),
                    collections=c.con.execute("SELECT id, name FROM collection ORDER BY name COLLATE NUMERIC").fetchall())


@router.post("/keys")
def keys_create(c: Ctx = Depends(ctx), name: str = Form(""), collection_id: str = Form("")):
    """A new access key for another program; it is shown once, on this answer only."""
    cid = int(collection_id) if collection_id.isdigit() and c.con.execute("SELECT 1 FROM collection WHERE id=?", (int(collection_id),)).fetchone() else None
    token = db.create_token(c.con, c.user["id"], name.strip() or c.t("Access key"), cid)
    c.con.commit()
    return _keys(c, token)


@router.post("/keys/{key_id}/delete")
def keys_delete(key_id: int, c: Ctx = Depends(ctx)):
    c.con.execute("DELETE FROM api_token WHERE id=? AND user_id=?", (key_id, c.user["id"]))
    return c.redirect("/keys", "The key no longer works.")


@router.get("/lists")
def lists_page(c: Ctx = Depends(ctx)):
    lists = db.choice_lists(c.con)
    for l in lists:
        l["text"] = "\n".join(f"{e['name']} | {e['url']}" if e["url"] else e["name"] for e in l["entries"])
    return c.render("lists.html", lists=lists)


@router.post("/lists")
def lists_save(c: Ctx = Depends(ctx), lid: str = Form(""), name: str = Form(""), entries: str = Form("")):
    """A list of choices for table columns: one entry per line, "Name | address with {} for the value"."""
    name = re.sub(r"[@,=]", " ", name).strip()
    if not name:
        return c.redirect("/lists", "Please enter a name.")
    same = c.con.execute("SELECT id FROM choice_list WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if lid.isdigit():
        if same and same["id"] != int(lid):
            return c.redirect("/lists", "A list with this name exists already.")
        old = c.con.execute("SELECT name FROM choice_list WHERE id=?", (int(lid),)).fetchone()
        if not old:
            return c.redirect("/lists", "Not found.")
        list_id = int(lid)
        c.con.execute("UPDATE choice_list SET name=? WHERE id=?", (name, list_id))
        if old["name"] != name:                 # the tables that use it follow the new name
            for col in c.con.execute("SELECT id, repeat_fields FROM collection").fetchall():
                text = re.sub(r"@\s*" + re.escape(old["name"]) + r"\s*(?=,|$)", "@" + name, col["repeat_fields"] or "", flags=re.I | re.M)
                c.con.execute("UPDATE collection SET repeat_fields=? WHERE id=?", (text, col["id"]))
    else:
        if same:
            return c.redirect("/lists", "A list with this name exists already.")
        list_id = c.con.execute("INSERT INTO choice_list(name) VALUES(?)", (name,)).lastrowid
    c.con.execute("DELETE FROM choice WHERE list_id=?", (list_id,))
    seen = set()
    for pos, line in enumerate(entries.splitlines()):
        entry, _sep, url = line.partition("|")
        entry, url = entry.strip(), url.strip()
        if entry and entry.casefold() not in seen:
            seen.add(entry.casefold())
            c.con.execute("INSERT INTO choice(list_id, name, url, pos) VALUES(?,?,?,?)", (list_id, entry, url, pos))
    return c.redirect("/lists", "Saved.")


@router.post("/lists/{lid}/delete")
def lists_delete(lid: int, c: Ctx = Depends(ctx)):
    c.con.execute("DELETE FROM choice_list WHERE id=?", (lid,))
    return c.redirect("/lists", "Deleted.")


GROUP_ORDER = {"Food and household": 0, "Electronics": 1, "Media and hobby": 2, "LEGO": 3, "General": 4}


@router.get("/collections")
def collections_page(c: Ctx = Depends(ctx)):
    rows = c.con.execute(
        "SELECT c.*, COALESCE(NULLIF(u.display_name, ''), u.name) AS owner, "
        "(SELECT COUNT(*) FROM item i WHERE i.collection_id=c.id) AS items, "
        "(SELECT COUNT(*) FROM vtemplate t WHERE t.collection_id=c.id) AS tpls "
        "FROM collection c LEFT JOIN users u ON u.id=c.owner_id ORDER BY c.name COLLATE NUMERIC").fetchall()
    return c.render("collections.html", collections=rows, list_names=[l["name"] for l in db.choice_lists(c.con)],
                    hidden=db.hidden_collections(c.con, c.user["id"]), catalog=sorted(sources.CATALOG.values(), key=lambda s: GROUP_ORDER.get(s.group, 9)), plugin_errors=sources.PLUGIN_ERRORS,
                    col_sources={r["id"]: db.collection_sources(c.con, r["id"]) for r in rows})


@router.post("/collections/{cid}/hide")
def hide_collection(cid: int, c: Ctx = Depends(ctx), hide: int = Form(1)):
    """Each user can hide collections from the switch in the header; one always stays."""
    if not c.con.execute("SELECT 1 FROM collection WHERE id=?", (cid,)).fetchone():
        return c.redirect("/collections", "Not found.")
    if not hide:
        c.con.execute("DELETE FROM col_hidden WHERE user_id=? AND collection_id=?", (c.user["id"], cid))
        return c.redirect("/collections")
    hidden = db.hidden_collections(c.con, c.user["id"]) | {cid}
    shown = [r["id"] for r in c.con.execute("SELECT id FROM collection ORDER BY name COLLATE NUMERIC") if r["id"] not in hidden]
    if not shown:
        return c.redirect("/collections", "One collection has to stay shown.")
    c.con.execute("INSERT OR IGNORE INTO col_hidden(user_id, collection_id) VALUES(?,?)", (c.user["id"], cid))
    if c.collection["id"] == cid:
        c.use_collection(shown[0])
        return c.redirect("/collections", c.t("Now working in {name}.", name=c.collection["name"]))
    return c.redirect("/collections")


@router.post("/collections")
def create_collection(c: Ctx = Depends(ctx), name: str = Form()):
    """A new collection; one works in it at once."""
    if not name.strip():
        return c.redirect("/collections")
    cid = c.con.execute("INSERT INTO collection(name,owner_id) VALUES(?,?)", (name.strip(), c.user["id"])).lastrowid
    c.use_collection(cid)
    return c.redirect("/collections", c.t("Now working in {name}.", name=name.strip()))


SWITCH_BACK_STAYS = re.compile(r"^/(inventory|search|bom|shopping|new|scan|ask|labels|collections|settings|units|history|trash|templates/?$|$)")


@router.post("/collections/switch")
def switch_collection(c: Ctx = Depends(ctx), cid: int = Form(0), back: str = Form("/")):
    """Work in another collection. A page that belongs to the old one (a box, a thing, a template) is left for
    the start page; lists and search stay where they are."""
    c.use_collection(cid)
    back = back if back.startswith("/") and not back.startswith("//") else "/"
    path = back.split("?", 1)[0]
    if not SWITCH_BACK_STAYS.match(path):
        back = "/"
    elif path.startswith("/shopping"):
        back = "/shopping"                       # the filters belong to the old collection
    return c.redirect(back)


@router.post("/collections/{cid}/rename")
def rename_collection(cid: int, c: Ctx = Depends(ctx), name: str = Form()):
    if name.strip():
        c.con.execute("UPDATE collection SET name=? WHERE id=?", (name.strip(), cid))
    return c.redirect("/collections")


@router.post("/collections/{cid}/fields")
def collection_fields_save(cid: int, c: Ctx = Depends(ctx), fields: str | None = Form(None), repeat_fields: str | None = Form(None)):
    """The fields every thing of this collection has (plug, battery …) and its tables (one row per supplier …)."""
    if fields is not None:
        c.con.execute("UPDATE collection SET fields=? WHERE id=?", (fields.strip(), cid))
    if repeat_fields is not None:
        c.con.execute("UPDATE collection SET repeat_fields=? WHERE id=?", (repeat_fields.strip(), cid))
    return c.redirect("/collections", "Saved.")


@router.post("/collections/{cid}/types")
def collection_types_save(cid: int, c: Ctx = Depends(ctx), types: str = Form("")):
    """What the containers of this collection are called (sets, binders …), one type per line."""
    db.set_container_types(c.con, cid, types)
    return c.redirect("/collections", "Saved.")


@router.post("/collections/{cid}/delete")
def delete_collection(cid: int, c: Ctx = Depends(ctx)):
    """Only an empty collection goes (with its templates and shopping list); the last one always stays."""
    if c.con.execute("SELECT 1 FROM item WHERE collection_id=? LIMIT 1", (cid,)).fetchone():
        return c.redirect("/collections", "This collection still holds boxes or things. Move them to another collection first.")
    if c.con.execute("SELECT COUNT(*) FROM collection").fetchone()[0] <= 1:
        return c.redirect("/collections", "The last collection cannot be deleted.")
    c.con.execute("DELETE FROM shop WHERE collection_id=?", (cid,))
    c.con.execute("DELETE FROM collection WHERE id=?", (cid,))
    if c.collection["id"] == cid:
        c.use_collection(None)
    return c.redirect("/collections", "Deleted.")


# --------------------------------------------------------------------- settings


@router.get("/settings")
def settings_page(c: Ctx = Depends(ctx)):
    return c.render(
        "settings.html", locales=i18n.locales(),
        users=c.con.execute("SELECT id,name,display_name,admin,locale,proxy_login FROM users ORDER BY name").fetchall(),
        proxy={"on": proxyauth.enabled(), "cloudflare": bool(proxyauth.cf_team() and os.environ.get("CF_ACCESS_AUD", "").strip()),
               "header": os.environ.get("AUTH_HEADER", "").strip(), "create": proxyauth.create_users(),
               "login": getattr(c.request.state, "proxy_login", "")},
        instance_id=db.instance_id(c.con), aliases=", ".join(db.instance_aliases(c.con)),
        code_length=db.setting(c.con, "code_length", "4"), ai_model=ai.label(),
    )


@router.post("/settings/profile")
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


@router.post("/settings/system")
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


@router.post("/settings/users")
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


@router.post("/settings/users/{uid}/proxy-login")
def set_proxy_login(uid: int, c: Ctx = Depends(admin_ctx), proxy_login: str = Form("")):
    """The name or e-mail the proxy in front reports for this user (Cloudflare Access: the e-mail)."""
    value = " ".join(proxy_login.split())[:200]
    if value and c.con.execute("SELECT 1 FROM users WHERE id!=? AND (proxy_login=? COLLATE NOCASE OR name=? COLLATE NOCASE)",
                               (uid, value, value)).fetchone():
        return c.redirect("/settings", "This proxy login belongs to another user.")
    c.con.execute("UPDATE users SET proxy_login=? WHERE id=?", (value, uid))
    return c.redirect("/settings", "Saved.")


@router.post("/settings/users/{uid}/password")
def reset_password(uid: int, c: Ctx = Depends(admin_ctx), password: str = Form()):
    if len(password) < 6:
        return c.redirect("/settings", "Name and a password of at least 6 characters are required.")
    c.con.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(password), uid))
    c.con.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    return c.redirect("/settings", "Saved.")


@router.post("/settings/users/{uid}/delete")
def delete_user(uid: int, c: Ctx = Depends(admin_ctx)):
    if uid != c.user["id"]:
        c.con.execute("DELETE FROM users WHERE id=?", (uid,))
    return c.redirect("/settings")


@router.get("/history")
def history_page(c: Ctx = Depends(ctx)):
    rows = c.con.execute("SELECT l.id, datetime(l.ts,'localtime') AS at, l.user, l.item_id, l.name, l.action, l.detail, "
                         "(SELECT 1 FROM item i WHERE i.id=l.item_id) AS alive FROM log l ORDER BY l.id DESC LIMIT 300").fetchall()
    return c.render("history.html", rows=rows)


@router.get("/trash")
def trash_page(c: Ctx = Depends(ctx)):
    rows = c.con.execute("SELECT id, datetime(ts,'localtime') AS at, user, name, kind, count FROM trash ORDER BY id DESC").fetchall()
    return c.render("trash.html", rows=rows, days=db.TRASH_DAYS)


@router.post("/trash/{trash_id}/restore")
def trash_restore(trash_id: int, c: Ctx = Depends(ctx)):
    new_id = db.restore(c.con, trash_id)
    return c.redirect(f"/i/{new_id}" if new_id else "/trash", "Restored." if new_id else "")


@router.post("/trash/{trash_id}/delete")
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
            "template": r["vtemplate_id"], **({"pinout": r["pinout"]} if r["pinout"] else {}),
            "photos": [p["file"] for p in c.con.execute("SELECT file FROM photo WHERE item_id=? ORDER BY main DESC, id", (r["id"],))],
            "created": r["created"], "updated": r["updated"],
        })
    return out


@router.get("/export.json")
def export_json(c: Ctx = Depends(ctx)):
    data = {"app": "kramkiste", "instance": db.instance_id(c.con), "exported": time.strftime("%Y-%m-%d %H:%M:%S"),
            "items": _export_rows(c), "templates": db.templates(c.con)}
    return Response(json.dumps(data, ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="kramkiste-{time.strftime("%Y%m%d")}.json"'})


@router.get("/export.csv")
def export_csv(c: Ctx = Depends(ctx)):
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["id", "kind", "name", "quantity", "minimum", "place", "also in", "tags", "values", "codes", "description"])
    for r in _export_rows(c):
        w.writerow([r["id"], r["kind"], r["name"], r["quantity"], r["minimum"], r["path"], " | ".join(r["also_in"]), ", ".join(r["tags"]),
                    "; ".join(f"{k}: {v}" for k, v in r["values"].items()), ", ".join(r["codes"]), r["description"]])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="kramkiste-{time.strftime("%Y%m%d")}.csv"'})


@router.get("/backup.zip")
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

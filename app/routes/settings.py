from __future__ import annotations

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

from .. import ai, db, i18n, units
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


@router.get("/collections")
def collections_page(c: Ctx = Depends(ctx)):
    rows = c.con.execute(
        "SELECT c.*, COALESCE(NULLIF(u.display_name, ''), u.name) AS owner, "
        "(SELECT COUNT(*) FROM item i WHERE i.collection_id=c.id) AS items, "
        "EXISTS(SELECT 1 FROM hidden h WHERE h.collection_id=c.id AND h.user_id=?) AS is_hidden "
        "FROM collection c LEFT JOIN users u ON u.id=c.owner_id ORDER BY c.name",
        (c.user["id"],)).fetchall()
    return c.render("collections.html", collections=rows)


@router.post("/collections")
def create_collection(c: Ctx = Depends(ctx), name: str = Form()):
    if name.strip():
        c.con.execute("INSERT INTO collection(name,owner_id) VALUES(?,?)", (name.strip(), c.user["id"]))
    return c.redirect("/collections")


@router.post("/collections/{cid}/toggle")
def toggle_collection(cid: int, c: Ctx = Depends(ctx)):
    key = (c.user["id"], cid)
    if c.con.execute("DELETE FROM hidden WHERE user_id=? AND collection_id=?", key).rowcount == 0:
        c.con.execute("INSERT OR IGNORE INTO hidden(user_id,collection_id) VALUES(?,?)", key)
    return c.redirect("/collections")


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


@router.post("/collections/{cid}/delete")
def delete_collection(cid: int, c: Ctx = Depends(ctx)):
    # Items stay; they just no longer belong to a collection.
    c.con.execute("DELETE FROM collection WHERE id=?", (cid,))
    return c.redirect("/collections")

# --------------------------------------------------------------------- settings


@router.get("/settings")
def settings_page(c: Ctx = Depends(ctx)):
    return c.render(
        "settings.html", locales=i18n.locales(),
        users=c.con.execute("SELECT id,name,display_name,admin,locale FROM users ORDER BY name").fetchall(),
        instance_id=db.instance_id(c.con), aliases=", ".join(db.instance_aliases(c.con)),
        code_length=db.setting(c.con, "code_length", "4"), ai_model=ai.MODEL,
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
            "template": r["vtemplate_id"],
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

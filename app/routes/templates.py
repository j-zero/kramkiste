from __future__ import annotations

import json
import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response

from .. import db, drawing, drawing_examples, template_library
from ..web import Ctx, _get_item, ctx

router = APIRouter()


@router.get("/templates")
def templates_page(c: Ctx = Depends(ctx), edit: int = 0, new: int = 0):
    """The list of templates; each one opens on a page of its own (older addresses lead there)."""
    if edit:
        return c.redirect(f"/templates/{edit}")
    if new:
        return c.redirect("/templates/new")
    return c.render("vtemplates.html", page="list")


# ------------------------------------------------- template files and catalogue
# One format for export, import and catalogues: {"format": "kramkiste-templates", "version": 1, "templates": [...]};
# a template: name, fields, pattern, drawing, data (kind, description, tags, compartments, contents); a category of
# older files becomes a tag.
TEMPLATE_FORMAT = "kramkiste-templates"
CATALOGUE_MAX = 2 * 1024 * 1024


def _template_entry(t: dict) -> dict:
    data = {k: t["data"].get(k, "") for k in ("kind", "description", "tags", "compartments", "contents")}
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
        clean = db.tags_with_category(clean)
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
        stored = json.dumps(data, ensure_ascii=False)
        old = c.con.execute("SELECT id FROM vtemplate WHERE name=? COLLATE NOCASE AND collection_id=?", (e["name"], c.collection["id"])).fetchone()
        if old and not replace:
            skipped += 1
            continue
        if old:
            c.con.execute("UPDATE vtemplate SET fields=?, pattern=?, data=?, drawing=? WHERE id=?",
                          (e["fields"], e["pattern"], stored, e["drawing"], old["id"]))
            db.apply_template_everywhere(c.con, old["id"])
            replaced += 1
        else:
            c.con.execute("INSERT INTO vtemplate(collection_id,name,fields,pattern,data,drawing) VALUES(?,?,?,?,?,?)",
                          (c.collection["id"], e["name"], e["fields"], e["pattern"], stored, e["drawing"]))
            added += 1
    return added, replaced, skipped


def _imported_message(c: Ctx, result: tuple[int, int, int]) -> str:
    added, replaced, skipped = result
    return c.t("Templates added: {a}, replaced: {r}, skipped (name exists): {s}", a=added, r=replaced, s=skipped)


@router.get("/templates/export.json")
def templates_export(c: Ctx = Depends(ctx), id: int = 0):
    """All templates (or one) as a file that can be imported elsewhere or put on the web as a catalogue."""
    tpls = [t for t in db.templates(c.con) if not id or t["id"] == id]
    doc = {"format": TEMPLATE_FORMAT, "version": 1, "templates": [_template_entry(t) for t in tpls]}
    name = "kramkiste-templates" if not id or not tpls else "kramkiste-template-" + re.sub(r"[^A-Za-z0-9_-]+", "-", tpls[0]["name"]).strip("-")
    return Response(json.dumps(doc, ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}.json"'})


@router.post("/templates/import")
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


@router.get("/templates/catalog")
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


@router.post("/templates/catalog")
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


@router.get("/templates/new")
def template_new_page(c: Ctx = Depends(ctx)):
    return c.render("vtemplates.html", page="edit", edit=None, new=1)


@router.get("/templates/{tid}")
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
                    drawing_sample="\n".join(lines))


def _svg_response(text: str) -> Response:
    """A drawing as a picture of its own: no scripts, nothing loaded from elsewhere."""
    return Response(text, media_type="image/svg+xml",
                    headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:",
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})


def _drawing_values(c: Ctx, item_id: int) -> list[dict]:
    return [dict(r) for r in c.con.execute("SELECT name, value, num FROM prop WHERE item_id=?", (item_id,))]


@router.get("/i/{item_id}/drawing.svg")
def item_drawing(item_id: int, c: Ctx = Depends(ctx)):
    """The drawing of a thing, made from its template's drawing and its values."""
    row = c.con.execute("SELECT t.drawing FROM item i JOIN vtemplate t ON t.id=i.vtemplate_id WHERE i.id=?", (item_id,)).fetchone()
    if not row or not row["drawing"].strip():
        return Response(status_code=404)
    try:
        return _svg_response(drawing.render(row["drawing"], _drawing_values(c, item_id)))
    except drawing.DrawingError as e:
        return _svg_response(drawing.error_svg(str(e)))


@router.post("/templates/drawing-preview")
def drawing_preview(c: Ctx = Depends(ctx), code: str = Form(""), sample: str = Form(""), fields: str = Form("")):
    """Live preview in the template editor: the drawing with the sample values typed there."""
    hints = {f["name"].casefold(): f["unit"] for f in db.parse_fields(fields) if f["unit"]}
    values = [{"name": n, "value": v, "num": num} for n, v, num, _base in db.norm_pairs(db.parse_props(sample), hints)]
    try:
        return _svg_response(drawing.render(code, values))
    except drawing.DrawingError as e:
        return _svg_response(drawing.error_svg(str(e)))


@router.post("/templates")
def templates_save(c: Ctx = Depends(ctx), tid: str = Form(""), name: str = Form(""), fields: str = Form(""), pattern: str = Form(""),
                   kind: str = Form("thing"), description: str = Form(""), tags: str = Form(""), compartments: str = Form(""),
                   contents: str = Form(""),
                   drawing_code: str | None = Form(None)):
    """One template: value fields with suggestions, a name pattern and what a new item starts with."""
    name = name.strip()
    if not name:
        return c.redirect("/templates", "A name is required.")
    kind = db.split_kind(kind)[0]                # a template knows the kind, not the type of container
    data = json.dumps({"kind": kind if kind in db.KINDS else "thing", "description": description.strip(),
                       "tags": ", ".join(db.parse_tags(tags)),
                       "compartments": int(compartments) if compartments.isdigit() and int(compartments) else "",
                       "contents": contents.strip()}, ensure_ascii=False)
    mine = "(collection_id=? OR collection_id IS NULL)"
    other = c.con.execute(f"SELECT id FROM vtemplate WHERE name=? COLLATE NOCASE AND {mine}", (name, c.collection["id"])).fetchone()
    if tid.isdigit() and c.con.execute(f"SELECT 1 FROM vtemplate WHERE id=? AND {mine}", (int(tid), c.collection["id"])).fetchone():
        if other and other["id"] != int(tid):
            return c.redirect(f"/templates/{tid}", "A template with this name exists already.")
        c.con.execute("UPDATE vtemplate SET name=?, fields=?, pattern=?, data=?, collection_id=? WHERE id=?",
                      (name, fields.strip(), pattern.strip(), data, c.collection["id"], int(tid)))
        template_id = int(tid)
    elif other:
        c.con.execute("UPDATE vtemplate SET fields=?, pattern=?, data=? WHERE id=?", (fields.strip(), pattern.strip(), data, other["id"]))
        template_id = other["id"]
    else:
        template_id = c.con.execute("INSERT INTO vtemplate(collection_id,name,fields,pattern,data) VALUES(?,?,?,?,?)",
                                    (c.collection["id"], name, fields.strip(), pattern.strip(), data)).lastrowid
    if drawing_code is not None:
        c.con.execute("UPDATE vtemplate SET drawing=? WHERE id=?", (drawing_code.strip()[:60000], template_id))
    n = db.apply_template_everywhere(c.con, template_id)
    return c.redirect(f"/templates/{template_id}", c.t("Saved, {n} items renamed.", n=n) if n else "Saved.")


@router.post("/i/{item_id}/savetpl")
def save_item_template(item_id: int, c: Ctx = Depends(ctx), name: str = Form("")):
    """Keep this item as a template: its values become the fields (the current value as a suggestion), kind,
    description, tags, compartments and contents are what a new item starts with."""
    it = _get_item(c, item_id)
    name = name.strip() or it["name"]
    contents, count = db.outline_of(c.con, item_id)
    data = json.dumps({"kind": it["kind"], "description": it["description"], "tags": ", ".join(db.tags_of(c.con, item_id)),
                       "compartments": count or "", "contents": contents}, ensure_ascii=False)
    base = next((t for t in db.templates(c.con) if t["id"] == it["vtemplate_id"]), None)
    known = {f["name"].casefold() for f in base["fields"]} if base else set()
    lines = ([base["text"]] if base and base["text"] else []) + [
        f"{p['name']}: {p['value']}" for p in db.props_of(c.con, item_id) if p["name"].casefold() not in known]
    c.con.execute("INSERT INTO vtemplate(collection_id,name,fields,pattern,data) VALUES(?,?,?,?,?) "
                  "ON CONFLICT(collection_id, name) DO UPDATE SET fields=excluded.fields, data=excluded.data",
                  (it["collection_id"] or c.collection["id"], name, "\n".join(lines), base["pattern"] if base else "", data))
    return c.redirect(f"/i/{item_id}", c.t("Saved as template: {name}", name=name))


@router.post("/templates/{tid}/delete")
def templates_delete(tid: int, c: Ctx = Depends(ctx)):
    if not c.con.execute("SELECT 1 FROM vtemplate WHERE id=? AND (collection_id=? OR collection_id IS NULL)", (tid, c.collection["id"])).fetchone():
        return c.redirect("/templates", "Not found.")
    c.con.execute("UPDATE item SET vtemplate_id=NULL, autoname=0 WHERE vtemplate_id=?", (tid,))
    c.con.execute("DELETE FROM vtemplate WHERE id=?", (tid,))
    return c.redirect("/templates")

from __future__ import annotations

from fastapi import APIRouter, Depends, Form
from fastapi.responses import JSONResponse

from .. import db, outline
from ..web import KIND_ICON, Ctx, _resolve_target, ctx

router = APIRouter()


# ------------------------------------------------------------- home and search


@router.get("/")
def home(c: Ctx = Depends(ctx)):
    where, args = db.scope(c.con)
    favorites = [r for r in c.con.execute(
        "SELECT i.* FROM favorite f JOIN item i ON i.id=f.item_id WHERE f.user_id=? ORDER BY i.name COLLATE NUMERIC", (c.user["id"],)).fetchall()
        if db.in_scope(c.con, r)]
    drafts = c.con.execute(f"SELECT * FROM item i WHERE draft=1{where} ORDER BY id DESC LIMIT 20", args).fetchall()
    # the highest boxes and things of the collection: loose ones and those that lie directly in a place
    heads = []
    for r in c.con.execute(
            "SELECT i.*, (SELECT file FROM photo p WHERE p.item_id=i.id ORDER BY p.main DESC, p.id LIMIT 1) AS image "
            "FROM item i LEFT JOIN item up ON up.id=i.parent_id WHERE i.kind!='place' AND i.draft=0 AND i.collection_id=? "
            "AND (up.id IS NULL OR up.kind='place')", (c.collection["id"],)):
        d = dict(r)
        d["path"] = db.path_text(c.con, r["parent_id"], True) if r["parent_id"] else ""
        heads.append(d)
    # the one changed last first; a change inside a box (a thing put in, a quantity) counts for the box
    changed = {r[0]: r[1] for r in c.con.execute("SELECT item_id, MAX(ts) FROM log WHERE item_id IS NOT NULL GROUP BY item_id")}
    last = {r["id"]: max(r["updated"], changed.get(r["id"], "")) for r in c.con.execute(
        "SELECT id, updated FROM item WHERE collection_id=? OR kind='place'", (c.collection["id"],))}
    parent = dict(c.con.execute("SELECT id, parent_id FROM item WHERE parent_id IS NOT NULL").fetchall())
    head_ids = {h["id"] for h in heads}
    for item_id, when in list(last.items()):
        up, seen = parent.get(item_id), 0
        while up and up not in head_ids and seen < 30:
            up, seen = parent.get(up), seen + 1
        if up in head_ids and when > last.get(up, ""):
            last[up] = when
    heads.sort(key=lambda h: (last.get(h["id"], ""), h["id"]), reverse=True)
    return c.render("home.html", heads=heads, favorites=[db._hit(c.con, f) for f in favorites],
                    drafts=[db._hit(c.con, r) for r in drafts], low=db.low_stock(c.con)[:10])


def _tree(c: Ctx) -> dict:
    """Every place, and the boxes and things of the collection worked in, as a tree."""
    where, args = db.scope(c.con)
    rows = c.con.execute(f"SELECT id,parent_id,kind,name,quantity,collection_id FROM item i WHERE 1=1{where} ORDER BY pos,id", args).fetchall()
    by_parent: dict = {}
    by_id = {r["id"]: r for r in rows}
    for r in rows:
        by_parent.setdefault(r["parent_id"] if r["parent_id"] in by_id else None, []).append(r)
    for s in c.con.execute("SELECT item_id, parent_id, quantity FROM stock"):    # also lies here
        if s["item_id"] in by_id and s["parent_id"] in by_id:
            by_parent.setdefault(s["parent_id"], []).append({**dict(by_id[s["item_id"]]), "quantity": s["quantity"], "extra": True})

    def build(r, depth=0):
        kids = [build(k, depth + 1) for k in by_parent.get(r["id"], [])] if depth < 30 else []
        return {"id": r["id"], "name": r["name"], "kind": r["kind"], "quantity": r["quantity"], "extra": bool(dict(r).get("extra")),
                "children": kids, "count": sum(1 + k["count"] for k in kids)}

    return {"tree": [build(r) for r in by_parent.get(None, [])]}


@router.get("/inventory")
def inventory(c: Ctx = Depends(ctx), by: str = "", tag: str = ""):
    """Of the collection worked in: the tree of places, boxes and things (by place), a flat list of the boxes or
    of the things (the default)."""
    if by == "place":       # the tree: entries are moved directly (pick one, then tap where it belongs)
        return c.render("inventory.html", counts=_inv_counts(c), mover=True, **_tree(c))
    if by == "container":
        return containers(c)
    return things(c, tag)


def _inv_counts(c: Ctx) -> dict:
    where, args = db.scope(c.con)
    return {k: c.con.execute(f"SELECT COUNT(*) FROM item i WHERE kind=?{where}", (k, *args)).fetchone()[0] for k in ("container", "thing")}


def containers(c: Ctx):
    """Flat list of every container with its place and a line of what is inside."""
    where, args = db.scope(c.con)
    rows = c.con.execute("SELECT i.*, (SELECT file FROM photo p WHERE p.item_id=i.id ORDER BY p.main DESC, p.id LIMIT 1) AS image "
                         f"FROM item i WHERE kind='container'{where} ORDER BY name COLLATE NUMERIC", args).fetchall()
    items = []
    for r in rows:
        d = db._hit(c.con, r)
        inside = [r["id"], *db.descendant_ids(c.con, r["id"])]
        marks = ",".join("?" * len(inside))
        names = [x[0] for x in c.con.execute(
            f"SELECT DISTINCT name FROM item WHERE kind='thing' AND (parent_id IN ({marks}) OR id IN "
            f"(SELECT item_id FROM stock WHERE parent_id IN ({marks}))) ORDER BY name COLLATE NUMERIC", inside + inside)]
        d["inside"] = names
        d["codes"] = db.codes_of(c.con, r["id"])
        d["type"] = c.kind_text(r) if len(c.container_types()) > 1 else ""
        d["compartments"] = c.con.execute("SELECT COUNT(*) FROM item WHERE parent_id=? AND kind='compartment'", (r["id"],)).fetchone()[0]
        items.append(d)
    return c.render("containers.html", items=items, counts=_inv_counts(c))


def things(c: Ctx, tag: str = ""):
    """Flat list of every thing with its place, filtered on the page."""
    # a tag from the address only preselects the tag filter of the page
    where, args = db.scope(c.con)
    rows = c.con.execute(f"SELECT * FROM item i WHERE kind='thing'{where} ORDER BY name COLLATE NUMERIC", args).fetchall()
    items = []
    for r in rows:
        d = db._hit(c.con, r)
        d["image"] = None
        items.append(d)
    return c.render("things.html", items=items, tag=tag, tags=db.all_tags(c.con), counts=_inv_counts(c), **_template_bar(c, items))


@router.get("/things")
def things_redirect(c: Ctx = Depends(ctx)):
    return c.redirect("/inventory?by=thing")


@router.get("/places")
def places(c: Ctx = Depends(ctx)):
    """The tree by place is part of the inventory now."""
    return c.redirect("/inventory?by=place")


def _all_places(nodes: list[dict]) -> list[dict]:
    for n in nodes:
        n["kind"], n["quantity"] = "place", ""
        n["children"] = _all_places(n["children"])
    return nodes


@router.post("/places/add")
def add_places(c: Ctx = Depends(ctx), names: str = Form(""), parent_id: str = Form(""), parent_text: str = Form("")):
    """One place per line, indented lines are inside the line above. Everything created here is a place."""
    parent = _resolve_target(c, parent_id, parent_text)
    if parent_text.strip() and not parent:
        return c.redirect("/inventory?by=place", "The storage location was not found or is ambiguous.")
    nodes = _all_places(outline.parse(names))
    if not nodes:
        return c.redirect("/inventory?by=place", "A name or description is required.")
    db.create_tree(c.con, nodes, parent)
    return c.redirect(f"/i/{parent}" if parent else "/inventory?by=place", c.t("Places created."))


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


@router.get("/search")
def search_page(c: Ctx = Depends(ctx), q: str = "", everything: int = 0, kind: str = "", tpl: str = ""):
    """Search in the collection worked in; the extended search (everything) looks into every collection, for
    something that went into the wrong one. A hit of another collection names it; opening it switches there."""
    code = db.norm_code(q)
    if db.code_valid(code) and " " not in q.strip():
        row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
        if row and row["item_id"]:
            return c.redirect(f"/i/{row['item_id']}")
    # kind only preselects a check button on the page (thing, container, place); the list holds everything
    hits = db.search(c.con, q, None, bool(everything), limit=1000 if tpl.isdigit() else 60)
    other_hits = 0
    if not everything and not tpl.isdigit() and q.strip():
        other_hits = len(db.search(c.con, q, None, True, limit=1000)) - len(db.search(c.con, q, None, False, limit=1000))
    all_hits = hits
    if tpl.isdigit():
        # "By template": the things made from this template; with words only those that also match them
        if q.strip():
            hits = [h for h in hits if h["kind"] == "thing" and h["vtemplate_id"] == int(tpl)]
        else:
            hits = [db._hit(c.con, r) for r in c.con.execute(
                "SELECT * FROM item WHERE kind='thing' AND vtemplate_id=? ORDER BY name COLLATE NUMERIC", (int(tpl),))]
    names = {r["id"]: r["name"] for r in c.con.execute("SELECT id, name FROM collection")}
    for h in hits:          # hits of another collection (extended search) say where they are
        h["other_collection"] = names.get(h["collection_id"], "") if h["kind"] != "place" and h["collection_id"] != c.collection["id"] else ""
    bar = _template_bar(c, hits, tpl, False)
    if q.strip():                                   # with words: only templates that have a match
        bar["tpls"] = [t for t in _template_bar(c, all_hits, "", True)["tpls"]] + [t for t in bar["tpls"] if bar["tpl"] and t["id"] == bar["tpl"]["id"]
                                                                                   and not any(h["vtemplate_id"] == t["id"] for h in all_hits)]
    return c.render("search.html", q=q, hits=hits, everything=everything, other_hits=other_hits, kind=kind, **bar)


@router.get("/api/code-free")
def api_code_free(c: Ctx = Depends(ctx), code: str = "", item_id: int = 0):
    """May this code go onto an item? Free or printed and unused: yes; malformed or on another item: no."""
    code = db.norm_code(code)
    if not db.code_valid(code):
        return {"ok": False, "code": code, "error": c.t("This code is invalid or already in use.")}
    row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
    taken = bool(row and row["item_id"] and row["item_id"] != item_id)
    return {"ok": not taken, "code": code, "error": c.t("This code is invalid or already in use.") if taken else ""}


@router.get("/api/thing-names")
def api_thing_names(c: Ctx = Depends(ctx)):
    """Names of the things of the collection, to suggest while objects are added to a container."""
    where, args = db.scope(c.con)
    return [r[0] for r in c.con.execute(f"SELECT DISTINCT name FROM item i WHERE kind='thing'{where} ORDER BY name COLLATE NUMERIC LIMIT 3000", args)]


@router.get("/api/thing-choices")
def api_thing_choices(c: Ctx = Depends(ctx)):
    """Things of the collection for the "existing thing" chooser: name and words to filter by (tags, values).
    Things of the same name are one entry (they are one sort)."""
    out: dict[str, dict] = {}
    where, args = db.scope(c.con)
    for r in c.con.execute(f"SELECT id, name FROM item i WHERE kind='thing' AND draft=0{where} "
                           "ORDER BY name COLLATE NUMERIC LIMIT 5000", args):
        e = out.setdefault(r["name"], {"name": r["name"], "collections": [], "words": ""})
        extra = " ".join(db.tags_of(c.con, r["id"]) + [p["value"] for p in db.props_of(c.con, r["id"])])
        e["words"] = (e["words"] + " " + extra).strip()
    return {"things": list(out.values()), "collections": []}


@router.post("/bulk")
def bulk_edit(c: Ctx = Depends(ctx), ids: str = Form(""), collection: str = Form(""), tags: str = Form(""), target_text: str = Form(""), target_id: str = Form(""),
              back: str = Form("/inventory")):
    """Change many entries at once: only what was filled in changes (collection, tags, place)."""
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
        if collection.isdigit() and int(collection):     # after moving: into another collection (places stay shared)
            db.set_collection(c.con, i, int(collection))
        if tags.strip():
            db.add_tags(c.con, i, db.parse_tags(tags))
            db.refresh_search(c.con, i)
    return c.redirect(back, c.t("{n} entries changed.", n=len(chosen)))


@router.get("/api/storage")
def api_storage(c: Ctx = Depends(ctx)):
    """All places, boxes and compartments in tree order, for the location chooser: those of other collections
    too (a thing may lie in a box of another collection), named with their collection."""
    rows = c.con.execute("SELECT id,parent_id,kind,name,collection_id FROM item i WHERE kind != 'thing' ORDER BY pos,id").fetchall()
    col_names = {r["id"]: r["name"] for r in c.con.execute("SELECT id, name FROM collection")}
    known = {r["id"] for r in rows}
    codes: dict = {}
    for r in c.con.execute("SELECT item_id, code FROM code WHERE item_id IS NOT NULL ORDER BY code"):
        if r["item_id"] in known:
            codes.setdefault(r["item_id"], []).append(r["code"])
    by_parent: dict = {}
    for r in rows:
        by_parent.setdefault(r["parent_id"] if r["parent_id"] in known else None, []).append(r)
    out: list[dict] = []

    def walk(parent, depth, trail):
        for r in by_parent.get(parent, []):
            other = r["kind"] != "place" and r["collection_id"] and r["collection_id"] != c.collection["id"]
            out.append({"id": r["id"], "name": r["name"], "depth": depth, "icon": KIND_ICON[r["kind"]],
                        "path": " › ".join(trail + [r["name"]]), "codes": codes.get(r["id"], []),
                        "collection_id": r["collection_id"] if r["kind"] != "place" else None,
                        "collection": col_names.get(r["collection_id"], "") if other else ""})
            if depth < 30:
                walk(r["id"], depth + 1, trail + [r["name"]])

    walk(None, 0, [])
    return out


@router.post("/api/newbox")
def api_newbox(c: Ctx = Depends(ctx), code: str = Form(""), name: str = Form(""), parent_id: str = Form(""),
               compartments: str = Form("")):
    """A free label scanned in the place chooser: a new container with this code, standing in parent_id (a
    place, box or compartment; empty: top level), with as many empty compartments as asked."""
    code = db.norm_code(code)
    row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
    if not db.code_valid(code) or (row and row["item_id"]):
        return JSONResponse({"error": c.t("This code is invalid or already in use.")}, status_code=409)
    where = db.item(c.con, int(parent_id)) if parent_id.strip().isdigit() else None
    if parent_id.strip() and (not where or where["kind"] == "thing"):
        return JSONResponse({"error": c.t("The storage location was not found or is ambiguous.")}, status_code=400)
    box = db.create(c.con, "container", name.strip() or f"{c.t('Container')} {code}", where["id"] if where else None)
    db.assign_code(c.con, code, box)
    slots = min(int(compartments), 200) if compartments.strip().isdigit() else 0
    if slots:
        db.create_tree(c.con, outline.empty_compartments(slots, c.t("Compartment")), box)
    c.con.commit()
    return {"id": box, "path": db.path_text(c.con, box, True), "compartments": slots}


@router.get("/api/search")
def api_search(c: Ctx = Depends(ctx), q: str = "", storage: int = 0):
    hits = db.search(c.con, q, None, bool(storage), bool(storage), limit=12)   # places: of every collection
    code = db.norm_code(q)
    if 2 <= len(code) <= 12 and code.isascii() and code.isalnum() and " " not in q.strip():
        # the beginning of a code is enough here: "AB" finds the box AB7K
        seen = {h["id"] for h in hits}
        where, args = ("", ()) if storage else db.scope(c.con)
        kinds = " AND i.kind != 'thing'" if storage else ""
        for r in c.con.execute(f"SELECT DISTINCT i.* FROM code k JOIN item i ON i.id=k.item_id WHERE k.code LIKE ?{kinds}{where} "
                               "ORDER BY k.code LIMIT 12", (code + "%", *args)):
            if r["id"] not in seen:
                hits.append(db._hit(c.con, r))
    names = {r["id"]: r["name"] for r in c.con.execute("SELECT id, name FROM collection")}
    return [{"id": h["id"], "name": h["name"], "path": h["path"], "kind": h["kind"], "code": h.get("ident") or "",
             "collection_id": h["collection_id"] if h["kind"] != "place" else None,
             "collection": names.get(h["collection_id"], "") if h["kind"] != "place" and h["collection_id"] != c.collection["id"] else ""}
            for h in hits[:12]]


@router.get("/api/suggest")
def api_suggest(c: Ctx = Depends(ctx), q: str = ""):
    """Suggestions while typing in the search: the best hits of the collection with photo, place and quantity."""
    if len(q.strip()) < 2:
        return []
    out = []
    for h in db.search(c.con, q, None, False, limit=8):
        photo = c.con.execute("SELECT file FROM photo WHERE item_id=? ORDER BY main DESC, id LIMIT 1", (h["id"],)).fetchone()
        out.append({"id": h["id"], "name": h["name"], "kind": h["kind"], "path": h["path"].rsplit(" › ", 1)[0] if " › " in h["path"] else "",
                    "quantity": h.get("quantity") or "", "photo": f"/media/{photo['file']}" if photo else "",
                    "code": h.get("ident") or ""})
    return out

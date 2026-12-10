from __future__ import annotations

from fastapi import APIRouter, Depends, Form

from .. import db, outline
from ..web import KIND_ICON, Ctx, _resolve_target, ctx

router = APIRouter()


# ------------------------------------------------------------- home and search


@router.get("/")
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


def _tree(c: Ctx, everything: int) -> dict:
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

    roots = by_parent.get(None, [])
    shown = [r for r in roots if everything or r["collection_id"] not in hidden]
    tree = [build(r) for r in shown]
    return {"tree": tree, "everything": everything, "hidden_roots": len(roots) - len(shown)}


@router.get("/inventory")
def inventory(c: Ctx = Depends(ctx), everything: int = 0, by: str = "", tag: str = "", col: str = ""):
    """The whole tree of places, boxes and things (by place), or a flat list of things (by thing); col narrows
    the lists and the search to one collection (0: without collection)."""
    if by == "place":       # the tree: entries are moved directly (pick one, then tap where it belongs)
        return c.render("inventory.html", counts=_inv_counts(c), mover=True, **_tree(c, everything))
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


@router.get("/things")
def things_redirect(c: Ctx = Depends(ctx)):
    return c.redirect("/inventory?by=thing")


@router.get("/places")
def places(c: Ctx = Depends(ctx), everything: int = 0):
    """The tree by place is part of the inventory now."""
    return c.redirect("/inventory?by=place" + ("&everything=1" if everything else ""))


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
def search_page(c: Ctx = Depends(ctx), q: str = "", everything: int = 0, kind: str = "", tpl: str = "", col: str = ""):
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
    if col.isdigit():                               # one collection: search everything in it, hidden or not
        if q.strip():
            hits = [h for h in db.search(c.con, q, c.user["id"], True, limit=1000) if h["collection_id"] == (int(col) or None)]
        elif not tpl.isdigit():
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
    return c.render("search.html", q=q, hits=hits, everything=everything, hidden_hits=hidden_hits, kind=kind, **colbar, **bar)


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
    """Names of all things, to suggest while objects are added to a container."""
    return [r[0] for r in c.con.execute("SELECT DISTINCT name FROM item WHERE kind='thing' ORDER BY name COLLATE NOCASE LIMIT 3000")]


@router.get("/api/thing-choices")
def api_thing_choices(c: Ctx = Depends(ctx)):
    """Things for the "existing thing" chooser: name, collections and words to filter by (tags, values).
    Things of the same name are one entry (they are one sort)."""
    out: dict[str, dict] = {}
    for r in c.con.execute("SELECT id, name, collection_id FROM item WHERE kind='thing' AND draft=0 "
                           "ORDER BY name COLLATE NOCASE LIMIT 5000"):
        e = out.setdefault(r["name"], {"name": r["name"], "collections": [], "words": ""})
        if r["collection_id"] not in e["collections"]:
            e["collections"].append(r["collection_id"])
        extra = " ".join(db.tags_of(c.con, r["id"]) + [p["value"] for p in db.props_of(c.con, r["id"])])
        e["words"] = (e["words"] + " " + extra).strip()
    collections = [{"id": r["id"], "name": r["name"]} for r in c.con.execute("SELECT id, name FROM collection ORDER BY name COLLATE NOCASE")]
    return {"things": list(out.values()), "collections": collections}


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
        if collection.isdigit():                 # after moving: the choice here wins over the new place's
            db.set_collection(c.con, i, int(collection) or None)
        if tags.strip():
            db.add_tags(c.con, i, db.parse_tags(tags))
            db.refresh_search(c.con, i)
    return c.redirect(back, c.t("{n} entries changed.", n=len(chosen)))


@router.get("/api/storage")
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


@router.get("/api/search")
def api_search(c: Ctx = Depends(ctx), q: str = "", storage: int = 0):
    hits = db.search(c.con, q, c.user["id"], True, bool(storage), limit=12)
    return [{"id": h["id"], "name": h["name"], "path": h["path"], "kind": h["kind"]} for h in hits]


@router.get("/api/suggest")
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

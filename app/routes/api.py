"""JSON API for other programs (Home Assistant, scripts): /api/v1/…, signed in with an access key
("Authorization: Bearer kk_…", made in Settings › Access keys). Everything works in one collection: ?collection=
(id or name), else the one of the key, else the one the user works in. Errors: {"error": "…"} with a status."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends

from .. import ai, db, sources
from ..web import ApiError, Ctx, api_ctx
from .assistant import ask_inventory, plain_answer
from .facts import lang_of, suggest_collection

router = APIRouter(prefix="/api/v1")

KINDS = ("place", "container", "compartment", "thing")


def _collection(c: Ctx, cid: int | None) -> dict | None:
    if not cid:
        return None
    row = c.con.execute("SELECT id, name FROM collection WHERE id=?", (cid,)).fetchone()
    return {"id": row["id"], "name": row["name"]} if row else None


def _brief(c: Ctx, r) -> dict:
    """An item in a list: what it is, how many, where it lies."""
    h = db._hit(c.con, r)
    return {"id": r["id"], "name": r["name"], "kind": r["kind"], "quantity": h["quantity"] or "",
            "path": h["path"], "also": h.get("also", []), "tags": h["tags"],
            "collection": _collection(c, r["collection_id"]), "url": f"{c.base_url()}/i/{r['id']}"}


def _item_or_404(c: Ctx, item_id: int):
    it = db.item(c.con, item_id)
    if not it or it["draft"]:
        raise ApiError(404, f"No item {item_id}.")
    return it


@router.get("/me")
def me(c: Ctx = Depends(api_ctx)):
    """Who the key belongs to, the collection worked in and all collections."""
    return {"user": {"id": c.user["id"], "name": c.user["name"], "display_name": c.user["display_name"] or c.user["name"]},
            "collection": c.collection, "collections": collections(c), "ai": ai.enabled()}


@router.get("/collections")
def collections(c: Ctx = Depends(api_ctx)):
    return [{"id": r["id"], "name": r["name"]} for r in c.con.execute("SELECT id, name FROM collection ORDER BY name COLLATE NUMERIC")]


@router.get("/search")
def search(q: str = "", kind: str = "", everything: bool = False, limit: int = 20, c: Ctx = Depends(api_ctx)):
    """Items by words, code or value ("pot 10k", "HN23", ">= 4.7k"); everything=true also looks into the other collections."""
    limit = max(1, min(limit, 200))
    hits = db.search(c.con, q, None, everything, limit=limit * 3 if kind else limit)
    if kind in KINDS:
        hits = [h for h in hits if h["kind"] == kind]
    return {"collection": c.collection, "items": [_brief(c, h) for h in hits[:limit]]}


@router.get("/items/{item_id}")
def item(item_id: int, c: Ctx = Depends(api_ctx)):
    """One item with its places, values, tags, codes and contents."""
    it = _item_or_404(c, item_id)
    out = _brief(c, it)
    out.update({
        "description": it["description"] or "", "min_quantity": it["min_quantity"] or "", "warning": it["warning"] or "",
        "parent_id": it["parent_id"], "codes": db.codes_of(c.con, item_id),
        "values": [{"name": p["name"], "value": p["value"]} for p in db.props_of(c.con, item_id)],
        "contents": [{"id": k["id"], "name": k["name"], "kind": k["kind"], "quantity": k["quantity"] or ""}
                     for k in c.con.execute("SELECT id, name, kind, quantity FROM item WHERE parent_id=? AND draft=0 ORDER BY pos, id", (item_id,))],
    })
    if it["kind"] == "thing":
        out["places"] = [{"place_id": s["parent_id"] or None, "path": s["path"], "quantity": s["quantity"] or "", "primary": s["primary"]}
                         for s in db.stocks(c.con, item_id)]
    return out


@router.post("/items/{item_id}/quantity")
def quantity(item_id: int, delta: float = Body(..., embed=True), place_id: int | None = Body(None, embed=True), c: Ctx = Depends(api_ctx)):
    """Take out (delta < 0) or put in; place_id: one of the places of the thing (default: its own place)."""
    it = _item_or_404(c, item_id)
    if it["kind"] != "thing":
        raise ApiError(400, "Only things have a quantity.")
    if not delta:
        raise ApiError(400, "delta must not be 0.")
    stock = None
    if place_id and place_id != (it["parent_id"] or 0):
        if not c.con.execute("SELECT 1 FROM stock WHERE item_id=? AND parent_id=?", (item_id, place_id)).fetchone():
            raise ApiError(404, f"The thing does not lie in {place_id}.")
        stock = place_id
    result = db.adjust_quantity(c.con, item_id, delta, stock)
    if result is None:
        raise ApiError(409, "The quantity of this item is not a number.")
    c.con.commit()
    return {"id": item_id, "name": it["name"], "before": result[0] or "0", "after": result[1]}


@router.get("/shopping")
def shopping(c: Ctx = Depends(api_ctx)):
    """The shopping list of the collection."""
    lst = db.shop_list(c.con)
    return {"collection": c.collection, "open": lst["open"],
            "entries": [{"id": e["id"], "name": e["name"], "quantity": e["quantity"] or "", "done": bool(e["done"]),
                         "item_id": e["item_id"], "have": e.get("have", "")} for e in lst["entries"]]}


def _entry(c: Ctx, entry_id: int):
    row = c.con.execute("SELECT * FROM shop WHERE id=? AND collection_id=?", (entry_id, c.collection["id"])).fetchone()
    if not row:
        raise ApiError(404, f"No entry {entry_id} on this list.")
    return row


@router.post("/shopping", status_code=201)
def shopping_add(name: str = Body("", embed=True), quantity: str = Body("", embed=True), item_id: int | None = Body(None, embed=True),
                 c: Ctx = Depends(api_ctx)):
    """Put a thing (item_id) or free text (name) on the list; a thing already on it gets the new quantity."""
    if item_id:
        _item_or_404(c, item_id)
    elif not name.strip():
        raise ApiError(400, "name or item_id is needed.")
    entry_id = db.shop_add(c.con, name, c.collection["id"], quantity, item_id)
    if not entry_id:
        raise ApiError(400, "Nothing to add.")
    c.con.commit()
    row = c.con.execute("SELECT * FROM shop WHERE id=?", (entry_id,)).fetchone()
    return {"id": row["id"], "name": row["name"], "quantity": row["quantity"] or "", "done": bool(row["done"]),
            "item_id": row["item_id"], "collection": _collection(c, row["collection_id"])}


@router.patch("/shopping/{entry_id}")
def shopping_change(entry_id: int, done: bool | None = Body(None, embed=True), quantity: str | None = Body(None, embed=True),
                    c: Ctx = Depends(api_ctx)):
    """Tick off (done=true) or back (done=false), change the quantity."""
    _entry(c, entry_id)
    if done is not None:
        c.con.execute("UPDATE shop SET done=? WHERE id=?", (1 if done else 0, entry_id))
    if quantity is not None:
        c.con.execute("UPDATE shop SET quantity=? WHERE id=?", (quantity.strip()[:40], entry_id))
    c.con.commit()
    row = _entry(c, entry_id)
    return {"id": row["id"], "name": row["name"], "quantity": row["quantity"] or "", "done": bool(row["done"]), "item_id": row["item_id"]}


@router.delete("/shopping/{entry_id}")
def shopping_delete(entry_id: int, c: Ctx = Depends(api_ctx)):
    _entry(c, entry_id)
    c.con.execute("DELETE FROM shop WHERE id=?", (entry_id,))
    c.con.commit()
    return {"ok": True}


@router.get("/lookup")
def lookup(q: str, c: Ctx = Depends(api_ctx)):
    """A barcode or name at the fact sources of the collection (Open Food Facts …), with a suggested collection."""
    found, problems = sources.find(db.collection_sources(c.con, c.collection["id"]), q, c.t, lang_of(c))
    keep = ("source", "ref", "title", "brand", "description", "facts", "tags", "image_url", "files", "url", "barcode")
    hits = [{k: getattr(f, k) for k in keep} for f in found]
    for h in hits:
        h["facts"] = [{"name": n, "value": v} for n, v in h["facts"]]
        h["files"] = [{"name": n, "url": u} for n, u in h["files"]]
    return {"query": q, "results": hits, "problems": problems,
            "suggested_collection": suggest_collection(c, " ".join([q] + [f.title for f in found[:1]]))}


@router.get("/low")
def low(c: Ctx = Depends(api_ctx)):
    """Running low: things below their minimum (missing) and those that will be within 30 days (days, until)."""
    found = db.running_low(c.con)
    keep = ("id", "name", "total", "minimum", "missing", "days", "until", "path")
    return {"collection": c.collection,
            "low": [{k: e.get(k) for k in keep if k in e} for e in found["low"]],
            "soon": [{k: e.get(k) for k in keep if k in e} for e in found["soon"]]}


@router.post("/ask")
def ask(q: str = Body(..., embed=True), c: Ctx = Depends(api_ctx)):
    """A question in plain words, answered by the AI from the inventory of the collection. The answer comes as
    plain text (to read out) and with links; proposed bookings are only returned, never carried out here."""
    q = q.strip()
    if not q:
        raise ApiError(400, "q is empty.")
    if not ai.enabled():
        raise ApiError(503, "AI is not set up.")
    try:
        text, item_ids, bookings = ask_inventory(c, q)
    except ai.AIError as e:
        raise ApiError(502, str(e)) from e
    items = [_brief(c, it) for it in (db.item(c.con, i) for i in item_ids[:8]) if it]
    return {"collection": c.collection, "answer": plain_answer(text), "answer_markdown": text, "items": items,
            "bookings": [{k: b[k] for k in ("item_id", "name", "place_id", "path", "delta", "before", "after")} for b in bookings]}

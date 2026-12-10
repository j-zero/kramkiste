from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query

from .. import db
from ..web import Ctx, ctx

router = APIRouter()


@router.get("/low")
def low_page(c: Ctx = Depends(ctx)):
    """Running low is part of the shopping list now."""
    return c.redirect("/shopping")


def _back(url: str, fallback: str) -> str:
    """Only addresses of this app."""
    return url if url.startswith("/") and not url.startswith("//") else fallback


@router.get("/shopping")
def shopping_page(c: Ctx = Depends(ctx), c_: int = Query(-1, alias="c"), tag: list[str] = Query(default=[]),
                  tpl: list[int] = Query(default=[])):
    """One shopping list per collection; the chosen one is shown (first with something open). Below the entries
    what runs low in that collection (below its minimum, or soon at the pace so far), to be put on the list
    with one tap; narrowed to tags and templates (a thing from the template "Resistor" need not carry a tag)."""
    lists = db.shop_lists(c.con, user_id=c.user["id"])
    low = {g["id"]: g for g in db.shopping_list(c.con, user_id=c.user["id"])}
    on_list = db.shop_open(c.con)
    if 0 in low and not any(l["id"] == 0 for l in lists):
        lists.append({"id": 0, "name": "", "entries": [], "open": 0})
    for l in lists:
        g = low.get(l["id"], {"low": [], "soon": []})
        l["low"] = [d for d in g["low"] if d["id"] not in on_list]
        l["soon"] = [d for d in g["soon"] if d["id"] not in on_list]
        l["suggested"] = len(l["low"]) + len(l["soon"])
    current = next((l for l in lists if l["id"] == c_), None) or next((l for l in lists if l["open"]), None) \
        or next((l for l in lists if l["low"]), None) or next((l for l in lists if l["entries"]), None) or (lists[0] if lists else None)
    if not current:
        return c.render("shopping.html", lists=lists, current=None)
    names = {t["id"]: t["name"] for t in db.templates(c.con)}
    tag_count: dict[str, int] = {}
    tpl_count: dict[int, int] = {}
    for d in current["low"] + current["soon"]:
        for t in d["tags"]:
            tag_count[t] = tag_count.get(t, 0) + 1
        if d.get("vtemplate_id") in names:
            tpl_count[d["vtemplate_id"]] = tpl_count.get(d["vtemplate_id"], 0) + 1
    picked_tags = {t.casefold() for t in tag}

    def wanted(d: dict) -> bool:
        if picked_tags and not picked_tags & {t.casefold() for t in d["tags"]}:
            return False
        return not tpl or d.get("vtemplate_id") in tpl

    def toggle(key: str, value) -> str:
        tags = [t for t in tag if not (key == "tag" and t == value)] + ([value] if key == "tag" and value not in tag else [])
        tpls = [t for t in tpl if not (key == "tpl" and t == value)] + ([value] if key == "tpl" and value not in tpl else [])
        return "/shopping?" + urlencode([("c", current["id"])] + [("tag", t) for t in tags] + [("tpl", t) for t in tpls])

    shown = {"low": [d for d in current["low"] if wanted(d)], "soon": [d for d in current["soon"] if wanted(d)]}
    tag_chips = [{"label": t, "n": n, "on": t in tag, "href": toggle("tag", t)}
                 for t, n in sorted(tag_count.items(), key=lambda x: (-x[1], x[0].casefold()))]
    tpl_chips = [{"label": names[i], "n": n, "on": i in tpl, "href": toggle("tpl", i)}
                 for i, n in sorted(tpl_count.items(), key=lambda x: (-x[1], names[x[0]].casefold()))]
    here = str(c.request.url.path) + (f"?{c.request.url.query}" if c.request.url.query else f"?c={current['id']}")
    return c.render("shopping.html", lists=lists, current=current, shown=shown, tag_chips=tag_chips, tpl_chips=tpl_chips,
                    filtered=bool(tag or tpl), back=here)


@router.post("/shopping/add")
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


@router.post("/shopping/{entry_id}/done")
def shopping_done(entry_id: int, c: Ctx = Depends(ctx), done: str = Form("")):
    c.con.execute("UPDATE shop SET done=? WHERE id=?", (1 if done else 0, entry_id))
    c.con.commit()
    return {"ok": True}


@router.post("/shopping/{entry_id}/quantity")
def shopping_quantity(entry_id: int, c: Ctx = Depends(ctx), quantity: str = Form("")):
    c.con.execute("UPDATE shop SET quantity=? WHERE id=?", (quantity.strip()[:40], entry_id))
    c.con.commit()
    return {"ok": True}


@router.post("/shopping/{entry_id}/delete")
def shopping_delete(entry_id: int, c: Ctx = Depends(ctx)):
    row = c.con.execute("SELECT collection_id FROM shop WHERE id=?", (entry_id,)).fetchone()
    c.con.execute("DELETE FROM shop WHERE id=?", (entry_id,))
    return c.redirect(f"/shopping?c={(row['collection_id'] or 0) if row else 0}")


@router.post("/shopping/clear")
def shopping_clear(c: Ctx = Depends(ctx), collection: int = Form(0)):
    """Take the bought entries off a list."""
    if collection:
        c.con.execute("DELETE FROM shop WHERE done=1 AND collection_id=?", (collection,))
    else:
        c.con.execute("DELETE FROM shop WHERE done=1 AND collection_id IS NULL")
    return c.redirect(f"/shopping?c={collection}")

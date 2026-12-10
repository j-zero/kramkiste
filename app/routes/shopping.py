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
def shopping_page(c: Ctx = Depends(ctx), tag: list[str] = Query(default=[]), tpl: list[int] = Query(default=[])):
    """The shopping list of the collection worked in. Below the entries what runs low (below its minimum, or soon
    at the pace so far), to be put on the list with one tap; narrowed to tags and templates (a thing from the
    template "Resistor" need not carry a tag)."""
    current = db.shop_list(c.con)
    low = db.running_low(c.con)
    on_list = db.shop_open(c.con)
    current["low"] = [d for d in low["low"] if d["id"] not in on_list]
    current["soon"] = [d for d in low["soon"] if d["id"] not in on_list]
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
        query = urlencode([("tag", t) for t in tags] + [("tpl", t) for t in tpls])
        return "/shopping" + (f"?{query}" if query else "")

    shown = {"low": [d for d in current["low"] if wanted(d)], "soon": [d for d in current["soon"] if wanted(d)]}
    tag_chips = [{"label": t, "n": n, "on": t in tag, "href": toggle("tag", t)}
                 for t, n in sorted(tag_count.items(), key=lambda x: (-x[1], x[0].casefold()))]
    tpl_chips = [{"label": names[i], "n": n, "on": i in tpl, "href": toggle("tpl", i)}
                 for i, n in sorted(tpl_count.items(), key=lambda x: (-x[1], names[x[0]].casefold()))]
    here = str(c.request.url.path) + (f"?{c.request.url.query}" if c.request.url.query else "")
    return c.render("shopping.html", current=current, shown=shown, tag_chips=tag_chips, tpl_chips=tpl_chips,
                    filtered=bool(tag or tpl), back=here)


@router.post("/shopping/add")
def shopping_add(c: Ctx = Depends(ctx), name: str = Form(""), quantity: str = Form(""), item_id: int = Form(0), back: str = Form("")):
    entry = db.shop_add(c.con, name, None, quantity, item_id or None)
    if not entry:
        return c.redirect(_back(back, "/shopping"))
    row = c.con.execute("SELECT name FROM shop WHERE id=?", (entry,)).fetchone()
    if item_id:
        db.log(c.con, item_id, "shopping", quantity, row["name"])
    if back:
        return c.redirect(_back(back, "/shopping"), "Put on the shopping list.")
    return c.redirect("/shopping")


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
    c.con.execute("DELETE FROM shop WHERE id=?", (entry_id,))
    return c.redirect("/shopping")


@router.post("/shopping/clear")
def shopping_clear(c: Ctx = Depends(ctx)):
    """Take the bought entries off the list of the collection."""
    c.con.execute("DELETE FROM shop WHERE done=1 AND collection_id=?", (c.collection["id"],))
    return c.redirect("/shopping")

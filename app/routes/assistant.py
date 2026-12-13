from __future__ import annotations

import json
import re
import time

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse
from markupsafe import Markup, escape

from .. import ai, db, i18n, outline
from . import facts
from ..web import PHOTO_NAME, Ctx, _ai_grid, _get_item, _new_start, _resolve_target, _sniff, _store_photos, _value_names, ctx

router = APIRouter()


# --------------------------------------------------------------------------- AI


@router.post("/api/structure")
def api_structure(c: Ctx = Depends(ctx), text: str = Form(""), photo: list[UploadFile] = File(default=[])):
    """Free text and/or photos -> form fields. The browser fills the form; the photos are stored
    (returned as "photos") and attached when the form is saved."""
    if not ai.enabled():
        return JSONResponse({"error": c.t("AI is not set up.")}, status_code=503)
    stored = _store_photos(photo)
    if not text.strip() and not stored:
        return JSONResponse({"error": c.t("A name or description is required.")}, status_code=400)
    try:
        if stored:
            found = ai.recognize([(d, t) for _n, d, t in stored], i18n.ai_language(c.locale), text, value_names=_value_names(c), templates=db.templates(c.con), tags=[t for t, _n in db.all_tags(c.con)])
            result = found.model_dump(exclude={"search_terms"})
            if found.visible_text and found.visible_text.lower() not in found.description.lower():
                result["description"] = (found.description + "\n" + found.visible_text).strip()
            result["photos"] = [n for n, _d, _t in stored]
            return result
        return ai.structure(text.strip()[:6000], i18n.ai_language(c.locale)).model_dump()
    except ai.AIError as e:
        return JSONResponse({"error": c.t(str(e))}, status_code=502)


@router.get("/assistant")
def assistant_start(c: Ctx = Depends(ctx), kind: str = "", code: str = "", parent_id: str = ""):
    return _new_start(c, kind, code, parent_id)


@router.post("/assistant")
def assistant_step(c: Ctx = Depends(ctx), photo: list[UploadFile] = File(default=[]), text: str = Form(""),
                   kind: str = Form(""), code: str = Form(""), parent_id: str = Form(""), parent_text: str = Form("")):
    """The first photo creates a draft item at once (so it can be finished on another device). The page
    then asks for more photos and a hint; "Finish" lets the AI fill the draft (/i/{id}/recognize)."""
    kind, ctype = db.split_kind(kind)
    stored = _store_photos(photo)
    if not stored and not text.strip():
        return c.redirect("/assistant", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    used = db.norm_code(code) if code.strip() else ""
    taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (used,)).fetchone() if used else None
    if taken and taken["item_id"]:                  # a photo of a label already in use is a scan: open its item
        return c.redirect(f"/c/{used}")
    series = c.series()
    new_id = _create_draft(c, kind, code, _resolve_target(c, parent_id, parent_text) or (series["id"] if series else None), ctype)
    if kind in db.KINDS:                            # chosen on the start page: the AI keeps it
        c.con.execute("UPDATE item SET kindset=1 WHERE id=?", (new_id,))
    if text.strip():
        c.con.execute("UPDATE item SET description=? WHERE id=?", (text.strip(), new_id))
        db.refresh_search(c.con, new_id)
    for n, _d, _t in stored:
        c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (new_id, n))
    if series:      # no questions in between: straight on to the next one
        count = c.con.execute("SELECT COUNT(*) FROM item WHERE draft=1 AND parent_id=?", (series["id"],)).fetchone()[0]
        return c.redirect("/assistant", c.t("Saved as draft no. {n} in {place}. Next one.", n=count, place=series["name"]))
    return c.render("assistant.html", item=db.item(c.con, new_id), photos=[n for n, _d, _t in stored],
                    code=(db.codes_of(c.con, new_id) or [""])[0])


def _create_draft(c: Ctx, kind: str = "", code: str = "", parent: int | None = None, ctype: str = "") -> int:
    kind = kind if kind in db.KINDS else "thing"
    name = f"{c.t('Draft')} {time.strftime('%d.%m. %H:%M')}"
    new_id = db.create(c.con, kind, name, parent, "", "", ctype=ctype)
    c.con.execute("UPDATE item SET draft=1 WHERE id=?", (new_id,))
    code = db.norm_code(code) if code.strip() else ""
    if code and db.code_valid(code):
        taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
        if not (taken and taken["item_id"]):
            db.assign_code(c.con, code, new_id)
    return new_id


@router.get("/drafts")
def drafts_page(c: Ctx = Depends(ctx)):
    rows = c.con.execute("SELECT i.*, (SELECT file FROM photo p WHERE p.item_id=i.id ORDER BY p.main DESC, p.id LIMIT 1) AS image "
                         f"FROM item i WHERE draft=1{db.scope(c.con)[0]} ORDER BY id", db.scope(c.con)[1]).fetchall()
    where, args = db.scope(c.con)
    places = [db.path_text(c.con, r["id"], True) for r in c.con.execute(f"SELECT id FROM item i WHERE kind!='thing' AND draft=0{where} ORDER BY id", args)]
    return c.render("drafts.html", drafts=[db._hit(c.con, r) for r in rows], places=sorted(places, key=str.lower))


@router.post("/drafts")
async def drafts_save(c: Ctx = Depends(ctx)):
    """The drafts table: name, kind, quantity, template and place of every row at once."""
    form = await c.request.form()
    finish_all = bool(form.get("finish_all"))
    saved = finished = 0
    problems: list[str] = []
    for raw in form.getlist("ids"):
        it = db.item(c.con, int(raw)) if str(raw).isdigit() else None
        if not it or not it["draft"]:
            continue
        get = lambda key: str(form.get(f"{key}_{it['id']}", "")).strip()
        name, kind, qty = get("name") or it["name"], get("kind") or it["kind"], get("qty")
        if (name, kind, qty) != (it["name"], c.kind_value(it), it["quantity"]):
            db.update(c.con, it["id"], db.split_kind(kind)[0], name, it["description"], qty, db.split_kind(kind)[1])
            if name != it["name"]:
                c.con.execute("UPDATE item SET autoname=0 WHERE id=?", (it["id"],))
            saved += 1
        tpl = get("tpl")
        if tpl.isdigit() and int(tpl) != (it["vtemplate_id"] or 0):
            db.link_template(c.con, it["id"], int(tpl), False)
        if get("place"):
            target = _resolve_target(c, "", get("place"))
            error = db.move(c.con, it["id"], target) if target else "?"
            if error:
                problems.append(name)
        if (finish_all or get("done")) and name not in problems:
            c.con.execute("UPDATE item SET draft=0 WHERE id=?", (it["id"],))
            finished += 1
    msg = c.t("{saved} changed, {finished} finished.", saved=saved, finished=finished)
    if problems:
        msg += " " + c.t("Place not found for: {names}", names=", ".join(problems))
    where, args = db.scope(c.con)
    return c.redirect("/drafts" if c.con.execute(f"SELECT 1 FROM item i WHERE draft=1{where}", args).fetchone() else "/", msg)


@router.post("/series/start")
def series_start(c: Ctx = Depends(ctx), item_id: int = Form(0)):
    it = _get_item(c, item_id)
    if it["kind"] == "thing":
        return c.redirect(f"/i/{item_id}")
    response = c.redirect("/assistant")
    response.set_cookie("series", str(item_id), max_age=43200, samesite="lax")
    return response


@router.post("/series/stop")
def series_stop(c: Ctx = Depends(ctx)):
    series = c.series()
    response = c.redirect(f"/i/{series['id']}" if series else "/")
    response.delete_cookie("series")
    return response


ASK_LINES = 400


@router.get("/ask")
def ask_page(c: Ctx = Depends(ctx), q: str = ""):
    """A question in plain words ("do I still have 10k pots?"), answered by the AI from the inventory."""
    q = q.strip()
    answer, hits, error, bookings = "", [], "", []
    if q and not ai.enabled():
        error = c.t("AI is not set up.")
    elif q:
        try:
            text, item_ids, bookings = ask_inventory(c, q)
            answer = _linked_answer(c, text)
            hits = [db._hit(c.con, it) for it in (db.item(c.con, i) for i in item_ids[:8]) if it]
        except ai.AIError as e:
            error = c.t(str(e))
    return c.render("ask.html", q=q, answer=answer, hits=hits, error=error, bookings=bookings)


def ask_inventory(c: Ctx, q: str) -> tuple[str, list[int], list[dict]]:
    """Ask the AI about the inventory of the collection worked in (and the places): (answer with "[name](#id)"
    links, ids of the items it names, checked bookings it proposes). Raises ai.AIError."""
    where, args = db.scope(c.con)
    rows = c.con.execute(f"SELECT * FROM item i WHERE draft=0 AND kind!='compartment'{where} ORDER BY id", args).fetchall()
    if len(rows) > ASK_LINES:       # large inventory: only what the words of the question point to
        found = db.search(c.con, q, None, False, limit=150) + db.similar(c.con, [q], limit=ASK_LINES)
        ids = list(dict.fromkeys(h["id"] for h in found))[:ASK_LINES]
        rows = [db.item(c.con, i) for i in ids]
    lines = []
    for r in rows:
        h = db._hit(c.con, r)
        # where it lies, with ids, so the answer can link boxes, compartments and places
        parents = [r["parent_id"], *[s[0] for s in c.con.execute("SELECT parent_id FROM stock WHERE item_id=?", (r["id"],))]]
        at = " + ".join(" › ".join(f"{p['name']}#{p['id']}" for p in reversed(db.path(c.con, pid))) for pid in parents if pid)
        values = ", ".join(f"{p['name']} {p['value']}" for p in db.props_of(c.con, r["id"]))
        stock = "; ".join(f"{s['parent_id']}: {s['quantity'] or '?'} @ {s['path']}" for s in db.stocks(c.con, r["id"])) if r["kind"] == "thing" else ""
        lines.append(f"{r['id']} | {r['kind']} | {r['name']} | {h['quantity']} | {at} | {values} | {', '.join(db.tags_of(c.con, r['id']))} | {stock}")
    result = ai.answer(q, "\n".join(lines), i18n.ai_language(c.locale))
    bookings = [b for b in (_booking(c, x.item_id, x.place_id, x.delta) for x in result.bookings[:10]) if b]
    return result.answer, list(result.item_ids), bookings


def plain_answer(text: str) -> str:
    """The answer without its links, to read out or show as text: "[Pot 10k](#11)" -> "Pot 10k"."""
    return _ANSWER_LINK.sub(lambda m: m.group(1), text)


_ANSWER_LINK = re.compile(r"\[([^\]\n]{1,200})\]\(#(\d+)\)")


def _linked_answer(c: Ctx, text: str) -> Markup:
    """The AI's answer with "[name](#id)" made into links to the items; everything else stays plain text."""
    from ..web import _linkify                           # web addresses in it are links too
    out, last = [], 0
    for m in _ANSWER_LINK.finditer(text):
        out.append(_linkify(text[last:m.start()]))
        if db.item(c.con, int(m.group(2))):
            out.append(Markup('<a href="/i/{}">{}</a>').format(int(m.group(2)), m.group(1)))
        else:
            out.append(escape(m.group(1)))
        last = m.end()
    out.append(_linkify(text[last:]))
    return Markup("").join(out)


def _booking(c: Ctx, item_id: int, place_id: int, delta: float) -> dict | None:
    """A proposed booking, checked against the inventory: the thing, its place, the quantity before and after."""
    it = db.item(c.con, item_id)
    if not it or it["kind"] != "thing" or not delta:
        return None
    places = db.stocks(c.con, item_id)
    s = next((p for p in places if place_id and p["parent_id"] == place_id), places[0])
    before = s["quantity"] or "0"
    q = db.parse_qty(before)
    if before.strip() and before != "0" and not q:
        return None                                     # "a few": no number to count with
    n = q[1] if q else 0.0
    after = db._fmt_number(max(0.0, n + delta)) + (q[3] if q else "")
    return {"item_id": item_id, "name": it["name"], "place_id": s["parent_id"], "primary": s["primary"],
            "path": s["path"], "delta": delta, "amount": db._fmt_number(abs(delta)), "before": before, "after": after}


@router.post("/ask/book")
def ask_book(c: Ctx = Depends(ctx), bookings: str = Form("")):
    """Carry out the bookings the AI proposed and the user confirmed."""
    done = []
    try:
        wanted = json.loads(bookings or "[]")
    except ValueError:
        wanted = []
    for w in wanted[:10]:
        try:
            item_id, place_id, delta, primary = int(w["item_id"]), int(w["place_id"]), float(w["delta"]), bool(w["primary"])
        except (KeyError, TypeError, ValueError):
            continue
        it = db.item(c.con, item_id)
        if not it or it["kind"] != "thing":
            continue
        if not primary and not c.con.execute("SELECT 1 FROM stock WHERE item_id=? AND parent_id=?", (item_id, place_id)).fetchone():
            continue
        if db.adjust_quantity(c.con, item_id, delta, None if primary else place_id):
            done.append(it["name"])
    if not done:
        return c.redirect("/ask", "Nothing was booked.")
    return c.redirect("/ask", c.t("Booked: {names}", names=", ".join(done)))


@router.post("/identify")
def identify(c: Ctx = Depends(ctx), photo: list[UploadFile] = File(default=[]), text: str = Form(""),
             pending_photo: str = Form(""), kind: str = Form(""), name: str = Form(""),
             description: str = Form(""), quantity: str = Form(""), contents: str = Form(""),
             compartments: str = Form(""), parent_id: str = Form(""), parent_text: str = Form(""),
             collection_id: str = Form(""), code: str = Form(""), tags: str = Form(""), values: str = Form(""),
             tplid: str = Form(""), tplvalues: str = Form(""), grid: str = Form("")):
    """Photos and/or what the user has typed -> prefilled "new item" form plus matching items already
    in the inventory. The AI only fills what is still empty; the user's own entries stay."""
    stored = _store_photos(photo)
    names = [n.strip() for n in pending_photo.split(",")
             if PHOTO_NAME.match(n.strip()) and (db.PHOTO_DIR / n.strip()).is_file()]
    images: list[tuple[bytes, str]] = []
    for n in names:
        data = (db.PHOTO_DIR / n).read_bytes()
        sniffed = _sniff(data)
        if sniffed:
            images.append((data, sniffed[1]))
    names += [n for n, _d, _t in stored]
    images += [(d, t) for _n, d, t in stored]
    note = (text or description).strip()
    if not images and not note:
        return c.redirect("/new", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    form = {"name": name, "description": description, "quantity": quantity, "contents": contents, "tags": tags, "values": values,
            "compartments": compartments, "visible_text": "", "collection_id": collection_id, "grid": grid,
            "tplid": int(tplid) if tplid.isdigit() else 0, "tplcurrent": dict(db.parse_props(tplvalues))}
    kind, ctype = db.split_kind(kind)
    new_kind = kind if kind in db.KINDS else "thing"
    candidates, verdict, error = [], None, ""

    def fill(key, value):
        if value and not str(form.get(key, "")).strip():
            form[key] = value

    if ai.enabled():
        try:
            language = i18n.ai_language(c.locale)
            if images:
                found = ai.recognize(images[:ai.MAX_PHOTOS], language, note, value_names=_value_names(c), templates=db.templates(c.con), tags=[t for t, _n in db.all_tags(c.con)])
                if not kind or kind == "thing":
                    new_kind = found.kind
                fill("name", found.name)
                extra = found.visible_text if found.visible_text.lower() not in found.description.lower() else ""
                fill("description", (found.description + ("\n" + extra if extra else "")).strip())
                if new_kind == "thing":
                    fill("quantity", db.at_least_one(found.quantity))
                if not contents.strip() and not compartments.strip():
                    form["contents"], form["compartments"] = outline.labels_only(found.contents), found.compartments or ""
                    if outline.count_things(outline.parse(found.contents)):
                        form["proposal"], form["proposal_count"] = found.contents, outline.count_things(outline.parse(found.contents))
                    form["grid"] = form["grid"] or _ai_grid(found)
                form["visible_text"] = found.visible_text
                fill("tags", ", ".join(found.tags))
                tpl = db.template_by_name(c.con, getattr(found, "template", "")) if new_kind == "thing" else None
                if tpl and not tplid.isdigit():
                    fields = {f["name"].casefold() for f in tpl["fields"]}
                    pairs = db.parse_props(found.values)
                    form["tplid"] = tpl["id"]
                    form["tplcurrent"] = {n: v for n, v in pairs if n.casefold() in fields}
                    fill("values", "\n".join(f"{n}: {v}" for n, v in pairs if n.casefold() not in fields))
                else:
                    fill("values", "\n".join(found.values))
                if new_kind == "thing":         # facts and pinout of the part, its name from there
                    read = [w for w in re.findall(r"[A-Za-z0-9][\w\-/.+]*\d[\w\-/.+]*", found.visible_text or "") if len(w) >= 4]
                    facts.facts_into_form(c, form, [*read[:2], form.get("name", "")], keep_name=bool(name.strip()))
                # Only things are checked against the inventory. Boxes, places and compartments are
                # often there many times over (15 identical boxes), asking would only be in the way.
                if new_kind == "thing":
                    # Text read from a label (e.g. "Chicken, 23.10.16") is the strongest hint.
                    exact = db.search(c.con, found.visible_text, None, False, limit=5) if found.visible_text else []
                    candidates = exact + [h for h in db.similar(c.con, [found.name, *found.search_terms])
                                          if h["id"] not in {e["id"] for e in exact}]
                if candidates:
                    m = ai.match(found, candidates, language)
                    verdict = {"verdict": m.verdict, "item_id": m.item_id, "reason": m.reason}
                    candidates.sort(key=lambda h: h["id"] != m.item_id)
            else:
                result = ai.structure(note[:6000], language)
                if not kind or kind == "thing":
                    new_kind = result.kind
                fill("name", result.name)
                if new_kind == "thing":
                    fill("quantity", db.at_least_one(result.quantity))
                if not contents.strip() and not compartments.strip():
                    form["contents"], form["compartments"] = outline.labels_only(result.contents), result.compartments or ""
                    if outline.count_things(outline.parse(result.contents)):
                        form["proposal"], form["proposal_count"] = result.contents, outline.count_things(outline.parse(result.contents))
                    form["grid"] = form["grid"] or _ai_grid(result)
                fill("description", result.description)
        except ai.AIError as e:
            error = c.t(str(e))
    parent = _resolve_target(c, parent_id, parent_text)
    suggested = db.item(c.con, parent) if parent else None
    suggestion = facts.suggest_collection(c, f"{form.get('name', '')} {form.get('description', '')}", db.parse_tags(form.get("tags", "")))
    if suggestion and not form.get("collection_id"):
        form["collection_id"] = suggestion["id"]
    best = next((h for h in candidates if verdict and h["id"] == verdict["item_id"]), None)
    # Only when the user has not chosen a place: "same" goes next to the match, "similar" into it.
    if best and not suggested:
        target = best["id"] if best["kind"] != "thing" else best["parent_id"]
        suggested = db.item(c.con, target) if target else None
    return c.render(
        "new.html", parent=suggested,
        parent_path=db.path_text(c.con, suggested["id"], True) if suggested else "",
        code=db.norm_code(code) if code.strip() else "", kind=new_kind, form=form,
        kind_sel=c.kind_value({"kind": new_kind, "ctype": ctype, "collection_id": c.collection["id"]}),
        kind_name=c.kind_text({"kind": new_kind, "ctype": ctype, "collection_id": c.collection["id"]}),
        pending_photo=",".join(names), candidates=candidates, verdict=verdict, error=error,
        collections=c.con.execute("SELECT * FROM collection ORDER BY name COLLATE NUMERIC").fetchall(), suggestion=suggestion,
    )

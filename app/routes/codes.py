from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response

from .. import ai, db, i18n, labels, sources
from ..web import PHOTO_NAME, Ctx, _get_item, _resolve_target, _store_photo, _value_names, ctx
from . import facts

router = APIRouter()


@router.post("/i/{item_id}/code")
def add_code(item_id: int, c: Ctx = Depends(ctx), code: str = Form("")):
    _get_item(c, item_id)
    if not code.strip():
        new = db.new_codes(c.con, 1)[0]
        db.assign_code(c.con, new, item_id)
        return c.redirect(f"/i/{item_id}")
    code = db.norm_code(code)
    taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
    if not db.code_valid(code) or (taken and taken["item_id"] not in (None, item_id)):
        return c.redirect(f"/i/{item_id}", "This code is invalid or already in use.")
    db.assign_code(c.con, code, item_id)
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/code/{code}/remove")
def remove_code(item_id: int, code: str, c: Ctx = Depends(ctx)):
    c.con.execute("UPDATE code SET item_id=NULL WHERE code=? AND item_id=?", (code, item_id))
    return c.redirect(f"/i/{item_id}")

# ---------------------------------------------------------------- codes and QR


@router.get("/scan/result")
def scan_result(c: Ctx = Depends(ctx), value: str = "", kk: int = 0):
    """What a scan read: a Kramkiste code opens its item, a barcode the thing that carries it as a value;
    anything unknown is shown with ways to go on."""
    value = value.strip()
    if not value:
        return c.redirect("/scan")
    code = db.norm_code(value)
    if db.code_valid(code) and (kk or c.con.execute("SELECT 1 FROM code WHERE code=?", (code,)).fetchone()):
        return c.redirect(f"/c/{code}")
    rows = c.con.execute("SELECT DISTINCT i.* FROM item i JOIN prop p ON p.item_id=i.id WHERE p.value=? COLLATE NOCASE "
                         "ORDER BY i.name COLLATE NUMERIC LIMIT 30", (value,)).fetchall()
    if len(rows) == 1:
        return c.redirect(f"/i/{rows[0]['id']}")
    hits = [db._hit(c.con, r) for r in rows] or db.search(c.con, value, c.user["id"], True, limit=20)
    known, problems = facts.barcode_candidates(c, value) if not rows and sources.is_barcode(value) else ([], [])
    names = {r["id"]: r["name"] for r in c.con.execute("SELECT id, name FROM collection")}
    known = [{"c": k, "col": cid, "col_name": names.get(cid, ""), "source": sources.CATALOG[k.source].name} for k, cid in known]
    return c.render("scan_result.html", value=value, hits=hits, mode="barcode", photo="", found=None, verdict=None, chr10="\n",
                    known=known, problems=problems)


@router.post("/scan/assign")
def scan_assign(c: Ctx = Depends(ctx), value: str = Form(""), target_id: str = Form(""), target_text: str = Form("")):
    """Remember a scanned barcode on an existing item, so the next scan opens it."""
    target = _resolve_target(c, target_id, target_text)
    if not target or not value.strip():
        return c.redirect("/scan/result?value=" + quote(value), "The item was not found or is ambiguous.")
    db.set_props(c.con, target, [(c.t("Barcode"), value.strip())])
    return c.redirect(f"/i/{target}")


@router.post("/scan/analyze")
def scan_analyze(c: Ctx = Depends(ctx), photo: UploadFile = File(None)):
    """Photo of anything: the AI says what it is and reads the writing on it, then the inventory is
    checked for it. The result says whether it is already there and offers to create it otherwise."""
    stored = _store_photo(photo)
    if not stored:
        return c.redirect("/scan", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    if not ai.enabled():
        return c.redirect("/scan", "AI is not set up.")
    name, data, media = stored
    language = i18n.ai_language(c.locale)
    verdict = None
    try:
        found = ai.recognize([(data, media)], language, value_names=_value_names(c), templates=db.templates(c.con), tags=[t for t, _n in db.all_tags(c.con)])
        text = found.visible_text.strip()
        hits = db.search(c.con, text, c.user["id"], True, limit=5) if text else []
        seen = {h["id"] for h in hits}
        hits += [h for h in db.similar(c.con, [found.name, *found.search_terms]) if h["id"] not in seen]
        if hits:
            m = ai.match(found, hits, language)
            verdict = {"verdict": m.verdict, "item_id": m.item_id, "reason": m.reason}
            hits.sort(key=lambda h: h["id"] != m.item_id)
    except ai.AIError as e:
        return c.redirect("/scan", c.t(str(e)))
    return c.render("scan_result.html", value=text, hits=hits[:20], mode="ai", photo=name, found=found, verdict=verdict, chr10="\n",
                    same=_same_thing(c, verdict))


def _same_thing(c: Ctx, verdict: dict | None) -> dict | None:
    """The AI says the photo shows a thing that is stored already: that thing, its photo and every place it lies
    in, so the page can ask whether the recognised one goes there too."""
    if not verdict or verdict["verdict"] != "same" or not verdict["item_id"]:
        return None
    it = db.item(c.con, verdict["item_id"])
    if not it or it["kind"] != "thing" or not db.in_scope(c.con, it):
        return None
    photo = c.con.execute("SELECT file FROM photo WHERE item_id=? ORDER BY main DESC, id LIMIT 1", (it["id"],)).fetchone()
    return {"item": it, "photo": photo["file"] if photo else "", "stocks": [s for s in db.stocks(c.con, it["id"]) if s["parent_id"]]}


@router.post("/scan/same")
def scan_same(c: Ctx = Depends(ctx), item_id: int = Form(0), place: int = Form(0)):
    """The recognised thing is one more of a stored one: it goes to that place, the quantity there grows by one."""
    it = _get_item(c, item_id)
    stock = place if place and place != (it["parent_id"] or 0) else None
    result = db.adjust_quantity(c.con, item_id, 1, stock)
    if result is None:
        return c.redirect(f"/i/{item_id}", "The quantity of this item is not a number. Change it with Edit.")
    return c.redirect(f"/i/{item_id}", c.t("{name}: {old} → {new}", name=it["name"], old=result[0] or "0", new=result[1]))


@router.post("/scan/new")
def scan_new(c: Ctx = Depends(ctx), name: str = Form(""), quantity: str = Form(""), text: str = Form(""),
             visible: str = Form(""), tags: str = Form(""), values: str = Form(""), template: str = Form(""),
             photo: str = Form("")):
    """A thing the scan recognised but did not find in the inventory becomes a draft, as with "New": the
    photo, what the AI saw, then the fact sources (name, values, datasheet, pinout). The draft's page asks
    for the place."""
    from .assistant import _create_draft
    from .items import _use_template
    new_id = _create_draft(c, "thing")
    name = " ".join(name.split())[:200] or db.item(c.con, new_id)["name"]
    db.update(c.con, new_id, "thing", name, text.strip(), db.at_least_one(quantity.strip()))
    db.add_tags(c.con, new_id, db.parse_tags(tags))
    db.set_props(c.con, new_id, db.parse_props(values))
    photo = photo.strip()
    if PHOTO_NAME.match(photo) and (db.PHOTO_DIR / photo).is_file():
        c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (new_id, photo))
    if template.strip():
        _use_template(c, new_id, template.strip(), [], False)
    message = facts.auto_facts(c, new_id, [*facts.part_numbers(visible), name])
    return c.redirect(f"/i/{new_id}", message or c.t("Saved as draft: choose its place."))


@router.get("/c/{code}")
def open_code(code: str, c: Ctx = Depends(ctx)):
    code = db.norm_code(code)
    if not db.code_valid(code):
        return c.redirect("/scan", "This is not a valid code.")
    row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
    if row and row["item_id"]:
        return c.redirect(f"/i/{row['item_id']}")
    return c.render("code_free.html", code=code, known=row is not None)


@router.post("/c/{code}/assign")
def assign_free_code(code: str, c: Ctx = Depends(ctx), target_id: str = Form(""),
                     target_text: str = Form("")):
    code = db.norm_code(code)
    target = _resolve_target(c, target_id, target_text)
    if not db.code_valid(code) or not target:
        return c.redirect(f"/c/{code}", "The item was not found or is ambiguous.")
    db.assign_code(c.con, code, target)
    return c.redirect(f"/i/{target}")


@router.get("/labels/preview.svg")
def label_preview(layout: str = "notes", mark: str = "k", c: Ctx = Depends(ctx)):
    return Response(labels.preview_svg(layout, mark == "k"), media_type="image/svg+xml")


@router.get("/qr/{code}.svg")
def qr_image(code: str, c: Ctx = Depends(ctx)):
    code = db.norm_code(code)
    if not db.code_valid(code):
        return Response(status_code=404)
    return Response(labels.qr_svg(labels.code_uri(db.instance_id(c.con), code)), media_type="image/svg+xml")


@router.get("/scan")
def scan_page(c: Ctx = Depends(ctx)):
    return c.render("scan.html", instance_id=db.instance_id(c.con))

# ----------------------------------------------------------------------- labels


@router.get("/labels")
def labels_page(c: Ctx = Depends(ctx), item: int = 0, children: int = 0, edit: int = 0):
    selected = []
    if item and db.item(c.con, item):
        selected = db.children(c.con, item) if children else [db.item(c.con, item)]
    return c.render(
        "labels.html", selected=selected,
        formats=c.con.execute("SELECT * FROM label_format ORDER BY id").fetchall(),
        edit=c.con.execute("SELECT * FROM label_format WHERE id=?", (edit,)).fetchone(),
        free=c.con.execute("SELECT COUNT(*) FROM code WHERE item_id IS NULL").fetchone()[0],
        instance_id=db.instance_id(c.con),
    )


@router.post("/labels/pdf")
def labels_pdf(c: Ctx = Depends(ctx), format_id: int = Form(), count: str = Form(""), pages: str = Form("1"),
               skip: int = Form(0), items: str = Form(""), source: str = Form("new"),
               with_name: str = Form(""), layout: str = Form("notes"), mark: str = Form("k")):
    fmt = c.con.execute("SELECT * FROM label_format WHERE id=?", (format_id,)).fetchone()
    if not fmt:
        return c.redirect("/labels", "Unknown label format.")
    pairs: list[tuple[str, str]] = []
    ids = [int(i) for i in items.split(",") if i.isdigit()]
    if ids:
        for i in ids:
            it = db.item(c.con, i)
            if it:
                pairs.append((db.ensure_code(c.con, i), it["name"] if with_name else ""))
    else:
        # No exact number given: fill whole pages, taking the used positions on the first sheet into account.
        size = labels.per_page(fmt, layout)
        if count.strip().isdigit() and int(count) > 0:
            wanted = int(count)
        else:
            n_pages = int(pages) if pages.strip().isdigit() and int(pages) > 0 else 1
            wanted = max(1, n_pages * size - max(0, skip) % size)
        wanted = min(wanted, 5000)
        if source == "free":
            # Unused codes first (they were generated before but never attached), new ones fill up.
            pairs = [(r["code"], "") for r in c.con.execute(
                "SELECT code FROM code WHERE item_id IS NULL ORDER BY created, code LIMIT ?", (wanted,))]
        pairs += [(code, "") for code in db.new_codes(c.con, wanted - len(pairs))]
    if not pairs:
        return c.redirect("/labels", "There is nothing to print.")
    pdf = labels.sheet_pdf(fmt, pairs, db.instance_id(c.con), skip, layout, mark == "k")
    c.con.commit()
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="labels.pdf"'})


@router.post("/labels/unused/delete")
def delete_unused_codes(c: Ctx = Depends(ctx)):
    n = c.con.execute("DELETE FROM code WHERE item_id IS NULL").rowcount
    return c.redirect("/labels", c.t("{n} unused codes deleted.", n=n))


@router.post("/labels/format")
def save_format(c: Ctx = Depends(ctx), format_id: str = Form(""), name: str = Form(),
                page_w: float = Form(), page_h: float = Form(), margin_left: float = Form(),
                margin_top: float = Form(), cols: int = Form(), rows: int = Form(),
                width: float = Form(), height: float = Form(), gap_x: float = Form(0),
                gap_y: float = Form(0), cut_lines: str = Form("")):
    values = (name.strip() or "?", page_w, page_h, margin_left, margin_top, max(1, cols),
              max(1, rows), width, height, gap_x, gap_y, 1 if cut_lines else 0)
    if min(page_w, page_h, width, height) <= 0:
        return c.redirect("/labels", "Sizes must be greater than zero.")
    if format_id.isdigit():
        c.con.execute(
            "UPDATE label_format SET name=?,page_w=?,page_h=?,margin_left=?,margin_top=?,cols=?,"
            "rows=?,width=?,height=?,gap_x=?,gap_y=?,cut_lines=? WHERE id=?", (*values, int(format_id)))
    else:
        c.con.execute(
            "INSERT INTO label_format(name,page_w,page_h,margin_left,margin_top,cols,rows,width,"
            "height,gap_x,gap_y,cut_lines) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", values)
    return c.redirect("/labels")


@router.post("/labels/format/{format_id}/delete")
def delete_format(format_id: int, c: Ctx = Depends(ctx)):
    c.con.execute("DELETE FROM label_format WHERE id=?", (format_id,))
    return c.redirect("/labels")

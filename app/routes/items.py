from __future__ import annotations

import json
import re
import time
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse, Response

from .. import ai, boxphoto, db, i18n, outline, sources
from .. import pinout as pin_text
from ..web import (
    KIND_LABEL,
    PHOTO_NAME,
    Ctx,
    _ai_grid,
    _attach_pending,
    _get_item,
    _new_start,
    _resolve_target,
    _sniff,
    _store_photos,
    _value_names,
    ctx,
    file_thumb,
)
from . import facts

router = APIRouter()


@router.get("/i/{item_id}")
def item_page(item_id: int, c: Ctx = Depends(ctx)):
    it = _get_item(c, item_id)
    if it["kind"] != "place" and it["collection_id"] and it["collection_id"] != c.collection["id"]:
        # a box or thing of another collection (a scanned label, a hit of the extended search): work there
        c.use_collection(it["collection_id"])
        return c.redirect(f"/i/{item_id}", c.t("Now working in {name}.", name=c.collection["name"]))
    stocks = db.stocks(c.con, item_id) if it["kind"] == "thing" else []
    col_name, col_fields = db.collection_fields(c.con, item_id) if it["kind"] == "thing" else ("", [])
    col_groups = db.collection_rows(c.con, item_id) if it["kind"] == "thing" else []
    in_groups = {f["name"].casefold() for g in col_groups for f in g["fields"]}
    col_fields = [f for f in col_fields if f["name"].casefold() not in in_groups]     # a value of a source wins
    boxlike = it["kind"] in ("container", "compartment")       # in a box lies what lies in it, of any collection
    kids = db.children(c.con, item_id, all_things=boxlike)
    grandkids = {k["id"]: db.children(c.con, k["id"], all_things=boxlike) for k in kids if k["kind"] != "thing"}
    col_names = {r["id"]: r["name"] for r in c.con.execute("SELECT id, name FROM collection")}
    for k in [*kids, *(g for gs in grandkids.values() for g in gs)]:
        if k["kind"] == "thing" and k["collection_id"] and k["collection_id"] != c.collection["id"]:
            k["other_collection"] = col_names.get(k["collection_id"], "")
    sortable, sort_boxes = _sort_boxes(c, stocks)
    return c.render(
        "item.html", sortable=sortable, sort_boxes=sort_boxes, item=it, path=db.path(c.con, item_id)[:-1], on_list=db.shop_open(c.con) if it["kind"] == "thing" else {}, children=kids, grandkids=grandkids, col_name=col_name, col_fields=col_fields, files=[dict(f, thumb=file_thumb(f["stored"], f["type"]) is not None) for f in db.attachments_of(c.con, item_id)], col_groups=col_groups, tables_filled=any(f["value"] for g in col_groups for r in g["rows"] for f in r),
        compartment_count=sum(1 for k in kids if k["kind"] == "compartment"),
        layout=db.grid_layout(it, [k for k in kids if k["kind"] == "compartment"]) if it["kind"] != "place" else None,
        shelf=db.shelf_layout(it, [k for k in kids if k["kind"] != "thing" and not k.get("extra")]),
        proposal=_proposal(it), known=_known(c, it) if it["draft"] else None, names=_names(it), place_hints=db.place_hints(c.con, item_id), ident=db.ident(c.con, item_id) if it["kind"] == "thing" else "",
        copyprops={t["id"]: {p["name"]: p["value"] for p in db.props_of(c.con, t["id"])}
                   for t in [*kids, *(g for gs in grandkids.values() for g in gs)] if t["kind"] == "thing" and t["vtemplate_id"]},
        pieces={kid: db.piece_count([g["quantity"] for g in gs]) for kid, gs in grandkids.items()},
        photos=c.con.execute("SELECT * FROM photo WHERE item_id=? ORDER BY main DESC, id", (item_id,)).fetchall(),
        marks=db.marks_for(c.con, item_id),
        codes=db.codes_of(c.con, item_id), tags=db.tags_of(c.con, item_id), auto_tags=db.auto_tags_of(c.con, item_id), props=db.props_of(c.con, item_id), propdict={p['name']: p['value'] for p in db.props_of(c.con, item_id)}, known_props=db.all_prop_names(c.con), known_tags=[t for t, _n in db.all_tags(c.con)],
        stocks=stocks, total=db.total_quantity([s["quantity"] for s in stocks]) if len(stocks) > 1 else it["quantity"],
        favorite=c.con.execute("SELECT 1 FROM favorite WHERE user_id=? AND item_id=?",
                               (c.user["id"], item_id)).fetchone() is not None,
        collections=c.con.execute("SELECT * FROM collection ORDER BY name COLLATE NUMERIC").fetchall(),
        fact_sources=[sources.CATALOG[e["source"]].name for e in db.collection_sources(c.con, it["collection_id"] or c.collection["id"])
                      if e["source"] in sources.CATALOG],
        descendants=len(db.descendant_ids(c.con, item_id)), links=db.links_of(c.con, item_id),
        history=c.con.execute("SELECT datetime(ts,'localtime') AS at, user, action, detail FROM log WHERE item_id=? "
                              "ORDER BY id DESC LIMIT 15", (item_id,)).fetchall(),
    )


def _new_form(c: Ctx, kind: str, parent, code: str, form: dict, pending_photo: str = "", error: str = "",
              parent_text: str = "", status: int = 200, suggestion: dict | None = None) -> Response:
    """kind: as the forms send it, "container:Set" for a container of a type of the collection."""
    kind, ctype = db.split_kind(kind)
    kind = kind if kind in db.KINDS else "thing"
    new = {"kind": kind, "ctype": ctype, "collection_id": c.collection["id"]}
    response = c.render(
        "new.html", parent=parent, parent_path=db.path_text(c.con, parent["id"], True) if parent else parent_text,
        code=code, kind=kind, kind_sel=c.kind_value(new), kind_name=c.kind_text(new), collections=c.con.execute("SELECT * FROM collection ORDER BY name COLLATE NUMERIC").fetchall(),
        form=form, pending_photo=pending_photo, candidates=[], verdict=None, error=error, suggestion=suggestion)
    response.status_code = status
    return response


@router.get("/new")
def new_page(c: Ctx = Depends(ctx), parent: int = 0, code: str = "", kind: str = "", nocode: str = "",
             barcode: str = "", text: str = "", photo: str = "", name: str = "", quantity: str = "",
             tags: str = "", values: str = "", contents: str = "", compartments: str = "", tpl: int = 0,
             col: int = 0, fsrc: str = ""):
    code = db.norm_code(code) if code else ""
    if not (kind or code or nocode or parent or name or barcode or text or photo):
        return _new_start(c)                      # "New" asks how to start: photo, text or by hand
    parent_item = db.item(c.con, parent) if parent else None
    if not parent_item:
        last = c.request.cookies.get("lastplace", "")      # the place used last, inventorying goes faster
        parent_item = db.item(c.con, int(last)) if last.isdigit() else None
        if parent_item and parent_item["kind"] == "thing":
            parent_item = None
    suggestion = None
    if fsrc and barcode.strip() and col:
        # a scanned barcode a source knows: the form is filled from it, the collection with that source suggested
        entry = next((e for e in db.collection_sources(c.con, col) if e["source"] == fsrc), None)
        try:
            found = sources.lookup(fsrc, barcode.strip(), entry["settings"], c.t, facts.lang_of(c)) if entry else []
        except sources.SourceError:
            found = []
        if found:
            hit = found[0]
            name, text = name or hit.title, text or hit.description
            values = "\n".join(x for x in (values.strip(), *(f"{n}: {v}" for n, v in facts.shown_facts(c, hit) if n != c.t("Barcode"))) if x)
            tags = tags or ", ".join(hit.tags)
            photo = photo or facts.store_photo_from(hit.image_url)
            row = c.con.execute("SELECT id, name FROM collection WHERE id=?", (col,)).fetchone()
            if row:
                suggestion = {"id": row["id"], "name": row["name"],
                              "reason": c.t("found at {source}, a source of this collection", source=sources.CATALOG[fsrc].name)}
    if not suggestion and (name or text or tags):
        suggestion = facts.suggest_collection(c, f"{name} {text}", db.parse_tags(tags))
    form = {k: v for k, v in (
        ("values", "\n".join(x for x in (values.strip(), f"{c.t('Barcode')}: {barcode.strip()}" if barcode.strip() else "") if x)),
        ("description", text.strip()), ("name", name.strip()), ("quantity", quantity.strip()), ("tags", tags.strip()),
        ("contents", contents.strip()), ("compartments", compartments.strip()), ("tplid", tpl), ("tplapply", bool(tpl))) if v}
    if suggestion:
        form["collection_id"] = suggestion["id"]
    return _new_form(c, kind or ("container" if code else "thing"), parent_item, code, form,
                     photo if PHOTO_NAME.match(photo) and (db.PHOTO_DIR / photo).is_file() else "", suggestion=suggestion)


@router.post("/new")
def new_item(c: Ctx = Depends(ctx), kind: str = Form("thing"), name: str = Form(""),
             description: str = Form(""), quantity: str = Form(""), contents: str = Form(""),
             compartments: str = Form(""), parent_id: str = Form(""), parent_text: str = Form(""),
             collection_id: str = Form(""), code: str = Form(""), pending_photo: str = Form(""),
             again: str = Form(""), draft: str = Form(""), rows_mode: str = Form(""), objects: str = Form(""), grid: str = Form(""), parent_code: str = Form(""), tags: str = Form(""), values: str = Form(""), tplvalues: str = Form(""), tplname: str = Form(""), tplid: str = Form(""), photo: list[UploadFile] = File(default=[]),
             collection_choice: str = Form(""), pinout: str = Form("")):
    kind_sent = kind
    kind, ctype = db.split_kind(kind)
    kind = kind if kind in db.KINDS else "thing"
    parent = _resolve_target(c, parent_id, parent_text)
    # A scanned label as the place: a code in use is that item; a free one becomes a new container with this
    # code, so sorting things into fresh, labelled boxes needs no detour. A typed code counts only if the label
    # was printed (the code is known), so a typing mistake never creates a container.
    new_place_code = ""
    scanned = db.norm_code(parent_code) if parent_code.strip() else ""
    typed_code = db.norm_code(parent_text) if parent_text.strip() and not parent else ""
    for candidate, known_only in ((scanned, False), (typed_code, True)):
        if not candidate or not db.code_valid(candidate) or new_place_code:
            continue
        row = c.con.execute("SELECT item_id FROM code WHERE code=?", (candidate,)).fetchone()
        if row and row["item_id"]:
            parent = parent or row["item_id"]
        elif row or not known_only:
            new_place_code = candidate
    if parent:
        new_place_code = ""
    typed = {"name": name, "description": description, "quantity": quantity, "contents": contents, "compartments": compartments, "grid": grid,
             "tags": tags, "collection_id": collection_id, "objects": objects, "tplid": int(tplid) if tplid.isdigit() else 0,
             "values": values, "tplcurrent": dict(db.parse_props(tplvalues)), "pinout": pinout}

    def fail(message: str) -> Response:
        """Show the form again with everything that was typed; photos already uploaded are kept."""
        names = [n for n in pending_photo.split(",") if n.strip()] + [n for n, _d, _t in _store_photos(photo)]
        return _new_form(c, kind_sent, db.item(c.con, parent) if parent else None, code, typed, ",".join(names),
                         c.t(message), parent_text, 422)

    if parent_text.strip() and not parent and not new_place_code:
        return fail("The storage location was not found or is ambiguous.")
    if new_place_code and code.strip() and db.norm_code(code) == new_place_code:
        return fail("This code is invalid or already in use.")
    auto_named = not name.strip()
    if not name.strip() and tplvalues.strip() and not description.strip():
        # Template chosen, no name: "Potentiometer B 10k 16mm" from the template and its values.
        name = " ".join([tplname.strip(), *[v for _n, v in db.parse_props(tplvalues)]]).strip()
    if not name.strip():
        # The name is optional: the first line of the description becomes the name (a long first
        # line is shortened and the description stays complete).
        first, _sep, rest = description.strip().partition("\n")
        first = first.strip()
        if len(first) > 60:
            name = first[:57].rstrip() + "…"
        else:
            name, description = first, rest
    if not name.strip() and (kind != "thing" or code.strip()):
        # Boxes, places and compartments can be nameless: the label code (or the kind) names them.
        name = (db.norm_code(code) if code.strip() else c.kind_text({"kind": kind, "ctype": ctype, "collection_id": c.collection["id"]}))
    if not name.strip() and draft:
        name = f"{c.t('Draft')} {time.strftime('%d.%m. %H:%M')}"
    if not name.strip():
        return fail("A name or description is required.")
    code = db.norm_code(code) if code.strip() else ""
    if code:
        taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
        if not db.code_valid(code) or (taken and taken["item_id"]):
            return fail("This code is invalid or already in use.")
    if new_place_code:
        parent = db.create(c.con, "container", f"{c.box_word()} {new_place_code}", None)
        db.assign_code(c.con, new_place_code, parent)
    new_id = db.create(c.con, kind, name, parent, description, quantity,
                       int(collection_id) if collection_id.isdigit() else None, follow_box=collection_choice != "keep", ctype=ctype)
    if compartments.isdigit():
        db.create_tree(c.con, outline.empty_compartments(int(compartments), c.t("Compartment")), new_id)
    if kind != "thing":
        db.set_grid(c.con, new_id, grid)
    db.create_tree(c.con, outline.parse_rows(contents) if rows_mode else outline.parse(contents), new_id, bool(rows_mode))
    if objects.strip():
        db.create_tree(c.con, outline.parse_things(objects), new_id, True)
    if code:
        db.assign_code(c.con, code, new_id)
    if draft:
        c.con.execute("UPDATE item SET draft=1 WHERE id=?", (new_id,))
    db.add_tags(c.con, new_id, db.parse_tags(tags))
    db.set_props(c.con, new_id, db.parse_props(values) + db.parse_props(tplvalues))
    if kind == "thing" and pinout.strip() and pin_text.parse(pinout):
        c.con.execute("UPDATE item SET pinout=? WHERE id=?", (pinout.strip()[:pin_text.MAX_TEXT], new_id))
    if tplid.isdigit() and c.con.execute("SELECT 1 FROM vtemplate WHERE id=?", (int(tplid),)).fetchone():
        db.link_template(c.con, new_id, int(tplid), auto_named)
        db.apply_pattern(c.con, new_id)
        db.learn_options(c.con, int(tplid), db.parse_props(tplvalues))
    for stored in _store_photos(photo):
        c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (new_id, stored[0]))
    if pending_photo:
        _attach_pending(c.con, new_id, pending_photo)
    if again:
        # Save and go on: same place, same kind, ready for the next one.
        target = f"/new?kind={quote(kind_sent if kind == 'container' else kind)}" + (f"&parent={parent}" if parent else "")
        response = c.redirect(target, c.t("Saved: {name}", name=name))
    else:
        response = c.redirect(f"/i/{new_id}")
    if parent:
        response.set_cookie("lastplace", str(parent), max_age=30 * 86400, samesite="lax")
    return response


@router.post("/i/{item_id}/adjust")
def adjust_item(item_id: int, c: Ctx = Depends(ctx), amount: str = Form("1"), direction: str = Form("+"), place: str = Form(""),
                back: str = Form("")):
    it = _get_item(c, item_id)
    quick = c.request.headers.get("x-fetch") == "1"
    try:
        value = abs(float(amount.strip().replace(",", ".")))
    except ValueError:
        value = 0.0
    if value <= 0:
        return c.redirect(f"/i/{item_id}", "Enter a number greater than zero.")
    sp = int(place) if place.isdigit() and int(place) != (it["parent_id"] or 0) else None
    result = db.adjust_quantity(c.con, item_id, value if direction == "+" else -value, sp)
    target = f"/i/{back}" if back.isdigit() else f"/i/{item_id}"
    if result is None:
        if quick:
            return JSONResponse({"error": c.t("The quantity of this item is not a number. Change it with Edit.")})
        return c.redirect(target, "The quantity of this item is not a number. Change it with Edit.")
    old, new = result
    if quick:
        c.con.commit()
        return JSONResponse({"quantity": new})
    return c.redirect(target, c.t("{name}: {old} → {new}", name=it["name"], old=old or "0", new=new))


@router.get("/i/{item_id}/edit")
def edit_page(item_id: int, c: Ctx = Depends(ctx)):
    it = _get_item(c, item_id)
    return c.render("edit.html", item=it, parent_path=db.path_text(c.con, it["parent_id"], True) if it["parent_id"] else "")


@router.post("/i/{item_id}/edit")
def edit_item(item_id: int, c: Ctx = Depends(ctx), kind: str = Form("thing"), name: str = Form(""),
              description: str = Form(""), quantity: str = Form(""), finish: str = Form(""),
              parent_id: str = Form(""), parent_text: str = Form(""), has_place: str = Form(""),
              warning: str = Form(""), has_warning: str = Form(""), collection_choice: str = Form("")):
    old = _get_item(c, item_id)
    kind, ctype = db.split_kind(kind)
    if has_place:                                   # the place is part of the form: saving also moves
        target = _resolve_target(c, parent_id, parent_text) if parent_text.strip() else None
        if parent_text.strip() and not target:
            return c.redirect(f"/i/{item_id}/edit", "The storage location was not found or is ambiguous.")
        if target != old["parent_id"]:
            error = db.move(c.con, item_id, target, follow_box=collection_choice != "keep")
            if error:
                return c.redirect(f"/i/{item_id}/edit", error)
    db.update(c.con, item_id, kind, name, description, quantity, ctype)
    if has_warning:
        db.set_warning(c.con, item_id, warning)
    if name.strip() != old["name"]:
        c.con.execute("UPDATE item SET autoname=0 WHERE id=?", (item_id,))
    if finish:
        c.con.execute("UPDATE item SET draft=0 WHERE id=?", (item_id,))
    return c.redirect(f"/i/{item_id}", "Draft finished." if finish and old["draft"] else "")


@router.post("/i/{item_id}/add")
def add_contents(item_id: int, c: Ctx = Depends(ctx), contents: str = Form(""),
                 compartments: str = Form(""), rows_mode: str = Form(""), objects: str = Form("")):
    _get_item(c, item_id)
    if compartments.isdigit():
        existing = c.con.execute(
            "SELECT COUNT(*) FROM item WHERE parent_id=? AND kind='compartment'", (item_id,)).fetchone()[0]
        nodes = outline.empty_compartments(existing + int(compartments), c.t("Compartment"))[existing:]
        db.create_tree(c.con, nodes, item_id)
    db.create_tree(c.con, outline.parse_rows(contents) if rows_mode else outline.parse(contents), item_id, bool(rows_mode))
    if objects.strip():
        db.create_tree(c.con, outline.parse_things(objects), item_id, True)
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/recognize")
def recognize_item(item_id: int, c: Ctx = Depends(ctx), photo: list[UploadFile] = File(default=[]),
                   text: str = Form(""), finish: str = Form(""), code: str = Form("")):
    """Photos of an item or of what is in a box: the AI names it (if it still has a generic name or is a
    draft), fills what is empty, adds contents and keeps the photos. With finish=1 all photos of the
    item are looked at together with the hint text and a draft opens in the edit form."""
    it = _get_item(c, item_id)
    stored = _store_photos(photo)
    for n, _d, _t in stored:
        c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (item_id, n))
    code = db.norm_code(code) if code.strip() else ""
    if code and db.code_valid(code) and not db.codes_of(c.con, item_id):
        taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
        if not (taken and taken["item_id"]):
            db.assign_code(c.con, code, item_id)
    images: list[tuple[bytes, str]] = []
    if finish:
        for r in c.con.execute("SELECT file FROM photo WHERE item_id=? ORDER BY id", (item_id,)):
            f = db.PHOTO_DIR / r["file"]
            sniffed = _sniff(f.read_bytes()) if f.is_file() else None
            if sniffed:
                images.append((f.read_bytes(), sniffed[1]))
    else:
        images = [(d, t) for _n, d, t in stored]
    if finish and it["draft"] and not text.strip():
        text = it["description"]                          # words typed at the start are the hint
    news = text.strip() if finish and not it["draft"] else ""
    if news and news.lower() not in it["description"].lower():   # the user's words stay, also if the AI fails
        db.update(c.con, item_id, it["kind"], it["name"], (it["description"].rstrip() + "\n\n" + news).strip(), it["quantity"])
        c.con.commit()
        it = db.item(c.con, item_id)
    if news:                                              # new words about a thing that exists: what it is so far, then them
        known = "; ".join(f"{p['name']}: {p['value']}" for p in db.props_of(c.con, item_id))
        text = (f"The item is '{it['name']}'." + (f" Description: {it['description'][:1500]}" if it["description"] else "")
                + (f" Known values: {known}." if known else "") + f"\nNew information from the user: {news}\nUse it to complete the entry; values may also come from "
                "what is reliably known about a named part or model (its datasheet), not only from the photos.")
    if not stored and not images and not text.strip():
        return c.redirect(f"/i/{item_id}", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    after = f"/i/{item_id}"          # the item page has everything: place, values, tags, photos and "Finish draft"
    if not ai.enabled():
        if text.strip() and not it["description"] and not news:
            db.update(c.con, item_id, it["kind"], it["name"], text, it["quantity"])
        return c.redirect(after, "Photo added." if stored else "Note saved.")
    language = i18n.ai_language(c.locale)
    box_groups = None
    try:
        if images or news:
            hint = text.strip() or (f"This is the photo of the contents of the item '{it['name']}'."
                                    if not it["draft"] else "")
            hint = (hint + " " + boxphoto.hint(c.con, it)).strip()
            comps = boxphoto.compartments(c.con, item_id) if it["kind"] != "thing" and not news else []
            size = db.grid_of(it, len(comps)) if comps else None
            if images and size:
                # a box with a grid: its compartments row by row with their width in cells, the stored names
                # given, so what is seen is compared with what is stored
                known = sorted({x["name"] for x in boxphoto.stored_in(c.con, item_id, comps, boxphoto.Layout(it, comps, size))})
                view = ai.box_rows(images[:ai.MAX_PHOTOS], language, size[0], size[1], known, text)
                contents, box_groups = boxphoto.from_rows(view, *size)
                found = ai.Recognition(kind=it["kind"], name=it["name"], description="", quantity="", visible_text="",
                                       search_terms=[], tags=[], values=[], contents=contents, compartments=len(comps),
                                       columns=size[0], rows=size[1])
            else:
                found = ai.recognize(images[:ai.MAX_PHOTOS], language, hint, value_names=_value_names(c), templates=db.templates(c.con), tags=[t for t, _n in db.all_tags(c.con)])
        else:
            found = ai.structure(text[:6000], language)
    except ai.AIError as e:
        return c.redirect(after, c.t(str(e)))
    draft_name = c.t("Draft").lower() + " "
    generic = {"", "?", *(db.norm_code(x).lower() for x in db.codes_of(c.con, item_id)),
               *(v.lower() for v in KIND_LABEL.values()), *(c.t(v).lower() for v in KIND_LABEL.values())}
    is_generic = it["name"].strip().lower() in generic or (it["draft"] and it["name"].lower().startswith(draft_name))
    # the AI decides the kind of a draft, unless the kind was chosen when it was started
    kind = found.kind if (it["kind"] == "thing" and it["draft"] and not it["kindset"]) else it["kind"]
    name = found.name if is_generic and found.name.strip() else it["name"]
    description = it["description"] or (found.description + (
        "\n" + found.visible_text if getattr(found, "visible_text", "") and found.visible_text.lower() not in found.description.lower() else "")).strip()
    quantity = it["quantity"] or (found.quantity if kind == "thing" else "")
    if kind == "thing":
        quantity = db.at_least_one(quantity)             # nobody inventories zero things
    parts = []
    if name != it["name"]:
        parts.append(c.t("Named: {name}", name=name))
    db.update(c.con, item_id, kind, name, description, quantity)
    if getattr(found, "tags", None):
        db.add_tags(c.con, item_id, db.parse_tags(", ".join(found.tags)))
    if getattr(found, "values", None):
        existing = {p["name"] for p in db.props_of(c.con, item_id)}
        db.set_props(c.con, item_id, [(n, v) for n, v in db.parse_props(found.values) if n not in existing])
    if kind == "thing" and getattr(found, "template", "") and not it["vtemplate_id"]:
        if _use_template(c, item_id, found.template, [], is_generic):
            parts.append(c.t("Template: {name}", name=found.template))
    if kind == "thing" and (it["draft"] or is_generic):
        # a new thing: the fact sources and the built-in pinouts are asked right away, by the name of the AI
        # and the part number it read; a result that fits gives the name, values, datasheet and pinout
        message = facts.auto_facts(c, item_id, [*facts.part_numbers(getattr(found, "visible_text", "")), name])
        if message:
            parts.append(message)
    if kind == "thing" and it["draft"] and isinstance(found, ai.Recognition):
        known = _known_already(c, item_id, found, language)
        if known:
            db.add_hints(c.con, item_id, known=known)
            parts.append(c.t("You have this already: {name}", name=known["name"]) if known["verdict"] == "same"
                         else c.t("Something similar is there already: {name}", name=known["name"]))
    if kind != "thing":
        # Structure only: compartments and their labels. Things the AI believes to see are kept as a proposal
        # and are made with a button on the item page, so a wrong guess does not litter the inventory.
        comps = boxphoto.compartments(c.con, item_id)
        nodes = outline.parse(outline.labels_only(found.contents))
        if not comps:                                  # things lying in the box loose do not stop its compartments
            if found.compartments > 0:
                nodes = outline.numbered_compartments(nodes, found.compartments, c.t("Compartment"))
                if _ai_grid(found) and not it["grid"]:
                    db.set_grid(c.con, item_id, _ai_grid(found))
            if nodes:
                db.create_tree(c.con, nodes, item_id)
                parts.append(c.t("Compartments added."))
        elif not it["grid"] and _ai_grid(found) and found.columns * found.rows == len(comps):
            db.set_grid(c.con, item_id, _ai_grid(found))      # the compartments are there: the photo gives their grid
            parts.append(c.t("Grid taken over: {grid}", grid=_ai_grid(found)))
        seen = outline.count_things(outline.parse(boxphoto.split_spans(found.contents)[0]))
        if comps:
            # a box with compartments: what the photo shows is compared with what is stored, the differences
            # (layout, moved, new, a label changed, not seen) are proposed to tick
            stored = c.con.execute("SELECT COUNT(*) FROM item WHERE parent_id IN (SELECT id FROM item WHERE parent_id=?) "
                                   "OR parent_id=? AND kind='thing'", (item_id, item_id)).fetchone()[0]
            plan = boxphoto.plan(c.con, db.item(c.con, item_id), found, language, c.t, box_groups)
            if plan:
                db.add_hints(c.con, item_id, contents=found.contents, things=seen, plan=plan["changes"], same=plan["same"],
                             unseen=plan["unseen"], numbering=plan["numbering"], layout=plan["layout"], parts=[{"name": p.name, "template": p.template, "values": list(p.values)}
                                                           for p in getattr(found, "parts", None) or []])
                parts.append(c.t("Compared with the {n} things stored here: {k} changes proposed below.", n=stored, k=len(plan["changes"]))
                             if plan["changes"] else c.t("Compared with the {n} things stored here: everything is in its place.", n=stored))
                seen = 0
        if seen:
            c.con.execute("UPDATE item SET proposal=? WHERE id=?", (json.dumps({
                "contents": found.contents, "things": seen,
                "parts": [{"name": p.name, "template": p.template, "values": list(p.values)} for p in getattr(found, "parts", None) or []],
            }, ensure_ascii=False), item_id))
            parts.append(c.t("{n} things recognised: check them below and add them with the button.", n=seen))
    return c.redirect(after, " ".join(parts) or c.t("Photo added." if stored else "Saved."))


@router.post("/i/{item_id}/count")
def set_count(item_id: int, c: Ctx = Depends(ctx), value: str = Form(""), place: str = Form("")):
    """The stepper shows the total in the middle; +/- and typing set the new total for one place."""
    it = _get_item(c, item_id)
    if re.match(r"^\s*-\s*\d", value):                 # never below zero
        value = "0"
    typed = db.parse_qty(value)
    if not typed or typed[3].strip():
        return c.redirect(f"/i/{item_id}", "Enter a number greater than zero.")
    sp = int(place) if place.isdigit() and int(place) != (it["parent_id"] or 0) else None
    q = (c.con.execute("SELECT quantity FROM stock WHERE item_id=? AND parent_id=?", (item_id, sp)).fetchone()["quantity"]
         if sp else it["quantity"]) or ""
    if db.qty_number(q) == db.qty_number(value) or (not q.strip() and value.strip() in ("0", "")):
        return c.redirect(f"/i/{item_id}")
    current = db.parse_qty(q)
    if current is None and q.strip():
        result = None
    else:                                           # the typed number (or range, "ca. 10") with the unit kept
        rest = current[3] if current else ""
        result = db.write_quantity(c.con, item_id, q.strip(), db.qty_number(value) + rest, sp)
    if result is None:
        return c.redirect(f"/i/{item_id}", "The quantity of this item is not a number. Change it with Edit.")
    return c.redirect(f"/i/{item_id}", c.t("{name}: {old} → {new}", name=it["name"], old=result[0] or "0", new=result[1]))


@router.post("/i/{item_id}/stock/move")
def stock_move(item_id: int, c: Ctx = Depends(ctx), parent_id: int = Form(0), target_id: str = Form(""),
               target_text: str = Form(""), to_top: str = Form(""), collection_choice: str = Form(""), back: str = Form("")):
    """Change one of the places a thing lies in (the quantity there goes with it). With back (a box the
    thing was moved within) the box page shows again."""
    it = _get_item(c, item_id)
    page = f"/i/{int(back)}#contents" if back.isdigit() and db.item(c.con, int(back)) else f"/i/{item_id}"
    target = None if to_top else _resolve_target(c, target_id, target_text)
    if not to_top and not target:
        return c.redirect(page, "The storage location was not found or is ambiguous.")
    if target and (target == it["parent_id"] or c.con.execute(
            "SELECT 1 FROM stock WHERE item_id=? AND parent_id=?", (item_id, target)).fetchone()):
        return c.redirect(page, "The thing is already in this place.")
    done = c.t("{name} → {place}", name=it["name"], place=db.item(c.con, target)["name"]) if target and back else "Moved."
    if parent_id == (it["parent_id"] or 0):
        error = db.move(c.con, item_id, target, follow_box=collection_choice != "keep")
        return c.redirect(page, error or done)
    if not target:
        return c.redirect(page, "A thing needs at least one place. Use Move to change it.")
    c.con.execute("UPDATE stock SET parent_id=? WHERE item_id=? AND parent_id=?", (target, item_id, parent_id))
    db.log(c.con, item_id, "moved", db.path_text(c.con, target, True))
    if collection_choice == "move":
        db.follow_collection(c.con, item_id, target)
    return c.redirect(page, done)


@router.post("/i/{item_id}/stock/add")
def stock_add(item_id: int, c: Ctx = Depends(ctx), target_id: str = Form(""), target_text: str = Form(""),
              quantity: str = Form(""), collection_choice: str = Form("")):
    """The same thing also lies in another place (with its own quantity)."""
    _get_item(c, item_id)
    target = _resolve_target(c, target_id, target_text)
    if not target:
        return c.redirect(f"/i/{item_id}", "The storage location was not found or is ambiguous.")
    error = db.add_stock(c.con, item_id, target, quantity)
    if not error and collection_choice == "move":
        db.follow_collection(c.con, item_id, target)
    return c.redirect(f"/i/{item_id}", error or "Place added.")


@router.post("/i/{item_id}/stock/transfer")
def stock_transfer(item_id: int, c: Ctx = Depends(ctx), from_id: int = Form(0), target_id: str = Form(""),
                   target_text: str = Form(""), quantity: str = Form(""), collection_choice: str = Form("")):
    """Move an amount (or all) from one place of the thing to another one."""
    it = _get_item(c, item_id)
    target = _resolve_target(c, target_id, target_text)
    if not target:
        return c.redirect(f"/i/{item_id}", "The storage location was not found or is ambiguous.")
    error = db.transfer_stock(c.con, item_id, from_id or it["parent_id"], target, quantity)
    if not error and collection_choice == "move":
        db.follow_collection(c.con, item_id, target)
    return c.redirect(f"/i/{item_id}", error or "Moved.")


@router.post("/i/{item_id}/stock/{parent_id}/set")
def stock_set(item_id: int, parent_id: int, c: Ctx = Depends(ctx), quantity: str = Form("")):
    it = _get_item(c, item_id)
    if parent_id == it["parent_id"]:
        db.update(c.con, item_id, it["kind"], it["name"], it["description"], quantity)
    else:
        c.con.execute("UPDATE stock SET quantity=? WHERE item_id=? AND parent_id=?", (quantity.strip(), item_id, parent_id))
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/addobject")
def add_object(item_id: int, c: Ctx = Depends(ctx), qty: str = Form(""), name: str = Form(""), back: str = Form(""),
               tplid: str = Form(""), tplvalues: str = Form("")):
    """One object into this place or compartment: picked by name, or described by a template and its values.
    A thing that exists already is not made twice, it also lies here."""
    _get_item(c, item_id)
    target = f"/i/{back}" if back.isdigit() else f"/i/{item_id}"
    if tplid.isdigit():
        new_id = db.thing_from_template(c.con, int(tplid), db.parse_props(tplvalues), item_id, qty.strip())
        if new_id:
            db.apply_pattern(c.con, new_id)
        return c.redirect(target)
    name = name.strip()
    where, args = db.scope(c.con)
    known = c.con.execute(f"SELECT id, parent_id FROM item i WHERE kind='thing' AND name=? COLLATE NOCASE{where} " + db.SORT_ONLY + "ORDER BY id LIMIT 1",
                          (name, *args)).fetchone() if name else None
    text = (f"{qty.strip()}x " if qty.strip() and name else "") + name
    nodes = outline.parse_things(text)
    if nodes:
        db.create_tree(c.con, nodes, item_id, True)
    if known and known["parent_id"] and known["parent_id"] != item_id:
        return c.redirect(target, c.t("{name} exists already in {place}; it now also lies here.", name=name,
                                      place=db.path_text(c.con, known["parent_id"], True)))
    return c.redirect(target)


@router.post("/i/{item_id}/leave")
def leave_place(item_id: int, c: Ctx = Depends(ctx), parent_id: int = Form(0), back: str = Form("")):
    """Take a thing out of one place: it stays where else it lies, and is deleted if this was its only place."""
    it = _get_item(c, item_id)
    extra = c.con.execute("SELECT parent_id, quantity FROM stock WHERE item_id=? ORDER BY rowid", (item_id,)).fetchall()
    if parent_id == it["parent_id"]:
        if extra:
            c.con.execute("UPDATE item SET parent_id=?, quantity=? WHERE id=?", (extra[0]["parent_id"], extra[0]["quantity"], item_id))
            c.con.execute("DELETE FROM stock WHERE item_id=? AND parent_id=?", (item_id, extra[0]["parent_id"]))
        else:
            db.delete(c.con, item_id)
    else:
        c.con.execute("DELETE FROM stock WHERE item_id=? AND parent_id=?", (item_id, parent_id))
    return c.redirect(f"/i/{back}" if back.isdigit() else f"/i/{parent_id}")


@router.post("/i/{item_id}/stock/{parent_id}/remove")
def stock_remove(item_id: int, parent_id: int, c: Ctx = Depends(ctx)):
    _get_item(c, item_id)
    error = db.remove_stock(c.con, item_id, parent_id)        # the first place goes: the next one takes over
    return c.redirect(f"/i/{item_id}", error or "")


@router.post("/i/{item_id}/link")
def link_add(item_id: int, c: Ctx = Depends(ctx), target_id: str = Form(""), target_text: str = Form("")):
    """Free link between two objects ("belongs to"): accessory, spare part, counterpart, project."""
    _get_item(c, item_id)
    other = int(target_id) if target_id.isdigit() and db.item(c.con, int(target_id)) else None
    if not other and target_text.strip():
        hit = db.unique_hit(c.con, db.search(c.con, target_text, None, False, limit=40))
        where, args = db.scope(c.con)
        exact = c.con.execute(f"SELECT id FROM item i WHERE name=? COLLATE NOCASE{where} LIMIT 2", (target_text.strip(), *args)).fetchall()
        other = exact[0]["id"] if len(exact) == 1 else (hit["id"] if hit else None)
    if not other or other == item_id:
        return c.redirect(f"/i/{item_id}", "The item was not found or is ambiguous.")
    db.add_link(c.con, item_id, other)
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/unlink")
def link_remove(item_id: int, c: Ctx = Depends(ctx), other: int = Form(0)):
    db.remove_link(c.con, item_id, other)
    return c.redirect(f"/i/{item_id}")


def _use_template(c: Ctx, item_id: int, template_name: str, values: list[str], follow_pattern: bool) -> bool:
    """The AI named a template for a thing: link it, keep the values under the template's names."""
    tpl = db.template_by_name(c.con, template_name)
    if not tpl:
        return False
    existing = {p["name"].casefold() for p in db.props_of(c.con, item_id)}
    db.set_props(c.con, item_id, [(n, v) for n, v in db.parse_props(values) if n.casefold() not in existing])
    db.link_template(c.con, item_id, tpl["id"], follow_pattern)
    db.apply_pattern(c.con, item_id)
    return True


@router.post("/i/{item_id}/props")
def props_add(item_id: int, c: Ctx = Depends(ctx), name: str = Form(""), value: str = Form(""), values: str = Form(""),
              tplvalues: str = Form(""), tplid: str = Form(""), unit: str = Form(""), clear: str = Form("")):
    for gone in [n.strip() for n in clear.split("\n") if n.strip()]:      # fields emptied on the page
        db.remove_prop(c.con, item_id, gone)
    link = db.URL.match(value.strip()) or (db.URL.match(name.strip()) and not value.strip())
    if link:                                    # a web address as a value: datasheet, shop, recipe
        if not value.strip():
            name, value = "", name
        taken = {p["name"].casefold() for p in db.props_of(c.con, item_id)}
        typed = " ".join(name.split())
        name, n = typed or c.t("Web link"), 1
        while not typed and name.casefold() in taken:          # several links without a name: Link, Link 2, …
            n += 1
            name = f"{c.t('Web link')} {n}"
    elif unit.strip() and value.strip() and not value.strip().endswith(unit.strip()):
        value = f"{value.strip()} {unit.strip()}"
    it = _get_item(c, item_id)
    if tplid.isdigit() and c.con.execute("SELECT 1 FROM vtemplate WHERE id=?", (int(tplid),)).fetchone():
        db.link_template(c.con, item_id, int(tplid), True if it["vtemplate_id"] != int(tplid) else bool(it["autoname"]))
    pairs = db.parse_props(values) + db.parse_props(tplvalues) + ([(" ".join(name.split()), value.strip())] if name.strip() and value.strip() else [])
    db.set_props(c.con, item_id, pairs)
    db.apply_pattern(c.con, item_id)
    if tplid.isdigit():
        db.learn_options(c.con, int(tplid), db.parse_props(tplvalues))
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/props/remove")
def props_remove(item_id: int, c: Ctx = Depends(ctx), name: str = Form("")):
    _get_item(c, item_id)
    db.remove_prop(c.con, item_id, name)
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/tags")
def tags_add(item_id: int, c: Ctx = Depends(ctx), tags: str = Form("")):
    _get_item(c, item_id)
    db.add_tags(c.con, item_id, db.parse_tags(tags))
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/tags/remove")
def tags_remove(item_id: int, c: Ctx = Depends(ctx), tag: str = Form("")):
    _get_item(c, item_id)
    db.remove_tag(c.con, item_id, tag)
    db.turn_off_auto_tag(c.con, item_id, tag)          # a tag from the contents: stays away
    db.refresh_search(c.con, item_id)
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/description")
def describe_item(item_id: int, c: Ctx = Depends(ctx), description: str = Form("")):
    """The description, edited in place on the item's page."""
    it = _get_item(c, item_id)
    description = description.replace("\r\n", "\n")
    if description.strip() != (it["description"] or "").strip():
        db.update(c.con, item_id, it["kind"], it["name"], description.strip(), it["quantity"])
    if c.request.headers.get("x-fetch") == "1":
        c.con.commit()
        return JSONResponse({"ok": True})
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/rename")
def rename_item(item_id: int, c: Ctx = Depends(ctx), name: str = Form(""), stay: str = Form("")):
    it = _get_item(c, item_id)
    if name.strip():
        db.update(c.con, item_id, it["kind"], name, it["description"], it["quantity"])
        if name.strip() != it["name"]:
            c.con.execute("UPDATE item SET autoname=0 WHERE id=?", (item_id,))
        if _names(it):                              # chosen (or typed): no more choice offered
            db.add_hints(c.con, item_id, names=None)
    if c.request.headers.get("x-fetch") == "1":          # renamed in place: no page to load
        c.con.commit()
        return JSONResponse({"ok": True})
    return c.redirect(f"/i/{it['parent_id']}" if it["parent_id"] and not stay else f"/i/{item_id}")


def _known_already(c: Ctx, item_id: int, found, language: str) -> dict | None:
    """A new thing (a draft the AI filled in) that is stored already: the things with the same words or the text
    read on it are the candidates, the AI decides whether one of them is the same. {id, name, verdict, reason}"""
    it = db.item(c.con, item_id)
    text = (getattr(found, "visible_text", "") or "").strip()
    seen, candidates = set(), []
    for h in (db.search(c.con, text, None, False, limit=5) if text else []) + db.similar(
            c.con, [it["name"], found.name, *getattr(found, "search_terms", [])]):
        if h["id"] != item_id and h["kind"] == "thing" and not h["draft"] and h["id"] not in seen:
            seen.add(h["id"])
            candidates.append(h)
    if not candidates:
        return None
    try:
        m = ai.match(found, candidates[:15], language)
    except ai.AIError:
        return None
    hit = next((h for h in candidates if h["id"] == m.item_id), None)
    if m.verdict not in ("same", "similar") or not hit:
        return None
    return {"id": hit["id"], "name": hit["name"], "verdict": m.verdict, "reason": m.reason}


def _names(it) -> list[str]:
    """The names found for a new thing – the AI's and those of the fact sources – to choose from; the current
    name first. Empty when there is nothing to choose."""
    try:
        names = json.loads(it["proposal"] or "{}").get("names") or []
    except (ValueError, AttributeError):
        return []
    names = list(dict.fromkeys([it["name"], *[str(n) for n in names if str(n).strip()]]))
    return names if len(names) > 1 else []


def _known(c: Ctx, it) -> dict | None:
    """The stored thing a draft probably is, with where it lies, for the banner on the draft's page."""
    try:
        data = json.loads(it["proposal"] or "{}").get("known")
    except (ValueError, AttributeError):
        return None
    other = db.item(c.con, data["id"]) if data and data.get("id") else None
    if not other or other["kind"] != "thing" or not db.in_scope(c.con, other):
        return None
    photo = c.con.execute("SELECT file FROM photo WHERE item_id=? ORDER BY main DESC, id LIMIT 1", (other["id"],)).fetchone()
    return {**data, "item": other, "photo": photo["file"] if photo else "", "quantity": db._hit(c.con, other)["quantity"],
            "stocks": [s for s in db.stocks(c.con, other["id"]) if s["parent_id"]]}


@router.post("/i/{item_id}/known")
def use_known(item_id: int, c: Ctx = Depends(ctx), action: str = Form(""), place: int = Form(0)):
    """The draft is one more of a stored thing: "add" puts its quantity there (the draft goes to the trash).
    "beside" gives the draft the place of the stored thing (similar things in one box). Anything else keeps
    the draft as it is."""
    it = _get_item(c, item_id)
    known = _known(c, it)
    db.add_hints(c.con, item_id, known=None)
    if not known or action not in ("add", "beside"):
        return c.redirect(f"/i/{item_id}")
    other = known["item"]
    places = [s["parent_id"] for s in known["stocks"]]
    if action == "beside":
        target = place if place in places else (places[0] if places else None)
        error = db.move(c.con, item_id, target) if target else "The thing has no place yet."
        return c.redirect(f"/i/{item_id}", error or "Moved.")
    q = db.parse_qty(it["quantity"] or "")
    amount = q[1] if q and q[1] > 0 else 1
    stock = place if place and place != (other["parent_id"] or 0) else None
    result = db.adjust_quantity(c.con, other["id"], amount, stock)
    if result is None:
        return c.redirect(f"/i/{other['id']}", "The quantity of this item is not a number. Change it with Edit.")
    db.log(c.con, item_id, "counted", f"#{other['id']} {other['name']}")
    db.delete(c.con, item_id)
    return c.redirect(f"/i/{other['id']}", c.t("{name}: {old} → {new}", name=other["name"], old=result[0] or "0", new=result[1]))


def _sort_boxes(c: Ctx, stocks: list) -> tuple[dict, dict]:
    """The places of a thing that are in a box with several compartments (or loose in one): there it can be
    moved within the box. {place id: box id}, {box id: its compartments, layout and what is in each}."""
    sortable: dict[int, int] = {}
    boxes: dict[int, dict] = {}
    for s in stocks:
        place = db.item(c.con, s["parent_id"]) if s["parent_id"] else None
        if not place:
            continue
        box = db.item(c.con, place["parent_id"]) if place["kind"] == "compartment" and place["parent_id"] else place
        if not box or box["kind"] == "place":
            continue
        comps = boxphoto.compartments(c.con, box["id"])
        if len(comps) < 2:
            continue
        sortable[place["id"]] = box["id"]
        if box["id"] not in boxes:
            boxes[box["id"]] = {"compartments": comps, "layout": db.grid_layout(box, comps),
                                "inside": {k["id"]: db.children(c.con, k["id"], all_things=True) for k in comps}}
    return sortable, boxes


def _compartment_word(c: Ctx, box_id: int) -> str:
    """The word the compartments of a box are named with ("Fach" of "Fach 7")."""
    for k in boxphoto.compartments(c.con, box_id):
        if boxphoto.GENERIC.match(k["name"].strip()):
            return re.sub(r"\s*\d+$", "", k["name"].strip()) or c.t("Compartment")
    return c.t("Compartment")


def _proposal(it) -> dict | None:
    try:
        data = json.loads(it["proposal"] or "{}")
    except ValueError:
        return None
    return data if data.get("contents") else None


@router.post("/i/{item_id}/proposal")
def use_proposal(item_id: int, c: Ctx = Depends(ctx), action: str = Form(""), pick: list[str] = Form([])):
    """The things the AI recognised in a container: "apply" makes them (in their compartments), anything else drops them.
    Compared with what is stored (a plan): only the ticked changes (pick) are made."""
    it = _get_item(c, item_id)
    try:
        data = json.loads(it["proposal"] or "{}")
    except ValueError:
        data = {}
    db.add_hints(c.con, item_id, contents=None, things=None, plan=None, same=None, unseen=None, numbering=None, layout=None, parts=None)
    if action not in ("apply", "photo") or not data.get("contents"):
        return c.redirect(f"/i/{item_id}")
    if data.get("plan") is not None:
        picked = set(pick)
        if action == "photo":                          # re-sorted: the layout of the photo and every move
            picked |= {ch["key"] for ch in data["plan"] if ch["op"] in ("layout", "move")}
        done = boxphoto.apply(c.con, it, data, picked, _compartment_word(c, item_id),
                              lambda new_id, template, values: _use_template(c, new_id, template, values, True))
        return c.redirect(f"/i/{item_id}", c.t("{n} changes made.", n=done))
    comps = [k for k in db.children(c.con, item_id) if k["kind"] == "compartment"]
    for n in outline.parse(data["contents"]):
        target = None
        if n["kind"] != "thing":
            m = re.match(r"^\D*(\d+)$", n["name"].strip())
            number = n.get("number") or (int(m.group(1)) if m else 0)
            target = (next((k for k in comps if k["name"].casefold() == n["name"].casefold()), None)
                      or (comps[number - 1] if 1 <= number <= len(comps) else None))
        if target:
            db.create_tree(c.con, n["children"], target["id"], True)
        else:
            db.create_tree(c.con, [n], item_id, True)
    inside = db.descendant_ids(c.con, item_id)
    for part in data.get("parts") or []:
        marks = ",".join("?" * len(inside))
        for row in c.con.execute(f"SELECT id FROM item WHERE kind='thing' AND vtemplate_id IS NULL AND name=? COLLATE NOCASE "
                                 f"AND id IN ({marks})", (str(part.get("name", "")).strip(), *inside)).fetchall():
            _use_template(c, row["id"], part.get("template", ""), part.get("values") or [], True)
    return c.redirect(f"/i/{item_id}", c.t("Things added."))


@router.post("/i/{item_id}/grid")
def set_grid(item_id: int, c: Ctx = Depends(ctx), grid: str = Form(""), rotate: str = Form("")):
    """Columns x rows of the compartments ("8x4"); empty removes the grid view. A new size starts a fresh
    layout (merged compartments stay, but everything is placed in order again); rotate keeps the layout."""
    it = _get_item(c, item_id)
    if it["kind"] == "place":                       # a shelf: slots for boxes; a new size places them in order again
        db.set_grid(c.con, item_id, grid)
        c.con.execute("UPDATE item SET cell='' WHERE parent_id=? AND kind != 'thing'", (item_id,))
        return c.redirect(f"/i/{item_id}")
    comps = [k for k in db.children(c.con, item_id) if k["kind"] == "compartment"]
    lay = db.grid_layout(it, comps)
    if rotate and lay:
        db.save_layout(c.con, item_id, lay["rows"], lay["cols"], {i: (r, col, h, w) for i, (col, r, w, h) in lay["cells"].items()})
    else:
        db.set_grid(c.con, item_id, grid)
        c.con.execute("UPDATE item SET cell='' WHERE parent_id=? AND kind='compartment'", (item_id,))
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/layout")
def edit_layout(item_id: int, c: Ctx = Depends(ctx), action: str = Form(""), a: str = Form(""), b: str = Form("")):
    """Change the grid of a container: merge two compartments that together form a rectangle, split a merged
    one into single compartments again, or let two compartments of the same size change places."""
    it = _get_item(c, item_id)
    back = f"/i/{item_id}?layout=1#grid"
    comps = [k for k in db.children(c.con, item_id) if k["kind"] == "compartment"]
    lay = db.grid_layout(it, comps)
    if not lay:
        return c.redirect(f"/i/{item_id}")
    cells = lay["cells"]
    names = {k["id"]: k["name"] for k in comps}
    first = int(a) if a.isdigit() and int(a) in cells else None
    second = int(b) if b.isdigit() and int(b) in cells and b != a else None
    word = c.t("Compartment")
    if action == "split" and first:
        x, y, w, h = cells[first]
        if w * h == 1:
            return c.redirect(back, "This compartment is not merged, so there is nothing to split.")
        numbers = [int(m.group(1)) for m in (re.match(r"^\D*(\d+)$", n.strip()) for n in names.values()) if m]
        n = 0
        cells[first] = (x, y, 1, 1)
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                if (xx, yy) != (x, y):
                    n += 1
                    while n in numbers:             # numbers that became free by merging are used again
                        n += 1
                    cells[db.create(c.con, "compartment", f"{word} {n}", item_id)] = (xx, yy, 1, 1)
    elif action == "merge" and first and second:
        (ax, ay, aw, ah), (bx, by, bw, bh) = cells[first], cells[second]
        x0, y0, x1, y1 = min(ax, bx), min(ay, by), max(ax + aw, bx + bw), max(ay + ah, by + bh)
        if (x1 - x0) * (y1 - y0) != aw * ah + bw * bh:
            return c.redirect(back, "Only compartments that lie next to each other and together form a rectangle can be merged.")
        generic = re.compile(rf"^{re.escape(word)} \d+$", re.IGNORECASE)
        if generic.match(names[first]) and not generic.match(names[second]):       # keep the name that says something
            row = db.item(c.con, first)
            db.update(c.con, first, row["kind"], names[second], row["description"], row["quantity"])
        db.merge_into(c.con, first, second)
        del cells[second]
        cells[first] = (x0, y0, x1 - x0, y1 - y0)
    elif action == "swap" and first and second:
        if cells[first][2:] != cells[second][2:]:
            return c.redirect(back, "Only compartments of the same size can change places.")
        cells[first], cells[second] = cells[second][:2] + cells[first][2:], cells[first][:2] + cells[second][2:]
    else:
        return c.redirect(back)
    db.save_layout(c.con, item_id, lay["cols"], lay["rows"], cells)
    return c.redirect(back)


@router.post("/i/{item_id}/shelf")
def arrange_shelf(item_id: int, c: Ctx = Depends(ctx), a: str = Form(""), x: str = Form(""), y: str = Form("")):
    """Shelf view of a place: put box a into the slot (x, y). A box that stands there changes places with it."""
    it = _get_item(c, item_id)
    lay = db.shelf_layout(it, [k for k in db.children(c.con, item_id) if k["kind"] != "thing"])
    back = f"/i/{item_id}#shelf"
    if not lay or not (a.isdigit() and int(a) in lay["cells"] and x.isdigit() and y.isdigit()):
        return c.redirect(back)
    cells, slot = lay["cells"], (int(x), int(y))
    if not (1 <= slot[0] <= lay["cols"] and 1 <= slot[1] <= lay["rows"]):
        return c.redirect(back)
    other = next((i for i, cell in cells.items() if cell[:2] == slot), None)
    if other:
        cells[other] = cells[int(a)]
    cells[int(a)] = (*slot, 1, 1)
    db.save_layout(c.con, item_id, lay["cols"], max(lay["rows"], int(db.norm_grid(it["grid"]).split("x")[1])), cells)
    return c.redirect(back)


@router.post("/i/{item_id}/move")
def move_item(item_id: int, c: Ctx = Depends(ctx), target_id: str = Form(""),
              target_text: str = Form(""), to_top: str = Form(""), collection_choice: str = Form("")):
    _get_item(c, item_id)
    target = None if to_top else _resolve_target(c, target_id, target_text)
    if not to_top and not target:
        if c.request.headers.get("x-fetch") == "1":
            return JSONResponse({"ok": False, "error": c.t("The storage location was not found or is ambiguous.")})
        return c.redirect(f"/i/{item_id}", "The storage location was not found or is ambiguous.")
    error = db.move(c.con, item_id, target, follow_box=collection_choice != "keep")
    if c.request.headers.get("x-fetch") == "1":          # moved in the tree of places: the page reloads itself
        c.con.commit()
        return JSONResponse({"ok": not error, "error": c.t(error) if error else ""})
    return c.redirect(f"/i/{item_id}", error or "")


@router.post("/i/{item_id}/scanned/box")
def scanned_new_box(item_id: int, c: Ctx = Depends(ctx), code: str = Form(""), name: str = Form(""),
                    parent_id: str = Form(""), parent_text: str = Form(""), compartments: str = Form("")):
    """A free code scanned on a draft: a new box with this code, the thing goes into it (or, with
    compartments, the compartments are offered as for any scanned box)."""
    _get_item(c, item_id)
    code = db.norm_code(code)
    taken = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
    if not db.code_valid(code) or (taken and taken["item_id"]):
        return c.redirect(f"/i/{item_id}", "This code is invalid or already in use.")
    where = _resolve_target(c, parent_id, parent_text)
    if parent_text.strip() and not where:
        return c.redirect(f"/i/{item_id}/scanned?code={code}&new=1", "The storage location was not found or is ambiguous.")
    box = db.create(c.con, "container", name.strip() or f"{c.t('Container')} {code}", where)
    db.assign_code(c.con, code, box)
    if compartments.isdigit() and int(compartments) > 0:
        db.create_tree(c.con, outline.empty_compartments(min(int(compartments), 200), c.t("Compartment")), box)
        c.con.commit()
        return c.redirect(f"/i/{item_id}/scanned?code={code}")
    error = db.move(c.con, item_id, box)
    c.con.commit()
    return c.redirect(f"/i/{item_id}", error or c.t("It now lies in {place}.", place=db.path_text(c.con, box, True)))


@router.get("/i/{item_id}/scanned")
def scanned_code(item_id: int, c: Ctx = Depends(ctx), code: str = "", new: str = "", own: str = ""):
    """A code scanned on the page of a draft (or any thing). The code of a box or place: the thing goes there;
    if the box has compartments, they are offered first. A free code becomes the code of the thing."""
    it = _get_item(c, item_id)
    back = f"/i/{item_id}"
    code = db.norm_code(code)
    if not db.code_valid(code):
        return c.redirect(back, "No code found in the photo. Try again, closer and sharper.")
    row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone()
    target = db.item(c.con, row["item_id"]) if row and row["item_id"] else None
    if not target and not own:                            # free: a new box with this code, or the thing's own code
        where = db.item(c.con, it["parent_id"]) if it["parent_id"] else None
        return c.render("scanned_free.html", item=it, code=code, where=where,
                        where_path=db.path_text(c.con, where["id"], True) if where else "")
    if not target:                                        # chosen: it is the thing's own code
        db.assign_code(c.con, code, item_id)
        c.con.commit()
        return c.redirect(back, c.t("Code {code} now belongs to this item.", code=code))
    if target["id"] == item_id:
        return c.redirect(back, c.t("Code {code} already belongs to this item.", code=code))
    if target["kind"] == "thing":
        return c.redirect(back, c.t("Code {code} belongs to the thing “{name}”, not to a place.", code=code, name=target["name"]))
    # the compartments and boxes inside, as a list with their path below the scanned box
    inner = c.con.execute(
        "WITH RECURSIVE d(id, depth) AS (SELECT id, 1 FROM item WHERE parent_id=? AND kind != 'thing' "
        "UNION ALL SELECT i.id, d.depth + 1 FROM item i JOIN d ON i.parent_id=d.id WHERE i.kind != 'thing' AND d.depth < 6) "
        "SELECT i.*, d.depth FROM d JOIN item i ON i.id=d.id ORDER BY i.pos, i.id", (target["id"],)).fetchall()
    if not inner:
        error = db.move(c.con, item_id, target["id"])
        c.con.commit()
        return c.redirect(back, error or c.t("It now lies in {place}.", place=db.path_text(c.con, target["id"], True)))
    # in the order of the box page (position), each compartment right after the one it lies in
    kids: dict = {}
    for r in inner:
        kids.setdefault(r["parent_id"], []).append(r)
    rows: list[dict] = []

    def walk(parent_id: int, trail: str) -> None:
        for r in sorted(kids.get(parent_id, []), key=lambda r: (r["pos"], r["id"])):
            label = f"{trail} › {r['name']}" if trail else r["name"]
            rows.append({"id": r["id"], "kind": r["kind"], "label": label, "depth": r["depth"]})
            walk(r["id"], label)

    walk(target["id"], "")
    return c.render("scanned_place.html", item=it, target=target, target_path=db.path_text(c.con, target["id"], True),
                    code=code, inner=rows)


@router.post("/i/{item_id}/copy")
def copy_item(item_id: int, c: Ctx = Depends(ctx), contents: str = Form("")):
    """A copy of a container, compartment or place with its structure; see db.copy_item."""
    it = _get_item(c, item_id)
    new_id = db.copy_item(c.con, item_id, c.t("{name} (copy)", name=it["name"]), bool(contents))
    if not new_id:
        return c.redirect(f"/i/{item_id}")
    return c.redirect(f"/i/{new_id}", c.t("This is the copy. It has no code and no photos yet."))


@router.post("/i/{item_id}/delete")
def delete_item(item_id: int, c: Ctx = Depends(ctx)):
    it = _get_item(c, item_id)
    db.delete(c.con, item_id)
    return c.redirect(f"/i/{it['parent_id']}" if it["parent_id"] else "/",
                      c.t("{name} is in the trash and can be restored for {days} days.", name=it["name"], days=db.TRASH_DAYS))


@router.post("/i/{item_id}/favorite")
def toggle_favorite(item_id: int, c: Ctx = Depends(ctx)):
    _get_item(c, item_id)
    key = (c.user["id"], item_id)
    if c.con.execute("DELETE FROM favorite WHERE user_id=? AND item_id=?", key).rowcount == 0:
        c.con.execute("INSERT INTO favorite(user_id,item_id) VALUES(?,?)", key)
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/collection")
def set_item_collection(item_id: int, c: Ctx = Depends(ctx), collection_id: str = Form("")):
    """A box or thing goes into another collection with everything in it (places are shared, they stay)."""
    it = _get_item(c, item_id)
    if it["kind"] == "place" or not collection_id.isdigit() or not c.con.execute("SELECT 1 FROM collection WHERE id=?", (int(collection_id),)).fetchone():
        return c.redirect(f"/i/{item_id}")
    db.set_collection(c.con, item_id, int(collection_id))
    c.use_collection(int(collection_id))
    return c.redirect(f"/i/{item_id}", c.t("Moved to {name}.", name=c.collection["name"]))


@router.post("/i/{item_id}/min")
def set_minimum(item_id: int, c: Ctx = Depends(ctx), value: str = Form("")):
    _get_item(c, item_id)
    value = value.strip()
    if value and db.number(value) is None:
        return c.redirect(f"/i/{item_id}", "Enter a number greater than zero.")
    c.con.execute("UPDATE item SET min_quantity=? WHERE id=?", (value, item_id))
    return c.redirect(f"/i/{item_id}")


@router.post("/i/{item_id}/done")
def draft_done(item_id: int, c: Ctx = Depends(ctx)):
    _get_item(c, item_id)
    c.con.execute("UPDATE item SET draft=0 WHERE id=?", (item_id,))
    return c.redirect(f"/i/{item_id}", "Draft finished.")

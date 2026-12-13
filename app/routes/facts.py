"""Facts from outside sources (Open Food Facts, Open Library, Mouser …): each collection chooses its sources;
a thing looks itself up by barcode or name and takes over what the user ticks. Also the suggestion which
collection a new thing belongs to."""
from __future__ import annotations

import base64
import re
import uuid
from collections import defaultdict
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response

from .. import ai, db, i18n, pinout, sources
from ..web import MAX_FILE, MAX_PHOTO, Ctx, _file_kind, _get_item, _sniff, ctx

router = APIRouter()


def lang_of(c: Ctx) -> str:
    return (c.locale or "en")[:2].lower()


def item_query(c: Ctx, item) -> str:
    """What to look a thing up by: its barcode, else its name."""
    for p in db.props_of(c.con, item["id"]):
        if sources.is_barcode((p["value"] or "").replace(" ", "")):
            return p["value"].replace(" ", "")
    return item["name"]


def shown_facts(c: Ctx, cand: sources.Candidate) -> list[tuple[str, str]]:
    """The values offered for a candidate, the barcode and the page at the source included."""
    facts = [(n, " ".join(v.replace(";", ",").split())) for n, v in cand.facts if n and v]
    if cand.barcode:
        facts.append((c.t("Barcode"), cand.barcode))
    if cand.url:
        facts.append((sources.CATALOG[cand.source].name, cand.url))
    return facts


def _all_sources(c: Ctx) -> list[tuple[dict, int]]:
    """Every collection's sources, the current collection first: [(entry, collection id)]."""
    cols = sorted(c.con.execute("SELECT id FROM collection").fetchall(), key=lambda r: r["id"] != c.collection["id"])
    return [(e, r["id"]) for r in cols for e in db.collection_sources(c.con, r["id"])]


def barcode_candidates(c: Ctx, code: str) -> tuple[list[tuple[sources.Candidate, int]], list[str]]:
    """A scanned barcode at the sources of all collections; each hit with the collection whose source found it."""
    out, problems, asked = [], [], set()
    for entry, cid in _all_sources(c):
        src = sources.CATALOG.get(entry["source"])
        if not src or not src.by_barcode or src.id in asked:
            continue
        asked.add(src.id)
        found, trouble = sources.find([entry], code, c.t, lang_of(c))
        out += [(f, cid) for f in found]
        problems += trouble
        if len(out) >= 3:
            break
    return out, problems


def _words(text: str) -> list[str]:
    seen, out = set(), []
    for w in re.findall(r"\w{3,}", (text or "").casefold()):
        if w not in seen and not w.isdigit():
            seen.add(w)
            out.append(w)
    return out[:14]


def suggest_collection(c: Ctx, text: str, tags: list[str] | None = None) -> dict | None:
    """The collection whose things look most like this one ("Tiefkühl-Pizza" → food). Counts things with the same
    words or tags in each collection; a collection is suggested only when it is clearly ahead."""
    if c.con.execute("SELECT COUNT(*) FROM collection").fetchone()[0] < 2:
        return None
    score, example = defaultdict(float), {}
    for w in _words(text) + [t.casefold() for t in tags or []]:
        rows = c.con.execute(
            "SELECT collection_id, COUNT(*) AS n, MIN(name) AS name FROM item WHERE kind='thing' AND collection_id IS NOT NULL "
            "AND search LIKE ? GROUP BY collection_id", (f"%{w.replace('%', '').replace('_', '')}%",)).fetchall()
        total = sum(r["n"] for r in rows)
        for r in rows:
            score[r["collection_id"]] += min(r["n"], 5) * r["n"] / total      # a word found everywhere says little
            example.setdefault(r["collection_id"], r["name"])
    ranked = sorted(score.items(), key=lambda kv: -kv[1])
    if not ranked or ranked[0][1] < 1.5 or (len(ranked) > 1 and ranked[0][1] < 1.5 * ranked[1][1]):
        return None
    col = c.con.execute("SELECT id, name FROM collection WHERE id=?", (ranked[0][0],)).fetchone()
    return {"id": col["id"], "name": col["name"],
            "reason": c.t("similar things are there, e.g. {name}", name=example[col["id"]])} if col else None


def store_photo_from(url: str) -> str:
    """Download a picture a source shows; the file name in the photo folder, or ""."""
    data = sources.download(url, MAX_PHOTO) if url else None
    kind = _sniff(data) if data else None
    if not kind:
        return ""
    name = f"{uuid.uuid4().hex}.{kind[0]}"
    (db.PHOTO_DIR / name).write_bytes(data)
    return name


def apply_candidate(c: Ctx, item_id: int, cand: sources.Candidate, take: set[str]) -> int:
    """Take over the ticked parts of a candidate; returns how many were taken."""
    it = db.item(c.con, item_id)
    taken = 0
    name, description = it["name"], it["description"] or ""
    if "name" in take and cand.title:
        name, taken = cand.title[:200], taken + 1
    if "desc" in take and cand.description and cand.description.strip() not in description:
        description, taken = (description.rstrip() + "\n\n" + cand.description.strip()).strip(), taken + 1
    if (name, description) != (it["name"], it["description"] or ""):
        db.update(c.con, item_id, it["kind"], name, description, it["quantity"])
    pairs = [f for i, f in enumerate(shown_facts(c, cand)) if f"fact:{i}" in take]
    if pairs:
        db.set_props(c.con, item_id, pairs)
        taken += len(pairs)
    if "pinout" in take and cand.pinout:
        c.con.execute("UPDATE item SET pinout=? WHERE id=?", (cand.pinout, item_id))
        db.log(c.con, item_id, "pinout", sources.CATALOG[cand.source].name)
        taken += 1
    if "tags" in take and cand.tags:
        db.add_tags(c.con, item_id, cand.tags)
        taken += 1
    if "photo" in take:
        photo = store_photo_from(cand.image_url)
        if photo:
            c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (item_id, photo))
            taken += 1
    for i, (fname, url) in enumerate(cand.files):
        if f"file:{i}" not in take:
            continue
        data = sources.download(url, MAX_FILE)
        kind = _file_kind(data[:512]) if data else None
        if not kind:
            continue
        stored = f"{uuid.uuid4().hex}.{kind[1]}"
        (db.FILE_DIR / stored).write_bytes(data)
        c.con.execute("INSERT INTO attachment(item_id,name,stored,size,type) VALUES(?,?,?,?,?)",
                      (item_id, fname[:200], stored, len(data), kind[2]))
        db.log(c.con, item_id, "file", fname[:200])
        taken += 1
    return taken


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").casefold())


# what is printed next to the pins of a board is not a part number: BOOT1, PC13, B11, GPIO21, A0, D13, TX0, 3V3 …
PIN_MARK = re.compile(r"^(P?[A-K]\d{1,2}|P\d{1,2}[._]\d{1,2}|GPIO\d+|GP\d+|IO\d+|BOOT\d|[ADT]\d+|ADC\d*|DAC\d|TXD?\d?|RXD?\d?"
                      r"|SCL\d?|SDA\d?|SWD\w*|USB\d?|VCC\d?|VDD\d?|\d+V\d*|V\d+|J\d+|[RCLUQYSKF]\d+|LED\d*|PWR\d*|SW\d+|TP\d+)$",
                      re.IGNORECASE)


def part_numbers(text: str) -> list[str]:
    """Part numbers in the text read on a thing ("ATMEGA328P-PU 1932" -> ["ATMEGA328P-PU"]), at most two: letters
    and digits (two letters and three digits at least: "STM32" is a family) and not a pin or component mark (BOOT1, PC13)."""
    out = []
    for w in re.findall(r"[A-Za-z0-9][\w\-/.+]*\d[\w\-/.+]*", text or ""):
        w = w.strip(".-/+")
        letters, digits = sum(ch.isalpha() for ch in w), sum(ch.isdigit() for ch in w)
        if len(w) >= 5 and letters >= 2 and digits >= 3 and not PIN_MARK.match(w) and w not in out:
            out.append(w)
    return out[:2]


# iFixit finds guides about a thing, Wikidata often only its family ("STM32"): taken over only when ticked
NOT_THE_THING = {"ifixit", "wikidata"}


def fits(query: str, cand: sources.Candidate) -> bool:
    """Whether a result really is the thing asked for, so it may be taken over without asking: the same barcode,
    a part number from the query in its name or number, or its name in the query."""
    if sources.is_barcode(query):
        return cand.barcode == query or cand.ref == query
    have = _norm(f"{cand.ref} {cand.title}")
    # a part number has letters and digits ("ATMEGA328P", "N16R8"); a year or a plain number ("2020") says nothing
    numbers = [n for n in (_norm(w) for w in re.findall(r"[\w\-/.]+", query)) if len(n) >= 4 and re.search(r"\d", n) and re.search(r"[a-z]", n)]
    title, asked = _norm(cand.title), _norm(query)
    # its whole name in the query, and not just a family name in a long description ("STM32" in "Blue Pill STM32F103 …")
    return any(n in have for n in numbers) or (len(title) >= 4 and title in asked and len(title) * 2 >= len(asked))


def fitting_candidate(c: Ctx, collection_id: int | None, queries: list[str]) -> tuple[sources.Candidate | None, list[str]]:
    """The first result of the collection's sources that fits one of the queries (barcode first), else a built-in
    pinout for them: (candidate, the names of all results that fit, to choose from). Never fails: the facts are
    a bonus to the AI's result."""
    queries = [q for q in dict.fromkeys(" ".join((q or "").split())[:120] for q in queries) if q][:3]
    entries = db.collection_sources(c.con, collection_id or c.collection["id"])
    try:
        for q in queries:
            found, _problems = sources.find(entries, q, c.t, lang_of(c)) if entries else ([], [])
            fitting = [f for f in found if f.source not in NOT_THE_THING and fits(q, f)]
            if fitting:
                return fitting[0], list(dict.fromkeys(" ".join(f.title.split())[:200] for f in fitting if f.title.strip()))
        for q in queries:                          # no source knew it: perhaps the built-in pinouts do
            if pinout.lookup(q):
                found = sources.lookup("pinouts", q, {}, c.t, lang_of(c))
                if found:
                    return sources.Candidate(source="pinouts", ref=found[0].ref, title="", pinout=found[0].pinout), []
    except Exception as e:                         # noqa: BLE001 – a source must never break the AI's result
        import logging
        logging.getLogger("kramkiste").warning("facts for %s: %s", queries, e)
    return None, []


def auto_facts(c: Ctx, item_id: int, names: list[str]) -> str:
    """After the AI recognised a new thing: the sources of its collection are asked (by its barcode, else by the
    part numbers the AI read and the name it gave) and the first result that fits is taken over: its name, the
    values not yet there, tags, datasheets and the pinout. Returns a message or ""."""
    it = db.item(c.con, item_id)
    if not it or it["kind"] != "thing":
        return ""
    barcode = item_query(c, it)
    cand, titles = fitting_candidate(c, it["collection_id"], ([barcode] if sources.is_barcode(barcode) else []) + names)
    if not cand:
        return ""
    have = {p["name"].casefold() for p in db.props_of(c.con, item_id)}
    take = {"name", "tags"} | {f"fact:{i}" for i, (n, _v) in enumerate(shown_facts(c, cand)) if n.casefold() not in have}
    take |= {f"file:{i}" for i in range(len(cand.files))}
    if not it["pinout"]:
        take.add("pinout")
    try:
        n = apply_candidate(c, item_id, cand, take)
        choices = list(dict.fromkeys([it["name"], *titles]))
        if len(choices) > 1:                       # the AI's name and every name found: chosen on the item's page
            db.add_hints(c.con, item_id, names=choices)
    except Exception as e:                         # noqa: BLE001 – e.g. a datasheet that cannot be fetched
        import logging
        logging.getLogger("kramkiste").warning("facts for item %s: %s", item_id, e)
        return ""
    if not n:
        return ""
    return c.t("Taken over from {source}: {n}", source=sources.CATALOG[cand.source].name, n=n)


def facts_into_form(c: Ctx, form: dict, names: list[str], keep_name: bool = False) -> None:
    """The same for the form of a new thing ("Recognise a thing"): name, values, tags and pinout of the first
    fitting result go into the form, before it is saved."""
    barcode = next((v.replace(" ", "") for _n, v in db.parse_props(form.get("values", "")) if sources.is_barcode(v.replace(" ", ""))), "")
    col = int(form["collection_id"]) if str(form.get("collection_id", "")).isdigit() else None
    cand, _titles = fitting_candidate(c, col, ([barcode] if barcode else []) + names)
    if not cand:
        return
    if cand.title and not keep_name:
        form["name"] = cand.title[:200]
    have = {n.casefold() for n, _v in db.parse_props(form.get("values", ""))} | {n.casefold() for n in form.get("tplcurrent", {})}
    extra = [f"{n}: {v}" for n, v in shown_facts(c, cand) if n.casefold() not in have]
    form["values"] = "\n".join([form.get("values", "").strip(), *extra]).strip()
    if cand.tags:
        form["tags"] = ", ".join(dict.fromkeys([t for t in db.parse_tags(form.get("tags", ""))] + cand.tags))
    if cand.pinout:
        form["pinout"] = cand.pinout
        form["pinout_img"] = pinout_data_url(c, cand.pinout, form.get("name", ""))
    form["facts_from"] = sources.CATALOG[cand.source].name


@router.get("/i/{item_id}/facts")
def facts_page(item_id: int, c: Ctx = Depends(ctx), q: str = "", text: str = ""):
    it = _get_item(c, item_id)
    entries = db.collection_sources(c.con, it["collection_id"] or c.collection["id"])
    q = " ".join((q or text).split())[:200] or item_query(c, it)        # text: the words from "Fill in with new information"
    found, problems = sources.find(entries, q, c.t, lang_of(c)) if entries else ([], [])
    have = {p["name"].casefold(): p["value"] for p in db.props_of(c.con, item_id)}
    cards = [{"c": f, "facts": shown_facts(c, f), "source": sources.CATALOG[f.source].name,
              "pinout": pinout_data_url(c, f.pinout, f.title)} for f in found[:8]]
    return c.render("facts.html", item=it, q=q, cards=cards, problems=problems, have=have,
                    has_pinout=bool(it["pinout"]),
                    used=[sources.CATALOG[e["source"]].name for e in entries if e["source"] in sources.CATALOG],
                    has_photo=bool(c.con.execute("SELECT 1 FROM photo WHERE item_id=?", (item_id,)).fetchone()))


@router.post("/i/{item_id}/facts")
async def facts_apply(item_id: int, c: Ctx = Depends(ctx)):
    it = _get_item(c, item_id)
    form = await c.request.form()
    source, ref, q = form.get("source", ""), form.get("ref", ""), form.get("q", "")
    entry = next((e for e in db.collection_sources(c.con, it["collection_id"] or c.collection["id"]) if e["source"] == source), None)
    if not entry:
        return c.redirect(f"/i/{item_id}", "Not found.")
    try:                                        # asked again (from the cache): what is taken over comes from the source, not the form
        cand = next((f for f in sources.lookup(source, q, entry["settings"], c.t, lang_of(c)) if f.ref == ref), None)
        if not cand and ref:
            cand = next((f for f in sources.lookup(source, ref, entry["settings"], c.t, lang_of(c)) if f.ref == ref), None)
    except sources.SourceError as e:
        return c.redirect(f"/i/{item_id}/facts?q={quote(q)}", f"{sources.CATALOG[source].name}: {c.t(str(e))}")
    if not cand:
        return c.redirect(f"/i/{item_id}/facts?q={quote(q)}", "Not found.")
    sources.with_pinouts([cand], c.t)
    n = apply_candidate(c, item_id, cand, set(form.getlist("take")))
    return c.redirect(f"/i/{item_id}", c.t("Taken over from {source}: {n}", source=sources.CATALOG[source].name, n=n))


@router.post("/collections/{cid}/sources")
async def collection_sources_save(cid: int, c: Ctx = Depends(ctx)):
    """The sources a collection looks things up at. A key field left empty keeps the saved key."""
    if not c.con.execute("SELECT 1 FROM collection WHERE id=?", (cid,)).fetchone():
        return c.redirect("/collections", "Not found.")
    form = await c.request.form()
    old = {e["source"]: e["settings"] for e in db.collection_sources(c.con, cid)}
    chosen = []
    for sid in form.getlist("source"):
        src = sources.CATALOG.get(sid)
        if not src or any(sid == s for s, _x in chosen):
            continue
        settings = dict(old.get(sid, {}))
        for name, _hint in src.secrets:
            typed = (form.get(f"key_{sid}_{name}") or "").strip()
            if typed:
                settings[name] = typed
        chosen.append((sid, settings))
    db.set_collection_sources(c.con, cid, chosen)
    return c.redirect("/collections", "Saved.")


# ------------------------------------------------- pinouts: drawn from the text at the thing

def pinout_words(c: Ctx) -> dict:
    return {"front": c.t("Front"), "back": c.t("Back"),
            **{f"legend:{k}": c.t(v) for k, v in pinout.LEGEND.items()}}


def pinout_svg(c: Ctx, text: str, title: str) -> str | None:
    return pinout.svg(text, title, pinout_words(c))


def pinout_data_url(c: Ctx, text: str, title: str) -> str:
    """A preview on the facts page, as a data address (the candidate is not stored anywhere)."""
    svg = pinout_svg(c, text, title) if text else None
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode() if svg else ""


@router.get("/i/{item_id}/pinout.svg")
def item_pinout(item_id: int, c: Ctx = Depends(ctx)):
    it = _get_item(c, item_id)
    svg = pinout_svg(c, it["pinout"], it["name"])
    if not svg:
        return Response(status_code=404)
    return Response(svg, media_type="image/svg+xml",
                    headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})


@router.post("/i/{item_id}/pinout")
def item_pinout_save(item_id: int, c: Ctx = Depends(ctx), text: str = Form("")):
    """The pinout typed or corrected by hand; empty removes it."""
    _get_item(c, item_id)
    text = text.strip()[:pinout.MAX_TEXT]
    if text and not pinout.parse(text):
        return c.redirect(f"/i/{item_id}#pinout", "No pins found in the text.")
    c.con.execute("UPDATE item SET pinout=? WHERE id=?", (text, item_id))
    db.log(c.con, item_id, "pinout", "")
    return c.redirect(f"/i/{item_id}#pinout", "Saved." if text else "Pinout removed.")


@router.post("/i/{item_id}/pinout/photo")
async def item_pinout_photo(item_id: int, c: Ctx = Depends(ctx), photo: list[UploadFile] = File(default=[])):
    """A picture of a pinout (the maker's diagram, a datasheet page, a photo of the board): the AI reads it into
    the pinout of the thing; the picture is kept as a file of the thing."""
    it = _get_item(c, item_id)
    if not ai.enabled():
        return c.redirect(f"/i/{item_id}#pinout", "AI is not set up.")
    images = []
    for up in photo[:ai.MAX_PHOTOS]:
        data = await up.read(MAX_PHOTO + 1)
        kind = _sniff(data) if data and len(data) <= MAX_PHOTO else None
        if kind:
            images.append((data, kind[1], kind[0]))
    if not images:
        return c.redirect(f"/i/{item_id}#pinout", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    try:
        found = ai.read_pinout([(d, m) for d, m, _e in images], i18n.ai_language(c.locale), it["name"])
    except ai.AIError as e:
        return c.redirect(f"/i/{item_id}#pinout", c.t(str(e)))
    text = found.pinout.strip()[:pinout.MAX_TEXT]
    if not pinout.parse(text):
        return c.redirect(f"/i/{item_id}#pinout", "No pins found in the picture.")
    c.con.execute("UPDATE item SET pinout=? WHERE id=?", (text, item_id))
    for i, (data, media, ext) in enumerate(images, 1):
        stored = f"{uuid.uuid4().hex}.{ext}"
        (db.FILE_DIR / stored).write_bytes(data)
        name = f"{c.t('Pinout')}{f' {i}' if len(images) > 1 else ''}.{ext}"
        c.con.execute("INSERT INTO attachment(item_id,name,stored,size,type) VALUES(?,?,?,?,?)", (item_id, name, stored, len(data), media))
    db.log(c.con, item_id, "pinout", c.t("from a picture"))
    return c.redirect(f"/i/{item_id}#pinout", c.t("Pinout read: {n} pins.", n=pinout.parse(text).count))

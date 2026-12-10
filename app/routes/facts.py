"""Facts from outside sources (Open Food Facts, Open Library, Mouser …): each collection chooses its sources;
a thing looks itself up by barcode or name and takes over what the user ticks. Also the suggestion which
collection a new thing belongs to."""
from __future__ import annotations

import re
import uuid
from collections import defaultdict
from urllib.parse import quote

from fastapi import APIRouter, Depends

from .. import db, sources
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


@router.get("/i/{item_id}/facts")
def facts_page(item_id: int, c: Ctx = Depends(ctx), q: str = "", text: str = ""):
    it = _get_item(c, item_id)
    entries = db.collection_sources(c.con, it["collection_id"] or c.collection["id"])
    q = " ".join((q or text).split())[:200] or item_query(c, it)        # text: the words from "Fill in with new information"
    found, problems = sources.find(entries, q, c.t, lang_of(c)) if entries else ([], [])
    have = {p["name"].casefold(): p["value"] for p in db.props_of(c.con, item_id)}
    cards = [{"c": f, "facts": shown_facts(c, f), "source": sources.CATALOG[f.source].name} for f in found[:8]]
    return c.render("facts.html", item=it, q=q, cards=cards, problems=problems, have=have,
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

"""A new contents photo of a box that holds compartments: what is seen is compared with what is stored.

The AI is told the compartments and the grid of the box and lists what it sees per cell ("Compartment 7: …");
a compartment covering several cells (the dividers of many boxes can be moved) is written once with all its
cells, "Compartment 3+4: …". The comparison gives a list of changes to tick: the layout of the photo (cells
joined or split), things moved, new things, the label of a compartment. Things not seen are only listed.
"""
import re

from . import ai, db, outline

SPAN = re.compile(r"^(\s*[-*•]?\s*\D*?)(\d+)((?:\s*\+\s*\d+)+)(?=\s*[:=])")
GENERIC = re.compile(r"^\D*\d+$")      # "Fach 7", "Compartment 7": a name that is only a number


def compartments(con, box_id: int) -> list:
    """The compartments of a box in their order."""
    return [k for k in db.children(con, box_id) if k["kind"] == "compartment"]


def split_spans(contents: str) -> tuple[str, dict[int, list[int]]]:
    """'Compartment 3+4: x' → 'Compartment 3: x' and {3: [3, 4]}: the cells a compartment covers."""
    spans: dict[int, list[int]] = {}
    lines = []
    for raw in (contents or "").splitlines():
        m = SPAN.match(raw) if raw[:1] not in (" ", "\t") else None
        if m:
            cells = sorted({int(m.group(2)), *(int(x) for x in re.findall(r"\d+", m.group(3)))})
            spans[cells[0]] = cells
            raw = f"{m.group(1)}{cells[0]}{raw[m.end():]}"
        lines.append(raw)
    return "\n".join(lines), spans


def cells_text(cells) -> str:
    """3, 4, 5 → "3–5"; cells that are not one run → "3+12"."""
    cells = sorted(cells)
    if len(cells) > 2 and cells[-1] - cells[0] == len(cells) - 1:
        return f"{cells[0]}–{cells[-1]}"
    return "+".join(map(str, cells))


def from_rows(view, cols: int, rows: int) -> tuple[str, list[list[int]]]:
    """The rows of a box (ai.BoxView) as contents ("Compartment 3+4: a; b") and the compartments it shows as cells.
    A row whose widths do not add up to the columns gives its things, but no layout."""
    lines: list[str] = []
    groups: list[list[int]] = []
    for r, row in enumerate(view.rows[:rows]):
        widths = [max(1, int(k.width or 1)) for k in row.compartments]
        fits = sum(widths) == cols
        start = 1
        for k, w in zip(row.compartments, widths):
            if start > cols:
                break
            cells = [r * cols + x for x in range(start, min(cols, start + w - 1) + 1)] if fits else [r * cols + start]
            start += w
            if fits:
                groups.append(cells)
            things = "; ".join(t.strip() for t in k.things if t.strip())
            label = k.label.strip().replace(":", " ")
            if not things and not label:
                continue
            head = "Compartment " + "+".join(map(str, cells)) + (f" = {label}" if label else "")
            lines.append(head + (f": {things}" if things else ""))
    return "\n".join(lines), groups


class Layout:
    """Where the compartments of a box are: cell numbers 1… row by row from the top left."""

    def __init__(self, box, comps: list, size: tuple[int, int] | None):
        self.size = size
        self.cols = size[0] if size else 0
        self.cells: dict[int, set[int]] = {}           # compartment id → its cells
        if size:
            lay = db.grid_layout(box, comps, size) or {"cells": {}}
            for cid, (c, r, w, h) in lay["cells"].items():
                self.cells[cid] = {(y - 1) * self.cols + x for x in range(c, c + w) for y in range(r, r + h)}
        else:
            self.cells = {k["id"]: {i} for i, k in enumerate(comps, 1)}
        self.owner = {n: cid for cid, cells in self.cells.items() for n in cells}

    def first(self, cid: int) -> int:
        return min(self.cells.get(cid) or {0})

    def xy(self, n: int) -> tuple[int, int]:
        return (n - 1) % self.cols + 1, (n - 1) // self.cols + 1

    def rect(self, cells) -> tuple[int, int, int, int] | None:
        """(col, row, width, height) of cells that fill a rectangle; None otherwise."""
        pts = [self.xy(n) for n in cells]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        c, r, w, h = min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
        return (c, r, w, h) if w * h == len(set(pts)) else None


def size_of(box, count: int, found=None) -> tuple[int, int] | None:
    cols, rows = (getattr(found, "columns", 0) or 0, getattr(found, "rows", 0) or 0) if found else (0, 0)
    if cols and rows and 1 <= cols <= 20 and 1 <= rows <= 20 and cols * rows >= count:
        return cols, rows
    return db.grid_of(box, count)


def hint(con, box) -> str:
    """For the AI: the compartments and grid of the box, so it numbers what it sees like the inventory does."""
    if box["kind"] == "thing":
        return ""
    comps = compartments(con, box["id"])
    if not comps:
        return ""
    size = db.grid_of(box, len(comps))
    lay = Layout(box, comps, size)
    named = [f"{lay.first(k['id'])} = {k['name']}" for k in comps if not GENERIC.match(k["name"].strip())]
    wide = ["+".join(map(str, sorted(cells))) for cells in lay.cells.values() if len(cells) > 1]
    if size:
        text = (f"The box has a grid of {size[0]} columns and {size[1]} rows of cells, numbered 1 to {size[0] * size[1]} "
                f"row by row from the top left as seen from the front. Set columns to {size[0]} and rows to {size[1]}. "
                "Its dividers may have been moved: a compartment can cover several cells. List the things per "
                "compartment as 'Compartment N: …' with the cell number; write a compartment covering several cells "
                "once with all its cells joined by '+', like 'Compartment 3+4: …' (two cells wide) or 'Compartment "
                f"3+{3 + size[0]}: …' (two cells high). Empty compartments may be left out.")
        if wide:
            text += f" Stored so far as covering several cells: {', '.join(wide[:40])}."
    else:
        text = (f"The box has {len(comps)} compartments. Set compartments to {len(comps)} and list the things in "
                "each compartment as 'Compartment N: …' with these numbers.")
    if named:
        text += f" Labelled compartments (cell = label): {'; '.join(named[:60])}."
    return text


def stored_in(con, box_id: int, comps: list, lay: Layout) -> list[dict]:
    """The things in a box, loose or in a compartment, also as a second place: one entry per place."""
    places = {k["id"] for k in comps} | {box_id}
    marks = ",".join("?" * len(places))
    rows = con.execute(
        f"SELECT id, name, description, parent_id AS place FROM item WHERE kind='thing' AND parent_id IN ({marks}) "
        f"UNION ALL SELECT i.id, i.name, i.description, s.parent_id FROM stock s JOIN item i ON i.id=s.item_id "
        f"WHERE s.parent_id IN ({marks}) ORDER BY 1", [*places, *places]).fetchall()
    return [{"id": r["id"], "name": r["name"], "description": r["description"], "place": r["place"],
             "cells": sorted(lay.cells.get(r["place"], set())), "compartment": lay.first(r["place"]) if r["place"] != box_id else 0}
            for r in rows]


def seen_in(contents: str, spans: dict[int, list[int]], comps: list, lay: Layout) -> list[dict]:
    """The things of recognised contents with the cells they were seen in ([]: loose in the box)."""
    out: list[dict] = []

    def things(nodes, cells):
        for n in nodes:
            if n["kind"] == "thing":
                out.append({"n": len(out) + 1, "name": n["name"], "quantity": n.get("quantity", ""), "cells": cells,
                            "compartment": cells[0] if cells else 0})
            things(n.get("children", []), cells)

    for n in outline.parse(contents or ""):
        if n["kind"] == "thing":
            things([n], [])
            continue
        m = re.match(r"^\D*(\d+)$", n["name"].strip())
        number = n.get("number") or (int(m.group(1)) if m else 0)
        named = next((k for k in comps if k["name"].casefold() == n["name"].casefold()), None)
        cells = (sorted(lay.cells.get(named["id"], set())) if named else
                 spans.get(number) or ([number] if number >= 1 else []))
        things(n.get("children", []), cells)
    # a board lying across two cells, listed in both: once, in the first
    merged: list[dict] = []
    for s in out:
        prev = merged[-1] if merged else None
        if prev and len(s["cells"]) == 1 and len(prev["cells"]) == 1 and s["name"].casefold() == prev["name"].casefold() \
                and (s["cells"][0] - prev["cells"][0] == 1 and (not lay.cols or s["cells"][0] % lay.cols != 1)):
            continue
        merged.append(s)
    return merged


def target_groups(lay: Layout, photo: list[list[int]], total: int) -> list[set[int]]:
    """The compartments after taking the layout of the photo: what the photo shows as one compartment is one;
    the cells it does not mention stay as they are stored."""
    mentioned = {n for g in photo for n in g}
    groups: list[set[int]] = [set(g) for g in photo]
    for cells in lay.cells.values():
        rest = {n for n in cells if n <= total} - mentioned
        if not rest:
            continue
        if lay.rect(rest):
            groups.append(rest)
        else:
            groups += [{n} for n in rest]
    return sorted(groups, key=min)


def plan(con, box, found, language: str, t, groups: list[list[int]] | None = None) -> dict | None:
    """What changed in a box since it was stored, from a new photo of it: {"changes": [...], "same": n,
    "unseen": [...], "numbering": the photo's numbers fit, "layout": {cols, rows, groups} or None}."""
    box_id = box["id"]
    comps = compartments(con, box_id)
    size = size_of(box, len(comps), found)
    lay = Layout(box, comps, size)
    contents, spans = split_spans(found.contents)
    names = {k["id"]: k["name"] for k in comps} | {box_id: t("loose in the box")}
    stored, seen = stored_in(con, box_id, comps, lay), seen_in(contents, spans, comps, lay)

    def place_name(cells):
        if not cells:
            return names[box_id]
        owners = [lay.owner.get(n) for n in cells]
        word = re.sub(r"\s*\d+$", "", next((names[o] for o in owners if o and GENERIC.match(names[o])), t("Compartment")))
        return names[owners[0]] if len(cells) == 1 and owners[0] else f"{word} {cells_text(cells)}"

    # pairs: the same name first, the AI for the rest
    pairs: dict[int, int] = {}
    taken: set[int] = set()
    twice = {n for n in (s["name"].casefold() for s in seen) if sum(1 for x in seen if x["name"].casefold() == n) > 1}
    for s in seen:
        if s["name"].casefold() in twice:              # a name given to two things: the AI decides which one it is
            continue
        hit = next((x["id"] for x in stored if x["name"].casefold() == s["name"].casefold() and x["id"] not in taken), None)
        if hit:
            pairs[s["n"]] = hit
            taken.add(hit)
    rest_seen = [s for s in seen if s["n"] not in pairs]
    rest_stored = [x for x in stored if x["id"] not in taken]
    if rest_seen and rest_stored:
        try:
            pairs |= ai.reconcile(rest_seen, rest_stored)
        except Exception:
            pass
    changes, same = [], 0
    for s in seen:
        item_id = pairs.get(s["n"])
        if not item_id:
            changes.append({"key": f"new:{s['n']}", "op": "new", "on": True, "name": s["name"], "quantity": s["quantity"],
                            "to_cell": s["compartment"], "to_name": place_name(s["cells"])})
            continue
        places = [x for x in stored if x["id"] == item_id]
        if any(set(x["cells"]) & set(s["cells"]) or (not x["cells"] and not s["cells"]) for x in places):
            same += 1
            continue
        here = places[0]
        changes.append({"key": f"move:{item_id}:{here['place']}", "op": "move", "on": True, "item_id": item_id,
                        "name": here["name"], "seen_as": s["name"], "from": here["place"], "from_name": names.get(here["place"], ""),
                        "to_cell": s["compartment"], "to_name": place_name(s["cells"])})
    for node in outline.parse(outline.labels_only(contents)):
        number = node.get("number") or 0
        cid = lay.owner.get(number)
        label = node["name"].strip()
        if cid and label and label.casefold() != names[cid].casefold() and not GENERIC.match(label):
            changes.append({"key": f"rename:{cid}", "op": "rename", "on": bool(GENERIC.match(names[cid].strip())),
                            "item_id": cid, "name": names[cid], "label": label[:80]})
    # the layout of the photo: cells joined or split
    layout = None
    if size:
        total = size[0] * size[1]
        photo = [g for g in (groups if groups is not None else [spans.get(s["compartment"]) or s["cells"] for s in seen] +
                             [spans[k] for k in spans]) if g and max(g) <= total and lay.rect(g)]
        photo = [sorted(g) for g in {tuple(g) for g in photo}]
        mentioned: set[int] = set()
        clean = []
        for g in sorted(photo, key=len, reverse=True):   # overlapping groups: the larger wins
            if not set(g) & mentioned:
                clean.append(g)
                mentioned |= set(g)
        groups = target_groups(lay, clean, total)
        now = {frozenset(n for n in cells if n <= total) for cells in lay.cells.values()} - {frozenset()}
        if {frozenset(g) for g in groups} != now:
            joined = [cells_text(g) for g in groups if len(g) > 1 and frozenset(g) not in now]
            split = [names[cid] for cid, cells in lay.cells.items() if len(cells) > 1 and frozenset(cells) not in {frozenset(g) for g in groups}]
            layout = {"cols": size[0], "rows": size[1], "groups": [sorted(g) for g in groups]}
            changes.insert(0, {"key": "layout", "op": "layout", "on": not split, "grid": f"{size[0]} × {size[1]}",
                               "joined": joined, "split": split})
    paired = set(pairs.values())
    unseen = [{"id": x["id"], "name": x["name"], "where": names.get(x["place"], "")} for x in stored if x["id"] not in paired]
    moved = sum(1 for ch in changes if ch["op"] == "move")
    # most found things in other compartments than stored: the box was re-sorted (or the photo is turned):
    # nothing that moves things is ticked, one button takes the photo as it is
    numbering = not (moved + same >= 3 and same < 0.6 * (moved + same))
    for ch in changes:
        if ch["op"] in ("move", "layout") and not numbering:
            ch["on"] = False
        if ch["op"] == "new" and unseen:               # perhaps one of those not seen, under another name
            ch["on"] = False
    if not seen and not changes:
        return None
    return {"changes": changes, "same": same, "unseen": unseen, "numbering": numbering, "layout": layout}


def take_layout(con, box, layout: dict, word: str) -> None:
    """The compartments of the box as the photo shows them: cells joined into one compartment (what lay in the
    others goes with it) or split (a new compartment for each cell that is free then)."""
    box_id = box["id"]
    comps = compartments(con, box_id)
    cols, rows = layout["cols"], layout["rows"]
    lay = Layout(box, comps, (cols, rows))
    groups = [set(g) for g in layout["groups"]]
    keeper: dict[int, int] = {}                         # group index → compartment id
    used: set[int] = set()
    for i, g in enumerate(groups):
        candidates = sorted((cid for cid, cells in lay.cells.items() if cells & g and cid not in used),
                            key=lambda cid: (lay.first(cid) != min(g), lay.first(cid)))
        if candidates:
            keeper[i] = candidates[0]
        else:
            keeper[i] = db.create(con, "compartment", f"{word} {min(g)}", box_id)
        used.add(keeper[i])
    for cid, cells in lay.cells.items():
        if cid in used or not cells or min(cells) > cols * rows:
            continue
        home = next(i for i, g in enumerate(groups) if min(cells) in g) if any(min(cells) in g for g in groups) else None
        if home is not None:
            db.merge_into(con, keeper[home], cid)
    db.save_layout(con, box_id, cols, rows, {keeper[i]: lay.rect(g) or (*lay.xy(min(g)), 1, 1) for i, g in enumerate(groups)})


def apply(con, box, data: dict, picked: set[str], word: str, use_template) -> int:
    """Make the ticked changes; the number made."""
    box_id = box["id"]
    done = 0
    if "layout" in picked and data.get("layout"):
        take_layout(con, box, data["layout"], word)
        box = db.item(con, box_id)
        done += 1
    comps = compartments(con, box_id)
    lay = Layout(box, comps, db.grid_of(box, len(comps)))
    inside = {box_id, *(k["id"] for k in comps)}

    def target(cell: int) -> int:
        return lay.owner.get(cell, box_id) if cell else box_id

    for ch in data.get("plan") or []:
        if ch.get("key") not in picked or ch["op"] == "layout":
            continue
        if ch["op"] == "move":
            thing, to = db.item(con, ch.get("item_id", 0)), target(ch.get("to_cell", 0))
            if not thing:
                continue
            if thing["parent_id"] in inside:
                if thing["parent_id"] != to and not db.move(con, thing["id"], to):
                    done += 1
                continue
            row = con.execute(f"SELECT parent_id FROM stock WHERE item_id=? AND parent_id IN ({','.join('?' * len(inside))}) "
                              "ORDER BY parent_id=? DESC LIMIT 1", (thing["id"], *inside, ch.get("from"))).fetchone()
            if row and row["parent_id"] != to and not con.execute(
                    "SELECT 1 FROM stock WHERE item_id=? AND parent_id=?", (thing["id"], to)).fetchone():
                con.execute("UPDATE stock SET parent_id=? WHERE item_id=? AND parent_id=?", (to, thing["id"], row["parent_id"]))
                db.log(con, thing["id"], "moved", db.path_text(con, to, True))
                done += 1
        elif ch["op"] == "new":
            new_id = db.create(con, "thing", ch["name"], target(ch.get("to_cell", 0)), "", db.at_least_one(ch.get("quantity", "")))
            for part in data.get("parts") or []:
                if str(part.get("name", "")).strip().casefold() == ch["name"].strip().casefold():
                    use_template(new_id, part.get("template", ""), part.get("values") or [])
            done += 1
        elif ch["op"] == "rename" and ch.get("item_id") in inside:
            comp = db.item(con, ch["item_id"])
            db.update(con, comp["id"], comp["kind"], ch["label"], comp["description"], comp["quantity"])
            done += 1
    return done

"""A parts list (bill of materials): read it from pasted text or a CSV export and look up where its parts lie.

Text is either a table with a header row (as KiCad, EasyEDA, a spreadsheet … export it: quantity, reference,
value, name, package, part number in any order, separated by comma, semicolon or tab) or plain lines such as
"10x resistor 10k". The inventory is asked with the words of each line; when not all of them are found, with
fewer, and the hit is then only called similar.
"""
from __future__ import annotations

import csv
import io
import re
from itertools import combinations

from . import db, units

MAX_LINES = 300
COLUMNS = {
    "qty": ("qty", "quantity", "qnty", "menge", "anzahl", "stück", "stueck", "stk", "count", "amount", "pcs"),
    "ref": ("reference", "references", "ref", "refs", "designator", "designators", "refdes", "bezeichner", "referenz", "referenzen"),
    "value": ("value", "val", "wert"),
    "name": ("name", "description", "desc", "beschreibung", "bezeichnung", "comment", "part", "bauteil", "teil", "item",
             "artikel", "device", "component", "designation"),
    "package": ("footprint", "package", "case", "gehäuse", "gehaeuse", "bauform"),
    "mpn": ("mpn", "manufacturer part number", "manufacturer part", "mfr part", "mfr part number", "part number", "partnumber",
            "herstellernummer", "artikelnummer", "bestellnummer", "order number", "lcsc", "lcsc part", "supplier part"),
}
_LEAD = re.compile(r"^(\d+)\s*(x|×|\*|stk\.?|stück|pcs\.?)?\s+(\S.*)$", re.I)
_TAIL = re.compile(r"^(.*\S)\s*(?:[x×]\s*(\d+)|\s(\d+)\s*(?:x|×|stk\.?|stück|pcs\.?))$", re.I)


def _column(cell: str) -> str:
    key = " ".join(re.sub(r"[#.:_\-/()]", " ", cell.casefold()).split())
    return next((col for col, names in COLUMNS.items() if key in names), "")


def _number(text: str) -> float | None:
    m = re.search(r"\d+(?:[.,]\d+)?", text or "")
    return float(m.group().replace(",", ".")) if m else None


def _table(lines: list[str]) -> list[dict] | None:
    """The rows of a table with a header row, or None when the text is not one."""
    delimiter = max("\t;,", key=lines[0].count)
    head = [_column(c) for c in next(csv.reader([lines[0]], delimiter=delimiter))]
    if not ({"name", "value", "mpn"} & set(head)) or len([h for h in head if h]) < 2:
        return None
    out = []
    for row in csv.reader(io.StringIO("\n".join(lines[1:])), delimiter=delimiter):
        cells: dict[str, str] = {}
        for col, cell in zip(head, row):
            if col and cell.strip() and col not in cells:
                cells[col] = " ".join(cell.split())
        refs = cells.get("ref", "")
        words = list(dict.fromkeys(w for key in ("name", "value", "package") for w in cells.get(key, "").split()))
        name = " ".join(words) or cells.get("mpn", "")
        if not name:
            continue
        qty = _number(cells.get("qty", "")) or float(len([r for r in re.split(r"[,;\s]+", refs) if r]) or 1)
        out.append({"qty": qty, "name": name, "refs": refs, "mpn": cells.get("mpn", "")})
    return out


def _line(line: str) -> dict | None:
    """"10x resistor 10k", "resistor 10k x10" or just "resistor 10k" (one piece). A leading number that is a
    value ("100 nF capacitor") is not a quantity."""
    text = " ".join(re.sub(r"^\s*[-*•–]\s+", "", line).split())
    if not text:
        return None
    qty = 1.0
    lead, tail = _LEAD.match(text), _TAIL.match(text)
    if lead and (lead.group(2) or not getattr(units.parse(f"{lead.group(1)} {lead.group(3).split()[0]}"), "unit", "")):
        qty, text = float(lead.group(1)), lead.group(3)
    elif tail:
        qty, text = float(tail.group(2) or tail.group(3)), tail.group(1)
    return {"qty": qty, "name": text, "refs": "", "mpn": ""}


def parse(text: str) -> list[dict]:
    """The lines of a parts list: [{qty, name, refs, mpn}]."""
    lines = [l for l in (text or "").replace("\r", "").split("\n") if l.strip()]
    if not lines:
        return []
    rows = _table(lines) if len(lines) > 1 else None
    if rows is None:
        rows = [e for e in (_line(l) for l in lines) if e]
    return rows[:MAX_LINES]


def as_text(rows: list[dict]) -> str:
    """Rows (as the AI reads them from a photo) as a table that parse() reads again, to be corrected by hand."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\n")
    writer.writerow(["Qty", "Name", "Reference"])
    for r in rows:
        writer.writerow([r.get("quantity", "") or "1", " ".join(str(r.get("name", "")).split()), " ".join(str(r.get("reference", "")).split())])
    return out.getvalue().strip()


def _find(con, entry: dict) -> tuple[list[dict], bool]:
    """Things that fit a line and whether all its words were found (else: only similar)."""
    things = lambda query: [h for h in db.search(con, query, limit=6, kinds=("thing",)) if not h["draft"]]
    if entry["mpn"]:
        hits = things(entry["mpn"])
        if hits:
            return hits, True
    words = entry["name"].replace(",", " ").replace(";", " ").split()[:5]
    for n in range(len(words), 0 if len(words) < 3 else 1, -1):
        found: dict[int, dict] = {}
        for combo in combinations(words, n):
            for h in things(" ".join(combo)):
                found.setdefault(h["id"], h)
        if found:
            return list(found.values())[:6], n == len(words)
    return [], False


def _fmt(n: float) -> str:
    return str(int(n)) if n == int(n) else f"{n:.3f}".rstrip("0").rstrip(".")


def locate(con, entries: list[dict]) -> list[dict]:
    """Where the parts of a list lie. Every entry gets hits [{id, name, places: [{path, quantity, code}], have}]
    and a status: ok, short (fewer than needed), similar (not all words found) or missing."""
    out = []
    for e in entries:
        hits, exact = _find(con, e)
        shown = []
        for h in hits[:3 if exact else 5]:
            places, have = [], None
            for s in db.stocks(con, h["id"]):
                q = db.parse_qty(s["quantity"] or "")
                if q:
                    have = (have or 0) + q[1]
                places.append({"path": s["path"], "quantity": s["quantity"],
                               "code": next((p["code"] for p in reversed(s["inside_parts"]) if p["code"]), "")})
            shown.append({"id": h["id"], "name": h["name"], "places": places, "have": have})
        best = shown[0] if shown else None
        status = "missing" if not best else "similar" if not exact else "short" if best["have"] is not None and best["have"] < e["qty"] else "ok"
        out.append({**e, "qty_text": _fmt(e["qty"]), "hits": shown, "status": status})
    return out

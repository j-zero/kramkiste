"""Outline: one line per compartment or thing, indentation means "is inside".

Example:

    Compartment 1: pot 1k linear
    Compartment 2: pot 10k linear; pot 20k linear
    Bag heat shrink
      3x heat shrink tube 6 mm red

The web UI uses this notation, and the AI returns its proposals in it, so every
result can be corrected by hand before it is saved.
"""
from __future__ import annotations

import re

# Leading words that decide the kind of a line. Add words for further languages here.
WORDS = {
    "compartment": ("compartment", "slot", "drawer", "tray", "fach", "schublade", "lade", "einsatz",
                    "regalboden", "regaletage", "boden"),
    "container": ("box", "bag", "bin", "case", "jar", "crate", "pouch", "organizer",
                  "kiste", "tüte", "tuete", "beutel", "kasten", "sortierkasten", "sortimentskasten",
                  "dose", "schachtel", "karton", "glas", "eimer", "koffer", "tasche", "sack"),
    "place": ("room", "shelf", "rack", "cabinet", "cupboard", "basement", "workshop", "garage",
              "attic", "freezer", "fridge", "kitchen", "desk", "wall",
              "building", "house", "shed", "floor", "level", "storey",
              "gebäude", "gebaeude", "haus", "wohnhaus", "gartenhaus", "gartenhäuschen", "gartenhaeuschen",
              "schuppen", "etage", "stockwerk", "geschoss", "ebene", "erdgeschoss", "obergeschoss",
              "untergeschoss", "dachgeschoss",
              "raum", "regal", "schrank", "keller", "werkstatt", "dachboden", "zimmer", "küche",
              "gefrierschrank", "kühlschrank", "kommode", "werkbank", "wand"),
}
KIND_BY_WORD = {w: kind for kind, words in WORDS.items() for w in words}
# "3x screws", "10-12x chicken legs", "ca. 20x nails"
QUANTITY = re.compile(r"^((?:(?:ca\.?|~|≈)\s*)?\d+(?:[.,]\d+)?(?:\s*[-–]\s*\d+(?:[.,]\d+)?)?)\s*(?:x|×|pcs\.?|stk\.?|stück)\s+(.+)$", re.IGNORECASE)


def guess_kind(name: str) -> str:
    first = re.split(r"[\s\d:.,/-]", name.strip().casefold(), maxsplit=1)[0]
    return KIND_BY_WORD.get(first, "thing")


def _leaf(text: str) -> dict:
    text = text.strip()
    m = QUANTITY.match(text)
    if m:
        return {"kind": "thing", "name": m.group(2).strip(), "quantity": m.group(1), "children": []}
    return {"kind": guess_kind(text), "name": text, "quantity": "", "children": []}


LABELLED = re.compile(r"^(\D*?)(\d+)\s*=\s*([^:]+?)\s*(?::(.*))?$")


def labelled(text: str) -> dict | None:
    """"Compartment 3 = M3 screws": compartment number 3 carries a label, which becomes its name.
    Nothing is put into it unless things follow after a colon."""
    m = LABELLED.match(text.strip())
    if not m:
        return None
    return {"kind": "compartment", "name": m.group(3).strip(), "quantity": "", "number": int(m.group(2)),
            "children": parse_things(m.group(4) or "")}


def _line(text: str) -> dict:
    """"Compartment 3: pot 10k; pot 20k" becomes a compartment holding two things."""
    node = labelled(text)
    if node and guess_kind(text) == "compartment":
        return node
    head, sep, rest = text.partition(":")
    if sep and rest.strip() and guess_kind(head) != "thing":
        return {"kind": guess_kind(head), "name": head.strip(), "quantity": "",
                "children": [_leaf(t) for t in rest.split(";") if t.strip()]}
    return _leaf(text)


def parse(text: str) -> list[dict]:
    root: list[dict] = []
    stack: list[tuple[int, list[dict]]] = [(-1, root)]
    for raw in text.replace("\t", "  ").splitlines():
        content = raw.strip().lstrip("-*• ").strip()
        if not content:
            continue
        depth = len(raw) - len(raw.lstrip(" "))
        node = _line(content)
        while len(stack) > 1 and depth <= stack[-1][0]:
            stack.pop()
        stack[-1][1].append(node)
        stack.append((depth, node["children"]))
    _fix(root)
    return root


def _fix(nodes: list[dict]) -> None:
    """A "thing" that holds something is really a container."""
    for n in nodes:
        if n["children"] and n["kind"] == "thing":
            n["kind"] = "container"
        _fix(n["children"])


def empty_compartments(count: int, label: str = "Compartment") -> list[dict]:
    return [{"kind": "compartment", "name": f"{label} {i}", "quantity": "", "children": []}
            for i in range(1, max(0, min(count, 200)) + 1)]


def numbered_compartments(nodes: list[dict], total: int, word: str) -> list[dict]:
    """Compartments 1..total; a parsed node named like "Compartment 7" takes the place of number 7,
    all other nodes follow. This is what the form's compartment editor does in the browser."""
    by_number: dict[int, dict] = {}
    others: list[dict] = []
    for n in nodes:
        m = re.match(r"^\D*(\d+)$", n["name"].strip())
        number = n.get("number") or (int(m.group(1)) if m else 0)
        if 1 <= number <= total and number not in by_number:
            by_number[number] = n
        else:
            others.append(n)
    empty = lambda i: {"kind": "compartment", "name": f"{word} {i}", "quantity": "", "children": []}
    return [by_number.get(i) or empty(i) for i in range(1, total + 1)] + others


def parse_rows(text: str) -> list[dict]:
    """Text of the row editor, "Name: 5x a; b" per line: every row is a compartment, what is listed in
    it are things. Indented lines continue the row above."""
    rows: list[dict] = []
    for raw in (text or "").replace("\t", "  ").splitlines():
        if not raw.strip():
            continue
        line = raw.strip().lstrip("-*• ").strip()
        if raw[0] != " " or not rows:
            head, _sep, rest = line.partition(":")
            rows.append(labelled(line) or {"kind": "compartment", "name": head.strip(), "quantity": "", "children": parse_things(rest)})
        else:
            rows[-1]["children"] += parse_things(line)
    return rows


def parse_things(text: str) -> list[dict]:
    """One object per line or separated by ";": "5x M3 screw". Everything becomes a thing."""
    out = []
    for part in re.split(r"[\n;]+", text or ""):
        part = part.strip().lstrip("-*• ").strip()
        if not part:
            continue
        m = QUANTITY.match(part)
        out.append({"kind": "thing", "name": (m.group(2) if m else part).strip(),
                    "quantity": m.group(1) if m else "", "children": []})
    return out


def labels_only(text: str) -> str:
    """The structure of recognised contents without the things: only the labelled compartments stay
    ("Compartment 3 = M3 screws"). Numbered compartments come from the count."""
    out = []
    for raw in (text or "").splitlines():
        m = LABELLED.match(raw.strip().lstrip("-*• ").strip()) if raw[:1] not in (" ", "\t") else None
        if m:
            out.append(f"{m.group(1)}{m.group(2)} = {m.group(3).strip()}")
    return "\n".join(out)


def count_things(nodes: list[dict]) -> int:
    return sum(1 if n["kind"] == "thing" else count_things(n["children"]) for n in nodes)

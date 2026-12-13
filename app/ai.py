"""Optional AI helpers. The app works without this module being usable: no provider set up simply
means `enabled()` is False.

Providers (AI_PROVIDER, or chosen by the key that is set):
- anthropic: Claude, with ANTHROPIC_API_KEY.
- gemini: Google Gemini (has a free tier), with GEMINI_API_KEY, over Google's OpenAI-compatible endpoint.
- openai: any server that speaks the OpenAI chat completions API: LocalAI, Ollama, OpenClaw, OpenRouter,
  LM Studio, OpenAI itself. AI_BASE_URL (e.g. http://localai:8080/v1), AI_API_KEY if it wants one.
"""
from __future__ import annotations

import base64
import json
import os
import re
from typing import Literal

from pydantic import BaseModel, ValidationError

from . import pinout

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "gemini": "gemini-3.6-flash", "openai": ""}


def _provider() -> str:
    wanted = os.environ.get("AI_PROVIDER", "").strip().lower()
    if wanted in DEFAULT_MODELS:
        return wanted
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    if os.environ.get("AI_BASE_URL"):
        return "openai"
    return ""


PROVIDER = _provider()
MODEL = os.environ.get("AI_MODEL") or DEFAULT_MODELS.get(PROVIDER, "")
EFFORT = os.environ.get("AI_EFFORT", "low")
TIMEOUT = float(os.environ.get("AI_TIMEOUT", "180"))      # local models can be slow

OUTLINE_RULES = """Outline notation for contents (plain text):
- one line per compartment or thing; two spaces of indentation mean "is inside the line above"
- "Compartment 3: thing a; thing b" puts things into a compartment on one line
- a compartment that carries a label or inscription is written "Compartment 3 = text of the label": the label becomes
  its name. Do not list things for a labelled compartment: the label already says what belongs there
- a leading quantity is written as "5x name"
- never list compartments that are empty or unknown: they are covered by the "compartments" count
Use the user's language for the compartment word and all names."""


class AIError(Exception):
    pass


class Structure(BaseModel):
    kind: Literal["place", "container", "compartment", "thing"]
    compartments: int
    name: str
    description: str
    quantity: str
    contents: str


class Part(BaseModel):
    """A thing listed in the contents that fits a template of the inventory."""
    name: str
    template: str
    values: list[str]


class Recognition(BaseModel):
    kind: Literal["place", "container", "compartment", "thing"]
    compartments: int
    contents: str
    name: str
    description: str
    quantity: str
    visible_text: str
    search_terms: list[str]
    tags: list[str]
    values: list[str]
    template: str = ""
    parts: list[Part] = []
    columns: int = 0
    rows: int = 0


class Booking(BaseModel):
    item_id: int
    place_id: int          # where it is taken from or added to; 0: the thing's own (first) place
    delta: float           # negative: taken out, positive: added


class Answer(BaseModel):
    answer: str
    item_ids: list[int]
    bookings: list[Booking] = []


class BomLine(BaseModel):
    quantity: str
    name: str
    reference: str


class BomList(BaseModel):
    lines: list[BomLine]


class Match(BaseModel):
    verdict: Literal["same", "similar", "new"]
    item_id: int
    reason: str


def enabled() -> bool:
    if PROVIDER == "anthropic":
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return False
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False
        return True
    if PROVIDER == "gemini":
        return bool(os.environ.get("GEMINI_API_KEY")) and bool(MODEL)
    if PROVIDER == "openai":
        return bool(os.environ.get("AI_BASE_URL")) and bool(MODEL)
    return False


def label() -> str:
    """What is used, for the footer and the settings: "claude-opus-5-5", "gemini-3.6-flash (Gemini)"."""
    return MODEL if PROVIDER == "anthropic" else f"{MODEL} ({ {'gemini': 'Gemini', 'openai': 'OpenAI-compatible'}.get(PROVIDER, PROVIDER)})"


def _ask(schema: type[BaseModel], system: str, content: list | str):
    if PROVIDER in ("gemini", "openai"):
        return _ask_openai(schema, system, content)
    return _ask_anthropic(schema, system, content)


def _ask_anthropic(schema: type[BaseModel], system: str, content: list | str):
    import anthropic

    client = anthropic.Anthropic()
    try:
        # Server-side fallback: if the model declines, the API retries on a fallback model.
        response = client.beta.messages.parse(
            model=MODEL,
            max_tokens=8000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=system,
            output_config={"effort": EFFORT},
            output_format=schema,
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.AuthenticationError as e:
        raise AIError("The AI service rejected the API key.") from e
    except anthropic.RateLimitError as e:
        raise AIError("The AI service is busy. Try again in a moment.") from e
    except anthropic.APIStatusError as e:
        if "credit balance" in str(e).lower():
            raise AIError("The AI account has no credit left. Add credit in the Anthropic Console.") from e
        raise AIError(f"AI service error ({e.status_code}).") from e
    except anthropic.APIConnectionError as e:
        raise AIError("The AI service is not reachable.") from e
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise AIError("The AI gave no usable answer.")
    return response.parsed_output


# ----------------------------------------------------------- OpenAI-compatible servers (Gemini, LocalAI …)

def _inline_refs(schema: dict) -> dict:
    """The JSON schema of a model with its $defs put in place: several servers (Gemini, llama.cpp
    grammars) do not follow $ref."""
    defs = schema.get("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node
    return walk(schema)


def _openai_content(content: list | str) -> list | str:
    """Anthropic content blocks as OpenAI ones: pictures become data URLs."""
    if isinstance(content, str):
        return content
    out = []
    for block in content:
        if block.get("type") == "image":
            src = block["source"]
            out.append({"type": "image_url", "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}})
        else:
            out.append({"type": "text", "text": block.get("text", "")})
    return out


def _json_in(text: str) -> str:
    """The JSON object in an answer, also when it comes in a ```json fence or with words around it."""
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        return fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if start >= 0 and end > start else text


def _ask_openai(schema: type[BaseModel], system: str, content: list | str):
    """One structured answer from a server with the OpenAI chat completions API. Asks for the JSON schema
    (response_format json_schema); a server that does not know it gets json_object and the schema in the
    instructions. An answer that does not fit the schema is sent back once with the error."""
    import httpx

    if PROVIDER == "gemini":
        base, key = GEMINI_URL, os.environ.get("GEMINI_API_KEY", "")
    else:
        base, key = os.environ.get("AI_BASE_URL", "").rstrip("/"), os.environ.get("AI_API_KEY", "")
    shape = _inline_refs(schema.model_json_schema())
    instructions = (system + "\n\nAnswer with one JSON object only, no other text, following this JSON schema:\n"
                    + json.dumps(shape, ensure_ascii=False))
    messages = [{"role": "system", "content": instructions}, {"role": "user", "content": _openai_content(content)}]
    formats = [{"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": shape}}, {"type": "json_object"}]
    headers = {"Authorization": f"Bearer {key}"} if key else {}

    def post(body: dict) -> httpx.Response:
        try:
            return httpx.post(f"{base}/chat/completions", json=body, headers=headers, timeout=TIMEOUT)
        except httpx.TimeoutException as e:
            raise AIError("The AI service took too long to answer.") from e
        except httpx.HTTPError as e:
            raise AIError("The AI service is not reachable.") from e

    last_error = ""
    for attempt in range(2):
        response = None
        for fmt in formats:
            response = post({"model": MODEL, "messages": messages, "response_format": fmt, "max_tokens": 8000})
            if response.status_code not in (400, 422) or fmt is formats[-1]:
                break                         # a server that does not know json_schema: try json_object
        if response.status_code in (401, 403):
            raise AIError("The AI service rejected the API key.")
        if response.status_code == 429:
            raise AIError("The AI service is busy. Try again in a moment.")
        if response.status_code >= 400:
            raise AIError(f"AI service error ({response.status_code}).")
        try:
            text = response.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise AIError("The AI gave no usable answer.") from e
        try:
            return schema.model_validate_json(_json_in(text))
        except ValidationError as e:
            last_error = str(e)[:1500]
            messages = [*messages, {"role": "assistant", "content": text},
                        {"role": "user", "content": "That does not fit the JSON schema: " + last_error + "\nAnswer again with the corrected JSON object only."}]
    raise AIError("The AI gave no usable answer.")


def structure(text: str, language: str) -> Structure:
    """Turn a free-form description of a box, bag or organizer into structured fields."""
    system = (
        "You help catalogue a home inventory of parts and supplies. The user describes one "
        "storage item (a box, bag, organizer with compartments, shelf, or a single thing) in "
        "loose words. Return it structured.\n"
        "- name: short and searchable, the way one would label the box: after what is in it when the "
        "contents are known (for example 'M3 screws'), not just 'box'\n"
        "- description: remaining details worth keeping; empty if there are none\n"
        "- quantity: only if a count for the item itself is stated\n"
        "- compartments: the total number of compartments the item has (0 if it has none or it is not "
        "stated). Compartments are numbered 1..N by the app, so do not list empty ones.\n"
        "- contents: what is inside, in the outline notation below (with a count where countable, for example 'Compartment 2: 12x potentiometer 10k'); empty if nothing is stated. "
        "Only list compartments or things whose contents are stated. If values "
        "are listed for compartments, put one per compartment in the given order and repeat the "
        "shared words in each name so every line can be found on its own "
        "(for example 'pot 10k linear').\n\n"
        f"{OUTLINE_RULES}\n\nWrite all output text in {language}. Do not invent details."
    )
    return _ask(Structure, system, text)


MAX_PHOTOS = 6


def recognize(images: list[tuple[bytes, str]], language: str, text: str = "", value_names: list[str] | None = None,
              templates: list[dict] | None = None, tags: list[str] | None = None) -> Recognition:
    """Look at one or more photos of the same object, storage item, place or label."""
    system = (
        "You help catalogue a home inventory (electronic parts, hardware, tools, household "
        "supplies, frozen food). You get one or more photos of the SAME subject, for example "
        "from different angles, a close-up of a label, or an overview and details: an object, "
        "a box, bag or organizer, a shelf or room, or a label or handwritten note. Combine all "
        "photos into one answer. The user may add a note; trust it over your guess.\n"
        "- kind: thing (a single item or a pile of identical ones), container (box, bag, jar, "
        "organizer), compartment, or place (shelf, cabinet, freezer, room)\n"
        "- name: short, specific, searchable (type plus the key value or size). For a container, "
        "place or compartment name it after what is in it (for example 'M3 screws', 'USB and HDMI "
        "cables'), not just 'box'; for mixed contents use a short general term\n"
        "- description: further details you can actually see (markings, colour, dimensions)\n"
        "- quantity: a count if several identical pieces are visible, otherwise empty\n"
        "- columns, rows: if the compartments form a regular grid, the number of columns and rows as seen in the photo "
        "(columns times rows equals compartments; number the compartments row by row from the top left); otherwise 0 and 0\n"
        "- compartments: total number of compartments of a container (count the visible ones), 0 if none; "
        "the app numbers them 1..N, so never list empty compartments in contents\n"
        "- contents: only for container or place: what can be seen inside or on it, in the outline "
        "notation below; empty for a thing or if nothing can be made out\n"
        "- visible_text: text readable in the photos, transcribed exactly (labels, handwriting, "
        "part numbers, dates); empty if none. If the photos mainly show a label, also use that "
        "text as the name.\n"
        "- search_terms: 3 to 8 single words or values someone would have used when storing "
        "the same or a similar item, including synonyms\n"
        "- tags: 1 to 4 short lowercase keywords for filtering (category, use, material, for example "
        "'electronics', 'fastener', '3d printing'); no part numbers. Use existing tags listed below when they fit, exactly as written\n"
        "- values: measurable or readable properties as 'Name: value' strings (for example "
        "'Resistance: 10 kOhm', 'Length: 20 mm', 'Thread: M4'); only what is visible or printed, empty list if none\n\n"
        "Rules for contents: a compartment with a readable label (sticker, handwriting, embossed text) is listed as "
        "'Compartment N = label' without things, also when it is empty; an unlabelled empty compartment is never listed and never gets a thing such as 'empty'; every "
        "compartment appears once (two compartments never share a name: add its position if labels repeat); write a "
        "count only for pieces you can actually count.\n"
        "- template: if the object itself fits one of the templates listed below, its name exactly as listed, otherwise "
        "empty. Then name its values exactly like the template does and use a listed option when one fits.\n"
        "- parts: only for a container or place: one entry for every thing in contents that fits a template: name "
        "(exactly as written in contents, without the count), template and its values as 'Name: value' strings; "
        "empty list if no template fits\n\n"
        f"{OUTLINE_RULES}\n\n"
        + (("Templates of this inventory:\n" + "\n".join(
            "- " + t["name"] + ": " + "; ".join(f["name"] + (" [unit " + f["unit"] + "]" if f.get("unit") else "") + (" (" + " | ".join(f["options"][:12]) + ")" if f["options"] else "")
                                               for f in t["fields"][:15]) for t in templates[:40]) + "\n\n") if templates else "")
        + (("Tags of this inventory: " + "; ".join(tags[:80]) + "\n\n") if tags else "")
        + (("Names for values that already exist in this inventory (use exactly such a name when a value fits it, "
            "instead of inventing a synonym): " + "; ".join(value_names[:60]) + "\n\n") if value_names else "") +
        f"Write name, description, contents and search_terms in {language}. Say only what the photos "
        "support; if unsure what the object is, describe it plainly instead of guessing a part number."
    )
    content: list = []
    for number, (image, media_type) in enumerate(images[:MAX_PHOTOS], 1):
        if len(images) > 1:
            content.append({"type": "text", "text": f"Photo {number}:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": media_type,
                                                    "data": base64.standard_b64encode(image).decode()}})
    note = f"\nNote from the user: {text.strip()[:2000]}" if text.strip() else ""
    content.append({"type": "text", "text": "Catalogue this." + note})
    return _ask(Recognition, system, content)


def read_bom(images: list[tuple[bytes, str]], language: str) -> list[dict]:
    """Read a parts list (bill of materials) from photos or screenshots: [{quantity, name, reference}]."""
    system = (
        "You read a bill of materials (parts list) from one or more photos or screenshots: a printed or "
        "handwritten list, a table in a kit manual, the parts table of a schematic, an order confirmation. "
        "Return one entry per part line, in the order of the list.\n"
        "- quantity: the number of pieces as written; '1' if none is given\n"
        "- name: the part the way one would search for it in an inventory: type, value, size or package and "
        "part number as written (for example 'resistor 10k 0805', 'NE5532 DIP-8', 'M3x12 screw'). Copy values "
        f"and part numbers exactly; write the type of part in {language}\n"
        "- reference: reference designators such as 'R1, R2' if the list has them, otherwise empty\n"
        "Skip headings, prices, totals and suppliers. Do not invent lines; if the photos show no parts list, "
        "return no lines."
    )
    content: list = []
    for image, media_type in images[:MAX_PHOTOS]:
        content.append({"type": "image", "source": {"type": "base64", "media_type": media_type,
                                                    "data": base64.standard_b64encode(image).decode()}})
    content.append({"type": "text", "text": "Read this parts list."})
    return [l.model_dump() for l in _ask(BomList, system, content).lines if l.name.strip()]


class PinoutReading(BaseModel):
    name: str = ""                  # the part or board the picture is about
    pinout: str = ""


def read_pinout(images: list[tuple[bytes, str]], language: str, hint: str = "") -> PinoutReading:
    """Read a pinout diagram (a picture from the maker, a datasheet page, a photo of a board with printed pin
    names) into the text form of app/pinout.py."""
    system = ("You turn a pinout diagram into text: a maker's pinout picture, a datasheet page with the pin "
              "assignment, or a photo of a board or chip with its pin names printed on it. Read every pin you can see, "
              "in order, with all functions the picture gives it, and the board's size, connectors, buttons, LEDs and "
              "chips. Write it in this form: " + pinout.FORMAT + " Copy names exactly as printed. If the picture shows "
              "the top and the underside, write both. name: the part or board as printed in the picture. Leave pinout "
              f"empty if the pictures show no pins. Write the note in {language}.")
    content: list = []
    for image, media_type in images[:MAX_PHOTOS]:
        content.append({"type": "image", "source": {"type": "base64", "media_type": media_type,
                                                    "data": base64.standard_b64encode(image).decode()}})
    content.append({"type": "text", "text": "Read this pinout." + (f" It is: {hint.strip()[:200]}" if hint.strip() else "")})
    return _ask(PinoutReading, system, content)


def match(found: Recognition, candidates: list[dict], language: str) -> Match:
    """Decide whether a recognised object is already in the inventory."""
    system = (
        "A photographed object was described, and the inventory was searched for candidates. "
        "Decide where the object belongs.\n"
        "- verdict 'same': one candidate is the same kind of part (same type and value), so the "
        "object belongs with it; item_id is that candidate\n"
        "- verdict 'similar': no identical part, but a candidate holds closely related things and "
        "is a sensible place to put it; item_id is that candidate\n"
        "- verdict 'new': nothing fits; item_id is 0\n"
        f"- reason: one short sentence in {language}\n"
        "Only use ids from the candidate list."
    )
    lines = "\n".join(
        f"id {c['id']} | {c['kind']} | {c['path'] + ' › ' if c['path'] else ''}{c['name']}"
        + (f" | {c['description'][:120]}" if c["description"] else "")
        for c in candidates
    )
    text = (
        f"Object: {found.name}\nDetails: {found.description}\n"
        f"Text on it: {found.visible_text}\n\nCandidates:\n{lines}"
    )
    result = _ask(Match, system, text)
    if result.item_id not in {c["id"] for c in candidates}:
        return Match(verdict="new", item_id=0, reason=result.reason)
    return result


class BoxCompartment(BaseModel):
    width: int             # cells it covers in its row
    label: str             # readable label on it, else empty
    things: list[str]      # "2x name"; empty list for an empty compartment


class BoxRow(BaseModel):
    compartments: list[BoxCompartment]


class BoxView(BaseModel):
    rows: list[BoxRow]


def box_rows(images: list[tuple[bytes, str]], language: str, columns: int, rows: int, known: list[str], note: str = "") -> BoxView:
    """A photo of a box whose dividers sit on a grid of columns x rows cells: every row from the top, its
    compartments from left to right with their width in cells, label and things."""
    system = (
        f"You see a photo of a sorting box with a grid of {columns} columns and {rows} rows of cells. Its dividers can be "
        "moved, so a compartment covers one or more neighbouring cells of its row. Describe the box row by row from the "
        "top of the photo; in every row its compartments from left to right:\n"
        f"- width: the number of cells it covers; the widths of one row add up to exactly {columns}. Judge them by the "
        "slots for dividers along the walls, which mark every cell\n"
        "- label: text of a label stuck or written on it, else empty\n"
        "- things: what lies in it, one entry per kind of thing, '2x name' when you can count several; empty for an "
        "empty compartment. Empty compartments are listed too, so the widths add up\n"
        f"Give exactly {rows} rows. Name things short and specific (type, board, value)"
        + (". These things are stored in this box; when you are sure a thing is one of them (printed name, distinctive "
           "board), call it exactly by that name, but use every name at most once and describe all other things "
           "plainly (type, colour, connector):\n- " + "\n- ".join(known[:120]) if known else "") + f"\nWrite the names in {language}."
    )
    content: list = []
    for image, media_type in images[:MAX_PHOTOS]:
        content.append({"type": "image", "source": {"type": "base64", "media_type": media_type,
                                                    "data": base64.standard_b64encode(image).decode()}})
    content.append({"type": "text", "text": "Describe the compartments." + (f"\nNote from the user: {note.strip()[:2000]}" if note.strip() else "")})
    return _ask(BoxView, system, content)


class Pairing(BaseModel):
    seen: int              # number of the thing on the photo
    item_id: int           # the stored thing it is; 0: none of them


class Pairings(BaseModel):
    pairs: list[Pairing]


def reconcile(seen: list[dict], stored: list[dict]) -> dict[int, int]:
    """Which of the things seen on a photo of a box are which of the things stored in it: {seen number: item id}.
    seen: [{"n", "name", "compartment"}], stored: [{"id", "name", "compartment", "description"}]. A stored
    thing is given to one seen thing at most; one that is not there is left out."""
    system = (
        "A box with compartments was photographed again. You get the things recognised on the photo (numbered, with "
        "the compartment they were seen in) and the things stored in the box (with their id and the compartment they "
        "are stored in). Pair each seen thing with the stored thing it is.\n"
        "- the same thing: the same kind of part or board, also when the names differ in wording, language or detail "
        "(\"ESP32-C3 Super Mini\" is \"ESP32-C3 SuperMini Entwicklungsboard\"); a similar but different part is not\n"
        "- the compartment helps when two stored things look alike, but things may have been moved: never pair "
        "only because the compartment is the same\n"
        "- each stored id at most once; item_id 0 for a seen thing that is none of the stored ones\n"
        "Return one pair for every seen thing."
    )
    text = ("Seen on the photo:\n" + "\n".join(
        f"{s['n']} | compartment {s['compartment'] or '-'} | {s['name']}" for s in seen)
        + "\n\nStored in the box:\n" + "\n".join(
        f"id {s['id']} | compartment {s['compartment'] or '-'} | {s['name']}" + (f" | {s['description'][:100]}" if s.get("description") else "")
        for s in stored))
    result = _ask(Pairings, system, text)
    ids, numbers = {s["id"] for s in stored}, {s["n"] for s in seen}
    out: dict[int, int] = {}
    taken: set[int] = set()
    for p in result.pairs:
        if p.seen in numbers and p.seen not in out and p.item_id in ids and p.item_id not in taken:
            out[p.seen] = p.item_id
            taken.add(p.item_id)
    return out


def answer(question: str, listing: str, language: str) -> Answer:
    """Answer a question about the inventory from a listing of its items."""
    system = (
        "You answer questions about a home inventory and turn reports of taking things out or putting them in "
        "into bookings. Below the message you get the inventory as lines "
        "'id | kind | name | quantity | where it lies | values | tags | stock'; stock lists the places of a thing "
        "as 'place_id: quantity @ path'. Answer only from these lines.\n"
        "- bookings: only when the message reports that things were taken out, used up, added or bought "
        "(e.g. 'took two 10k lin pots', 'used 3 M4 screws', '5 more AA batteries'); one entry per thing, "
        "delta negative for taking out, positive for adding; place_id from its stock list, the place with enough "
        "quantity, or 0 if it has only one place; never guess when several things fit equally well: then no "
        "booking, ask in the answer which one is meant. For plain questions: no bookings\n"
        "- with bookings, answer says in one short sentence what will be booked\n"
        "- every item, box, compartment or place you mention in answer is written as a link [its name](#id) with its "
        "id from the list, e.g. [Potentiometer 10 kΩ](#11) in [Fach 1](#40); paths are lists of 'name#id'\n"
        "- answer: short and direct, with place and quantity where they matter; if nothing fits, say so plainly "
        "and mention the closest thing if there is one\n"
        "- item_ids: ids of the items the answer is about, most relevant first, at most 8; empty if none\n"
        f"Write the answer in {language}. Never invent items, places or quantities."
    )
    result = _ask(Answer, system, f"Question: {question.strip()[:500]}\n\nInventory:\n{listing}")
    return result


# ------------------------------------------------- web search: facts and datasheets of a thing (fact source "AI web search")

class WebItem(BaseModel):
    title: str
    manufacturer: str = ""
    description: str = ""
    values: list[str] = []          # "Name: value"
    datasheet_url: str = ""
    image_url: str = ""
    page_url: str = ""
    pinout: str = ""                # chips and boards: pin assignment in the text form of app/pinout.py


class WebFacts(BaseModel):
    items: list[WebItem] = []


def web_search_possible() -> bool:
    return enabled() and PROVIDER in ("anthropic", "gemini")


def web_lookup(query: str, language: str) -> WebFacts:
    """Search the web for a product or part: manufacturer, short description, key values, a direct link to its
    datasheet or manual (PDF) and a product picture. Claude uses its web search tool, Gemini Google Search."""
    if not web_search_possible():
        raise AIError("Web search needs Claude or Gemini as AI.")
    system = ("You look up products and parts for a home inventory. Search the web, prefer the manufacturer's site and "
              "well-known distributors. Answer in " + language + " with one JSON object only, no other text: "
              '{"items": [{"title": str, "manufacturer": str, "description": str (2-3 sentences), '
              '"values": ["Name: value", ...] (at most 12 key values with units), "datasheet_url": str (direct link to the '
              'datasheet, manual or spec sheet, PDF if there is one), "image_url": str (direct link to a product picture), '
              '"page_url": str (the product page), "pinout": str}]}. At most 3 items, the best match first. Only give URLs you actually '
              "found; leave a field empty if unsure. No items if nothing fits. "
              "pinout only for a microcontroller, chip, module or development board, taken from its datasheet or the "
              "maker's pinout diagram, else empty, as text in this form: " + pinout.FORMAT + " Never guess pins: leave "
              "pinout empty if you did not find them.")
    prompt = f"Find facts about: {query}"
    text = _web_gemini(system, prompt) if PROVIDER == "gemini" else _web_anthropic(system, prompt)
    try:
        return WebFacts.model_validate_json(_json_in(text))
    except ValidationError as e:
        raise AIError("The AI gave no usable answer.") from e


def _web_anthropic(system: str, prompt: str) -> str:
    import anthropic

    client = anthropic.Anthropic()
    messages: list = [{"role": "user", "content": prompt}]
    try:
        for _turn in range(4):
            response = client.beta.messages.create(
                model=MODEL, max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                system=system, output_config={"effort": EFFORT},
                tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 5}],
                messages=messages)
            if response.stop_reason != "pause_turn":          # a long search pauses: send it back to go on
                break
            messages = [*messages, {"role": "assistant", "content": response.content}]
    except anthropic.AuthenticationError as e:
        raise AIError("The AI service rejected the API key.") from e
    except anthropic.RateLimitError as e:
        raise AIError("The AI service is busy. Try again in a moment.") from e
    except anthropic.APIStatusError as e:
        raise AIError(f"AI service error ({e.status_code}).") from e
    except anthropic.APIConnectionError as e:
        raise AIError("The AI service is not reachable.") from e
    if response.stop_reason == "refusal":
        raise AIError("The AI gave no usable answer.")
    return "".join(b.text for b in response.content if b.type == "text")


def _web_gemini(system: str, prompt: str) -> str:
    import httpx

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}]}
    try:
        r = httpx.post(url, json=body, headers={"x-goog-api-key": os.environ.get("GEMINI_API_KEY", "")}, timeout=TIMEOUT)
    except httpx.TimeoutException as e:
        raise AIError("The AI service took too long to answer.") from e
    except httpx.HTTPError as e:
        raise AIError("The AI service is not reachable.") from e
    if r.status_code in (401, 403):
        raise AIError("The AI service rejected the API key.")
    if r.status_code == 429:
        raise AIError("The AI service is busy. Try again in a moment.")
    if r.status_code >= 400:
        raise AIError(f"AI service error ({r.status_code}).")
    try:
        parts = r.json()["candidates"][0]["content"]["parts"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise AIError("The AI gave no usable answer.") from e
    return "".join(p.get("text", "") for p in parts)


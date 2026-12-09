"""Optional AI helpers (Claude). The app works without this module being usable:
no API key or no `anthropic` package simply means `enabled()` is False.
"""
from __future__ import annotations

import base64
import os
from typing import Literal

from pydantic import BaseModel

MODEL = os.environ.get("AI_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("AI_EFFORT", "low")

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
    category: str = ""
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


class Match(BaseModel):
    verdict: Literal["same", "similar", "new"]
    item_id: int
    reason: str


def enabled() -> bool:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def _ask(schema: type[BaseModel], system: str, content: list | str):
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
              templates: list[dict] | None = None, categories: list[str] | None = None) -> Recognition:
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
        "'electronics', 'fastener', '3d printing'); no part numbers\n"
        "- values: measurable or readable properties as 'Name: value' strings (for example "
        "'Resistance: 10 kOhm', 'Length: 20 mm', 'Thread: M4'); only what is visible or printed, empty list if none\n\n"
        "Rules for contents: a compartment with a readable label (sticker, handwriting, embossed text) is listed as "
        "'Compartment N = label' without things, also when it is empty; an unlabelled empty compartment is never listed and never gets a thing such as 'empty'; every "
        "compartment appears once (two compartments never share a name: add its position if labels repeat); write a "
        "count only for pieces you can actually count.\n"
        "- template: if the object itself fits one of the templates listed below, its name exactly as listed, otherwise "
        "empty. Then name its values exactly like the template does and use a listed option when one fits.\n"
        "- category: only for a thing: its category, a short general group such as 'Resistors', 'Screws' or 'Glue'. "
        "Use one of the existing categories listed below when one fits, exactly as written; otherwise a new short one. "
        "Empty for containers and places.\n"
        "- parts: only for a container or place: one entry for every thing in contents that fits a template: name "
        "(exactly as written in contents, without the count), template and its values as 'Name: value' strings; "
        "empty list if no template fits\n\n"
        f"{OUTLINE_RULES}\n\n"
        + (("Templates of this inventory:\n" + "\n".join(
            "- " + t["name"] + ": " + "; ".join(f["name"] + (" [unit " + f["unit"] + "]" if f.get("unit") else "") + (" (" + " | ".join(f["options"][:12]) + ")" if f["options"] else "")
                                               for f in t["fields"][:15]) for t in templates[:40]) + "\n\n") if templates else "")
        + (("Categories of this inventory: " + "; ".join(categories[:80]) + "\n\n") if categories else "")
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

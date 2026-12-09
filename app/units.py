"""Values with units: "10k", "10 kΩ", "10000 Ohm" and "4k7" are numbers in a main unit (Ω, F, m, g ...).

A value is kept as text, but every value that can be read gets its number in the main unit next to it,
so "1000 Ohm" finds "1 kΩ", and it is shown in one form: the number between 1 and 1000 with an SI
prefix ("4.7 kΩ", "100 nF", "16 mm")."""
from __future__ import annotations

import re
from dataclasses import dataclass

PREFIXES = {"p": 1e-12, "n": 1e-9, "µ": 1e-6, "m": 1e-3, "c": 1e-2, "": 1.0, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
_PREFIX_ALIASES = {"u": "µ", "μ": "µ", "K": "k"}
SHOWN_PREFIXES = ["p", "n", "µ", "m", "", "k", "M", "G", "T"]

# Main units that take a prefix; for each the spellings that are read as it.
UNITS = {
    "Ω": ("Ω", "ω", "ohm", "ohms", "Ohm"), "F": ("F", "f", "farad"), "H": ("H", "henry"), "V": ("V", "v", "volt"),
    "A": ("A", "amp", "ampere"), "W": ("W", "w", "watt"), "Hz": ("Hz", "hz", "HZ"), "m": ("m", "meter", "metre"),
    "g": ("g", "gram"), "s": ("s", "sec"), "l": ("l", "L", "liter", "litre"), "Ah": ("Ah", "ah", "AH"),
    "Wh": ("Wh", "wh"), "VA": ("VA", "va"), "B": ("B", "byte"), "Pa": ("Pa",), "N": ("N",), "J": ("J",),
}
_ALIAS = {alias.casefold() if alias.lower() in ("ohm", "ohms", "farad", "henry", "volt", "amp", "ampere", "watt",
                                                  "meter", "metre", "gram", "sec", "liter", "litre", "byte") else alias: unit
          for unit, aliases in UNITS.items() for alias in aliases}
# Units that are numbers of their own and take no prefix: they are read, but not converted.
PLAIN_UNITS = ("%", "°C", "°", "dB", "mm²", "AWG", "pcs", "Stk", "U/min", "rpm")

_NUMBER = r"(\d+/\d+|\d+(?:[.,]\d+)?)"
_PLAIN = re.compile(rf"^{_NUMBER}(.*)$")
_RNOTE = re.compile(r"^(\d+)([pnuµμmkKMGR])(\d+)(.*)$")         # 4k7 = 4.7 k, 2R2 = 2.2, 4n7 = 4.7 n


@dataclass
class Amount:
    value: float        # in the main unit
    unit: str           # main unit, "" without one
    shown: str          # the value as it is shown
    prefixed: bool      # written with a prefix or a unit (not just a bare number)


def _unit_of(text: str) -> tuple[float, str] | None:
    """"kΩ" -> (1000, "Ω"), "mm" -> (0.001, "m"), "Ω" -> (1, "Ω"); None if it is not a unit we know."""
    t = text.strip()
    if not t:
        return None
    unit = _lookup(t)
    if unit:
        return 1.0, unit
    head, rest = _PREFIX_ALIASES.get(t[0], t[0]), t[1:]
    if head in PREFIXES and head and rest:
        unit = _lookup(rest)
        if unit:
            return PREFIXES[head], unit
    return None


def _lookup(text: str) -> str | None:
    # exact spelling first ("m" is metre, "M" is not a unit); words like "Ohm" in any case
    return _ALIAS.get(text) or (_ALIAS.get(text.casefold()) if len(text) >= 3 else None)


def _number(text: str) -> float:
    if "/" in text:
        a, b = text.split("/")
        return int(a) / int(b) if int(b) else 0.0
    return float(text.replace(",", "."))


def fmt(value: float, unit: str) -> str:
    """10000, "Ω" -> "10 kΩ"; 0.016, "m" -> "16 mm"; 0, "F" -> "0 F"."""
    if value == 0 or unit not in UNITS:
        return f"{_num(value)} {unit}".strip()
    if unit == "Ah" and abs(value) < 100:                            # batteries are counted in mAh
        return f"{_num(value * 1000)} mAh"
    best = ""
    for p in SHOWN_PREFIXES:
        if abs(value) / PREFIXES[p] >= 1:
            best = p
    if not best and abs(value) < 1:
        best = "p"
    return f"{_num(value / PREFIXES[best])} {best}{unit}"


def _num(x: float) -> str:
    text = f"{x:.4g}"
    if "e" in text:
        text = f"{x:.6f}".rstrip("0").rstrip(".")
    return text


def parse(text: str, hint: str = "") -> Amount | None:
    """Read a value; hint is the unit of the field ("Ω", "kΩ", "mm"), used when the value has none.
    None if the text is not a number with a known unit or prefix (then it is kept as typed)."""
    raw = " ".join((text or "").split())
    if not raw:
        return None
    compact = raw.replace(" ", "")
    hinted = _unit_of(hint) if hint.strip() else None
    m = _RNOTE.match(compact)
    if m:
        whole, mark, frac, rest = m.groups()
        prefix = "" if mark == "R" else _PREFIX_ALIASES.get(mark, mark)
        number = float(f"{whole}.{frac}") * PREFIXES[prefix]
        unit = _unit_of(rest) if rest else None
        if rest and not unit:
            return None
        base = unit[1] if unit else (hinted[1] if hinted else ("Ω" if mark == "R" else ""))
        number *= unit[0] if unit else 1.0
        return Amount(number, base, fmt(number, base) if base else compact, True)
    m = _PLAIN.match(compact)
    if not m:
        return None
    number_text, rest = m.groups()
    number = _number(number_text)
    fraction = "/" in number_text
    if any(rest == u or rest.casefold() == u.casefold() for u in PLAIN_UNITS):
        return Amount(number, "", f"{number_text} {rest}", True)
    if rest == "":
        if hinted:
            value = number * hinted[0]
            return Amount(value, hinted[1], f"{number_text} {hint.strip()}" if fraction else fmt(value, hinted[1]), False)
        return Amount(number, "", number_text, False)
    prefix = _PREFIX_ALIASES.get(rest, rest)
    if prefix in PREFIXES and prefix and prefix != "c":             # "10k": a prefix, the unit is the field's
        if hint.strip() and not hinted:
            return None
        base = hinted[1] if hinted else ""
        value = number * PREFIXES[prefix]
        return Amount(value, base, fmt(value, base) if base else f"{number_text}{prefix}", True)
    unit = _unit_of(rest)
    if not unit or (hinted and hinted[1] != unit[1]):
        return None
    value = number * unit[0]
    return Amount(value, unit[1], f"{number_text} {rest}" if fraction else fmt(value, unit[1]), True)


def field_option(value: float, field_unit: str) -> str:
    """A value as a suggestion of a template field, in the unit of the field: 4700 in "Ω" -> "4.7k",
    0.016 in "mm" -> "16"."""
    hinted = _unit_of(field_unit)
    if not hinted:
        return _num(value)
    factor, base = hinted
    if factor != 1.0:
        return _num(value / factor)
    shown = fmt(value, base)                                         # "4.7 kΩ"
    number, _sp, rest = shown.partition(" ")
    return number + rest[: -len(base)] if rest.endswith(base) else number


def unit_list() -> list[str]:
    """Units offered when a field or value gets a unit."""
    out = []
    for unit in UNITS:
        out.append(unit)
    return out + list(PLAIN_UNITS[:4])

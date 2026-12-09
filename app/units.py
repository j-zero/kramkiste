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

# The units an inventory starts with (the user edits them on the units page, kept in the table unit_def):
# name, takes SI prefixes (k, m, µ ...), other spellings that are read as it.
BUILTIN = [
    ("Ω", True, "ω, ohm, ohms"), ("F", True, "f, farad"), ("H", True, "henry"), ("V", True, "v, volt"),
    ("A", True, "amp, ampere"), ("W", True, "w, watt"), ("Hz", True, "hz"), ("m", True, "meter, metre"),
    ("g", True, "gram"), ("s", True, "sec"), ("l", True, "L, liter, litre"), ("Ah", True, "ah"), ("Wh", True, "wh"),
    ("VA", True, "va"), ("B", True, "byte"), ("Pa", True, ""), ("N", True, ""), ("J", True, ""),
    ("%", False, ""), ("°C", False, ""), ("°", False, ""), ("dB", False, ""), ("mm²", False, ""), ("AWG", False, ""),
    ("Stk", False, "pcs, Stück"), ("U/min", False, "rpm"),
]
# Units that are converted: name, other spellings, 1 of it equals factor x unit (+ offset, for °F).
BUILTIN_CONVERTED = [
    ("Zoll", '", in, inch, inches, Zoll', 2.54, "cm", 0.0), ("ft", "Fuß, foot, feet, '", 30.48, "cm", 0.0),
    ("lb", "lbs, pound", 453.59237, "g", 0.0), ("oz", "ounce", 28.349523, "g", 0.0),
    ("°F", "F°", 5 / 9, "°C", -160 / 9),
]

# Spoken names of the units (translated; a name typed on the units page wins)
DEFAULT_LABELS = {
    "Ω": "Ohm", "F": "Farad", "H": "Henry", "V": "Volt", "A": "Ampere", "W": "Watt", "Hz": "Hertz", "m": "Metre",
    "g": "Gram", "s": "Second", "l": "Litre", "Ah": "Ampere-hour", "Wh": "Watt-hour", "VA": "Volt-ampere", "B": "Byte",
    "Pa": "Pascal", "N": "Newton", "J": "Joule", "%": "Percent", "°C": "Degree Celsius", "°": "Degree (angle)",
    "dB": "Decibel", "mm²": "Square millimetre", "AWG": "American Wire Gauge", "Stk": "Pieces",
    "U/min": "Revolutions per minute", "Zoll": "Inch", "ft": "Foot", "lb": "Pound", "oz": "Ounce", "°F": "Degree Fahrenheit",
}
PREFIX_NAMES = {"p": "pico", "n": "nano", "µ": "micro", "m": "milli", "c": "centi", "k": "kilo", "M": "mega", "G": "giga", "T": "tera"}
# prefixed units that are offered as suggestions of their own
COMMON_PREFIXED = ["mm", "cm", "kΩ", "MΩ", "µF", "nF", "pF", "mA", "mAh", "mV", "kg", "ml"]

UNITS: dict[str, tuple[str, ...]] = {}      # units with prefixes: name -> spellings
PLAIN_UNITS: tuple[str, ...] = ()           # units without prefixes (numbers of their own: %, °C ...)
_ALIAS: dict[str, str] = {}                 # spelling -> unit with prefixes
_PLAIN_ALIAS: dict[str, str] = {}           # spelling -> unit without prefixes
CONVERTED: dict[str, tuple[float, str, float]] = {}     # converted unit -> (factor to the main unit, main unit, offset)
_CONV_ALIAS: dict[str, str] = {}            # spelling -> converted unit


def split_aliases(text: str) -> list[str]:
    return [a.strip() for a in (text or "").replace(";", ",").split(",") if a.strip()]


def configure(defs: list[tuple]) -> None:
    """Take the units of the inventory: (name, takes prefixes, other spellings[, factor, unit, offset]); with a
    factor and a unit it is converted: 1 Zoll = 2.54 cm."""
    global UNITS, PLAIN_UNITS
    _ALIAS.clear()
    _PLAIN_ALIAS.clear()
    _CONV_ALIAS.clear()
    CONVERTED.clear()
    UNITS = {}
    plain = []
    later = []
    for name, si, aliases, *conv in defs:
        spellings = (name, *split_aliases(aliases))
        if conv and conv[0] and (conv[1] or "").strip():
            later.append((name, spellings, float(conv[0]), conv[1].strip(), float(conv[2] or 0) if len(conv) > 2 else 0.0))
            continue
        if si:
            UNITS[name] = spellings
        else:
            plain.append(name)
        target = _ALIAS if si else _PLAIN_ALIAS
        for a in spellings:
            target.setdefault(a, name)
            if len(a) >= 3:                     # words such as "Ohm" are read in any case
                target.setdefault(a.casefold(), name)
    PLAIN_UNITS = tuple(plain)
    for _round in range(3):                     # a converted unit may refer to another converted unit
        for name, spellings, factor, of, offset in list(later):
            target = _unit_of(of) if of not in CONVERTED else (CONVERTED[of][0], CONVERTED[of][1])
            if target is None and of in CONVERTED:
                target = CONVERTED[of][:2]
            if not target:
                continue
            CONVERTED[name] = (factor * target[0], target[1], offset)
            for a in spellings:
                _CONV_ALIAS.setdefault(a, name)
                if len(a) >= 3:
                    _CONV_ALIAS.setdefault(a.casefold(), name)
            later.remove((name, spellings, factor, of, offset))




def _conv(text: str) -> str | None:
    return _CONV_ALIAS.get(text) or _CONV_ALIAS.get(text.casefold())


def converted_with(base: str) -> bool:
    """Is there a converted unit for this main unit (lengths when Zoll exists)? Then a search allows 1 % play."""
    return any(b == base for _f, b, _o in CONVERTED.values())


def approx(value: float | None, base: str) -> str:
    """The value in its main unit, shown next to a converted one: "≈ 6.35 mm"."""
    if value is None or not base:
        return ""
    return "≈ " + (fmt(value, base) if base in UNITS else f"{_num(value)} {base}")


def _with_unit(number_text: str, name: str) -> str:
    return f"{number_text}{name}" if name in ('"', "'") else f"{number_text} {name}"

_NUMBER = r"(\d+/\d+|\d+(?:[.,]\d+)?)"
_PLAIN = re.compile(rf"^{_NUMBER}(.*)$")
_RNOTE = re.compile(r"^(\d+)([pnuµμmkKMGR])(\d+)(.*)$")         # 4k7 = 4.7 k, 2R2 = 2.2, 4n7 = 4.7 n


@dataclass
class Amount:
    value: float        # in the main unit
    unit: str           # main unit, "" without one
    shown: str          # the value as it is shown
    prefixed: bool      # written with a prefix or a unit (not just a bare number)
    converted: bool = False     # written in a converted unit (1/4 Zoll): shown as written, with the main unit next to it


def _unit_of(text: str) -> tuple[float, str] | None:
    """"kΩ" -> (1000, "Ω"), "mm" -> (0.001, "m"), "Ω" -> (1, "Ω"); None if it is not a unit we know."""
    t = text.strip()
    if not t:
        return None
    if _plain(t):
        return 1.0, _plain(t)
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


def _plain(text: str) -> str | None:
    return _PLAIN_ALIAS.get(text) or _PLAIN_ALIAS.get(text.casefold())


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
    hint_conv = _conv(hint.strip()) if hint.strip() else None
    mixed = re.match(r"^(\d+) (\d+)/(\d+) ?(.*)$", raw)              # 1 1/4"
    if mixed:
        whole, a, b, rest = mixed.groups()
        number = int(whole) + (int(a) / int(b) if int(b) else 0)
        return _converted_amount(number, f"{whole} {a}/{b}", rest.strip(), hint, hint_conv)
    compact = raw.replace(" ", "")
    hinted = _unit_of(hint) if hint.strip() and not hint_conv else None
    if hint_conv:
        hinted = CONVERTED[hint_conv][:2]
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
    if _conv(rest) or (rest == "" and hint_conv):
        return _converted_amount(number, number_text, rest, hint, hint_conv)
    plain = _plain(rest) if rest else None
    if plain:                                                       # "5 %", "20 Stück" -> "20 Stk"
        if hinted and hinted[1] != plain:
            return None
        return Amount(number, plain, f"{number_text} {plain}", True)
    if rest == "":
        if hinted:
            value = number * hinted[0]
            return Amount(value, hinted[1], f"{number_text} {hint.strip()}" if fraction else fmt(value, hinted[1]), False)
        return Amount(number, "", number_text, False)
    prefix = _PREFIX_ALIASES.get(rest, rest)
    if prefix in PREFIXES and prefix and prefix != "c":             # "10k": a prefix, the unit is the field's
        if (hint.strip() and not hinted) or (hinted and hinted[1] not in UNITS):
            return None
        base = hinted[1] if hinted else ""
        value = number * PREFIXES[prefix]
        return Amount(value, base, fmt(value, base) if base else f"{number_text}{prefix}", True)
    unit = _unit_of(rest)
    if not unit or (hinted and hinted[1] != unit[1]):
        return None
    value = number * unit[0]
    return Amount(value, unit[1], f"{number_text} {rest}" if fraction else fmt(value, unit[1]), True)


def _converted_amount(number: float, number_text: str, rest: str, hint: str, hint_conv: str | None) -> Amount | None:
    """A value in a converted unit (1/4", 3 ft, 70 °F): kept as written, its number in the main unit."""
    name = _conv(rest) if rest else hint_conv
    if not name:
        if not rest:
            hinted = _unit_of(hint) if hint.strip() else None
            return Amount(number * hinted[0], hinted[1], fmt(number * hinted[0], hinted[1]), False) if hinted else Amount(number, "", number_text, False)
        unit = _unit_of(rest)
        if not unit:
            return None
        return Amount(number * unit[0], unit[1], fmt(number * unit[0], unit[1]) if unit[1] in UNITS else _with_unit(number_text, unit[1]), True)
    factor, base, offset = CONVERTED[name]
    if hint.strip():
        hinted = CONVERTED[hint_conv][:2] if hint_conv else _unit_of(hint)
        if not hinted or hinted[1] != base:                       # a length in a field of lengths only
            return None
    return Amount(number * factor + offset, base, _with_unit(number_text, name), True, True)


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
    return [*UNITS, *PLAIN_UNITS]


configure(BUILTIN + [(n, False, a, f, u, o) for n, a, f, u, o in BUILTIN_CONVERTED])

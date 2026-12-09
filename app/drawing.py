"""Drawings of things from their values, defined per template as SVG with placeholders.

A drawing is a Jinja template rendered in a sandbox: it sees only the values of the thing and the helpers
below, no files, no database, no Python internals. The result is served as image/svg+xml and shown with
<img>, so a browser never runs scripts in it either.
"""
from __future__ import annotations

import math

from jinja2 import TemplateError
from jinja2.sandbox import SandboxedEnvironment

MAX_OUTPUT = 256 * 1024


class _Env(SandboxedEnvironment):
    MAX_RANGE = 2000            # loops stay small


_env = _Env(autoescape=True, trim_blocks=True, lstrip_blocks=True)


class DrawingError(Exception):
    pass


def _digits(number, count: int = 2):
    """Significant digits and the power of ten: 220 -> digits [2, 2], exponent 1 (22 × 10¹);
    the code is the digits followed by the exponent, as printed on parts: "221", for 100000 "104"."""
    try:
        number = float(number)
    except (TypeError, ValueError):
        return None
    count = max(1, min(int(count), 6))
    if number <= 0 or math.isnan(number) or math.isinf(number):
        return None
    exponent = math.floor(math.log10(number)) - (count - 1)
    mantissa = round(number / 10 ** exponent)
    if mantissa >= 10 ** count:                 # 9.995 rounded up to 10.0
        mantissa //= 10
        exponent += 1
    digits = [int(d) for d in str(mantissa).zfill(count)]
    return {"digits": digits, "ziffern": digits, "exponent": exponent,
            "code": "".join(map(str, digits)) + (str(exponent) if exponent >= 0 else "")}


_PREFIX = [(1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p")]


def _si(number, unit: str = "", digits: int = 3) -> str:
    """4700 -> "4.7k", 1e-7 with "F" -> "100nF"."""
    try:
        number = float(number)
    except (TypeError, ValueError):
        return ""
    if number == 0:
        return f"0{unit}"
    for factor, prefix in _PREFIX:
        if abs(number) >= factor * 0.9995:
            value = number / factor
            return f"{value:.{digits}g}{prefix}{unit}"
    return f"{number:.{digits}g}{unit}"


def _rkm(number, digits: int = 2) -> str:
    """RKM code (IEC 60062): the letter takes the place of the decimal point: 4.7 -> "4R7", 4700 -> "4K7",
    220 -> "220R", 1000000 -> "1M0"."""
    try:
        number = float(number)
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    for factor, letter in ((1e9, "G"), (1e6, "M"), (1e3, "K"), (1, "R")):
        if number >= factor * 0.9995 or letter == "R":
            x = number / factor
            if x < 1:                                             # 0.47 -> R47
                return letter + f"{x:.{max(2, digits)}g}".partition(".")[2]
            whole = str(int(x))
            places = max(0, max(2, digits) - len(whole))           # significant digits after the point
            frac = f"{x:.{places}f}".partition(".")[2].rstrip("0") if places else ""
            if not frac and len(whole) == 1 and letter != "R":
                frac = "0"                                        # 1M0, 4K0
            return f"{whole}{letter}{frac}"
    return ""


def render(source: str, values: list[dict]) -> str:
    """values: [{name, value, num}] of one thing. Returns the SVG text or raises DrawingError."""
    by_name = {v["name"].casefold(): v for v in values}

    def find(names):
        for n in names:
            v = by_name.get(str(n).casefold())
            if v:
                return v
        return None

    def value(*names):
        v = find(names)
        return v["num"] if v and v["num"] is not None else None

    def text(*names):
        v = find(names)
        return v["value"] if v else ""

    helpers = {"value": value, "wert": value, "text": text, "digits": _digits, "ziffern": _digits,
               "si": _si, "rkm": _rkm, "floor": math.floor, "ceil": math.ceil, "log10": math.log10,
               "min": min, "max": max, "round": round, "abs": abs}
    try:
        out = _env.from_string(source).render(**helpers).strip()
    except (TemplateError, ArithmeticError, TypeError, ValueError, KeyError, IndexError, AttributeError) as e:
        raise DrawingError(f"{type(e).__name__}: {e}") from e
    if len(out) > MAX_OUTPUT:
        raise DrawingError("The drawing is too large.")
    start = out.find("<svg")
    if start < 0:
        raise DrawingError("The result has no <svg> element.")
    out = out[start:]
    if "xmlns=" not in out[:300]:
        out = out.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    return out


def error_svg(message: str) -> str:
    from markupsafe import escape
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 60"><rect width="300" height="60" rx="6" fill="#3a2a2a"/>'
            f'<text x="10" y="35" font-family="sans-serif" font-size="11" fill="#f08080">{escape(message[:120])}</text></svg>')

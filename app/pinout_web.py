"""Pinouts from open collections on the web, turned into the pinout text of app/pinout.py.

- CircuitBase (circuitbase.tech): boards with pin functions, CC BY 4.0
- esp32pin (esp32pin.com, github FelixKunzJr/ESPPinoutWebsite): ESP32 and ESP8266 boards, MIT
- Wokwi boards (github wokwi/wokwi-boards): boards with the place of every pin in mm
- STM32 database (github librepcb/stm-db): every STM8/STM32 chip with its package, from STM32CubeMX

Each is asked live (nothing of theirs is part of Kramkiste); lists and files are kept an hour in memory.
"""
from __future__ import annotations

import json
import re
import time

PITCH = 2.54
CACHE_SECONDS = 3600
_cache: dict[str, tuple[float, object]] = {}

CIRCUITBASE = "https://circuitbase.tech/data/v1/pinouts/"
ESP32PIN = "https://cdn.jsdelivr.net/gh/FelixKunzJr/ESPPinoutWebsite@main/"
ESP32PIN_LIST = "https://data.jsdelivr.com/v1/packages/gh/FelixKunzJr/ESPPinoutWebsite@main?structure=flat"
WOKWI = "https://cdn.jsdelivr.net/gh/wokwi/wokwi-boards@main/boards/"
WOKWI_LIST = "https://data.jsdelivr.com/v1/packages/gh/wokwi/wokwi-boards@main?structure=flat"
STMDB = "https://raw.githubusercontent.com/librepcb/stm-db/master/data/"
STMDB_LIST = "https://api.github.com/repos/librepcb/stm-db/git/trees/master?recursive=1"   # too big for jsDelivr


def _fetch(url: str, text: bool = False):
    """GET with a cache; JSON (or the text). Raises sources.SourceError when the site cannot be reached."""
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    import httpx

    from .sources import TIMEOUT, USER_AGENT, SourceError
    try:
        r = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True)
    except httpx.HTTPError as e:
        raise SourceError("not reachable") from e
    if r.status_code == 404:
        return None
    if r.status_code >= 400:
        raise SourceError(f"error {r.status_code}")
    try:
        value = r.text if text else r.json()
    except ValueError as e:
        raise SourceError("no usable answer") from e
    _cache[url] = (time.time(), value)
    return value


def _files(listing_url: str, folder: str, suffix: str) -> list[str]:
    """Names of the files in a folder of a GitHub repository (through jsDelivr), without folder and suffix."""
    data = _fetch(listing_url) or {}
    return [f["name"][len(folder):-len(suffix)] for f in data.get("files", [])
            if f["name"].startswith(folder) and f["name"].endswith(suffix) and "/" not in f["name"][len(folder):-len(suffix)]]


# ------------------------------------------------- which board a query means

STOP = {"board", "boards", "dev", "development", "entwicklungsboard", "mikrocontroller", "microcontroller", "modul",
        "module", "platine", "mit", "with", "und", "and", "the", "der", "die", "das", "von", "rev", "v", "pin", "mikrocontrollerboard"}


def _words(text: str) -> list[str]:
    text = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", (text or "").casefold().replace("-", " ").replace("_", " "))
    return [w for w in re.findall(r"[a-z0-9]+", text) if w not in STOP]


def _joined(text: str) -> str:
    return "".join(re.findall(r"[a-z0-9]", (text or "").casefold()))


# makers and sellers: a query need not name them (ESP32-S3-Zero is Waveshare's)
MAKERS = {"aitewinrobot", "waveshare", "seeed", "studio", "lolin", "wemos", "doit", "elegoo", "adafruit", "sparkfun",
          "espressif", "raspberry", "arduino", "st", "m5stack", "stmicroelectronics", "pi", "bbc", "nodemcu"}
# variant words a query may leave out (the Arduino Nano is the "Nano Classic")
OPTIONAL = {"classic", "amica", "cp", "2102", "esp", "8266", "30", "38"}
# the chip alone names no board ("ESP32 Entwicklungsboard" is not the Elegoo ESP32)
CHIP = {"esp", "32", "8266", "stm", "rp", "2040", "2350", "nrf", "atmega", "328"}


VERSION = re.compile(r"\b(?:rev\.?|r|v)\s?\d+(?:\.\d+)*\b", re.IGNORECASE)
ESP_VARIANT = re.compile(r"esp32[-_ ]?([schp]\d+)")       # ESP32-S3 is not an ESP32, nor an ESP32-C3


def best(query: str, entries: list[tuple[str, object]], most: int = 2) -> list[object]:
    """The entries the query names: every word of the name is in the query, but makers and variant words
    (Waveshare, Classic, v3) may be missing. The best ones only: words missing count against, so "Raspberry Pi
    Pico" is not the Pico 2, "ESP32-C3 Super Mini" not the XIAO ESP32-C3."""
    asked, joined = _words(query), _joined(query)
    asked_versions = {re.search(r"\d+", v).group() for v in VERSION.findall(query)}
    scored = []
    for name, value in entries:
        core = VERSION.sub(" ", name)                # "Rev3", "R3", "V1", "v3.0" need not be named
        words, name_joined = _words(core), _joined(core)
        if not words:
            continue
        found = [w for w in words if w in asked or (len(w) > 3 and w in joined)]
        missing = [w for w in words if w not in found]
        if any(w not in MAKERS and w not in OPTIONAL for w in missing):
            continue
        if not any(w not in MAKERS and w not in CHIP and len(w) > 1 for w in found):
            continue
        if set(ESP_VARIANT.findall(name.casefold())) != set(ESP_VARIANT.findall(query.casefold())):
            continue
        versions = {re.search(r"\d+", v).group() for v in VERSION.findall(name)}
        if versions and asked_versions and not versions & asked_versions:      # the Uno R4 is not the Uno R3
            continue
        back = sum(1 for w in asked if w in words or (len(w) > 1 and w in name_joined))
        scored.append((len(found) + back - 2 * len(missing), len(words), name, value))
    if not scored:
        return []
    top = max(sc[0] for sc in scored)
    return [sc[3] for sc in sorted((sc for sc in scored if sc[0] == top), key=lambda sc: (sc[1], sc[2]))[:most]]


# ------------------------------------------------- shared helpers for the text

def _row(pins: list[tuple[float, str]]) -> list[str]:
    """Pins of one side, as (place along the side in mm, line), in order, with '-' lines for the free places
    between them. The first line is the start offset."""
    pins = sorted(pins)
    lines = []
    for (a, _), (b, line) in zip([(pins[0][0] - PITCH, "")] + pins[:-1], pins, strict=True):
        free = round((b - a) / PITCH - 1, 1)
        if lines and free >= 0.2:
            whole, part = int(free), round(free - int(free), 1)
            lines += ["-"] * min(whole, 20) + ([f"- {part}"] if part >= 0.2 else [])
        lines.append(line)
    return lines


def _pin_line(label: str, name: str, functions: list[str]) -> str:
    label, name = (label or "").strip(), (name or "").strip()
    funcs = [f for f in dict.fromkeys(f.strip() for f in functions) if f and f not in (name, label)]
    if not name:
        name, label = label, ""
    head = f"{label}: {name}" if label and label != name else name
    return " / ".join([head, *funcs[:5]])


# ------------------------------------------------- CircuitBase

def circuitbase(query: str) -> list[dict]:
    index = _fetch(CIRCUITBASE + "index.json") or {}
    boards = best(query, [(b["name"], b) for b in index.get("boards", [])] + [(b["slug"], b) for b in index.get("boards", [])])
    out = []
    for b in list({b["slug"]: b for b in boards}.values())[:2]:
        data = _fetch(CIRCUITBASE + f"{b['slug']}.json")
        if data:
            out.append({"name": b["name"], "maker": b.get("manufacturer") or "", "mcu": b.get("mcu") or "",
                        "url": b.get("canonicalUrl") or "", "text": circuitbase_text(data)})
    return out


def _cb_function(cap: dict) -> str:
    kind, signal, sub = cap.get("type") or "", cap.get("signal") or "", cap.get("subsystem") or ""
    if kind in ("gpio", "gnd", "power", "input") or not (signal or sub):
        return "PWM" if kind == "pwm" else ""
    if kind in ("adc", "dac") or signal.startswith(("ADC", "DAC", "TOUCH")):
        return signal or sub
    return f"{sub} {signal}".strip() if sub and sub not in signal else signal


def circuitbase_text(data: dict) -> str:
    groups: dict[str, list[dict]] = {}
    for p in data.get("pins", []):
        groups.setdefault(p.get("header") or "pins", []).append(p)
    sides = {g: g for g in groups if g in ("left", "right", "top", "bottom")}
    rest = [g for g in groups if g not in sides]
    rest.sort(key=lambda g: -len(groups[g]))
    for g in rest:                                   # the two longest rows to the sides, the others below
        side = next((s for s in ("left", "right") if s not in sides.values()), "bottom")
        sides[g] = side
    lines = ["package: board"]
    if rest:
        lines.append("note: pin rows as CircuitBase lists them, not their place on the board")
    for side in ("left", "right", "top", "bottom"):
        rows = [g for g in groups if sides[g] == side]
        if not rows:
            continue
        lines.append(f"[{side}]")
        for i, g in enumerate(rows):
            if i:
                lines.append("-")
            for p in sorted(groups[g], key=lambda p: p.get("pinNumber") or 0):
                name = p.get("mcuPin") or ""
                label = p.get("label") or ""
                if name in ("GND", "VCC", "5V", "3V3", "3.3V", "VIN") or name == label:
                    name, label = label, ""
                funcs = [_cb_function(c) for c in p.get("capabilities", [])]
                lines.append(_pin_line(label, name, funcs))
    return "\n".join(lines)


# ------------------------------------------------- esp32pin

ESP_FAMILY = {"esp32": "ESP32_", "esp32wrover": "ESP32_", "esp32s2": "S2_", "esp32s3": "S3_", "esp32c3": "C3_",
              "esp32c6": "C6_", "esp32c5": "C5_", "esp32h2": "H2_", "esp8266": "ESP12F_"}
ESP_SHOWN = re.compile(r"^(ADC\d_CH\d+|TOUCH\d+|DAC_?\d|U0TXD|U0RXD|MTCK|MTDI|MTMS|MTDO|USB_D[+-]|XTAL_32K_[PN])$")


def _esp_gpio_names() -> dict[str, dict[int, list[str]]]:
    """GPIO number -> its names, for each family, from the chip data of esp32pin (Espressif's KiCad libraries)."""
    text = _fetch(ESP32PIN + "src/data/chips/generated.ts", text=True) or ""
    out: dict[str, dict[int, list[str]]] = {}
    current = ""
    for line in text.splitlines():
        m = re.match(r"export const (\w+)_PINS\b", line)
        if m:
            current = m.group(1) + "_"
            continue
        m = re.search(r"\{\s*gpio:\s*(\d+),\s*names:\s*\[([^\]]*)\]", line)
        if m and current:
            for family, prefix in ESP_FAMILY.items():
                if current.startswith(prefix):
                    names = out.setdefault(family, {}).setdefault(int(m.group(1)), [])
                    names += [n for n in re.findall(r'"([^"]+)"', m.group(2)) if n not in names]
    return out


def esp32pin(query: str) -> list[dict]:
    ids = [i for i in _files(ESP32PIN_LIST, "/contrib/boards/", ".board.json") if i != "example"]
    boards = []
    for i in ids:
        data = _fetch(ESP32PIN + f"contrib/boards/{i}.board.json")
        if data:
            boards.append((data.get("name") or i, data))
            boards.append((i, data))
    out = []
    for data in list({d["id"]: d for d in best(query, boards)}.values())[:2]:
        out.append({"name": data.get("name") or data["id"], "maker": "", "mcu": (data.get("baseChip") or "").upper(),
                    "url": "https://esp32pin.com", "text": esp32pin_text(data, _esp_gpio_names().get(data.get("baseChip") or "", {}))})
    return out


def esp32pin_text(data: dict, names: dict[int, list[str]]) -> str:
    over = data.get("overrides") or {}
    usb = data.get("usbEdge")
    lines = ["package: board"]
    if usb in ("top", "bottom"):
        lines.append(f"note: USB at the {usb}, seen from above")
    if data.get("antenna"):
        lines.append(f"part: antenna @ {'bottom' if usb == 'top' else 'top'}")
    front: dict[str, list[str]] = {}
    back: dict[str, list[str]] = {}
    for side, pins in (data.get("headers") or {}).items():
        if side not in ("left", "right", "top", "bottom") or not isinstance(pins, list):
            continue
        for p in pins:
            target = back if p.get("isBacksidePad") else front
            where = "pads" if p.get("isSurfacePad") else side
            if "gpio" in p:
                n = int(p["gpio"])
                label = (over.get(str(n)) or {}).get("label") or ""
                funcs = [x for x in names.get(n, []) if ESP_SHOWN.match(x)]
                target.setdefault(where, []).append(_pin_line(label, f"GPIO{n}", funcs))
            else:
                target.setdefault(where, []).append(p.get("label") or "-")
    for view, sides in (("", front), ("[back]", back)):
        if sides and view:
            lines.append(view)
        for side in ("left", "right", "top", "bottom", "pads"):
            if sides.get(side):
                lines += [f"[{side}]", *sides[side]]
    return "\n".join(lines)


# ------------------------------------------------- Wokwi boards

def _loose_json(text: str):
    """board.json of Wokwi: JSON with comments and trailing commas."""
    text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or "", text, flags=re.DOTALL)
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", text))


def wokwi(query: str) -> list[dict]:
    ids = _files(WOKWI_LIST, "/boards/", "/board.json")
    found = best(query, [(i.replace("-", " "), i) for i in ids])
    out = []
    for i in found[:2]:
        text = _fetch(WOKWI + f"{i}/board.json", text=True)
        if not text:
            continue
        try:
            data = _loose_json(text)
        except ValueError:
            continue
        if not data.get("pins"):
            continue
        out.append({"name": data.get("name") or i, "maker": "", "mcu": (data.get("mcu") or "").upper(),
                    "url": f"https://github.com/wokwi/wokwi-boards/tree/main/boards/{i}", "text": wokwi_text(data)})
    return out


def _wokwi_name(target: str) -> str:
    m = re.fullmatch(r"power\((\d+(?:\.\d+)?)\)", target or "")
    if m:
        return {"3": "3V3", "3.3": "3V3"}.get(m.group(1), m.group(1) + "V")
    return target or ""


def wokwi_text(data: dict) -> str:
    """Pins in a column (same x) make the left or right row, pins in a line (same y) the top or bottom row: the
    outermost of each side. Everything else (test pads, inner rows) goes under [pads]."""
    w, h = float(data.get("width") or 0), float(data.get("height") or 0)
    pins = []
    for label, p in data["pins"].items():
        if label.startswith("$"):                    # an inner connection of the simulator, no pin
            continue
        target = p.get("target", "") or ""
        if isinstance(target, list):                 # a pin on several nets: its first
            target = str(target[0]) if target else ""
        label = label.split(".")[0]
        power = target.startswith("power(") or target in ("GND", "")
        line = label if power or target == label else _pin_line(label, target, [])
        pins.append((float(p.get("x", 0)), float(p.get("y", 0)), line))
    key = lambda v: round(v * 2) / 2                                   # same row within half a millimetre
    w = w or max((x for x, _y, _l in pins), default=0)
    h = h or max((y for _x, y, _l in pins), default=0)
    inward = {"left": 1, "right": -1, "top": 1, "bottom": -1}

    def lines_of(values: list[float], low: str, high: str, middle: float) -> dict[str, float]:
        """The outermost line of at least three pins on each half, and the one a pitch further in."""
        count: dict[float, int] = {}
        for v in values:
            count[key(v)] = count.get(key(v), 0) + 1
        full = [k for k, n in count.items() if n >= 3]
        out = {low: min((k for k in full if k < middle), default=None), high: max((k for k in full if k >= middle), default=None)}
        for side in (low, high):
            if out[side] is not None:
                out[side + "_in"] = next((k for k in full if abs(k - (out[side] + inward[side] * PITCH)) <= 0.6), None)
        return {k: v for k, v in out.items() if v is not None}

    # first the columns (left, right), then rows (top, bottom) among the pins left over
    side_x = lines_of([x for x, _y, _l in pins], "left", "right", w / 2)
    sides: dict[str, list[tuple[float, str]]] = {}
    rest = []
    for x, y, line in pins:
        side = next((sd for sd, c in side_x.items() if key(x) == c), None)
        if side:
            sides.setdefault(side, []).append((y, line))
        else:
            rest.append((x, y, line))
    side_y = lines_of([y for _x, y, _l in rest], "top", "bottom", h / 2)
    for x, y, line in rest:
        side = next((sd for sd, r in side_y.items() if key(y) == r), None)
        if side:
            sides.setdefault(side, []).append((x, line))
        else:
            sides.setdefault("pads", []).append((y, line))
    lines = ["package: board"]
    if w and h:
        lines.append(f"size: {w:.1f} x {h:.1f} mm")
    for side in ("left", "left_in", "right", "right_in", "top", "top_in", "bottom", "bottom_in"):
        row = sides.get(side)
        if row:
            start = min(a for a, _ in row)              # where the first pin sits
            lines.append(f"[{side.replace('_in', ' inner')} {max(start, 0):.1f}]")
            lines += _row(row)
    if sides.get("pads"):
        lines += ["[pads]", *[line for _a, line in sorted(sides["pads"])]]
    return "\n".join(lines)


# ------------------------------------------------- STM8 / STM32 chips (librepcb/stm-db)

def _stm_refs(query: str) -> list[str]:
    """Part numbers of STM chips in the query ("STM32F103C8T6")."""
    return [w.upper() for w in re.findall(r"\bSTM(?:8|32)[A-Z0-9]{3,}", (query or "").upper())]


def _stm_fits(file: str, ref: str) -> bool:
    """STM32F103C8Tx (x: any) is the file of STM32F103C8T6 and of STM32F103C8."""
    n = min(len(file), len(ref))
    return n >= len(file) - 2 and all(a == "x" or a == b for a, b in zip(file[:n], ref[:n], strict=True))


def stmdb(query: str) -> list[dict]:
    asked = _stm_refs(query)
    if not asked:
        return []
    tree = (_fetch(STMDB_LIST) or {}).get("tree", [])
    files = [f["path"][5:-5] for f in tree if f["path"].startswith("data/") and f["path"].endswith(".json")]
    out = []
    for ref in asked[:2]:
        fitting = [f for f in files if _stm_fits(f, ref)]
        fitting.sort(key=lambda f: (f.count("x"), f))
        for f in fitting[:1]:
            data = _fetch(STMDB + f + ".json")
            if data:
                out.append({"name": data["names"].get("rpn") or f, "maker": "STMicroelectronics", "mcu": data["names"].get("name", f),
                            "url": f"https://github.com/librepcb/stm-db/blob/master/data/{f}.json", "text": stmdb_text(data),
                            "facts": _stm_facts(data)})
    return out


def _stm_facts(data: dict) -> list[tuple[str, str]]:
    info, silicon = data.get("info") or {}, data.get("silicon") or {}
    facts = [("Core", silicon.get("core", "")), ("Flash", f"{info['flash']} KB" if info.get("flash") else ""),
             ("RAM", f"{info['ram']} KB" if info.get("ram") else ""), ("Clock", f"{info['frequency']} MHz" if info.get("frequency") else "")]
    v = info.get("voltage") or {}
    if v.get("min") and v.get("max"):
        facts.append(("Supply voltage", f"{v['min']} – {v['max']} V"))
    return [(k, val) for k, val in facts if val]


def _stm_package(name: str) -> str:
    m = re.match(r"([A-Z]+?)(\d+)$", name or "")
    return f"{m.group(1)}-{m.group(2)}" if m else (name or "chip")


def stmdb_text(data: dict) -> str:
    lines = [f"package: {_stm_package(data.get('package', ''))}"]
    for p in sorted(data.get("pinout", []), key=lambda p: int(p["position"]) if str(p.get("position", "")).isdigit() else 9999):
        name = (p.get("name") or "").split("-")[0]
        funcs = [s for s in p.get("signals", []) if s != "GPIO"]
        lines.append(_pin_line(str(p.get("position") or ""), name, funcs))
    return "\n".join(lines)

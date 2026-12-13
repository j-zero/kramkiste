"""Pinouts of microcontrollers, chips and boards: kept as plain text at the thing, drawn as SVG.

The text is what the fact search brings (the built-in list below, the AI web search, a photo of a pinout read
by the AI) and what the user can correct:

    package: DIP-28
    note: notch at the top
    1: PC6 / RESET
    2: PD0 / RXD / D0
    …

A chip lists its pins by number; the package says how they sit (DIP, SOIC … on two sides, QFP, QFN … on four,
counted counter-clockwise from pin 1 top left). A board lists its pins by where they are, seen from above:
[left] and [right] from top to bottom, [top] and [bottom] from left to right, [pads] for pads on the face
(test points, the second row of a castellated module). [back] switches to the underside, seen from below,
with the same sections ([back], then [left] … or [back pads]). A double row of pins (a 2 × 20 header) has
its second row, the one further in from the edge, under [left inner] ([right inner], [top inner] …), counted
the same way as the outer row.

A board is drawn to scale when its size is given; the pins then sit 2.54 mm apart (or "pitch: 2.0"), centred
on their side unless the section says where the first one is ("[top 18.8]": 18.8 mm from the left edge).
A line "-" leaves one place free in a row of pins, "- 0.6" a part of one. Parts on the board ("part:") are
drawn too: at an edge ("top", "bottom left" = on the bottom edge, to the left; "left top" = on the left edge,
at the top), in the middle ("center") or at a point in mm from the top left corner ("5, 11"), optionally
with their size ("7x7"):

    package: board
    size: 18 x 23.5 mm
    part: usb-c @ top
    part: button BOOT @ 5, 11
    part: jst BAT @ bottom right
    [left]
    5V
    29: GP29 / ADC3
    [right]
    0: GP0 / SPI0 RX / I2C0 SDA / UART0 TX
    [back]
    part: chip RP2040 7x7 @ center
    [pads]
    GP17 / UART0 RX

Parts: usb-c, micro-usb, mini-usb, usb-a, usb-b, barrel (DC jack), jst (battery), qwiic (JST-SH), sd,
antenna, button, led, chip, module, crystal; anything else is drawn as a box with its name.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from markupsafe import escape

# how the AI is told to write a pinout (web search, photo of a pinout)
FORMAT = (
    "One pin per line as 'label: NAME / function / function' (label: the pin number or the mark printed next to it; "
    "leave it out with its colon if there is none). Names as the maker writes them (GP0, PB5, GPIO21, 3V3, GND), "
    "functions short (ADC0, SPI0 RX, I2C0 SDA, UART0 TX, PWM). "
    "A chip: first the line 'package: DIP-28' (or SOIC-8, TQFP-32, QFN-32 …), then all pins by number. "
    "A board or module: first 'package: board', 'size: <width> x <height> mm' as seen in the drawing (the real size "
    "if known) and 'note: <how it lies, e.g. USB at the top, seen from above>'. Then the pins under the lines "
    "[left], [right] (each from top to bottom) and [top], [bottom] (each from left to right). Pins in a row are "
    "2.54 mm apart; write 'pitch: 2.0' if they are closer, '[left 4.2]' if the first pin of a side is 4.2 mm from "
    "the top (from the left for top and bottom), a line '-' for a free place in a row (or '- 0.6' for part of one). "
    "A double row of pins: the outer row (at the edge) under [left] …, the row next to it under [left inner] "
    "([right inner], [top inner], [bottom inner]), in the same order. "
    "Pads on the face of the board go under [pads]. The underside, seen from below, under [back], then its "
    "sections ([back] [left] … or [back pads]). "
    "Parts that can be seen, one per line before the pins of their side: 'part: <kind> <label> <W>x<H> @ <where>' "
    "with kind usb-c, micro-usb, mini-usb, usb-a, usb-b, barrel, jst (battery connector), qwiic, sd, antenna, button, "
    "led, chip, module or crystal; label and size (mm) optional; where: an edge with a position along it "
    "('top', 'bottom left', 'left top'), 'center', or 'x, y' in mm from the top left corner. Include connectors "
    "(USB, battery, Qwiic), buttons, LEDs and the main chip or module."
)

MAX_TEXT = 20000
MAX_PINS = 300
MAX_PARTS = 40
SIDES = ("left", "right", "top", "bottom", "pads")
EDGES = ("left", "right", "top", "bottom")
INNER = {"inner", "innen", "inside", "second", "zweite", "2nd", "innere"}     # [left inner]: the second row of a side
VIEWS = ("front", "back")
QUAD = re.compile(r"QFP|QFN|MLF|LGA|PLCC|BGA", re.IGNORECASE)       # four sides of pins
DIP = re.compile(r"DIP|SDIP|PDIP", re.IGNORECASE)
_WORDS = {"links": "left", "rechts": "right", "oben": "top", "unten": "bottom", "pad": "pads", "flaeche": "pads",
          "fläche": "pads", "face": "pads", "vorne": "front", "vorderseite": "front", "oberseite": "front",
          "hinten": "back", "rückseite": "back", "rueckseite": "back", "unterseite": "back", "bottomside": "back",
          "topside": "front", "underside": "back", "mitte": "center", "centre": "center", "middle": "center"}


@dataclass
class Pin:
    label: str                      # number or header mark ("1", "D5"), may be empty
    name: str                       # the main name ("PB5", "GND")
    functions: list[str] = field(default_factory=list)
    pos: float = 0                  # place in its row, in pin distances (a gap moves the next one on)


@dataclass
class Part:
    kind: str                       # usb-c, jst, button … (PART_SIZE), or "other"
    label: str = ""
    size: tuple[float, float] | None = None      # mm, along the edge × into the board
    where: str = "center"           # "top", "bottom left", "center" … or "x,y" in mm


@dataclass
class View:
    sides: dict[str, list[Pin]] = field(default_factory=dict)       # left, right, top, bottom, pads
    start: dict[str, float] = field(default_factory=dict)          # mm from the corner to the first pin of a side
    parts: list[Part] = field(default_factory=list)

    @property
    def count(self) -> int:
        return sum(len(v) for v in self.sides.values())


@dataclass
class Pinout:
    package: str = ""
    note: str = ""
    size: tuple[float, float] | None = None       # width × height of a board in mm
    pitch: float = 2.54
    views: dict[str, View] = field(default_factory=dict)            # front, back

    @property
    def count(self) -> int:
        return sum(v.count for v in self.views.values())

    @property
    def board(self) -> bool:
        if self.package.casefold() in ("board", "modul", "module", "header", "platine"):
            return True
        if QUAD.search(self.package) or DIP.search(self.package):
            return False
        return bool(self.size) or "back" in self.views or any(
            v.sides.get(s) or v.parts for v in self.views.values() for s in ("top", "bottom", "pads", *(e + "_in" for e in EDGES)))


def _pin(line: str) -> Pin | None:
    label, sep, rest = line.partition(":")
    if not sep or " " in label.strip() or len(label.strip()) > 10:
        label, rest = "", line
    parts = [p.strip()[:24] for p in re.split(r"\s*/\s*|\s*,\s*", rest) if p.strip()]
    if not parts and label:
        parts, label = [label.strip()], ""
    if not parts:
        return None
    return Pin(label.strip()[:10], parts[0], parts[1:6])


def _section(line: str) -> tuple[str | None, str | None, float | None] | None:
    """"[back left]" -> ("back", "left", None); "[top 18.8]" -> (None, "top", 18.8); None for anything else."""
    m = re.fullmatch(r"\[\s*([^\]]+?)\s*\]", line.casefold())
    if not m:
        return None
    view = side = start = None
    inner = False
    for w in re.split(r"[\s,/]+", m.group(1)):
        w = _WORDS.get(w, w)
        if w in VIEWS:
            view = w
        elif w in SIDES:
            side = w
        elif w in INNER:
            inner = True
        elif re.fullmatch(r"\d+(\.\d+)?(mm)?", w):
            start = float(w.removesuffix("mm"))
    if inner and side in EDGES:
        side += "_in"
    return (view, side, start) if view or side else None


_PART_WORDS = {"usbc": "usb-c", "typec": "usb-c", "usb": "usb-c", "microusb": "micro-usb", "usbmicro": "micro-usb",
               "microb": "micro-usb", "miniusb": "mini-usb", "usbmini": "mini-usb", "usba": "usb-a", "usbb": "usb-b",
               "barrel": "barrel", "dc": "barrel", "dcjack": "barrel", "hohlstecker": "barrel", "power": "barrel",
               "jst": "jst", "jstph": "jst", "battery": "jst", "batterie": "jst", "akku": "jst", "bat": "jst", "lipo": "jst",
               "qwiic": "qwiic", "stemmaqt": "qwiic", "jstsh": "qwiic", "sd": "sd", "microsd": "sd", "sdcard": "sd",
               "antenna": "antenna", "antenne": "antenna", "button": "button", "taster": "button", "knopf": "button",
               "led": "led", "chip": "chip", "ic": "chip", "mcu": "chip", "module": "module", "modul": "module",
               "shield": "module", "crystal": "crystal", "quarz": "crystal"}
# mm along the edge × into the board, how far it sticks out over the edge, colour
PART_SIZE = {"usb-c": (9.0, 7.4, 1.0), "micro-usb": (7.5, 5.5, 1.0), "mini-usb": (7.7, 9.2, 1.0), "usb-a": (13.2, 14.0, 2.0),
             "usb-b": (12.0, 16.0, 6.0), "barrel": (9.0, 14.0, 2.5), "jst": (6.0, 4.5, 0.0), "qwiic": (6.0, 4.3, 0.0),
             "sd": (14.0, 15.0, 0.5), "antenna": (16.0, 5.0, 0.0), "button": (4.0, 4.0, 0.0), "led": (2.0, 2.0, 0.0),
             "chip": (7.0, 7.0, 0.0), "module": (18.0, 20.0, 0.0), "crystal": (3.2, 2.5, 0.0), "other": (5.0, 4.0, 0.0)}
AT_EDGE = {"usb-c", "micro-usb", "mini-usb", "usb-a", "usb-b", "barrel", "jst", "qwiic", "sd"}


def _part(text: str) -> Part | None:
    """"usb-c @ top", "button BOOT @ 5, 11", "chip RP2040 7x7 @ center"."""
    what, _at, where = text.partition("@")
    words = what.split()
    if not words:
        return None
    kind = _PART_WORDS.get(re.sub(r"[^a-z0-9]", "", words[0].casefold()))
    size = None
    rest = []
    for w in words[1:]:
        m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)(mm)?", w, re.IGNORECASE)
        if m:
            size = (min(float(m.group(1).replace(",", ".")), 200), min(float(m.group(2).replace(",", ".")), 200))
        else:
            rest.append(w)
    label = " ".join(rest if kind else words[:1] + rest)[:24]
    where = " ".join(_WORDS.get(w, w) for w in where.casefold().replace(";", ",").split()) or "center"
    return Part(kind or "other", label, size, where)


def parse(text: str) -> Pinout | None:
    """The pinout in the text, or None when it holds no pins."""
    out = Pinout()
    view, side, loose, sections = "front", None, [], False
    total = 0
    place: dict[tuple[str, str], float] = {}         # next free place in each row
    for raw in (text or "")[:MAX_TEXT].splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        sec = _section(line)
        if sec:
            sections = True
            if sec[0]:
                view, side = sec[0], sec[1]
            else:
                side = sec[1]
            if side and sec[2] is not None:
                out.views.setdefault(view, View()).start[side] = sec[2]
            continue
        gap = re.fullmatch(r"(?:-|–|gap|lücke)(?:\s+(\d+(?:[.,]\d+)?))?", line.casefold())
        if gap:
            key = (view, side or "pads")
            place[key] = place.get(key, 0) + min(float((gap.group(1) or "1").replace(",", ".")), 50)
            continue
        key_word, sep, value = line.partition(":")
        key_word = key_word.strip().casefold()
        if sep and key_word in ("package", "gehäuse", "bauform"):
            out.package = value.strip()[:40]
            continue
        if sep and key_word in ("note", "hinweis"):
            out.note = value.strip()[:160]
            continue
        if sep and key_word in ("size", "größe", "groesse", "maße", "masse"):
            m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:mm)?\s*[x×]\s*(\d+(?:[.,]\d+)?)", value)
            if m:
                w, h = (float(g.replace(",", ".")) for g in m.groups())
                if 2 <= w <= 400 and 2 <= h <= 400:
                    out.size = (w, h)
            continue
        if sep and key_word in ("pitch", "raster"):
            m = re.search(r"\d+(?:[.,]\d+)?", value)
            if m and 0.3 <= float(m.group().replace(",", ".")) <= 10:
                out.pitch = float(m.group().replace(",", "."))
            continue
        if sep and key_word in ("part", "teil", "bauteil", "connector", "anschluss"):
            part = _part(value)
            v = out.views.setdefault(view, View())
            if part and len(v.parts) < MAX_PARTS:
                v.parts.append(part)
            continue
        pin = _pin(line)
        if not pin:
            continue
        if not sections:
            loose.append(pin)
        else:
            key = (view, side or "pads")
            pin.pos = place.get(key, 0)
            place[key] = pin.pos + 1
            out.views.setdefault(view, View()).sides.setdefault(side or "pads", []).append(pin)
        total += 1
        if total >= MAX_PINS:
            break
    if loose:
        front = out.views.setdefault("front", View())
        if front.count:
            front.sides.setdefault("pads", []).extend(loose)
        else:
            _arrange(out, front, loose)
    out.views = {k: out.views[k] for k in VIEWS if k in out.views and (out.views[k].count or out.views[k].parts)}
    return out if out.count else None


def _number(pin: Pin) -> int | None:
    return int(pin.label) if pin.label.isdigit() else None


def _arrange(out: Pinout, view: View, pins: list[Pin]) -> None:
    """Numbered pins around the package: two sides (DIP: 1 … n/2 down the left, the rest up the right) or four
    (QFP: down the left, along the bottom, up the right, back along the top). A pad numbered after the
    rest (QFN-32 with pin 33) lies on the face."""
    if all(_number(p) is not None for p in pins):
        pins = sorted(pins, key=_number)
    if QUAD.search(out.package) and len(pins) % 4 == 1 and len(pins) > 8:
        pins, view.sides["pads"] = pins[:-1], pins[-1:]
    n = len(pins)
    if QUAD.search(out.package) and n >= 8 and n % 4 == 0:
        k = n // 4
        view.sides.update(left=pins[:k], bottom=pins[k:2 * k], right=pins[2 * k:3 * k][::-1], top=pins[3 * k:][::-1])
    else:
        half = (n + 1) // 2
        view.sides.update(left=pins[:half], right=pins[half:][::-1])
    for side_pins in view.sides.values():
        for i, p in enumerate(side_pins):
            p.pos = i


# ------------------------------------------------- what a function is: the colour of its label

KINDS = [   # (kind, colour, text colour, pattern) – the first that fits
    ("ground", "#2d2f36", "#ffffff", r"^(GND|VSS|AGND|DGND|PGND|VSSA|AVSS|0V|GROUND|MASSE|EP)\b"),
    ("power", "#e53935", "#ffffff", r"^(VCC|VDD|AVCC|AVDD|VDDA|VIN|VBUS|VSYS|VBAT|VB|BAT\+?|3V3|3\.3V|5V|IOREF|V\+|V-|VREF|AREF|ADC_VREF|VDDIO|VDD_\w+|\+?\d+(\.\d+)?V)\b(?!_)"),
    ("control", "#ef8a17", "#ffffff", r"^(N?RST|N?RESET|RUN|EN|CHIP_EN|BOOT\d?|PROG|XTAL\d?|OSC\w*|TOSC\d|CLKI|CLKO|CKOUT|SWDIO|SWCLK|SWD\w*|SWO|TDI|TDO|TMS|TCK|JT\w+|NJTRST|DW|UPDI|3V3_EN|WAKE)\b"),
    ("uart", "#7e57c2", "#ffffff", r"^(U\d?TXD?|U\d?RXD?|TXD?\d?|RXD?\d?|UART\w*|USART\w*|SERIAL\w*|CTS|RTS|XCK)\b"),
    ("i2c", "#3d9be0", "#ffffff", r"^(SDA\d?|SCL\d?|I2C\w*|TWI\w*)\b"),
    ("spi", "#d63384", "#ffffff", r"^(MOSI|MISO|SCK|SCLK|SS|N?CS\d?|NSS|CE\d|COPI|CIPO|SPI\w*|HSPI\w*|VSPI\w*|FSPI\w*|SD\d|CMD|CLK)\b"),
    ("analog", "#2e7d32", "#ffffff", r"^(A\d+|ADC\w*|AIN\d*|ANALOG|DAC\w*|TOUCH\d*|SENSOR_\w+|VP|VN|AN\d+)\b"),
    ("usb", "#00897b", "#ffffff", r"^(USB\w*|D\+|D-|DP|DM)$"),
    ("gpio", "#6cc04a", "#ffffff", r"^(PWM\w*|OC\d\w*|TIM\d\w*|INT\d*|PCINT\d+|EXTI\w*|ICP\d?|T\d|GPIO\d+|GP\d+|IO\d+|P[A-K]\d+|P\d+[._]\d+|D\d+|PIO\w*)\b"),
]
_KIND_RE = [(k, bg, fg, re.compile(rx, re.IGNORECASE)) for k, bg, fg, rx in KINDS]
GPIO = ("gpio", "#6cc04a", "#ffffff")
OTHER = ("other", "#dcdcdc", "#333333")
LEGEND = {"power": "Supply", "ground": "Ground", "gpio": "GPIO, PWM", "analog": "Analog", "spi": "SPI", "i2c": "I²C",
          "uart": "UART", "usb": "USB", "control": "Reset, boot, clock, debug", "other": "Other function"}


def kind_of(text: str, name: bool = False) -> tuple[str, str, str]:
    """(kind, colour, text colour) of a pin name or function; an unknown name counts as GPIO, an unknown
    function ("flash", "input only") as other."""
    if re.fullmatch(r"N/?C|DNC|RSV|NONE|-", text.strip(), re.IGNORECASE):
        return OTHER
    for k, bg, fg, rx in _KIND_RE:
        if rx.search(text.strip()):
            return k, bg, fg
    return GPIO if name else OTHER


# ------------------------------------------------- drawing

FS = 11                 # label font size
CH = 7.0                # width of a character, bold sans (generous)
PITCH = 24              # distance of two rows
MM = PITCH / 2.54       # pixels per millimetre: pins 2.54 mm apart are one row apart
PILL_H = 18
COLGAP = 4
LEAD = 22               # from the body to the first label
FONT = "Arial,Helvetica,'Liberation Sans',sans-serif"


def _pill_w(text: str) -> float:
    return len(text) * CH + 12


class _Canvas:
    def __init__(self):
        self.parts: list[str] = []
        self.x0 = self.y0 = float("inf")
        self.x1 = self.y1 = float("-inf")
        self.body = (0.0, 0.0)

    def add(self, svg: str, x0: float, y0: float, x1: float, y1: float) -> None:
        self.parts.append(svg)
        self.x0, self.y0 = min(self.x0, x0), min(self.y0, y0)
        self.x1, self.y1 = max(self.x1, x1), max(self.y1, y1)


def _row(cv: _Canvas, pin: Pin, x: float, y: float, sign: int, widths: list[float], used: set) -> None:
    """One pin's labels in columns, from x away from the body (sign 1: to the right, -1: to the left)."""
    items = [(pin.name, *kind_of(pin.name, True))] + [(f, *kind_of(f)) for f in pin.functions]
    for i, (text, kind, bg, fg) in enumerate(items):
        w = widths[i] if i < len(widths) else _pill_w(text)
        left = x if sign > 0 else x - w
        used.add(kind)
        cv.add(f'<rect x="{left:.1f}" y="{y - PILL_H / 2:.1f}" width="{w:.1f}" height="{PILL_H}" rx="2" fill="{bg}"/>'
               f'<text x="{left + w / 2:.1f}" y="{y + 4:.1f}" text-anchor="middle" fill="{fg}">{escape(text)}</text>',
               left, y - PILL_H / 2, left + w, y + PILL_H / 2)
        x += sign * (w + COLGAP)


def _widths(pins: list[Pin]) -> list[float]:
    cols: list[float] = []
    for p in pins:
        for i, t in enumerate([p.name, *p.functions]):
            w = _pill_w(t)
            if i < len(cols):
                cols[i] = max(cols[i], w)
            else:
                cols.append(w)
    return cols


def _spread(wanted: list[float]) -> list[float]:
    """Label rows as near as possible to their pins, at least one row apart (pins closer than 2.54 mm)."""
    out: list[float] = []
    for y in wanted:
        out.append(max(y, out[-1] + PITCH) if out else y)
    if out:
        shift = sum(a - b for a, b in zip(out, wanted)) / len(out)
        out = [y - shift for y in out]
    return out


def _slots(pins: list[Pin]) -> float:
    return max((p.pos for p in pins), default=-1) + 1


def _place_part(part: Part, w: float, h: float) -> tuple[float, float, float, float, str]:
    """Where a part lies on a body of w × h pixels: (x, y, width, height, edge it sits at or "")."""
    pw, ph, out = PART_SIZE.get(part.kind, PART_SIZE["other"])
    if part.size:
        pw, ph = part.size
    pw, ph, out = pw * MM, ph * MM, out * MM
    words = part.where.replace(",", " , ").split()
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", part.where)
    edge = ""
    if m:
        cx, cy = float(m.group(1)) * MM, float(m.group(2)) * MM
        near = min((cy, "top"), (h - cy, "bottom"), (cx, "left"), (w - cx, "right"))
        if part.kind in AT_EDGE and near[0] <= 3 * MM:
            edge = near[1]
    else:
        edge = words[0] if words and words[0] in ("top", "bottom", "left", "right") else ""
        along = words[1] if len(words) > 1 else "center"
        cx, cy = w / 2, h / 2
        if edge in ("top", "bottom"):
            cx = {"left": pw / 2 + 2 * MM, "right": w - pw / 2 - 2 * MM}.get(along, w / 2)
        elif edge in ("left", "right"):
            cy = {"top": pw / 2 + 2 * MM, "bottom": h - pw / 2 - 2 * MM}.get(along, h / 2)
        if edge and part.kind not in AT_EDGE:       # a button "at the top": inside, near that edge
            depth = ph if edge in ("top", "bottom") else pw
            cy = {"top": depth / 2 + 2 * MM, "bottom": h - depth / 2 - 2 * MM}.get(edge, cy)
            cx = {"left": depth / 2 + 2 * MM, "right": w - depth / 2 - 2 * MM}.get(edge, cx)
            edge = ""
    if not edge:
        return cx - pw / 2, cy - ph / 2, pw, ph, ""
    if edge == "top":
        return cx - pw / 2, -out, pw, ph, edge
    if edge == "bottom":
        return cx - pw / 2, h - ph + out, pw, ph, edge
    if edge == "left":                               # along the edge is now the height
        return -out, cy - pw / 2, ph, pw, edge
    return w - ph + out, cy - pw / 2, ph, pw, edge


def _draw_part(cv: _Canvas, part: Part, w: float, h: float) -> None:
    x, y, pw, ph, edge = _place_part(part, w, h)
    k = part.kind
    label = escape(part.label or {"usb-c": "USB-C", "micro-usb": "Micro-USB", "mini-usb": "Mini-USB", "usb-a": "USB-A",
                                  "usb-b": "USB-B", "barrel": "DC", "jst": "BAT", "qwiic": "Qwiic", "sd": "microSD"}.get(k, ""))
    cx, cy = x + pw / 2, y + ph / 2
    small = min(pw, ph)
    fs = max(6.0, min(9.0, small * 0.45, pw / max(len(str(label)), 1) * 1.6))
    text = lambda fill, ty=None: (f'<text x="{cx:.1f}" y="{(ty if ty is not None else cy + fs / 3):.1f}" text-anchor="middle" '
                                  f'class="part" style="font-size:{fs:.1f}px" fill="{fill}">{label}</text>') if label else ""
    svg = ""
    if k in ("usb-c", "micro-usb", "mini-usb", "usb-a", "usb-b", "sd"):
        svg = f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="{1.2 * MM if k == "usb-c" else 2:.1f}" fill="#c9cdd3" stroke="#7d838c"/>'
        slot = 1.4 * MM                              # the opening, at the edge
        if edge in ("top", "bottom"):
            sy = y + 0.6 * MM if edge == "top" else y + ph - 0.6 * MM - slot
            svg += f'<rect x="{x + pw * 0.12:.1f}" y="{sy:.1f}" width="{pw * 0.76:.1f}" height="{slot:.1f}" rx="{slot / 2:.1f}" fill="#3a3d42"/>'
        elif edge in ("left", "right"):
            sx = x + 0.6 * MM if edge == "left" else x + pw - 0.6 * MM - slot
            svg += f'<rect x="{sx:.1f}" y="{y + ph * 0.12:.1f}" width="{slot:.1f}" height="{ph * 0.76:.1f}" rx="{slot / 2:.1f}" fill="#3a3d42"/>'
        svg += text("#2b2b2b")
    elif k == "barrel":
        svg = (f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="2" fill="#262626"/>'
               f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{small * 0.28:.1f}" fill="#555"/>' + text("#ffffff", y + ph - 4))
    elif k in ("jst", "qwiic"):
        n = 2 if k == "jst" else 4
        svg = f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="1.5" fill="#f1ede2" stroke="#b9b08f"/>'
        for i in range(n):
            f = (i + 0.5) / n
            px, py = (x + pw * f, cy) if pw >= ph else (cx, y + ph * f)
            svg += f'<rect x="{px - 2:.1f}" y="{py - 2:.1f}" width="4" height="4" fill="#8a7f5c"/>'
        if label:
            ty = y + ph + fs + 2 if edge != "bottom" else y - 4
            svg += text("#ffffff", ty)
    elif k == "antenna":
        steps = max(3, int(pw // (2.2 * MM)))
        d = f"M{x:.1f} {y + ph:.1f}"
        for i in range(steps):
            xx = x + pw * (i + 0.5) / steps
            d += f" L{xx:.1f} {y + ph:.1f} L{xx:.1f} {y:.1f} L{xx + pw / steps / 2:.1f} {y:.1f} L{xx + pw / steps / 2:.1f} {y + ph:.1f}"
        svg = f'<path d="{d}" fill="none" stroke="#e0b43a" stroke-width="2"/>' + text("#ffffff", y + ph + fs + 2)
    elif k == "button":
        svg = (f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="1.5" fill="#d9dadc" stroke="#9a9ca0"/>'
               f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{small * 0.3:.1f}" fill="#3a3a3a"/>' + text("#ffffff", y - 3))
    elif k == "led":
        svg = (f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="1" fill="#f5f5f0" stroke="#bbb"/>'
               f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{small * 0.3:.1f}" fill="#f6c343"/>' + text("#ffffff", y + ph + fs + 2))
    elif k == "chip":
        svg = (f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="2" fill="#1e1e1e" stroke="#000"/>'
               f'<circle cx="{x + 4:.1f}" cy="{y + 4:.1f}" r="1.6" fill="#555"/>' + text("#a9a9a9"))
    elif k == "module":
        svg = f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="2" fill="#8d939b" stroke="#5f656c"/>' + text("#ffffff")
    elif k == "crystal":
        svg = f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="{small / 2:.1f}" fill="#d0d3d8" stroke="#8b9098"/>' + text("#333", y + ph + fs + 2)
    else:
        svg = f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="2" fill="#4a4f57" stroke="#2c3036"/>' + text("#ffffff")
    cv.add(svg, x, y, x + pw, y + ph)


def _view(v: View, p: Pinout, back: bool, used: set, size: tuple[float, float] = (0, 0)) -> _Canvas:
    """One face of the part in local coordinates, the body at (0, 0). size: at least this big (the back as
    big as the front)."""
    cv = _Canvas()
    board, package = p.board, p.package
    s = v.sides
    left, right, top, bottom, pads = (s.get(k, []) for k in SIDES)
    left_in, right_in, top_in, bottom_in = (s.get(k + "_in", []) for k in EDGES)
    rows = max(_slots(left), _slots(right), _slots(left_in), _slots(right_in))
    cols = max(_slots(top), _slots(bottom), _slots(top_in), _slots(bottom_in))
    lab = lambda pins: max((len(x.label) for x in pins), default=0) * 6 + 8
    scaled = bool(p.size and board)
    edge_pad = 22 if board else 10                   # room for the side pins in the corners
    if scaled:
        body_w, body_h = p.size[0] * MM, p.size[1] * MM
        top_gap = 0
    else:
        body_w = max(cols * PITCH + 2 * (edge_pad + lab(left + right)) + PITCH * (bool(left_in) + bool(right_in)),
                     lab(left) + lab(right) + 40 + PITCH * (bool(left_in) + bool(right_in)), 96 if board else 64, size[0])
        if DIP.search(package):                      # a DIP is 0.3" (0.6" from 32 pins on) between its rows
            body_w = max(lab(left) + lab(right) + 16, (13.2 if rows >= 16 else 6.4) * MM)
        top_gap = (26 if top or top_in else 8) + (PITCH if top_in else 0)
        body_h = max(top_gap + rows * PITCH + (26 if bottom or bottom_in else 8) + (PITCH if bottom_in else 0), 56, size[1], len(pads) * 14 + 24,
                     body_w * 0.5 if board and not rows else 0)
        if QUAD.search(package):                     # QFP, QFN: square
            body_w = body_h = max(body_w, body_h)
    if board:
        fill, line = ("#24578f", "#173a60") if back else ("#2a6db5", "#1b4a7c")
        cv.add(f'<rect x="0" y="0" width="{body_w:.1f}" height="{body_h:.1f}" rx="{min(8, 1.5 * MM):.1f}" fill="{fill}" stroke="{line}" stroke-width="2"/>',
               0, 0, body_w, body_h)
    else:
        cv.add(f'<rect x="0" y="0" width="{body_w:.1f}" height="{body_h:.1f}" rx="4" fill="#2b2b2b" stroke="#111" stroke-width="2"/>',
               0, 0, body_w, body_h)
        if top or bottom:
            cv.add('<circle cx="14" cy="14" r="4" fill="#555"/>', 0, 0, 0, 0)
        else:
            cv.add(f'<path d="M{body_w / 2 - 8:.1f} 0 a8 8 0 0 0 16 0" fill="#555"/>', 0, 0, 0, 0)
        if package:
            cx, cy = body_w / 2, body_h / 2
            rot = f' transform="rotate(-90 {cx:.1f} {cy:.1f})"' if body_h > body_w * 1.6 else ""
            cv.add(f'<text x="{cx:.1f}" y="{cy + 4:.1f}" text-anchor="middle" class="pkg"{rot}>{escape(package)}</text>', 0, 0, 0, 0)
    for part in v.parts:
        _draw_part(cv, part, body_w, body_h)
    ink = "#ffffff" if board else "#bbbbbb"

    def pad(x: float, y: float) -> str:
        return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="#e0b43a"/><circle cx="{x:.1f}" cy="{y:.1f}" r="2.2" fill="#1d2021"/>'

    def label(text: str, x: float, y: float, anchor: str) -> str:
        return f'<text x="{x:.1f}" y="{y + 3:.1f}" text-anchor="{anchor}" class="num" fill="{ink}">{escape(text)}</text>' if text else ""

    step_in = p.pitch * MM if scaled else PITCH        # from the outer row of a side to its inner row

    def along(pins: list[Pin], side: str, length: float) -> list[float]:
        """Where the pins of a side sit, from the top or left corner. Both rows of a double row line up."""
        edge_side = side.removesuffix("_in")
        n = max(_slots(s.get(edge_side, [])), _slots(s.get(edge_side + "_in", []))) if side != "pads" else _slots(pins)
        if scaled:
            step = p.pitch * MM
            start = v.start.get(side, v.start.get(edge_side))
            start = start * MM if start is not None else (length - step * (n - 1)) / 2
            return [start + step * x.pos for x in pins]
        if edge_side in ("left", "right"):
            return [top_gap + PITCH * (x.pos + 0.5) for x in pins]
        inner = body_w - 2 * (edge_pad + lab(left + right))
        step = PITCH if n * PITCH <= inner + PITCH else inner / max(n - 1, 1)
        return [length / 2 + step * (x.pos - (n - 1) / 2) for x in pins]

    lines = []                          # leader lines go under the labels
    left_rows, right_rows = [], []
    for outer, inner, edge, sign, rowlist, side in ((left, left_in, 0, -1, left_rows, "left"),
                                                    (right, right_in, body_w, 1, right_rows, "right")):
        # a double row: each place has two label rows, the outer pin's first
        entries = sorted([(y, 0, p_) for p_, y in zip(outer, along(outer, side, body_h))]
                         + [(y, 1, p_) for p_, y in zip(inner, along(inner, side + "_in", body_h))], key=lambda e: e[:2])
        ys = [e[0] for e in entries]
        for (y, is_in, p_), ry in zip(entries, _spread(ys)):
            inset = edge - sign * 9 if board else edge
            px = inset - sign * step_in * is_in
            if board or is_in:
                cv.add(pad(px, y), px - 5, y - 5, px + 5, y + 5)
            else:
                cv.add(f'<rect x="{min(edge, edge + sign * 8):.1f}" y="{y - 3:.1f}" width="8" height="6" fill="#c8c8c8"/>', 0, 0, 0, 0)
            if inner and not is_in:                  # the mark above the pad: the inner pad is beside it
                cv.add(label(p_.label, px, y - 9, "middle"), 0, 0, 0, 0)
            else:
                cv.add(label(p_.label, px - sign * (9 if board or is_in else 5), y, "start" if sign < 0 else "end"), 0, 0, 0, 0)
            if is_in:                                # between the outer pads to the edge
                mid = y + step_in * 0.35             # below the outer pad, above the mark of the next one
                lines.append(f'M{px:.1f} {y:.1f}L{inset:.1f} {mid:.1f}H{edge + sign * 6:.1f}L{edge + sign * (LEAD - 6):.1f} {ry:.1f}H{edge + sign * LEAD:.1f}')
            elif abs(ry - y) < 0.5:
                lines.append(f'M{inset:.1f} {y:.1f}H{edge + sign * LEAD:.1f}')
            else:
                lines.append(f'M{inset:.1f} {y:.1f}H{edge + sign * 6:.1f}L{edge + sign * (LEAD - 6):.1f} {ry:.1f}H{edge + sign * LEAD:.1f}')
            rowlist.append((p_, ry))
    # pins on the top and bottom edge are led to a side column
    routed_up, routed_down = [], []      # (pin, x, y where it starts, x of its line, inner row)
    for p_, x in zip(top, along(top, "top", body_w)):
        y = 9 if board else 0
        if board:
            cv.add(pad(x, y), x - 5, y - 5, x + 5, y + 5)
        else:
            cv.add(f'<rect x="{x - 3:.1f}" y="-8" width="6" height="8" fill="#c8c8c8"/>', x - 3, -8, x + 3, 0)
        if not top_in:                               # with an inner row below, its marks are enough
            cv.add(label(p_.label, x, y + 14, "middle"), 0, 0, 0, 0)
        routed_up.append((p_, x, y, x, False))
    for p_, x in zip(top_in, along(top_in, "top_in", body_w)):
        y = (9 if board else 0) + step_in
        cv.add(pad(x, y), x - 5, y - 5, x + 5, y + 5)
        cv.add(label(p_.label, x, y + 14, "middle"), 0, 0, 0, 0)
        routed_up.append((p_, x, y, x + step_in / 2, True))
    for p_, x in zip(bottom, along(bottom, "bottom", body_w)):
        y = body_h - 9 if board else body_h
        if board:
            cv.add(pad(x, y), x - 5, y - 5, x + 5, y + 5)
        else:
            cv.add(f'<rect x="{x - 3:.1f}" y="{body_h:.1f}" width="6" height="8" fill="#c8c8c8"/>', x - 3, body_h, x + 3, body_h + 8)
        if not bottom_in:
            cv.add(label(p_.label, x, y - 13, "middle"), 0, 0, 0, 0)
        routed_down.append((p_, x, y, x, False))
    for p_, x in zip(bottom_in, along(bottom_in, "bottom_in", body_w)):
        y = (body_h - 9 if board else body_h) - step_in
        cv.add(pad(x, y), x - 5, y - 5, x + 5, y + 5)
        cv.add(label(p_.label, x, y - 13, "middle"), 0, 0, 0, 0)
        routed_down.append((p_, x, y, x + step_in / 2, True))
    top_out = min(0.0, cv.y0)                       # parts sticking out over the edges
    bottom_out = max(body_h, cv.y1)
    # to which column: down to the right (to the left when only the left has pins), up to the left
    down_side = "left" if not (right or right_in) and (left or left_in) else "right"
    up_side = "right" if not (left or left_in) and (right or right_in) else "left"
    for routed, side, upward in ((routed_up, up_side, True), (routed_down, down_side, False)):
        if not routed:
            continue
        rowlist = right_rows if side == "right" else left_rows
        to_right = side == "right"
        routed.sort(key=lambda r: r[3], reverse=(to_right != upward))     # so the lines do not cross
        if upward:
            first = min((y for _p, y in rowlist), default=0)
            start = (min(first - PITCH, top_out - 14) if rowlist else top_out - 14) - (len(routed) - 1) * PITCH
        else:
            last = max((y for _p, y in rowlist), default=body_h)
            start = max(last + PITCH, bottom_out + 14)
        edge = body_w if to_right else 0
        sign = 1 if to_right else -1
        for i, (p_, x, y0, lx, is_in) in enumerate(routed):
            ry = start + PITCH * i
            jog = f'L{lx:.1f} {y0 + (-1 if upward else 1) * step_in / 2:.1f}' if is_in else ""    # between the outer pads
            lines.append(f'M{x:.1f} {y0:.1f}{jog}V{ry:.1f}H{edge + sign * LEAD:.1f}')
            rowlist.append((p_, ry))
    # pads on the face: a column of pads inside the body, each led straight to its row beside the body
    if pads:
        side = "left" if (right or right_in) and not (left or left_in) else "right"
        rowlist = right_rows if side == "right" else left_rows
        sign, edge = (1, body_w) if side == "right" else (-1, 0)
        px = edge - sign * (34 if board else 22)
        step = min(PITCH, (body_h - 24) / max(len(pads) - 1, 1))
        py0 = body_h / 2 - step * (len(pads) - 1) / 2
        if rowlist:
            start = max(max(y for _p, y in rowlist) + PITCH, bottom_out + 14)
        else:
            start = body_h / 2 - PITCH * (len(pads) - 1) / 2
        for i, p_ in enumerate(pads):
            py, ry = py0 + step * i, start + PITCH * i
            cv.add(f'<rect x="{px - 5:.1f}" y="{py - 5:.1f}" width="10" height="10" rx="2" fill="#e0b43a"/>', px - 5, py - 5, px + 5, py + 5)
            cv.add(label(p_.label, px - sign * 9, py, "end" if sign > 0 else "start"), 0, 0, 0, 0)
            lines.append(f'M{px:.1f} {py:.1f}L{edge + sign * 10:.1f} {ry:.1f}H{edge + sign * LEAD:.1f}')
            rowlist.append((p_, ry))
    cv.body = (body_w, body_h)
    if lines:
        cv.parts.insert(1, f'<path d="{" ".join(lines)}" fill="none" stroke="#8a8a8a" stroke-width="1"/>')
    for rowlist, sign, edge in ((left_rows, -1, 0), (right_rows, 1, body_w)):
        widths = _widths([x for x, _y in rowlist])
        for x, y in rowlist:
            _row(cv, x, edge + sign * LEAD, y, sign, widths, used)
    return cv


def render(p: Pinout, title: str = "", words: dict | None = None) -> str:
    """The pinout as an SVG picture: each face (front, then back) with its labels, a legend below.
    words: the texts in the user's language ("front", "back" and the legend entries)."""
    words = words or {}
    used: set[str] = set()
    pad = 16
    y = 16
    out = []
    width = 0.0
    if title:
        out.append(f'<text x="{pad}" y="{y + 14}" class="title">{escape(title)}</text>')
        y += 24
        width = max(width, len(title) * 9.5 + 2 * pad)
    sub = " · ".join(x for x in (p.note, f"{p.size[0]:g} × {p.size[1]:g} mm" if p.size and p.board else "") if x)
    if sub:
        out.append(f'<text x="{pad}" y="{y + 12}" class="note">{escape(sub)}</text>')
        y += 20
        width = max(width, len(sub) * 6.4 + 2 * pad)
    many = len(p.views) > 1 or "back" in p.views
    size = (0.0, 0.0)
    canvases = []
    for name, v in p.views.items():
        cv = _view(v, p, name == "back", used, size)
        size = cv.body
        canvases.append((name, cv))
    body_x = pad + max((-cv.x0 for _n, cv in canvases), default=0)      # front and back one below the other
    for name, cv in canvases:
        y += 8
        if many:
            out.append(f'<text x="{pad}" y="{y + 12}" class="view">{escape(words.get(name, name.capitalize()))}</text>')
            y += 22
        dy = y - cv.y0
        out.append(f'<g transform="translate({body_x:.1f} {dy:.1f})">{"".join(cv.parts)}</g>')
        width = max(width, body_x + cv.x1 + pad)
        y += cv.y1 - cv.y0 + 12
    # legend: a card of its own below
    order = [k for k in LEGEND if k in used]
    legend = []
    card_h = y - pad / 2
    if order:
        ly, lx = y + 22, pad + 14
        items = [(k, words.get(f"legend:{k}", LEGEND[k])) for k in order]
        width = max(width, 300)
        x, yy, rows = lx, ly, 1
        for k, text in items:                       # one after the other, a new line when the card is full
            w = len(text) * 6.8 + 34
            if x + w > width - pad and x > lx:
                x, yy, rows = lx, yy + 24, rows + 1
            bg = next((b for kk, b, _f, _r in KINDS if kk == k), OTHER[1])
            legend.append(f'<rect x="{x:.1f}" y="{yy:.1f}" width="12" height="12" fill="{bg}"/>'
                          f'<text x="{x + 18:.1f}" y="{yy + 10:.1f}" class="legend">{escape(text)}</text>')
            x += w
        box_h = rows * 24 + 16
        legend.insert(0, f'<rect x="{pad / 2}" y="{y + 8:.1f}" width="{width - pad:.1f}" height="{box_h:.1f}" rx="8" fill="#ffffff" stroke="#e2e2e2"/>')
        y += 8 + box_h + 8
    height = y + 8
    style = (f"<style>text{{font-family:{FONT};font-size:{FS}px;font-weight:700}}"
             ".title{font-size:17px;fill:#222}.note{font-size:12px;font-weight:400;fill:#666}"
             ".view{font-size:12px;fill:#555;text-transform:uppercase;letter-spacing:.06em}"
             ".num{font-size:9px;font-weight:400}.pkg{fill:#999;font-size:12px}.part{font-weight:700}"
             ".legend{font-weight:400;fill:#333;font-size:12px}</style>")
    card = f'<rect x="{pad / 2}" y="{pad / 2}" width="{width - pad:.1f}" height="{card_h:.1f}" rx="10" fill="#ffffff" stroke="#e2e2e2"/>'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.0f} {height:.0f}" width="{width:.0f}" height="{height:.0f}">'
            f'{style}<rect width="100%" height="100%" fill="#f2f2f2"/>{card}{"".join(out)}{"".join(legend)}</svg>')


def svg(text: str, title: str = "", words: dict | None = None) -> str | None:
    p = parse(text)
    return render(p, title, words) if p else None


# ------------------------------------------------- built-in pinouts of common microcontrollers and boards

def _gp(n: int) -> str:
    """A GPIO of the RP2040 with its functions, as the Raspberry Pi datasheet lists them."""
    f = []
    if n in (26, 27, 28, 29):
        f.append(f"ADC{n - 26}")
    if n <= 19:
        f.append(f"SPI{1 if 8 <= n <= 15 else 0} {('RX', 'CSn', 'SCK', 'TX')[n % 4]}")
    if n <= 21 or n in (26, 27):
        f.append(f"I2C{(n // 2) % 2} {'SDA' if n % 2 == 0 else 'SCL'}")
    uart = {0: "UART0 TX", 1: "UART0 RX", 4: "UART1 TX", 5: "UART1 RX", 8: "UART1 TX", 9: "UART1 RX",
            12: "UART0 TX", 13: "UART0 RX", 16: "UART0 TX", 17: "UART0 RX"}
    if n in uart:
        f.append(uart[n])
    return " / ".join([f"GP{n}", *f])


def _pico() -> str:
    gp = _gp
    left = [gp(0), gp(1), "GND", gp(2), gp(3), gp(4), gp(5), "GND", gp(6), gp(7), gp(8), gp(9), "GND",
            gp(10), gp(11), gp(12), gp(13), "GND", gp(14), gp(15)]
    right = ["VBUS", "VSYS", "GND", "3V3_EN", "3V3 / OUT", "ADC_VREF", gp(28), "GND / AGND", gp(27), gp(26), "RUN", gp(22),
             "GND", gp(21), gp(20), gp(19), gp(18), "GND", gp(17), gp(16)]
    return ("package: board\nnote: USB at the top, seen from above\nsize: 21 x 51 mm\npart: micro-usb @ top\n"
            "part: button BOOTSEL @ 6, 12.5\npart: led LED @ 5, 3\npart: chip RP2040 7x7 @ 10.5, 24\n"
            "part: chip Flash 4x5 @ 10.5, 15\n[left]\n"
            + "\n".join(f"{i + 1}: {x}" for i, x in enumerate(left)) + "\n[right]\n"
            + "\n".join(f"{40 - i}: {x}" for i, x in enumerate(right))
            + "\n[bottom]\nSWCLK\nGND\nSWDIO")


def _rp2040_zero() -> str:
    gp = _gp
    return "\n".join(["package: board", "note: USB at the top; GP16 drives the WS2812 RGB LED", "size: 18 x 23.5 mm",
                      "part: usb-c @ top", "part: button BOOT @ 5, 12", "part: button RESET @ 13, 12",
                      "part: led WS2812 @ 9, 12.5", "[left]",
                      "5V", "GND", "3V3", f"29: {gp(29)}", f"28: {gp(28)}", f"27: {gp(27)}", f"26: {gp(26)}",
                      f"15: {gp(15)}", f"14: {gp(14)}", "[right]", *(f"{n}: {gp(n)}" for n in range(9)),
                      "[bottom]", *(f"{n}: {gp(n)}" for n in (13, 12, 11, 10, 9)),
                      "[back]", "part: chip RP2040 7x7 @ 9, 12", "[pads]", "GND", *(gp(n) for n in range(25, 16, -1))])


LIBRARY = [
    {"name": "ATmega328P (DIP-28)", "maker": "Microchip (Atmel)", "aliases": ("atmega328p", "atmega328", "atmega168", "atmega88", "atmega48"),
     "packages": ("dip", "pdip", "pu"), "kind": "Microcontroller", "text": """package: DIP-28
1: PC6 / RESET
2: PD0 / D0 / RXD
3: PD1 / D1 / TXD
4: PD2 / D2 / INT0
5: PD3 / D3 / INT1 / OC2B
6: PD4 / D4 / T0 / XCK
7: VCC
8: GND
9: PB6 / XTAL1 / TOSC1
10: PB7 / XTAL2 / TOSC2
11: PD5 / D5 / T1 / OC0B
12: PD6 / D6 / AIN0 / OC0A
13: PD7 / D7 / AIN1
14: PB0 / D8 / ICP1 / CLKO
15: PB1 / D9 / OC1A
16: PB2 / D10 / SS / OC1B
17: PB3 / D11 / MOSI / OC2A
18: PB4 / D12 / MISO
19: PB5 / D13 / SCK
20: AVCC
21: AREF
22: GND
23: PC0 / A0 / ADC0
24: PC1 / A1 / ADC1
25: PC2 / A2 / ADC2
26: PC3 / A3 / ADC3
27: PC4 / A4 / ADC4 / SDA
28: PC5 / A5 / ADC5 / SCL"""},
    {"name": "ATmega328P (TQFP-32)", "maker": "Microchip (Atmel)", "aliases": ("atmega328p", "atmega328", "atmega168", "atmega88", "atmega48"),
     "packages": ("tqfp", "au", "mu", "qfn", "mlf", "vqfn"), "kind": "Microcontroller", "text": """package: TQFP-32
1: PD3 / D3 / INT1 / OC2B
2: PD4 / D4 / T0 / XCK
3: GND
4: VCC
5: GND
6: VCC
7: PB6 / XTAL1 / TOSC1
8: PB7 / XTAL2 / TOSC2
9: PD5 / D5 / T1 / OC0B
10: PD6 / D6 / AIN0 / OC0A
11: PD7 / D7 / AIN1
12: PB0 / D8 / ICP1 / CLKO
13: PB1 / D9 / OC1A
14: PB2 / D10 / SS / OC1B
15: PB3 / D11 / MOSI / OC2A
16: PB4 / D12 / MISO
17: PB5 / D13 / SCK
18: AVCC
19: ADC6 / A6
20: AREF
21: GND
22: ADC7 / A7
23: PC0 / A0 / ADC0
24: PC1 / A1 / ADC1
25: PC2 / A2 / ADC2
26: PC3 / A3 / ADC3
27: PC4 / A4 / ADC4 / SDA
28: PC5 / A5 / ADC5 / SCL
29: PC6 / RESET
30: PD0 / D0 / RXD
31: PD1 / D1 / TXD
32: PD2 / D2 / INT0"""},
    {"name": "ATtiny85 (DIP-8)", "maker": "Microchip (Atmel)", "aliases": ("attiny85", "attiny45", "attiny25"), "packages": (),
     "kind": "Microcontroller", "text": """package: DIP-8
1: PB5 / RESET / ADC0 / dW
2: PB3 / ADC3 / XTAL1 / CLKI
3: PB4 / ADC2 / XTAL2 / OC1B
4: GND
5: PB0 / MOSI / SDA / AIN0 / OC0A
6: PB1 / MISO / AIN1 / OC0B / OC1A
7: PB2 / SCK / SCL / ADC1 / INT0
8: VCC"""},
    {"name": "ATtiny84 (DIP-14)", "maker": "Microchip (Atmel)", "aliases": ("attiny84", "attiny44", "attiny24"), "packages": (),
     "kind": "Microcontroller", "text": """package: DIP-14
1: VCC
2: PB0 / XTAL1
3: PB1 / XTAL2
4: PB3 / RESET / dW
5: PB2 / INT0 / OC0A / CKOUT
6: PA7 / ADC7 / OC0B / ICP
7: PA6 / ADC6 / MOSI / SDA / OC1A
8: PA5 / ADC5 / MISO / OC1B
9: PA4 / ADC4 / SCK / SCL / T1
10: PA3 / ADC3 / T0
11: PA2 / ADC2 / AIN1
12: PA1 / ADC1 / AIN0
13: PA0 / ADC0 / AREF
14: GND"""},
    {"name": "STM32F103C8T6 (LQFP-48)", "maker": "STMicroelectronics", "aliases": ("stm32f103c8", "stm32f103cb", "stm32f103c6"), "packages": (),
     "kind": "Microcontroller", "text": """package: LQFP-48
1: VBAT
2: PC13 / TAMPER / RTC
3: PC14 / OSC32_IN
4: PC15 / OSC32_OUT
5: PD0 / OSC_IN
6: PD1 / OSC_OUT
7: NRST
8: VSSA
9: VDDA
10: PA0 / ADC_IN0 / WKUP / USART2_CTS
11: PA1 / ADC_IN1 / USART2_RTS
12: PA2 / ADC_IN2 / USART2_TX
13: PA3 / ADC_IN3 / USART2_RX
14: PA4 / ADC_IN4 / SPI1_NSS
15: PA5 / ADC_IN5 / SPI1_SCK
16: PA6 / ADC_IN6 / SPI1_MISO
17: PA7 / ADC_IN7 / SPI1_MOSI
18: PB0 / ADC_IN8
19: PB1 / ADC_IN9
20: PB2 / BOOT1
21: PB10 / I2C2_SCL / USART3_TX
22: PB11 / I2C2_SDA / USART3_RX
23: VSS
24: VDD
25: PB12 / SPI2_NSS
26: PB13 / SPI2_SCK
27: PB14 / SPI2_MISO
28: PB15 / SPI2_MOSI
29: PA8 / MCO / TIM1_CH1
30: PA9 / USART1_TX
31: PA10 / USART1_RX
32: PA11 / USB_DM / CAN_RX
33: PA12 / USB_DP / CAN_TX
34: PA13 / SWDIO
35: VSS
36: VDD
37: PA14 / SWCLK
38: PA15 / JTDI
39: PB3 / JTDO / SWO
40: PB4 / NJTRST
41: PB5 / I2C1_SMBA
42: PB6 / I2C1_SCL / USART1_TX
43: PB7 / I2C1_SDA / USART1_RX
44: BOOT0
45: PB8 / TIM4_CH3
46: PB9 / TIM4_CH4
47: VSS
48: VDD"""},
    {"name": "Arduino Nano", "maker": "Arduino", "aliases": ("arduinonano", "nanov3", "nano3"), "packages": (),
     "kind": "Board", "text": """package: board
note: USB at the top, seen from above (ATmega328P)
size: 18 x 45 mm
part: mini-usb @ top
part: button RESET @ 9, 24
part: chip ATmega328P 7x7 @ 9, 31
[left 4.2]
1: D1 / TX
2: D0 / RX
3: RST
4: GND
5: D2 / INT0
6: D3 / PWM / INT1
7: D4
8: D5 / PWM
9: D6 / PWM
10: D7
11: D8
12: D9 / PWM
13: D10 / PWM / SS
14: D11 / PWM / MOSI
15: D12 / MISO
[right 4.2]
30: VIN
29: GND
28: RST
27: 5V
26: A7
25: A6
24: A5 / SCL
23: A4 / SDA
22: A3
21: A2
20: A1
19: A0
18: AREF
17: 3V3
16: D13 / SCK / LED"""},
    {"name": "Arduino Uno R3", "maker": "Arduino", "aliases": ("arduinouno", "unor3", "genuinouno"), "packages": (),
     "kind": "Board", "text": """package: board
note: USB and power jack on the left, seen from above (ATmega328P)
size: 68.6 x 53.3 mm
part: usb-b @ 0, 15
part: barrel @ 0, 43.5
part: button RESET @ 8, 4
part: chip ATmega328P 35x7.5 @ 47, 39
part: chip 16U2 5x5 @ 21, 15
[top 18.8]
SCL
SDA
AREF
GND
D13 / SCK / LED
D12 / MISO
D11 / PWM / MOSI
D10 / PWM / SS
D9 / PWM
D8
- 0.6
D7
D6 / PWM
D5 / PWM
D4
D3 / PWM / INT1
D2 / INT0
D1 / TX
D0 / RX
[bottom 27.9]
NC
IOREF
RESET
3V3
5V
GND
GND
VIN
-
A0
A1
A2
A3
A4 / SDA
A5 / SCL"""},
    {"name": "Raspberry Pi Pico", "maker": "Raspberry Pi", "aliases": ("raspberrypipico", "pipico", "picow", "pico2", "pico", "rp2350"),
     "packages": (), "kind": "Board", "text": _pico()},
    {"name": "RP2040-Zero", "maker": "Waveshare", "aliases": ("rp2040zero",), "packages": (),
     "kind": "Board", "text": _rp2040_zero()},
    {"name": "ESP32 DevKitC (38 pins)", "maker": "Espressif", "aliases": ("esp32devkitc", "esp32wroom32", "esp32wroom", "esp32devkit38", "esp32"),
     "packages": ("devkitc", "38", "wroom"), "kind": "Board", "text": """package: board
note: antenna at the top, seen from above; GPIO6-11 belong to the flash
size: 27.9 x 54.4 mm
part: module ESP32-WROOM-32 18x25.5 @ 13.95, 12.75
part: antenna 16x5 @ 13.95, 3.5
part: micro-usb @ bottom
part: button EN @ 7.5, 50
part: button BOOT @ 20.5, 50
[left 6]
3V3
EN / RESET
VP: GPIO36 / ADC1_0 / input only
VN: GPIO39 / ADC1_3 / input only
GPIO34 / ADC1_6 / input only
GPIO35 / ADC1_7 / input only
GPIO32 / ADC1_4 / TOUCH9
GPIO33 / ADC1_5 / TOUCH8
GPIO25 / DAC1 / ADC2_8
GPIO26 / DAC2 / ADC2_9
GPIO27 / ADC2_7 / TOUCH7
GPIO14 / ADC2_6 / TOUCH6 / HSPI_CLK
GPIO12 / ADC2_5 / TOUCH5 / HSPI_MISO / strapping
GND
GPIO13 / ADC2_4 / TOUCH4 / HSPI_MOSI
SD2: GPIO9 / flash
SD3: GPIO10 / flash
CMD: GPIO11 / flash
5V
[right 6]
GND
GPIO23 / VSPI_MOSI
GPIO22 / SCL
TX: GPIO1 / U0TXD
RX: GPIO3 / U0RXD
GPIO21 / SDA
GND
GPIO19 / VSPI_MISO
GPIO18 / VSPI_CLK
GPIO5 / VSPI_CS / strapping
GPIO17 / U2TXD
GPIO16 / U2RXD
GPIO4 / ADC2_0 / TOUCH0
GPIO0 / BOOT / ADC2_1 / TOUCH1
GPIO2 / ADC2_2 / TOUCH2 / strapping
GPIO15 / ADC2_3 / TOUCH3 / HSPI_CS
SD1: GPIO8 / flash
SD0: GPIO7 / flash
CLK: GPIO6 / flash"""},
    {"name": "ESP32 DevKit V1 (30 pins)", "maker": "DOIT", "aliases": ("esp32devkitv1", "esp32doit", "doitesp32", "esp32devkit30", "esp32"),
     "packages": ("v1", "30", "doit"), "kind": "Board", "text": """package: board
note: antenna at the top, seen from above
size: 28 x 51.5 mm
part: module ESP32-WROOM-32 18x25.5 @ 14, 12.75
part: antenna 16x5 @ 14, 3.5
part: micro-usb @ bottom
part: button EN @ 7.5, 47.5
part: button BOOT @ 20.5, 47.5
[left 9.5]
EN / RESET
VP: GPIO36 / ADC1_0 / input only
VN: GPIO39 / ADC1_3 / input only
D34: GPIO34 / ADC1_6 / input only
D35: GPIO35 / ADC1_7 / input only
D32: GPIO32 / ADC1_4 / TOUCH9
D33: GPIO33 / ADC1_5 / TOUCH8
D25: GPIO25 / DAC1 / ADC2_8
D26: GPIO26 / DAC2 / ADC2_9
D27: GPIO27 / ADC2_7 / TOUCH7
D14: GPIO14 / ADC2_6 / HSPI_CLK
D12: GPIO12 / ADC2_5 / HSPI_MISO / strapping
D13: GPIO13 / ADC2_4 / HSPI_MOSI
GND
VIN
[right 9.5]
D23: GPIO23 / VSPI_MOSI
D22: GPIO22 / SCL
TX0: GPIO1 / U0TXD
RX0: GPIO3 / U0RXD
D21: GPIO21 / SDA
D19: GPIO19 / VSPI_MISO
D18: GPIO18 / VSPI_CLK
D5: GPIO5 / VSPI_CS / strapping
TX2: GPIO17 / U2TXD
RX2: GPIO16 / U2RXD
D4: GPIO4 / ADC2_0 / TOUCH0
D2: GPIO2 / ADC2_2 / LED / strapping
D15: GPIO15 / ADC2_3 / HSPI_CS
GND
3V3"""},
    {"name": "Wemos D1 mini", "maker": "Wemos / LOLIN", "aliases": ("d1mini", "wemosd1", "lolind1"), "packages": (),
     "kind": "Board", "text": """package: board
note: antenna at the top, USB at the bottom, seen from above (ESP8266)
size: 25.6 x 34.2 mm
part: module ESP-12F 16x24 @ 12.8, 12
part: antenna 14x4 @ 12.8, 3
part: micro-usb @ bottom
part: button RESET @ left bottom
[left 12]
RST
A0 / ADC0 / max 3.2 V
D0: GPIO16 / WAKE
D5: GPIO14 / SCK
D6: GPIO12 / MISO
D7: GPIO13 / MOSI
D8: GPIO15 / SS / pull-down
3V3
[right 12]
TX: GPIO1 / TXD
RX: GPIO3 / RXD
D1: GPIO5 / SCL
D2: GPIO4 / SDA
D3: GPIO0 / pull-up / flash
D4: GPIO2 / pull-up / LED
GND
5V"""},
    {"name": "NodeMCU (ESP8266)", "maker": "NodeMCU", "aliases": ("nodemcu", "esp8266devkit", "esp12e"), "packages": (),
     "kind": "Board", "text": """package: board
note: antenna at the top, USB at the bottom, seen from above (ESP-12E)
size: 26 x 48 mm
part: module ESP-12E 16x24 @ 13, 12
part: antenna 14x4 @ 13, 3
part: micro-usb @ bottom
part: button RST @ 5, 42
part: button FLASH @ 21, 42
[left 6.2]
A0 / ADC0
RSV
RSV
SD3: GPIO10 / flash
SD2: GPIO9 / flash
SD1: MOSI / flash
CMD: CS / flash
SD0: MISO / flash
CLK: SCLK / flash
GND
3V3
EN
RST
GND
VIN
[right 6.2]
D0: GPIO16 / WAKE
D1: GPIO5 / SCL
D2: GPIO4 / SDA
D3: GPIO0 / flash
D4: GPIO2 / LED
3V3
GND
D5: GPIO14 / SCK
D6: GPIO12 / MISO
D7: GPIO13 / MOSI
D8: GPIO15 / SS
RX: GPIO3 / RXD
TX: GPIO1 / TXD
GND
3V3"""},
    {"name": "Raspberry Pi GPIO header (40 pins)", "maker": "Raspberry Pi", "aliases": ("raspberrypi", "raspi", "rpi"), "packages": (),
     "kind": "Board", "text": """package: board
note: odd pins left, even pins right; pin 1 at the top, next to the SD card side
[left]
1: 3V3
3: GPIO2 / SDA1
5: GPIO3 / SCL1
7: GPIO4 / GPCLK0
9: GND
11: GPIO17
13: GPIO27
15: GPIO22
17: 3V3
19: GPIO10 / MOSI
21: GPIO9 / MISO
23: GPIO11 / SCLK
25: GND
27: ID_SD
29: GPIO5
31: GPIO6
33: GPIO13 / PWM1
35: GPIO19 / PWM1 / PCM_FS
37: GPIO26
39: GND
[right]
2: 5V
4: 5V
6: GND
8: GPIO14 / TXD
10: GPIO15 / RXD
12: GPIO18 / PWM0 / PCM_CLK
14: GND
16: GPIO23
18: GPIO24
20: GND
22: GPIO25
24: GPIO8 / CE0
26: GPIO7 / CE1
28: ID_SC
30: GND
32: GPIO12 / PWM0
34: GND
36: GPIO16
38: GPIO20 / PCM_DIN
40: GPIO21 / PCM_DOUT"""},
]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").casefold())


def match(query: str) -> list[dict]:
    """The built-in pinouts a name or part number means ("ATMEGA328P-PU", "ESP32 DevKitC"), best first.
    A package in the query (-PU, -AU, TQFP) picks between the packages of one chip."""
    q = _norm(query)
    words = {_norm(w) for w in re.split(r"[\s\-_/,()]+", query or "") if w}
    if len(q) < 4:
        return []
    hits = []
    for e in LIBRARY:
        alias = next((a for a in sorted(e["aliases"], key=len, reverse=True) if a in q), None)
        if not alias:
            continue
        rest = q.split(alias, 1)[1]
        score = len(alias)
        if e["packages"]:
            if any(rest.startswith(p) or p in words for p in e["packages"]):
                score += 20
            elif any(rest.startswith(p) or p in words for o in LIBRARY if o is not e and alias in o["aliases"] for p in o["packages"]):
                continue                                      # another package of this chip was asked for
        hits.append((score, e))
    hits.sort(key=lambda h: -h[0])
    return [e for _s, e in hits]


def lookup(query: str) -> str:
    """The pinout text for a name or part number, if exactly one fits best; "" otherwise."""
    found = match(query)
    return found[0]["text"] if found else ""

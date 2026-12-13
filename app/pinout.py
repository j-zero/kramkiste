"""Pinouts of microcontrollers, chips and boards: kept as plain text at the thing, drawn as SVG.

The text is what the fact search brings (the built-in list below, the AI web search) and what the user can correct:

    package: DIP-28
    note: notch at the top
    1: PC6 / RESET
    2: PD0 / RXD / D0
    …

A chip lists its pins by number; the package says how they sit (DIP, SOIC … on two sides, QFP, QFN … on four,
counted counter-clockwise from pin 1 top left). A board lists its pins by where they are, seen from above:
[left] and [right] from top to bottom, [top] and [bottom] from left to right, [pads] for pads on the face
(test points, the second row of a castellated module). [back] switches to the underside, seen from below,
with the same sections ([back], then [left] … or [back pads]):

    package: board
    [left]
    5V
    29: GP29 / ADC3
    [right]
    0: GP0 / SPI0 RX / I2C0 SDA / UART0 TX
    [back pads]
    GP17 / UART0 RX
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from markupsafe import escape

MAX_TEXT = 20000
MAX_PINS = 300
SIDES = ("left", "right", "top", "bottom", "pads")
VIEWS = ("front", "back")
QUAD = re.compile(r"QFP|QFN|MLF|LGA|PLCC|BGA", re.IGNORECASE)       # four sides of pins
_WORDS = {"links": "left", "rechts": "right", "oben": "top", "unten": "bottom", "pad": "pads", "flaeche": "pads",
          "fläche": "pads", "face": "pads", "vorne": "front", "vorderseite": "front", "oberseite": "front",
          "hinten": "back", "rückseite": "back", "rueckseite": "back", "unterseite": "back", "bottomside": "back",
          "topside": "front", "underside": "back"}


@dataclass
class Pin:
    label: str                      # number or header mark ("1", "D5"), may be empty
    name: str                       # the main name ("PB5", "GND")
    functions: list[str] = field(default_factory=list)


@dataclass
class View:
    sides: dict[str, list[Pin]] = field(default_factory=dict)       # left, right, top, bottom, pads

    @property
    def count(self) -> int:
        return sum(len(v) for v in self.sides.values())


@dataclass
class Pinout:
    package: str = ""
    note: str = ""
    views: dict[str, View] = field(default_factory=dict)            # front, back

    @property
    def count(self) -> int:
        return sum(v.count for v in self.views.values())

    @property
    def board(self) -> bool:
        if self.package.casefold() in ("board", "modul", "module", "header", "platine"):
            return True
        if QUAD.search(self.package):
            return False
        return "back" in self.views or any(v.sides.get(s) for v in self.views.values() for s in ("top", "bottom", "pads"))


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


def _section(line: str) -> tuple[str | None, str | None] | None:
    """"[back left]" -> ("back", "left"); "[pads]" -> (None, "pads"); None for anything else."""
    m = re.fullmatch(r"\[\s*([^\]]+?)\s*\]", line.casefold())
    if not m:
        return None
    view = side = None
    for w in re.split(r"[\s,/-]+", m.group(1)):
        w = _WORDS.get(w, w)
        if w in VIEWS:
            view = w
        elif w in SIDES:
            side = w
    return (view, side) if view or side else None


def parse(text: str) -> Pinout | None:
    """The pinout in the text, or None when it holds no pins."""
    out = Pinout()
    view, side, loose, sections = "front", None, [], False
    total = 0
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
            continue
        key, sep, value = line.partition(":")
        if sep and key.strip().casefold() in ("package", "gehäuse", "bauform"):
            out.package = value.strip()[:40]
            continue
        if sep and key.strip().casefold() in ("note", "hinweis"):
            out.note = value.strip()[:160]
            continue
        pin = _pin(line)
        if not pin:
            continue
        if not sections:
            loose.append(pin)
        else:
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
    out.views = {k: out.views[k] for k in VIEWS if k in out.views and out.views[k].count}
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


# ------------------------------------------------- what a function is: the colour of its label

KINDS = [   # (kind, colour, text colour, pattern) – the first that fits
    ("ground", "#2d2f36", "#ffffff", r"^(GND|VSS|AGND|DGND|PGND|VSSA|AVSS|0V|GROUND|MASSE|EP)\b"),
    ("power", "#e53935", "#ffffff", r"^(VCC|VDD|AVCC|AVDD|VDDA|VIN|VBUS|VSYS|VBAT|VB|3V3|3\.3V|5V|IOREF|V\+|V-|VREF|AREF|ADC_VREF|VDDIO|VDD_\w+|\+?\d+(\.\d+)?V)\b(?!_)"),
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


def _view(v: View, board: bool, package: str, back: bool, used: set, size: tuple[float, float] = (0, 0)) -> _Canvas:
    """One face of the part in local coordinates, the body at (0, 0). size: at least this big (the back as
    big as the front)."""
    cv = _Canvas()
    s = v.sides
    left, right, top, bottom, pads = (s.get(k, []) for k in SIDES)
    rows = max(len(left), len(right))
    lab = lambda pins: max((len(p.label) for p in pins), default=0) * 6 + 8
    edge_pad = 22 if board else 10                  # room for the side pins in the corners
    body_w = max(max(len(top), len(bottom)) * PITCH + 2 * (edge_pad + lab(left + right)), lab(left) + lab(right) + 40,
                 96 if board else 64, size[0])
    top_gap = 26 if top else 8                       # room for the pins along the edge and their marks
    side_h = top_gap + rows * PITCH
    body_h = max(side_h + (26 if bottom else 8), 56, size[1], len(pads) * 14 + 24, body_w * 0.5 if board and not rows else 0)
    if board:
        fill, line = ("#24578f", "#173a60") if back else ("#2a6db5", "#1b4a7c")
        cv.add(f'<rect x="0" y="0" width="{body_w:.1f}" height="{body_h:.1f}" rx="8" fill="{fill}" stroke="{line}" stroke-width="2"/>',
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
    ink = "#ffffff" if board else "#bbbbbb"

    def pad(x: float, y: float) -> str:
        return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="#e0b43a"/><circle cx="{x:.1f}" cy="{y:.1f}" r="2.2" fill="#1d2021"/>'

    def label(text: str, x: float, y: float, anchor: str) -> str:
        return f'<text x="{x:.1f}" y="{y + 3:.1f}" text-anchor="{anchor}" class="num" fill="{ink}">{escape(text)}</text>' if text else ""

    lines = []                          # leader lines go under the labels
    # where each pin sits on the body, and where it goes out
    ys = [top_gap + PITCH * (i + 0.5) for i in range(rows)]
    inner = body_w - 2 * (edge_pad + lab(left + right))
    xs = lambda n: [body_w / 2 + PITCH * (i - (n - 1) / 2) for i in range(n)] if n * PITCH <= inner + PITCH \
        else [body_w / 2 + inner / max(n - 1, 1) * (i - (n - 1) / 2) for i in range(n)]
    left_rows = [(p, ys[i]) for i, p in enumerate(left)]
    right_rows = [(p, ys[i]) for i, p in enumerate(right)]
    for pins, edge, sign, rowlist in ((left, 0, -1, left_rows), (right, body_w, 1, right_rows)):
        for (p, y) in rowlist:
            inset = edge - sign * 9 if board else edge
            if board:
                cv.add(pad(inset, y), inset - 5, y - 5, inset + 5, y + 5)
            else:
                cv.add(f'<rect x="{min(edge, edge + sign * 8):.1f}" y="{y - 3:.1f}" width="8" height="6" fill="#c8c8c8"/>', 0, 0, 0, 0)
            cv.add(label(p.label, inset - sign * (9 if board else 5), y, "start" if sign < 0 else "end"), 0, 0, 0, 0)
            lines.append(f'M{inset:.1f} {y:.1f}H{edge + sign * LEAD:.1f}')
    # pins on the top and bottom edge are led to a side column
    routed_up, routed_down = [], []      # (pin, x, y where it starts)
    for p, x in zip(top, xs(len(top))):
        y = 9 if board else 0
        if board:
            cv.add(pad(x, y), x - 5, y - 5, x + 5, y + 5)
        else:
            cv.add(f'<rect x="{x - 3:.1f}" y="-8" width="6" height="8" fill="#c8c8c8"/>', x - 3, -8, x + 3, 0)
        cv.add(label(p.label, x, y + 14, "middle"), 0, 0, 0, 0)
        routed_up.append((p, x, y))
    for p, x in zip(bottom, xs(len(bottom))):
        y = body_h - 9 if board else body_h
        if board:
            cv.add(pad(x, y), x - 5, y - 5, x + 5, y + 5)
        else:
            cv.add(f'<rect x="{x - 3:.1f}" y="{body_h:.1f}" width="6" height="8" fill="#c8c8c8"/>', x - 3, body_h, x + 3, body_h + 8)
        cv.add(label(p.label, x, y - 13, "middle"), 0, 0, 0, 0)
        routed_down.append((p, x, y))
    # to which column: down to the right (to the left when only the left has pins), up to the left
    down_side = "left" if not right and left else "right"
    up_side = "right" if not left and right else "left"
    for routed, side, upward in ((routed_up, up_side, True), (routed_down, down_side, False)):
        if not routed:
            continue
        rowlist = right_rows if side == "right" else left_rows
        to_right = side == "right"
        # order so the lines do not cross
        routed.sort(key=lambda r: r[1], reverse=(to_right != upward))
        if upward:
            first = min((y for _p, y in rowlist), default=0)
            start = (min(first - PITCH, -14) if rowlist else -14) - (len(routed) - 1) * PITCH   # the last row is nearest
        else:
            last = max((y for _p, y in rowlist), default=body_h)
            start = max(last + PITCH, body_h + 14)
        edge = body_w if to_right else 0
        sign = 1 if to_right else -1
        for i, (p, x, y0) in enumerate(routed):
            ry = start + PITCH * i
            lines.append(f'M{x:.1f} {y0:.1f}V{ry:.1f}H{edge + sign * LEAD:.1f}')
            rowlist.append((p, ry))
    # pads on the face: a column of pads inside the body, each led straight to its row beside the body
    if pads:
        side = "left" if right and not left else "right"
        rowlist = right_rows if side == "right" else left_rows
        sign, edge = (1, body_w) if side == "right" else (-1, 0)
        px = edge - sign * (34 if board else 22)
        step = min(PITCH, (body_h - 24) / max(len(pads) - 1, 1))
        py0 = body_h / 2 - step * (len(pads) - 1) / 2
        if rowlist:
            start = max(max(y for _p, y in rowlist) + PITCH, body_h + 14)
        else:
            start = body_h / 2 - PITCH * (len(pads) - 1) / 2
        for i, p in enumerate(pads):
            py, ry = py0 + step * i, start + PITCH * i
            cv.add(f'<rect x="{px - 5:.1f}" y="{py - 5:.1f}" width="10" height="10" rx="2" fill="#e0b43a"/>', px - 5, py - 5, px + 5, py + 5)
            cv.add(label(p.label, px - sign * 9, py, "end" if sign > 0 else "start"), 0, 0, 0, 0)
            lines.append(f'M{px:.1f} {py:.1f}L{edge + sign * 10:.1f} {ry:.1f}H{edge + sign * LEAD:.1f}')
            rowlist.append((p, ry))
    cv.body = (body_w, body_h)
    if lines:
        cv.parts.insert(1, f'<path d="{" ".join(lines)}" fill="none" stroke="#8a8a8a" stroke-width="1"/>')
    for rowlist, sign, edge in ((left_rows, -1, 0), (right_rows, 1, body_w)):
        widths = _widths([p for p, _y in rowlist])
        for p, y in rowlist:
            _row(cv, p, edge + sign * LEAD, y, sign, widths, used)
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
    if p.note:
        out.append(f'<text x="{pad}" y="{y + 12}" class="note">{escape(p.note)}</text>')
        y += 20
        width = max(width, len(p.note) * 6.4 + 2 * pad)
    board = p.board
    many = len(p.views) > 1 or "back" in p.views
    size = (0.0, 0.0)
    for name, v in p.views.items():
        cv = _view(v, board, p.package, name == "back", used, size)
        size = cv.body
        y += 8
        if many:
            out.append(f'<text x="{pad}" y="{y + 12}" class="view">{escape(words.get(name, name.capitalize()))}</text>')
            y += 22
        dx, dy = pad - cv.x0, y - cv.y0
        out.append(f'<g transform="translate({dx:.1f} {dy:.1f})">{"".join(cv.parts)}</g>')
        width = max(width, cv.x1 - cv.x0 + 2 * pad)
        y += cv.y1 - cv.y0 + 12
    # legend: a card of its own below
    order = [k for k in LEGEND if k in used]
    legend = []
    card_h = y - pad / 2
    if order:
        ly, lx = y + 22, pad + 14
        items = [(k, words.get(f"legend:{k}", LEGEND[k])) for k in order]
        col_w = max(len(t) for _k, t in items) * 7.2 + 34
        per = max(1, int((max(width, 320) - 2 * pad - 28) // col_w))
        for i, (k, text) in enumerate(items):
            r, c = divmod(i, per)
            bg = next((b for kk, b, _f, _r in KINDS if kk == k), OTHER[1])
            x, yy = lx + c * col_w, ly + r * 24
            legend.append(f'<rect x="{x:.1f}" y="{yy:.1f}" width="12" height="12" fill="{bg}"/>'
                          f'<text x="{x + 18:.1f}" y="{yy + 10:.1f}" class="legend">{escape(text)}</text>')
        rows = -(-len(items) // per)
        width = max(width, min(len(items), per) * col_w + 2 * pad + 28)
        box_h = rows * 24 + 16
        legend.insert(0, f'<rect x="{pad / 2}" y="{y + 8:.1f}" width="{width - pad:.1f}" height="{box_h:.1f}" rx="8" fill="#ffffff" stroke="#e2e2e2"/>')
        y += 8 + box_h + 8
    height = y + 8
    style = (f"<style>text{{font-family:{FONT};font-size:{FS}px;font-weight:700}}"
             ".title{font-size:17px;fill:#222}.note{font-size:12px;font-weight:400;fill:#666}"
             ".view{font-size:12px;fill:#555;text-transform:uppercase;letter-spacing:.06em}"
             ".num{font-size:9px;font-weight:400}.pkg{fill:#999;font-size:12px}.legend{font-weight:400;fill:#333;font-size:12px}</style>")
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
    return ("package: board\nnote: USB at the top, seen from above\n[left]\n"
            + "\n".join(f"{i + 1}: {x}" for i, x in enumerate(left)) + "\n[right]\n"
            + "\n".join(f"{40 - i}: {x}" for i, x in enumerate(right))
            + "\n[bottom]\nSWCLK\nGND\nSWDIO")


def _rp2040_zero() -> str:
    gp = _gp
    return "\n".join(["package: board", "note: USB at the top; GP16 drives the WS2812 RGB LED", "[left]",
                      "5V", "GND", "3V3", f"29: {gp(29)}", f"28: {gp(28)}", f"27: {gp(27)}", f"26: {gp(26)}",
                      f"15: {gp(15)}", f"14: {gp(14)}", "[right]", *(f"{n}: {gp(n)}" for n in range(9)),
                      "[bottom]", *(f"{n}: {gp(n)}" for n in (13, 12, 11, 10, 9)),
                      "[back pads]", "GND", *(gp(n) for n in range(25, 16, -1))])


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
[left]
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
[right]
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
[top]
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
D7
D6 / PWM
D5 / PWM
D4
D3 / PWM / INT1
D2 / INT0
D1 / TX
D0 / RX
[bottom]
NC
IOREF
RESET
3V3
5V
GND
GND
VIN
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
[left]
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
[right]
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
[left]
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
[right]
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
[left]
RST
A0 / ADC0 / max 3.2 V
D0: GPIO16 / WAKE
D5: GPIO14 / SCK
D6: GPIO12 / MISO
D7: GPIO13 / MOSI
D8: GPIO15 / SS / pull-down
3V3
[right]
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
[left]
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
[right]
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

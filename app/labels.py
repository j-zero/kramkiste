"""Label sheets as PDF: a QR code plus the human-readable code, laid out in millimetres."""
from __future__ import annotations

import io

import segno
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

CODE_FONT = "Courier-Bold"
TEXT_FONT = "Helvetica"


EC = "h"            # highest error correction leaves room for the K mark in the middle
MARK_RATIO = 0.28   # side of the K box relative to the QR code
LAYOUTS = ("notes", "compact", "qr", "tiny", "side", "strip")
SCHEME = "kramkiste"


def code_uri(instance: str, code: str) -> str:
    """What the QR code contains: no web address, the Kramkiste app opens it."""
    return f"{SCHEME}://{instance}/{code}"


def _matrix(content: str, error: str = EC) -> list[list[int]]:
    return [list(row) for row in segno.make(content, error=error, boost_error=False).matrix]


def qr_svg(content: str, mark: bool = True) -> bytes:
    m = _matrix(content)
    n, scale, border = len(m), 4, 2
    size = (n + 2 * border) * scale
    path = "".join(f"M{(j + border) * scale},{(i + border) * scale}h{scale}v{scale}h-{scale}z"
                   for i, row in enumerate(m) for j, dark in enumerate(row) if dark)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size}" '
             f'height="{size}" shape-rendering="crispEdges">',
             f'<rect width="{size}" height="{size}" fill="#fff"/><path d="{path}" fill="#000"/>']
    if mark:
        box = n * scale * MARK_RATIO
        x = (size - box) / 2
        parts.append(
            f'<rect x="{x:.2f}" y="{x:.2f}" width="{box:.2f}" height="{box:.2f}" rx="{box * 0.12:.2f}" fill="#fff"/>'
            f'<text x="{size / 2:.2f}" y="{size / 2 + box * 0.31:.2f}" text-anchor="middle" '
            f'font-family="Helvetica,Arial,sans-serif" font-weight="700" font-size="{box * 0.85:.2f}" fill="#000">K</text>')
    parts.append("</svg>")
    return "".join(parts).encode()


def preview_svg(layout: str, mark: bool = True) -> bytes:
    """Small demo of a label layout (white 40 x 30 label with a sample code), shown in the print form."""
    import base64
    layout = layout if layout in LAYOUTS else "notes"
    qr = base64.b64encode(qr_svg(code_uri("DEMO42", "F83G"), mark)).decode()

    def img(x, y, s):
        return f'<image x="{x}" y="{y}" width="{s}" height="{s}" href="data:image/svg+xml;base64,{qr}"/>'

    font = 'font-family="Courier New,monospace" font-weight="700"'
    body = {
        "notes": img(3, 3, 17) + f'<text x="22.5" y="13" font-size="6.5" {font}>F83G</text>'
                 '<g stroke="#999" stroke-width=".3"><line x1="3" y1="22" x2="37" y2="22"/>'
                 '<line x1="3" y1="27" x2="37" y2="27"/></g>',
        "compact": img(10, 2, 16) + f'<text x="20" y="26.5" font-size="7" text-anchor="middle" {font}>F83G</text>',
        "qr": img(4, 2, 26),
        "tiny": img(1, 10, 10) + '<text x="12.5" y="16" font-size="3" font-family="Helvetica,Arial,sans-serif">LED rot 5 mm</text>'
                '<rect x=".5" y="9.5" width="32" height="11" fill="none" stroke="#bbb" stroke-width=".3" stroke-dasharray="1 1"/>',
        "side": img(2, 4, 15) + f'<text x="9.5" y="24" font-size="4" text-anchor="middle" {font}>F83G</text>'
                '<text x="19" y="13" font-size="3.4" font-family="Helvetica,Arial,sans-serif">Kiste</text>'
                '<text x="19" y="17.5" font-size="3.4" font-family="Helvetica,Arial,sans-serif">Outdoor</text>',
        # two strips one above the other, the second with a strip of Dymo tape beside it
        "strip": '<rect x="1" y="4" width="38" height="8" fill="none" stroke="#bbb" stroke-width=".3" stroke-dasharray="1 1"/>'
                 + img(1.6, 4.6, 6.8) + '<text x="10" y="9.4" font-size="3.2" font-family="Helvetica,Arial,sans-serif">M3 Schrauben</text>'
                 f'<text x="38" y="9.2" font-size="2.2" text-anchor="end" {font}>F83G</text>'
                 '<rect x="1" y="14" width="38" height="8" fill="none" stroke="#bbb" stroke-width=".3" stroke-dasharray="1 1"/>'
                 + img(1.6, 14.6, 6.8) + '<text x="10" y="19.4" font-size="3.2" font-family="Helvetica,Arial,sans-serif">LED rot 5 mm</text>'
                 f'<text x="38" y="19.2" font-size="2.2" text-anchor="end" {font}>K2PX</text>'
                 '<rect x="1" y="24" width="30" height="4.5" rx=".6" fill="#1d1d1d"/>'
                 '<text x="16" y="27.3" font-size="2.6" text-anchor="middle" fill="#fff" font-family="Helvetica,Arial,sans-serif">DYMO</text>',
    }[layout]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 30" width="160" height="120">'
            f'<rect width="40" height="30" fill="#fff"/>{body}</svg>').encode()


def _draw_qr(c: canvas.Canvas, content: str, x: float, y: float, size: float, mark: bool = True,
             error: str = EC) -> None:
    """Draw the QR matrix as vector squares; (x, y) is the lower left corner. Without the K mark a
    lower error correction may be given: fewer, bigger modules for very small codes."""
    matrix = _matrix(content, error if not mark else EC)
    n = len(matrix)
    cell = size / n
    c.setFillGray(0)
    for r, row in enumerate(matrix):
        for col, dark in enumerate(row):
            if dark:
                # Slight overlap avoids hairline gaps between neighbouring modules.
                c.rect(x + col * cell, y + (n - 1 - r) * cell, cell * 1.03, cell * 1.03,
                       stroke=0, fill=1)
    if mark:
        # A small K in the middle shows at a glance that this is a Kramkiste code.
        box = size * MARK_RATIO
        bx, by = x + (size - box) / 2, y + (size - box) / 2
        c.setFillGray(1)
        c.roundRect(bx, by, box, box, box * 0.12, stroke=0, fill=1)
        c.setFillGray(0)
        font_size = box * 0.85
        c.setFont("Helvetica-Bold", font_size)
        c.drawCentredString(x + size / 2, by + (box - font_size * 0.718) / 2, "K")


def _fit(text: str, font: str, size: float, width: float, min_size: float = 4) -> float:
    while size > min_size and stringWidth(text, font, size) > width:
        size -= 0.25
    return size


def _clip(text: str, font: str, size: float, width: float) -> str:
    if stringWidth(text, font, size) <= width:
        return text
    while text and stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text + "…"


LINE_STEP = 5.5 * mm  # comfortable handwriting line spacing


def _ruled_lines(c: canvas.Canvas, x0: float, x1: float, y_bottom: float, y_top: float,
                 name: str = "") -> None:
    """Handwriting lines between y_bottom and y_top; a given name is pre-printed above the top line."""
    height = y_top - y_bottom
    n = max(1, min(4, int(height // LINE_STEP)))
    step = height / n
    c.saveState()
    c.setStrokeGray(0.55)
    c.setLineWidth(0.4)
    for i in range(n):
        c.line(x0, y_bottom + step * i, x1, y_bottom + step * i)
    c.restoreState()
    if name:
        size = max(4.5, min(step * 0.6, 9))
        c.setFont(TEXT_FONT, size)
        c.drawString(x0, y_bottom + step * (n - 1) + step * 0.2, _clip(name, TEXT_FONT, size, x1 - x0))


def _draw_label_notes(c: canvas.Canvas, x: float, y: float, w: float, h: float,
                      url: str, code: str, name: str, mark: bool = True) -> None:
    """Label with room for handwriting: small QR and code on top, ruled lines below."""
    pad = min(w, h) * 0.07
    if w >= h * 1.5:
        # Wide: QR on the left; code on top right, lines below it.
        qr = h - 2 * pad
        _draw_qr(c, url, x + pad, y + pad, qr, mark)
        tx, tw = x + qr + 2.2 * pad, w - qr - 3.2 * pad
        size = _fit(code, CODE_FONT, min(h * 0.3, 22), tw)
        c.setFont(CODE_FONT, size)
        baseline = y + h - pad - size * 0.8
        c.drawString(tx, baseline, code)
        _ruled_lines(c, tx, tx + tw, y + pad, baseline - size * 0.35, name)
    else:
        # Square or tall: QR top left, code beside it, lines across the full width below.
        qr = min(w * 0.5, h * 0.55)
        top = y + h - pad
        _draw_qr(c, url, x + pad, top - qr, qr, mark)
        tx, tw = x + qr + 2 * pad, w - qr - 3 * pad
        size = _fit(code, CODE_FONT, min(qr * 0.5, 24), tw)
        c.setFont(CODE_FONT, size)
        c.drawString(tx, top - qr / 2 - size * 0.35, code)
        _ruled_lines(c, x + pad, x + w - pad, y + pad, top - qr - pad * 0.6, name)


def _wrap(text: str, font: str, size: float, width: float, lines: int) -> list[str]:
    """Words onto at most `lines` lines of `width`; the last line is cut with … if text is left over."""
    out: list[str] = []
    words = text.split()
    while words and len(out) < lines:
        line = words.pop(0)
        while words and stringWidth(line + " " + words[0], font, size) <= width:
            line += " " + words.pop(0)
        out.append(line)
    if words:
        out[-1] = _clip(out[-1] + " " + " ".join(words), font, size, width)
    return [_clip(line, font, size, width) for line in out]


TINY_QR = 13 * mm   # the QR code of the compartment label, with its margin at most 15 mm


def _draw_label_tiny(c: canvas.Canvas, x: float, y: float, w: float, h: float,
                     url: str, code: str, name: str, mark: bool = True) -> None:
    """Label for small compartments: only a QR code of at most 13 mm (no code in letters), the name beside
    it, centred to the code, or a line to write on."""
    pad = min(1 * mm, h * 0.07)
    qr = min(h - 2 * pad, TINY_QR)
    # without the K the code needs less error correction: 25 instead of 29 modules, each one bigger
    _draw_qr(c, url, x + pad, y + (h - qr) / 2, qr, mark, error="m")
    tx = x + pad + qr + 1.2 * mm
    tw = x + w - pad - tx
    if name:
        # a wide strip (90 x 15 mm) has room for larger letters than a compartment label of 32 x 10 mm
        nsize = _fit(name, TEXT_FONT, min(12 if tw > 40 * mm else 7.5, h * 0.55), tw * 2, min_size=5)
        step = nsize * 1.15
        lines = _wrap(name, TEXT_FONT, nsize, tw, max(1, int(qr // step)))
        c.setFont(TEXT_FONT, nsize)
        first = y + h / 2 + (len(lines) - 1) * step / 2 - nsize * 0.35     # the block centred to the code
        for i, line in enumerate(lines):
            c.drawString(tx, first - i * step, line)
    else:
        c.saveState()
        c.setStrokeGray(0.55)
        c.setLineWidth(0.4)
        c.line(tx, y + (h - qr) / 2 + 0.5 * mm, tx + tw, y + (h - qr) / 2 + 0.5 * mm)
        c.restoreState()


def _draw_label_side(c: canvas.Canvas, x: float, y: float, w: float, h: float,
                     url: str, code: str, name: str, mark: bool = True) -> None:
    """QR code with the code below it on the left; to the right the name, centred to the label, or nothing
    (room to write on)."""
    pad = 2 * mm
    code_h = 4.5 * mm
    low = h < 25 * mm                                # a strip: the code goes right of the QR code, not below
    if low:
        pad = min(pad, h * 0.07)
        qr = min(h - 2 * pad, w * 0.42)
    else:
        qr = min(h - 2 * pad - code_h, w * 0.42)
    qx = x + pad
    _draw_qr(c, url, qx, y + h - pad - qr, qr, mark)
    right = x + w - pad                              # where the name ends
    if low:                                          # the code at the right end, the name before it
        size = _fit(code, CODE_FONT, min(8, h * 0.25), w * 0.25)
        c.setFont(CODE_FONT, size)
        c.drawRightString(right, y + h / 2 - size * 0.35, code)
        right -= stringWidth(code, CODE_FONT, size) + 2.5 * mm
    else:
        size = _fit(code, CODE_FONT, code_h / 0.8, qr)
        c.setFont(CODE_FONT, size)
        c.drawCentredString(qx + qr / 2, y + pad + (code_h - size * 0.65) / 2, code)
    if name:
        tx = qx + qr + 2.5 * mm
        tw = right - tx
        # as large as the room allows: all words on their lines, all lines within the label
        nsize = 14.0
        while True:
            step = nsize * 1.2
            room = max(1, int((h - 2 * pad) // step))
            lines = _wrap(name, TEXT_FONT, nsize, tw, room)
            fits = " ".join(lines) == " ".join(name.split()) and all(stringWidth(t, TEXT_FONT, nsize) <= tw for t in name.split())
            if fits or nsize <= 7:
                break
            nsize -= 0.5
        c.setFont(TEXT_FONT, nsize)
        first = y + h / 2 + (len(lines) - 1) * step / 2 - nsize * 0.35
        for i, line in enumerate(lines):
            c.drawString(tx, first - i * step, line)


def _draw_label(c: canvas.Canvas, x: float, y: float, w: float, h: float,
                url: str, code: str, name: str, layout: str = "notes", mark: bool = True) -> None:
    """One label; (x, y) is the lower left corner, all values in points.
    layout: "notes" (room for handwriting), "compact" (code below the QR code), "qr" (QR code only)."""
    if layout == "notes":
        return _draw_label_notes(c, x, y, w, h, url, code, name, mark)
    if layout == "tiny":
        return _draw_label_tiny(c, x, y, w, h, url, code, name, mark)
    if layout in ("side", "strip"):                  # a strip is a low "side" label: code at its right end
        return _draw_label_side(c, x, y, w, h, url, code, name, mark)
    if layout == "qr":
        pad = min(w, h) * 0.08  # keeps a quiet zone around the code
        qr = min(w, h) - 2 * pad
        return _draw_qr(c, url, x + (w - qr) / 2, y + (h - qr) / 2, qr, mark)
    # compact: QR on top, code centred below, optional name underneath
    pad = min(w, h) * 0.07
    code_h = h * 0.22
    name_h = h * 0.15 if name else 0
    qr = min(w - 2 * pad, h - code_h - name_h - 2 * pad)
    _draw_qr(c, url, x + (w - qr) / 2, y + h - pad - qr, qr, mark)
    size = _fit(code, CODE_FONT, code_h * 0.95, w - 2 * pad)
    c.setFont(CODE_FONT, size)
    c.drawCentredString(x + w / 2, y + pad + name_h + (code_h - size * 0.7) / 2, code)
    if name:
        small = _fit(name, TEXT_FONT, name_h * 0.8, w - 2 * pad, min_size=3.5)
        c.setFont(TEXT_FONT, small)
        c.drawCentredString(x + w / 2, y + pad + (name_h - small * 0.7) / 2,
                            _clip(name, TEXT_FONT, small, w - 2 * pad))


# Compact and QR-only labels need far less room than the format's cells, so on cut sheets
# (the user cuts them out anyway) they are packed tighter to save paper. Sizes in mm.
# The compartment label (tiny) and the label with text beside the code (side) have a size of their own on
# cut sheets: 32 x 10 mm (5 x 27 on A4) and 66 x 33 mm (three side by side, 3 x 8).
# Strips are 90 x 15 mm, two side by side (36 on A4), low enough for a row of Dymo tape beside one.
PACKED_SIZE = {"compact": (20, 27), "qr": (20, 20), "tiny": (32, 10), "side": (66, 33), "strip": (90, 15)}
PACK_MARGIN = {"side": 6}       # mm around the grid; 10 unless named here
OWN_SIZE = ("tiny", "side", "strip")     # these always take their size, the others only when more fit


def pack(fmt, layout: str) -> dict:
    """The format as a dict; on cut sheets the layouts above get their own, smaller grid."""
    f = dict(fmt)
    # only the roomy cut sheets: a strip format (cells under 25 mm high) is chosen for its size and keeps it
    if layout in PACKED_SIZE and f["cut_lines"] and f["cols"] * f["rows"] > 1 and f["height"] >= 25:
        w, h = PACKED_SIZE[layout]
        margin = PACK_MARGIN.get(layout, 10)
        cols = int((f["page_w"] - 2 * margin) // w)
        rows = int((f["page_h"] - 2 * margin) // h)
        if cols >= 1 and rows >= 1 and (layout in OWN_SIZE or cols * rows > f["cols"] * f["rows"]):
            f.update(width=w, height=h, cols=cols, rows=rows, gap_x=0, gap_y=0,
                     margin_left=(f["page_w"] - cols * w) / 2, margin_top=(f["page_h"] - rows * h) / 2)
    return f


def per_page(fmt, layout: str) -> int:
    """Labels on one sheet for this format and layout (compact and QR-only are packed tighter)."""
    f = pack(fmt, layout if layout in LAYOUTS else "notes")
    return f["cols"] * f["rows"]


def sheet_pdf(fmt, labels: list[tuple[str, str]], instance: str, skip: int = 0,
              layout: str = "notes", mark: bool = True) -> bytes:
    """fmt: a label_format row. labels: (code, name) pairs. skip: used positions on the first sheet.
    layout: see _draw_label. mark: put a small K in the middle of the QR code."""
    layout = layout if layout in LAYOUTS else "notes"
    fmt = pack(fmt, layout)
    out = io.BytesIO()
    pw, ph = fmt["page_w"] * mm, fmt["page_h"] * mm
    c = canvas.Canvas(out, pagesize=(pw, ph))
    c.setTitle("Labels")
    w, h = fmt["width"] * mm, fmt["height"] * mm
    per_page = fmt["cols"] * fmt["rows"]
    pos = max(0, skip) % per_page
    for i, (code, name) in enumerate(labels):
        if i and pos == 0:
            c.showPage()
        if pos == 0 or i == 0:
            if fmt["cut_lines"]:
                _cut_lines(c, fmt, ph)
        col, row = pos % fmt["cols"], pos // fmt["cols"]
        x = (fmt["margin_left"] + col * (fmt["width"] + fmt["gap_x"])) * mm
        y = ph - (fmt["margin_top"] + row * (fmt["height"] + fmt["gap_y"])) * mm - h
        _draw_label(c, x, y, w, h, code_uri(instance, code), code, name, layout, mark)
        pos = (pos + 1) % per_page
    c.save()
    return out.getvalue()


def _cut_lines(c: canvas.Canvas, fmt, ph: float) -> None:
    c.saveState()
    c.setStrokeGray(0.6)
    c.setLineWidth(0.3)
    c.setDash(2, 2)
    for col in range(fmt["cols"]):
        for row in range(fmt["rows"]):
            x = (fmt["margin_left"] + col * (fmt["width"] + fmt["gap_x"])) * mm
            y = ph - (fmt["margin_top"] + row * (fmt["height"] + fmt["gap_y"])) * mm
            c.rect(x, y - fmt["height"] * mm, fmt["width"] * mm, fmt["height"] * mm, stroke=1, fill=0)
    c.restoreState()

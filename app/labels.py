"""Label sheets as PDF: a QR code plus the human-readable code, laid out in millimetres."""
from __future__ import annotations

import io

import segno
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

CODE_FONT = "Courier-Bold"
TEXT_FONT = "Helvetica"


def qr_svg(content: str) -> bytes:
    out = io.BytesIO()
    segno.make(content, error="m").save(out, kind="svg", scale=4, border=2, xmldecl=False)
    return out.getvalue()


def _draw_qr(c: canvas.Canvas, content: str, x: float, y: float, size: float) -> None:
    """Draw the QR matrix as vector squares; (x, y) is the lower left corner."""
    matrix = [list(row) for row in segno.make(content, error="m").matrix]
    n = len(matrix)
    cell = size / n
    c.setFillGray(0)
    for r, row in enumerate(matrix):
        for col, dark in enumerate(row):
            if dark:
                # Slight overlap avoids hairline gaps between neighbouring modules.
                c.rect(x + col * cell, y + (n - 1 - r) * cell, cell * 1.03, cell * 1.03,
                       stroke=0, fill=1)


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
                      url: str, code: str, name: str) -> None:
    """Label with room for handwriting: small QR and code on top, ruled lines below."""
    pad = min(w, h) * 0.07
    if w >= h * 1.5:
        # Wide: QR on the left; code on top right, lines below it.
        qr = h - 2 * pad
        _draw_qr(c, url, x + pad, y + pad, qr)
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
        _draw_qr(c, url, x + pad, top - qr, qr)
        tx, tw = x + qr + 2 * pad, w - qr - 3 * pad
        size = _fit(code, CODE_FONT, min(qr * 0.5, 24), tw)
        c.setFont(CODE_FONT, size)
        c.drawString(tx, top - qr / 2 - size * 0.35, code)
        _ruled_lines(c, x + pad, x + w - pad, y + pad, top - qr - pad * 0.6, name)


def _draw_label(c: canvas.Canvas, x: float, y: float, w: float, h: float,
                url: str, code: str, name: str, notes: bool = False) -> None:
    """One label; (x, y) is the lower left corner, all values in points."""
    if notes:
        return _draw_label_notes(c, x, y, w, h, url, code, name)
    pad = min(w, h) * 0.07
    if w >= h * 1.5:
        # Wide label: QR on the left, code and name to the right.
        qr = h - 2 * pad
        _draw_qr(c, url, x + pad, y + pad, qr)
        tx, tw = x + qr + 2.2 * pad, w - qr - 3.2 * pad
        size = _fit(code, CODE_FONT, min(h * 0.38, 30), tw)
        c.setFont(CODE_FONT, size)
        if name:
            c.drawString(tx, y + h * 0.52, code)
            small = max(4.5, min(size * 0.5, 9))
            c.setFont(TEXT_FONT, small)
            c.drawString(tx, y + h * 0.52 - small * 1.4, _clip(name, TEXT_FONT, small, tw))
        else:
            c.drawString(tx, y + h / 2 - size * 0.35, code)
    else:
        # Tall or square label: QR on top, code centred below, optional name underneath.
        code_h = h * 0.22
        name_h = h * 0.15 if name else 0
        qr = min(w - 2 * pad, h - code_h - name_h - 2 * pad)
        _draw_qr(c, url, x + (w - qr) / 2, y + h - pad - qr, qr)
        size = _fit(code, CODE_FONT, code_h * 0.95, w - 2 * pad)
        c.setFont(CODE_FONT, size)
        c.drawCentredString(x + w / 2, y + pad + name_h + (code_h - size * 0.7) / 2, code)
        if name:
            small = _fit(name, TEXT_FONT, name_h * 0.8, w - 2 * pad, min_size=3.5)
            c.setFont(TEXT_FONT, small)
            c.drawCentredString(x + w / 2, y + pad + (name_h - small * 0.7) / 2,
                                _clip(name, TEXT_FONT, small, w - 2 * pad))


def sheet_pdf(fmt, labels: list[tuple[str, str]], base_url: str, skip: int = 0,
              notes: bool = False) -> bytes:
    """fmt: a label_format row. labels: (code, name) pairs. skip: used positions on the first sheet.
    notes: leave room for handwriting (smaller QR, ruled lines)."""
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
        _draw_label(c, x, y, w, h, f"{base_url}/c/{code}", code, name, notes)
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

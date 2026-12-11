from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile

from .. import ai, bom, db, i18n
from ..web import MAX_PHOTO, Ctx, _sniff, ctx

router = APIRouter()
MAX_TEXT = 200_000


def _page(c: Ctx, text: str = "", error: str = ""):
    entries = bom.locate(c.con, bom.parse(text)) if text.strip() else None
    counts = {s: sum(1 for e in entries or [] if e["status"] == s) for s in ("ok", "short", "similar", "missing")}
    return c.render("bom.html", text=text, entries=entries, counts=counts, error=error)


@router.get("/bom")
def bom_page(c: Ctx = Depends(ctx)):
    return _page(c)


@router.post("/bom")
def bom_find(c: Ctx = Depends(ctx), text: str = Form(""), file: list[UploadFile] = File(default=[]),
             photo: list[UploadFile] = File(default=[])):
    """A parts list as text, as a CSV file or as photos (read by the AI): where its parts lie."""
    text = text[:MAX_TEXT]
    for upload in file[:1]:
        data = upload.file.read(MAX_TEXT + 1)
        if len(data) > MAX_TEXT or b"\x00" in data or _sniff(data):
            return _page(c, text, c.t("This file is not a text or CSV file."))
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
    images = []
    for upload in photo[:ai.MAX_PHOTOS]:
        data = upload.file.read(MAX_PHOTO + 1)
        kind = _sniff(data)
        if kind and len(data) <= MAX_PHOTO:
            images.append((data, kind[1]))
    if photo and not images:
        return _page(c, text, c.t("The photo could not be read (JPEG, PNG or WebP, up to 15 MB)."))
    if images:
        if not ai.enabled():
            return _page(c, text, c.t("Reading a photo needs the AI. Paste the list as text or upload a CSV file."))
        try:
            rows = ai.read_bom(images, i18n.ai_language(c.locale))
        except ai.AIError as e:
            return _page(c, text, c.t(str(e)))
        if not rows:
            return _page(c, text, c.t("No parts list found in the photo."))
        text = bom.as_text(rows)
    return _page(c, text)

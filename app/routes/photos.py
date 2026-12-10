from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse

from .. import db
from ..web import PHOTO_NAME, Ctx, _get_item, _store_photos, ctx

router = APIRouter()


@router.post("/i/{item_id}/photo")
def add_photo(item_id: int, c: Ctx = Depends(ctx), photo: list[UploadFile] = File(default=[])):
    _get_item(c, item_id)
    stored = _store_photos(photo)
    if not stored:
        return c.redirect(f"/i/{item_id}", "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    for s_ in stored:
        c.con.execute("INSERT INTO photo(item_id,file) VALUES(?,?)", (item_id, s_[0]))
    return c.redirect(f"/i/{item_id}")


@router.post("/photo/{photo_id}/main")
def main_photo(photo_id: int, c: Ctx = Depends(ctx)):
    """This photo represents the item in lists and comes first on its page."""
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    c.con.execute("UPDATE photo SET main=(id=?) WHERE item_id=?", (photo_id, p["item_id"]))
    return c.redirect(f"/i/{p['item_id']}")


def _contents_tree(c: Ctx, root: int) -> list[dict]:
    """Everything inside an item in tree order, for "what is here on the photo": [{id, name, kind, depth}]."""
    where, args = db.scope(c.con)
    rows = c.con.execute(f"SELECT id, parent_id, kind, name FROM item i WHERE draft=0{where} ORDER BY pos, id", args).fetchall()
    by_parent: dict = {}
    for r in rows:
        by_parent.setdefault(r["parent_id"], []).append(r)
    names = {r["id"]: r for r in rows}
    for s in c.con.execute("SELECT item_id, parent_id FROM stock"):            # things that also lie here
        if s["item_id"] in names:
            by_parent.setdefault(s["parent_id"], []).append(names[s["item_id"]])
    out: list[dict] = []

    def walk(parent, depth):
        for r in by_parent.get(parent, []):
            if len(out) >= 600:
                return
            out.append({"id": r["id"], "name": r["name"], "kind": r["kind"], "depth": depth})
            if depth < 30 and r["kind"] != "thing":
                walk(r["id"], depth + 1)

    walk(root, 0)
    return out


@router.get("/photo/{photo_id}/marks")
def photo_marks_page(photo_id: int, c: Ctx = Depends(ctx)):
    """Mark on a photo where the boxes and things in it are: tap the spot, pick what is there."""
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    return c.render("photo_marks.html", photo=p, owner=db.item(c.con, p["item_id"]),
                    marks=db.marks_on(c.con, photo_id), contents=_contents_tree(c, p["item_id"]))


@router.post("/photo/{photo_id}/marks")
def photo_mark_add(photo_id: int, c: Ctx = Depends(ctx), pick: str = Form(""), item_id: str = Form(""),
                   item_text: str = Form(""), x: str = Form(""), y: str = Form("")):
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    back = f"/photo/{photo_id}/marks"
    target = next((int(v) for v in (pick, item_id) if v.isdigit() and db.item(c.con, int(v))), None)
    if not target and item_text.strip():
        code = db.norm_code(item_text)
        row = c.con.execute("SELECT item_id FROM code WHERE code=?", (code,)).fetchone() if db.code_valid(code) else None
        hits = [h for h in db.search(c.con, item_text, None, False, limit=5)
                if h["name"].casefold() == item_text.strip().casefold()] if not (row and row["item_id"]) else []
        target = row["item_id"] if row and row["item_id"] else (hits[0]["id"] if len(hits) == 1 else None)
    try:
        fx, fy = float(x), float(y)
    except ValueError:
        return c.redirect(back)
    if not target:
        return c.redirect(back, "Nothing found.")
    db.set_mark(c.con, photo_id, target, fx, fy)
    return c.redirect(back)


@router.post("/photo/mark/{mark_id}/delete")
def photo_mark_delete(mark_id: int, c: Ctx = Depends(ctx)):
    row = c.con.execute("SELECT photo_id FROM photo_mark WHERE id=?", (mark_id,)).fetchone()
    c.con.execute("DELETE FROM photo_mark WHERE id=?", (mark_id,))
    return c.redirect(f"/photo/{row['photo_id']}/marks" if row else "/")


@router.post("/photo/{photo_id}/rotate")
def rotate_photo(photo_id: int, c: Ctx = Depends(ctx), direction: str = Form("right")):
    """Turn a photo by a quarter. The turned picture gets a new file name, so no browser shows the old one."""
    from PIL import Image, ImageOps
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    back = f"/i/{p['item_id']}"
    old = db.PHOTO_DIR / p["file"]
    try:
        with Image.open(old) as img:
            fmt = img.format
            img = ImageOps.exif_transpose(img)           # a phone's "this side up" note becomes real pixels first
            img = img.transpose(Image.Transpose.ROTATE_90 if direction == "left" else Image.Transpose.ROTATE_270)
            name = f"{uuid.uuid4().hex}.{old.suffix.lstrip('.')}"
            img.save(db.PHOTO_DIR / name, format=fmt, **({"quality": 92} if fmt in ("JPEG", "WEBP") else {}))
    except (OSError, ValueError):
        return c.redirect(back, "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    c.con.execute("UPDATE photo SET file=?, original='', crop='' WHERE id=?", (name, photo_id))
    db.turn_marks(c.con, photo_id, direction)
    c.con.commit()
    keep = db.trash_files(c.con) | db.photo_files(c.con)
    for f in (p["file"], p["original"]):
        if f and f not in keep:
            (db.PHOTO_DIR / f).unlink(missing_ok=True)
    return c.redirect(back)


def _crop_rect(text: str) -> tuple[float, float, float, float]:
    try:
        x, y, w, h = (float(v) for v in text.split(","))
        return x, y, w, h
    except ValueError:
        return 0.0, 0.0, 1.0, 1.0


@router.get("/photo/{photo_id}/crop")
def crop_page(photo_id: int, c: Ctx = Depends(ctx)):
    """Choose the part of a photo to show; the whole picture is kept."""
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    return c.render("photo_crop.html", photo=p, owner=db.item(c.con, p["item_id"]),
                    whole=p["original"] or p["file"], rect=_crop_rect(p["crop"]) if p["original"] else (0, 0, 1, 1))


@router.post("/photo/{photo_id}/crop")
def crop_photo(photo_id: int, c: Ctx = Depends(ctx), x: float = Form(0), y: float = Form(0), w: float = Form(1), h: float = Form(1),
               whole: str = Form("")):
    """Show only a part of the photo (x, y, w, h as parts of the whole picture), or the whole picture again."""
    from PIL import Image, ImageOps
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    back = f"/i/{p['item_id']}"
    source = p["original"] or p["file"]
    old_rect = _crop_rect(p["crop"]) if p["original"] else (0.0, 0.0, 1.0, 1.0)
    x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
    w, h = min(max(w, 0.0), 1.0 - x), min(max(h, 0.0), 1.0 - y)
    if whole or w < 0.02 or h < 0.02 or (w > 0.995 and h > 0.995):          # the whole photo again
        if p["original"]:
            c.con.execute("UPDATE photo SET file=?, original='', crop='' WHERE id=?", (p["original"], photo_id))
            db.crop_marks(c.con, photo_id, old_rect, (0.0, 0.0, 1.0, 1.0))
            c.con.commit()
            if p["file"] not in db.trash_files(c.con) | db.photo_files(c.con):
                (db.PHOTO_DIR / p["file"]).unlink(missing_ok=True)
        return c.redirect(back)
    try:
        with Image.open(db.PHOTO_DIR / source) as img:
            fmt = img.format
            img = ImageOps.exif_transpose(img)
            box = (round(x * img.width), round(y * img.height), round((x + w) * img.width), round((y + h) * img.height))
            part = img.crop(box)
            name = f"{uuid.uuid4().hex}.{Path(source).suffix.lstrip('.')}"
            part.save(db.PHOTO_DIR / name, format=fmt, **({"quality": 92} if fmt in ("JPEG", "WEBP") else {}))
    except (OSError, ValueError):
        return c.redirect(back, "The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")
    c.con.execute("UPDATE photo SET file=?, original=?, crop=? WHERE id=?", (name, source, f"{x:.5f},{y:.5f},{w:.5f},{h:.5f}", photo_id))
    db.crop_marks(c.con, photo_id, old_rect, (x, y, w, h))
    c.con.commit()
    if p["original"] and p["file"] not in db.trash_files(c.con) | db.photo_files(c.con):
        (db.PHOTO_DIR / p["file"]).unlink(missing_ok=True)       # the previous part; the whole picture stays
    return c.redirect(back)


@router.post("/photos/pending/edit")
def edit_pending_photo(c: Ctx = Depends(ctx), name: str = Form(""), turns: int = Form(0),
                       x: float = Form(0), y: float = Form(0), w: float = Form(1), h: float = Form(1)):
    """A photo uploaded for a new item that is not saved yet: turned by quarters to the right, then cut to
    x, y, w, h (parts of the turned picture). Returns the name of the new file; the old one goes."""
    from PIL import Image, ImageOps
    path = db.PHOTO_DIR / name
    if not PHOTO_NAME.match(name) or not path.is_file() or name in db.photo_files(c.con) | db.trash_files(c.con):
        return JSONResponse({"error": c.t("Not found.")}, status_code=404)
    x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
    w, h = min(max(w, 0.0), 1.0 - x), min(max(h, 0.0), 1.0 - y)
    try:
        with Image.open(path) as img:
            fmt = img.format
            img = ImageOps.exif_transpose(img)
            for _turn in range(turns % 4):
                img = img.transpose(Image.Transpose.ROTATE_270)          # a quarter to the right
            if w >= 0.02 and h >= 0.02 and not (w > 0.995 and h > 0.995):
                img = img.crop((round(x * img.width), round(y * img.height), round((x + w) * img.width), round((y + h) * img.height)))
            new = f"{uuid.uuid4().hex}.{path.suffix.lstrip('.')}"
            img.save(db.PHOTO_DIR / new, format=fmt, **({"quality": 92} if fmt in ("JPEG", "WEBP") else {}))
    except (OSError, ValueError):
        return JSONResponse({"error": c.t("The photo could not be read (JPEG, PNG or WebP, up to 15 MB).")}, status_code=400)
    path.unlink(missing_ok=True)
    return {"name": new}


@router.post("/photo/{photo_id}/delete")
def delete_photo(photo_id: int, c: Ctx = Depends(ctx)):
    p = c.con.execute("SELECT * FROM photo WHERE id=?", (photo_id,)).fetchone()
    if not p:
        return c.redirect("/")
    c.con.execute("DELETE FROM photo WHERE id=?", (photo_id,))
    (db.PHOTO_DIR / p["file"]).unlink(missing_ok=True)
    return c.redirect(f"/i/{p['item_id']}")

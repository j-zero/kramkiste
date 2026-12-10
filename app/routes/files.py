from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse, Response

from .. import db
from ..web import FILE_KINDS, FILE_NAME, MAX_FILE, PHOTO_NAME, Ctx, _file_kind, _get_item, ctx, file_thumb

router = APIRouter()


@router.post("/i/{item_id}/files")
def files_add(item_id: int, c: Ctx = Depends(ctx), file: list[UploadFile] = File(default=[])):
    """Attach files to an item: datasheets, manuals, drawings, archives."""
    _get_item(c, item_id)
    added, refused = 0, []
    for up in file[:20]:
        if not up or not up.filename:
            continue
        head = up.file.read(512)
        kind = _file_kind(head)
        if not kind:
            refused.append(up.filename)
            continue
        stored = f"{uuid.uuid4().hex}.{kind[1]}"
        target = db.FILE_DIR / stored
        size = len(head)
        with open(target, "wb") as out:              # written in pieces: archives can be large
            out.write(head)
            while chunk := up.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE:
                    break
                out.write(chunk)
        if size > MAX_FILE:
            target.unlink(missing_ok=True)
            refused.append(up.filename)
            continue
        name = Path(up.filename).name.strip()[:200] or stored
        c.con.execute("INSERT INTO attachment(item_id,name,stored,size,type) VALUES(?,?,?,?,?)", (item_id, name, stored, size, kind[2]))
        db.log(c.con, item_id, "file", name)
        added += 1
    if refused:
        return c.redirect(f"/i/{item_id}", c.t("Not attached (only PDF, pictures and archives up to 100 MB): {names}", names=", ".join(refused)))
    return c.redirect(f"/i/{item_id}", c.t("Files attached: {n}", n=added) if added else "Nothing selected.")


@router.get("/file/{file_id}/thumb")
def file_thumb_get(file_id: int, c: Ctx = Depends(ctx)):
    r = c.con.execute("SELECT stored, type FROM attachment WHERE id=?", (file_id,)).fetchone()
    target = file_thumb(r["stored"], r["type"]) if r else None
    if not target:
        return Response(status_code=404)
    return FileResponse(target, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/file/{file_id}/{name}")
def file_get(file_id: int, name: str, c: Ctx = Depends(ctx)):
    r = c.con.execute("SELECT * FROM attachment WHERE id=?", (file_id,)).fetchone()
    if not r or not FILE_NAME.match(r["stored"]) or not (db.FILE_DIR / r["stored"]).is_file():
        return Response(status_code=404)
    inline = any(k[2] == r["type"] and k[3] for k in FILE_KINDS)
    return FileResponse(db.FILE_DIR / r["stored"], media_type=r["type"], filename=r["name"],
                        content_disposition_type="inline" if inline else "attachment",
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
                                 "Cache-Control": "private, max-age=86400"})


@router.post("/file/{file_id}/delete")
def file_delete(file_id: int, c: Ctx = Depends(ctx)):
    r = c.con.execute("SELECT * FROM attachment WHERE id=?", (file_id,)).fetchone()
    if not r:
        return c.redirect("/", "Not found.")
    c.con.execute("DELETE FROM attachment WHERE id=?", (file_id,))
    db.log(c.con, r["item_id"], "file removed", r["name"])
    if FILE_NAME.match(r["stored"]):
        (db.FILE_DIR / r["stored"]).unlink(missing_ok=True)
        db.drop_thumb(r["stored"])
    return c.redirect(f"/i/{r['item_id']}")


@router.get("/media/{name}")
def media(name: str, c: Ctx = Depends(ctx)):
    if not PHOTO_NAME.match(name) or not (db.PHOTO_DIR / name).is_file():
        return Response(status_code=404)
    return FileResponse(db.PHOTO_DIR / name, headers={"Cache-Control": "private, max-age=31536000"})

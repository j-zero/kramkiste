from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import APIRouter, Depends, Form
from fastapi.responses import FileResponse, JSONResponse, Response

from .. import db, i18n, proxyauth, version
from ..web import APP_NAME, HERE, SESSION_DAYS, Ctx, hash_pw, open_ctx

router = APIRouter()


def check_pw(password: str, stored: str) -> bool:
    try:
        salt, key = stored.split(":")
        test = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    except ValueError:
        return False
    return hmac.compare_digest(test.hex(), key)


def _sign_in(c: Ctx, user_id: int) -> Response:
    token = secrets.token_urlsafe(32)
    c.con.execute("DELETE FROM sessions WHERE expires <= datetime('now')")
    c.con.execute("INSERT INTO sessions(token,user_id,expires) VALUES(?,?,datetime('now',?))",
                  (token, user_id, f"+{SESSION_DAYS} days"))
    response = c.redirect("/")
    response.set_cookie("session", token, max_age=SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=c.request.url.scheme == "https")
    return response


@router.get("/setup")
def setup_page(c: Ctx = Depends(open_ctx)):
    if c.con.execute("SELECT 1 FROM users").fetchone():
        return c.redirect("/login")
    return c.render("setup.html", locales=i18n.locales(), locale=c.locale)


@router.post("/setup")
def setup(c: Ctx = Depends(open_ctx), name: str = Form(), password: str = Form(),
          locale: str = Form("en")):
    if c.con.execute("SELECT 1 FROM users").fetchone():
        return c.redirect("/login")
    if not name.strip() or len(password) < 6:
        return c.redirect("/setup", "Name and a password of at least 6 characters are required.")
    cur = c.con.execute("INSERT INTO users(name,pw,admin,locale) VALUES(?,?,1,?)",
                        (name.strip(), hash_pw(password), locale))
    return _sign_in(c, cur.lastrowid)


@router.get("/login")
def login_page(c: Ctx = Depends(open_ctx)):
    if c.user:                                  # already signed in by the proxy
        return c.redirect("/")
    return c.render("login.html", proxy_login=getattr(c.request.state, "proxy_login", ""))


@router.post("/login")
def login(c: Ctx = Depends(open_ctx), name: str = Form(), password: str = Form()):
    user = c.con.execute("SELECT * FROM users WHERE name=? COLLATE NOCASE", (name.strip(),)).fetchone()
    if not user or not check_pw(password, user["pw"]):
        time.sleep(1)
        return c.redirect("/login", "Wrong name or password.")
    return _sign_in(c, user["id"])


@router.post("/logout")
def logout(c: Ctx = Depends(open_ctx)):
    c.con.execute("DELETE FROM sessions WHERE token=?", (c.request.cookies.get("session", ""),))
    # signed in by a proxy: only the proxy can sign out (Cloudflare: /cdn-cgi/access/logout)
    response = c.redirect(proxyauth.logout_url() if getattr(c.request.state, "proxy_login", "") and proxyauth.logout_url() else "/login")
    response.delete_cookie("session")
    return response


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/instance.json")
def instance_info():
    """Public on purpose: the Android app reads the instance ID from the address (and could find
    servers on the network later). It reveals nothing that is not in every printed QR code."""
    con = db.connect()
    try:
        value = db.instance_id(con)
        aliases = db.instance_aliases(con)
        con.commit()
    finally:
        con.close()
    return {"app": "kramkiste", "id": value, "aliases": aliases, "version": version.VERSION, "release": version.RELEASE}


@router.get("/manifest.webmanifest")
def manifest():
    return JSONResponse({
        "name": APP_NAME, "short_name": APP_NAME, "start_url": "/", "display": "standalone",
        "background_color": "#282828", "theme_color": "#282828",
        "icons": [
            {"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
            {"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
    }, media_type="application/manifest+json")


@router.get("/sw.js")
def service_worker():
    # Served from the root so its scope covers the whole app.
    return FileResponse(HERE / "static" / "sw.js", media_type="text/javascript")

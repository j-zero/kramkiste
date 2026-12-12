"""Sign-in by a proxy in front of Kramkiste: the proxy has already checked who it is and says so in a header.

Two ways, set in the environment (both optional; without them only the password login exists):

- Cloudflare Access: CF_ACCESS_TEAM (e.g. "myteam" or "myteam.cloudflareaccess.com") and CF_ACCESS_AUD (the
  "Application Audience (AUD) tag" of the Access application). Every request carries a token signed by
  Cloudflare (header Cf-Access-Jwt-Assertion, or the cookie CF_Authorization); its signature, audience, issuer and
  time are checked, its e-mail is the user. A forged header is worthless, even on a request past Cloudflare.
- Any other proxy (Authelia, authentik, oauth2-proxy, Caddy, nginx with auth_request …): AUTH_HEADER names the
  header with the user name or e-mail, e.g. Remote-User. That header is believed, so Kramkiste must only be
  reachable through the proxy; AUTH_PROXY_SECRET adds a check: the proxy also sends X-Proxy-Secret with this value.

The user: the one whose login name or proxy login (Settings › Users) equals the value. AUTH_CREATE_USERS=1 creates
unknown ones (not administrators; on an empty system the first one is). AUTH_LOGOUT_URL: where "Sign out" leads
(Cloudflare: /cdn-cgi/access/logout).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time

PROXY_SECRET_HEADER = "x-proxy-secret"
_SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")     # DigestInfo of SHA-256 (RFC 8017)


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def cf_team() -> str:
    team = _env("CF_ACCESS_TEAM").removeprefix("https://").rstrip("/")
    return team if not team or "." in team else f"{team}.cloudflareaccess.com"


def enabled() -> bool:
    return bool((cf_team() and _env("CF_ACCESS_AUD")) or _env("AUTH_HEADER"))


def create_users() -> bool:
    return _env("AUTH_CREATE_USERS").lower() in ("1", "true", "yes", "on")


def logout_url() -> str:
    return _env("AUTH_LOGOUT_URL") or ("/cdn-cgi/access/logout" if cf_team() and _env("CF_ACCESS_AUD") else "")


# ------------------------------------------------- Cloudflare Access: RS256 tokens checked against the team's keys

_KEYS: dict[str, tuple[int, int]] = {}      # kid -> (n, e)
_KEYS_AT = 0.0
_LOCK = threading.Lock()


def _b64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _int(part: str) -> int:
    return int.from_bytes(_b64(part), "big")


def fetch_keys(team: str) -> dict:
    """The public keys of the Access team (https://<team>/cdn-cgi/access/certs)."""
    import httpx
    r = httpx.get(f"https://{team}/cdn-cgi/access/certs", timeout=10)
    r.raise_for_status()
    return r.json()


def _key(kid: str) -> tuple[int, int] | None:
    """A signing key by its id; the list is fetched again after an hour or for an unknown id (keys rotate),
    at most once a minute."""
    global _KEYS_AT
    with _LOCK:
        stale = time.time() - _KEYS_AT > 3600 or (kid not in _KEYS and time.time() - _KEYS_AT > 60)
        if stale:
            try:
                data = fetch_keys(cf_team())
                _KEYS.clear()
                _KEYS.update({k["kid"]: (_int(k["n"]), _int(k["e"])) for k in data.get("keys", [])
                              if k.get("kty") == "RSA" and k.get("kid") and k.get("n") and k.get("e")})
                _KEYS_AT = time.time()
            except Exception as e:         # Cloudflare not reachable: the known keys stay, nobody new gets in
                logging.getLogger("kramkiste").warning("Cloudflare Access keys not fetched: %s", e)
        return _KEYS.get(kid)


def rs256_valid(signed: bytes, signature: bytes, n: int, e: int) -> bool:
    """RSASSA-PKCS1-v1_5 with SHA-256: the signature, raised to e, must equal exactly the padded digest
    (compared as a whole, never parsed, so no forged padding can pass)."""
    size = (n.bit_length() + 7) // 8
    if len(signature) != size or size < 256:
        return False
    s = int.from_bytes(signature, "big")
    if s >= n:
        return False
    digest = _SHA256_INFO + hashlib.sha256(signed).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return hmac.compare_digest(pow(s, e, n).to_bytes(size, "big"), expected)


def cloudflare_user(token: str, now: float | None = None) -> str:
    """The e-mail of a valid Cloudflare Access token, else ''."""
    try:
        head_b64, body_b64, sig_b64 = token.split(".")
        head, body = json.loads(_b64(head_b64)), json.loads(_b64(body_b64))
    except (ValueError, TypeError):
        return ""
    if not isinstance(head, dict) or not isinstance(body, dict) or head.get("alg") != "RS256":
        return ""
    key = _key(str(head.get("kid", "")))
    if not key or not rs256_valid(f"{head_b64}.{body_b64}".encode(), _b64(sig_b64), *key):
        return ""
    now = time.time() if now is None else now
    aud = body.get("aud")
    if _env("CF_ACCESS_AUD") not in (aud if isinstance(aud, list) else [aud]):
        return ""
    if body.get("iss") != f"https://{cf_team()}":
        return ""
    if not isinstance(body.get("exp"), (int, float)) or body["exp"] < now - 30 or body.get("nbf", 0) > now + 30:
        return ""
    return str(body.get("email") or "").strip()


# ------------------------------------------------- who is it

def login_of(request) -> str:
    """The login the proxy vouches for in this request, '' for none."""
    if cf_team() and _env("CF_ACCESS_AUD"):
        token = request.headers.get("cf-access-jwt-assertion") or request.cookies.get("CF_Authorization", "")
        return cloudflare_user(token) if token else ""
    header = _env("AUTH_HEADER")
    if not header:
        return ""
    secret = _env("AUTH_PROXY_SECRET")
    if secret and not hmac.compare_digest(request.headers.get(PROXY_SECRET_HEADER, "").encode(), secret.encode()):
        return ""
    return " ".join(request.headers.get(header, "").split())[:200]


def user_for(con, login: str, locale: str = "en"):
    """The user of a proxy login: by login name or proxy login; created when that is switched on."""
    if not login:
        return None
    user = con.execute("SELECT * FROM users WHERE name=? COLLATE NOCASE OR (proxy_login!='' AND proxy_login=? COLLATE NOCASE) "
                       "ORDER BY name=? COLLATE NOCASE DESC LIMIT 1", (login, login, login)).fetchone()
    if user or not create_users():
        return user
    base = re.sub(r"[^\w.\-]", "", login.split("@")[0]) or "user"
    name, n = base, 1
    while con.execute("SELECT 1 FROM users WHERE name=? COLLATE NOCASE", (name,)).fetchone():
        n += 1
        name = f"{base}{n}"
    first = not con.execute("SELECT 1 FROM users").fetchone()
    # an unknown password: this user signs in through the proxy only (until an administrator sets one)
    from .web import hash_pw
    uid = con.execute("INSERT INTO users(name,pw,admin,locale,display_name,proxy_login) VALUES(?,?,?,?,?,?)",
                      (name, hash_pw(secrets.token_urlsafe(24)), 1 if first else 0, locale, name[:1].upper() + name[1:], login)).lastrowid
    con.commit()
    return con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

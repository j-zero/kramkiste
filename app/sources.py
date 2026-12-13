"""Fact sources: outside services that recognise a thing by its barcode or name and know facts about it
(brand, nutrition table, datasheet …). Each collection chooses its sources in Settings › Collections.

A source answers with candidates; the user picks one and ticks what is taken over. Nothing is written
without that, except when a scanned barcode creates a new thing (then everything of the one hit is taken).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import ipaddress
import json
import re
import secrets
import socket
import time
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import quote

from . import pinout, pinout_web, version

TIMEOUT = 15.0
USER_AGENT = f"Kramkiste/{version.RELEASE} (self-hosted home inventory)"
EAN = re.compile(r"^\d{8}$|^\d{12,14}$")


class SourceError(Exception):
    pass


@dataclass
class Candidate:
    """One thing a source found."""
    source: str                     # id of the source
    ref: str                        # what finds it again at the source: barcode, part number
    title: str
    brand: str = ""
    description: str = ""
    facts: list[tuple[str, str]] = field(default_factory=list)      # values for the thing
    tags: list[str] = field(default_factory=list)
    image_url: str = ""
    files: list[tuple[str, str]] = field(default_factory=list)      # (name, URL of a PDF)
    url: str = ""                   # its page at the source
    barcode: str = ""
    pinout: str = ""                # pin assignment as text (app/pinout.py), for chips and boards


@dataclass
class Source:
    id: str
    name: str
    info: str                       # one line for the settings
    by_barcode: bool
    by_name: bool
    lookup: Callable = None         # (query, settings, t, lang) -> list[Candidate]
    secrets: tuple = ()             # settings it needs: ((name, hint), …), e.g. (("api_key", "from …"),)
    group: str = ""                 # for the settings: Food, Electronics, Media …
    accepts: Callable | None = None  # a name query it can answer, e.g. only LCSC part numbers C12345

    @property
    def needs_key(self) -> bool:
        return bool(self.secrets)

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "info": self.info, "by_barcode": self.by_barcode,
                "by_name": self.by_name, "needs_key": self.needs_key, "group": self.group,
                "settings": [n for n, _h in self.secrets]}


def is_barcode(text: str) -> bool:
    """An EAN/UPC/GTIN: 8, 12, 13 or 14 digits with a valid check digit."""
    text = (text or "").strip()
    if not EAN.match(text):
        return False
    digits = [int(d) for d in text]
    check = digits.pop()
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits)))
    return (10 - total % 10) % 10 == check


def _need(settings: dict, *names: str) -> list[str]:
    values = [(settings or {}).get(n, "").strip() for n in names]
    if not all(values):
        raise SourceError("needs an API key")
    return values


def _get(url: str, headers: dict | None = None, **kw):
    import httpx
    try:
        r = httpx.get(url, headers={"User-Agent": USER_AGENT, **(headers or {})}, timeout=TIMEOUT, follow_redirects=True, **kw)
    except httpx.HTTPError as e:
        raise SourceError("not reachable") from e
    if r.status_code == 404:
        return None
    if r.status_code in (401, 403):
        raise SourceError("the API key was rejected")
    if r.status_code == 429:
        raise SourceError("too many requests, try again later")
    if r.status_code >= 400:
        raise SourceError(f"error {r.status_code}")
    try:
        return r.json()
    except ValueError as e:
        raise SourceError("no usable answer") from e


def _post(url: str, body: dict | None = None, headers: dict | None = None, **kw):
    import httpx
    try:
        r = httpx.post(url, json=body, headers={"User-Agent": USER_AGENT, **(headers or {})}, timeout=TIMEOUT, **kw)
    except httpx.HTTPError as e:
        raise SourceError("not reachable") from e
    if r.status_code in (401, 403):
        raise SourceError("the API key was rejected")
    if r.status_code >= 400:
        raise SourceError(f"error {r.status_code}")
    try:
        return r.json()
    except ValueError as e:
        raise SourceError("no usable answer") from e


def _num(x) -> str:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return ""
    return f"{v:.1f}".rstrip("0").rstrip(".").replace(".", ",") if v % 1 else str(int(v))


# ------------------------------------------------- Open Food Facts and its sisters (same software)

OFF_FIELDS = ("code,product_name,product_name_{lang},generic_name_{lang},brands,quantity,ingredients_text,"
              "ingredients_text_{lang},allergens_tags,nutriments,nutriscore_grade,image_front_url,image_url,"
              "categories_tags,origins,labels")


def _off_candidate(source: str, host: str, p: dict, t, lang: str) -> Candidate | None:
    name = (p.get(f"product_name_{lang}") or p.get("product_name") or "").strip()
    brands = p.get("brands") or ""
    brands = brands if isinstance(brands, list) else brands.split(",")       # the search API gives ["xx:aldi"]
    brand = (brands[0].split(":", 1)[-1].strip() if brands else "")
    brand = brand.title() if brand.islower() else brand
    if not name:
        return None
    facts: list[tuple[str, str]] = []
    if brand:
        facts.append((t("Brand"), brand))
    if p.get("quantity"):
        facts.append((t("Net quantity"), p["quantity"].strip()))
    n = p.get("nutriments") or {}
    for key, label, unit in (("energy-kcal_100g", "Energy per 100 g", "kcal"), ("fat_100g", "Fat per 100 g", "g"),
                             ("saturated-fat_100g", "Saturated fat per 100 g", "g"),
                             ("carbohydrates_100g", "Carbohydrates per 100 g", "g"), ("sugars_100g", "Sugar per 100 g", "g"),
                             ("fiber_100g", "Fibre per 100 g", "g"), ("proteins_100g", "Protein per 100 g", "g"),
                             ("salt_100g", "Salt per 100 g", "g")):
        value = _num(n.get(key))
        if value:
            facts.append((t(label), f"{value} {unit}"))
    if p.get("nutriscore_grade") and p["nutriscore_grade"] not in ("unknown", "not-applicable"):
        facts.append(("Nutri-Score", p["nutriscore_grade"].upper()))
    allergens = [a.split(":", 1)[-1].replace("-", " ") for a in p.get("allergens_tags") or []]
    if allergens:
        facts.append((t("Allergens"), ", ".join(allergens)))
    if p.get("origins"):
        facts.append((t("Origin"), p["origins"]))
    ingredients = (p.get(f"ingredients_text_{lang}") or p.get("ingredients_text") or "").strip()
    generic = (p.get(f"generic_name_{lang}") or "").strip()
    description = "\n\n".join(x for x in (generic, f"{t('Ingredients')}: {ingredients}" if ingredients else "") if x)
    code = str(p.get("code") or "")
    return Candidate(source=source, ref=code, title=f"{name}" + (f" ({p['quantity']})" if p.get("quantity") else ""),
                     brand=brand, description=description, facts=facts,
                     image_url=p.get("image_front_url") or p.get("image_url") or "",
                     url=f"https://{host}/product/{code}" if code else "", barcode=code)


def _off_lookup(source: str, host: str):
    def lookup(query: str, settings: dict, t, lang: str) -> list[Candidate]:
        fields = OFF_FIELDS.format(lang=lang)
        if is_barcode(query):
            data = _get(f"https://{host}/api/v2/product/{query}.json", params={"fields": fields})
            if not data or data.get("status") != 1:
                return []
            c = _off_candidate(source, host, data.get("product") or {}, t, lang)
            return [c] if c else []
        # by name: only Open Food Facts has a search service for programs (search.openfoodfacts.org)
        data = _get("https://search.openfoodfacts.org/search", params={"q": query, "langs": lang, "page_size": 6, "fields": fields}) or {}
        return [c for c in (_off_candidate(source, host, p, t, lang) for p in data.get("hits") or []) if c]
    return lookup


# ------------------------------------------------- UPCitemdb: barcodes of all kinds of products

def _upcitemdb(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    if not is_barcode(query):
        return []
    data = _get("https://api.upcitemdb.com/prod/trial/lookup", params={"upc": query}) or {}
    out = []
    for it in data.get("items") or []:
        if not it.get("title"):
            continue
        facts = [(t("Brand"), it["brand"])] if it.get("brand") else []
        if it.get("model"):
            facts.append((t("Model"), it["model"]))
        out.append(Candidate(source="upcitemdb", ref=it.get("ean") or query, title=it["title"], brand=it.get("brand") or "",
                             description=it.get("description") or "", facts=facts,
                             tags=[x.strip().lower() for x in (it.get("category") or "").split(">")[-1:] if x.strip()],
                             image_url=(it.get("images") or [""])[0], barcode=it.get("ean") or query))
    return out


# ------------------------------------------------- Mouser: electronic parts with datasheets

def _mouser(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    key, = _need(settings, "api_key")
    data = _post("https://api.mouser.com/api/v1/search/keyword", {"SearchByKeywordRequest": {
        "keyword": query, "records": 6, "startingRecord": 0, "searchOptions": "", "searchWithYourSignUpLanguage": ""}},
        params={"apiKey": key}) or {}
    if data.get("Errors"):
        raise SourceError("; ".join(str(e.get("Message", e)) for e in data["Errors"])[:200])
    out = []
    for p in (data.get("SearchResults") or {}).get("Parts") or []:
        mpn = p.get("ManufacturerPartNumber") or ""
        if not mpn:
            continue
        facts = [(t("Manufacturer"), p["Manufacturer"])] if p.get("Manufacturer") else []
        facts.append((t("Part number"), mpn))
        if p.get("MouserPartNumber"):
            facts.append(("Mouser", p["MouserPartNumber"]))
        seen = {n.casefold() for n, _v in facts}
        for a in p.get("ProductAttributes") or []:
            n, v = (a.get("AttributeName") or "").strip(), (a.get("AttributeValue") or "").strip()
            if n and v and n.casefold() not in seen and len(facts) < 14:
                seen.add(n.casefold())
                facts.append((n, v))
        sheet = (p.get("DataSheetUrl") or "").strip()
        out.append(Candidate(source="mouser", ref=mpn, title=f"{p.get('Manufacturer', '')} {mpn}".strip(), brand=p.get("Manufacturer") or "",
                             description=p.get("Description") or "", facts=facts,
                             tags=[p["Category"].strip().lower()] if p.get("Category") else [],
                             image_url=p.get("ImagePath") or "", files=[(f"{mpn} datasheet.pdf", sheet)] if sheet.startswith("http") else [],
                             url=p.get("ProductDetailUrl") or ""))
    return out


# ------------------------------------------------- Open Library: books by ISBN (the barcode on the back)

def _openlibrary(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    isbn = query.replace("-", "")
    if is_barcode(isbn) and isbn[:3] in ("978", "979"):
        data = _get("https://openlibrary.org/api/books", params={"bibkeys": f"ISBN:{isbn}", "format": "json", "jscmd": "data"}) or {}
        books = list(data.values())
    elif is_barcode(isbn):
        return []
    else:
        found = _get("https://openlibrary.org/search.json", params={"q": query, "limit": 5,
                     "fields": "key,title,author_name,first_publish_year,isbn,publisher,cover_i,number_of_pages_median"}) or {}
        books = [{"title": d.get("title"), "authors": [{"name": a} for a in d.get("author_name") or []],
                  "publish_date": str(d.get("first_publish_year") or ""), "publishers": [{"name": p} for p in (d.get("publisher") or [])[:1]],
                  "number_of_pages": d.get("number_of_pages_median"), "url": f"https://openlibrary.org{d['key']}" if d.get("key") else "",
                  "cover": {"large": f"https://covers.openlibrary.org/b/id/{d['cover_i']}-L.jpg"} if d.get("cover_i") else {},
                  "isbn": (d.get("isbn") or [""])[0]} for d in found.get("docs") or []]
    out = []
    for b in books:
        if not b.get("title"):
            continue
        authors = ", ".join(a.get("name", "") for a in b.get("authors") or [] if a.get("name"))
        facts = [(t("Author"), authors)] if authors else []
        for label, value in ((t("Publisher"), ", ".join(p.get("name", "") for p in b.get("publishers") or [])),
                             (t("Published"), b.get("publish_date") or ""), (t("Pages"), str(b.get("number_of_pages") or "")),
                             ("ISBN", b.get("isbn") or (isbn if is_barcode(isbn) else ""))):
            if value:
                facts.append((label, value))
        title = b["title"] + (f": {b['subtitle']}" if b.get("subtitle") else "")
        out.append(Candidate(source="openlibrary", ref=b.get("isbn") or isbn, title=title + (f" – {authors}" if authors else ""),
                             facts=facts, tags=[t("book")], image_url=(b.get("cover") or {}).get("large", ""),
                             url=b.get("url") or "", barcode=isbn if is_barcode(isbn) else ""))
    return out


def _facts_from(pairs) -> list[tuple[str, str]]:
    return [(n, str(v).strip()) for n, v in pairs if n and v not in (None, "") and str(v).strip()]


def _cap(text: str, n: int = 1200) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


# ------------------------------------------------- OAuth client credentials (DigiKey, Nexar): tokens kept until they run out

_TOKENS: dict[tuple[str, str], tuple[str, float]] = {}


def _oauth_token(url: str, client_id: str, secret: str, **extra) -> str:
    import time

    import httpx
    hit = _TOKENS.get((url, client_id))
    if hit and hit[1] > time.time() + 60:
        return hit[0]
    try:
        r = httpx.post(url, data={"grant_type": "client_credentials", "client_id": client_id, "client_secret": secret, **extra},
                       headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise SourceError("not reachable") from e
    if r.status_code >= 400:
        raise SourceError("the API key was rejected")
    data = r.json()
    _TOKENS[(url, client_id)] = (data["access_token"], time.time() + float(data.get("expires_in", 600)))
    return data["access_token"]


# ------------------------------------------------- DigiKey: electronic parts (Product Information API v4)

def _digikey(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    client_id, secret = _need(settings, "client_id", "client_secret")
    token = _oauth_token("https://api.digikey.com/v1/oauth2/token", client_id, secret)
    data = _post("https://api.digikey.com/products/v4/search/keyword", {"Keywords": query, "Limit": 6},
                 headers={"Authorization": f"Bearer {token}", "X-DIGIKEY-Client-Id": client_id,
                          "X-DIGIKEY-Locale-Language": lang, "X-DIGIKEY-Locale-Currency": "EUR",
                          "X-DIGIKEY-Locale-Site": "DE" if lang == "de" else "US"}) or {}
    out = []
    for p in data.get("Products") or []:
        mpn = p.get("ManufacturerProductNumber") or ""
        if not mpn:
            continue
        maker = (p.get("Manufacturer") or {}).get("Name", "")
        desc = p.get("Description") or {}
        facts = _facts_from([(t("Manufacturer"), maker), (t("Part number"), mpn)]
                            + [(a.get("ParameterText"), a.get("ValueText")) for a in (p.get("Parameters") or [])[:12]])
        sheet = (p.get("DatasheetUrl") or "").strip()
        sheet = "https:" + sheet if sheet.startswith("//") else sheet
        out.append(Candidate(source="digikey", ref=mpn, title=f"{maker} {mpn}".strip(), brand=maker,
                             description=desc.get("DetailedDescription") or desc.get("ProductDescription") or "", facts=facts,
                             tags=[(p.get("Category") or {}).get("Name", "").lower()] if (p.get("Category") or {}).get("Name") else [],
                             image_url=p.get("PhotoUrl") or "", files=[(f"{mpn} datasheet.pdf", sheet)] if sheet.startswith("http") else [],
                             url=p.get("ProductUrl") or ""))
    return out


# ------------------------------------------------- Nexar (Octopart): electronic parts of all distributors

NEXAR_QUERY = """query($q: String!) { supSearch(q: $q, limit: 6) { results { part {
  mpn shortDescription manufacturer { name } category { name } bestDatasheet { url } bestImage { url } octopartUrl
  specs { attribute { name } displayValue } } } } }"""


def _nexar(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    client_id, secret = _need(settings, "client_id", "client_secret")
    token = _oauth_token("https://identity.nexar.com/connect/token", client_id, secret, scope="supply.domain")
    data = _post("https://api.nexar.com/graphql", {"query": NEXAR_QUERY, "variables": {"q": query}},
                 headers={"Authorization": f"Bearer {token}"}) or {}
    if data.get("errors"):
        raise SourceError("; ".join(str(e.get("message", e)) for e in data["errors"])[:200])
    out = []
    for r in ((data.get("data") or {}).get("supSearch") or {}).get("results") or []:
        p = r.get("part") or {}
        mpn, maker = p.get("mpn") or "", (p.get("manufacturer") or {}).get("name", "")
        if not mpn:
            continue
        facts = _facts_from([(t("Manufacturer"), maker), (t("Part number"), mpn)]
                            + [((s.get("attribute") or {}).get("name"), s.get("displayValue")) for s in (p.get("specs") or [])[:12]])
        sheet = (p.get("bestDatasheet") or {}).get("url") or ""
        out.append(Candidate(source="nexar", ref=mpn, title=f"{maker} {mpn}".strip(), brand=maker,
                             description=p.get("shortDescription") or "", facts=facts,
                             tags=[(p.get("category") or {}).get("name", "").lower()] if (p.get("category") or {}).get("name") else [],
                             image_url=(p.get("bestImage") or {}).get("url") or "",
                             files=[(f"{mpn} datasheet.pdf", sheet)] if sheet.startswith("http") else [], url=p.get("octopartUrl") or ""))
    return out


# ------------------------------------------------- LCSC: parts by their LCSC number (C14663), e.g. from a JLCPCB order

LCSC_CODE = re.compile(r"^C\d{3,9}$", re.I)


def _lcsc(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    code = query.strip().upper()
    data = _get("https://wmsc.lcsc.com/ftps/wm/product/detail", params={"productCode": code}) or {}
    p = data.get("result") or {}
    if not p.get("productCode"):
        return []
    model, maker = p.get("productModel") or "", p.get("brandNameEn") or ""
    facts = _facts_from([(t("Manufacturer"), maker), (t("Part number"), model), ("LCSC", p["productCode"]), (t("Package"), p.get("encapStandard"))]
                        + [(a.get("paramNameEn"), a.get("paramValueEn")) for a in (p.get("paramVOList") or [])[:12]])
    sheet = p.get("pdfUrl") or ""
    images = p.get("productImages") or []
    return [Candidate(source="lcsc", ref=p["productCode"], title=f"{maker} {model}".strip(), brand=maker,
                      description=p.get("productIntroEn") or p.get("productDescEn") or "", facts=facts,
                      tags=[p["catalogName"].lower()] if p.get("catalogName") else [], image_url=images[0] if images else "",
                      files=[(f"{model or code} datasheet.pdf", sheet)] if sheet.startswith("http") else [],
                      url=f"https://www.lcsc.com/product-detail/{p['productCode']}.html")]


# ------------------------------------------------- AI with web search: anything without a database of its own

def _aiweb(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    from . import ai, i18n
    if not ai.web_search_possible():
        raise SourceError("needs Claude or Gemini as AI")
    try:
        found = ai.web_lookup(query, i18n.ai_language(lang))
    except ai.AIError as e:
        raise SourceError(str(e)) from e
    out = []
    for it in found.items[:3]:
        if not it.title.strip():
            continue
        facts = [(t("Manufacturer"), it.manufacturer)] if it.manufacturer else []
        for line in it.values[:14]:
            name, sep, value = line.partition(":")
            if sep and name.strip() and value.strip():
                facts.append((name.strip()[:60], value.strip()[:200]))
        sheet = it.datasheet_url.strip()
        out.append(Candidate(source="aiweb", ref=it.title.strip()[:120], title=it.title.strip(), brand=it.manufacturer,
                             description=it.description, facts=facts, image_url=it.image_url.strip(),
                             pinout=it.pinout.strip()[:pinout.MAX_TEXT] if pinout.parse(it.pinout) else "",
                             files=[(f"{it.title.strip()[:80]}.pdf", sheet)] if sheet.startswith("http") else [],
                             url=it.page_url.strip()))
    return out


# ------------------------------------------------- built-in pinouts of common microcontrollers and boards

def _pinouts(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    out = []
    for e in pinout.match(query)[:3]:
        p = pinout.parse(e["text"])
        facts = [(t("Manufacturer"), e["maker"]), (t("Package"), p.package if not p.board else t(e["kind"])), (t("Pins"), str(p.count))]
        out.append(Candidate(source="pinouts", ref=e["name"], title=e["name"], brand=e["maker"], facts=facts,
                             tags=[t(e["kind"])], pinout=localized_pinout(e["text"], t)))
    return out


# ------------------------------------------------- pinouts from open collections on the web (app/pinout_web.py)

def _web_pinouts(source_id: str, fetch, credit: str = ""):
    def lookup(query: str, settings: dict, t, lang: str) -> list[Candidate]:
        out = []
        for b in fetch(query):
            p = pinout.parse(b["text"])
            if not p.count:
                continue
            kind = t("Board") if p.board else t("Chip")
            facts = [(t("Manufacturer"), b.get("maker", "")), (t("Microcontroller"), b.get("mcu", "") if p.board else ""),
                     (t("Package"), p.package if not p.board else ""), (t("Pins"), str(p.count))]
            facts += [(t(k), v) for k, v in b.get("facts", [])]
            if credit:
                facts.append((t("Pinout from"), credit))
            out.append(Candidate(source=source_id, ref=b["name"], title=b["name"], brand=b.get("maker", ""),
                                 facts=[(k, v) for k, v in facts if v], tags=[kind], url=b.get("url", ""),
                                 pinout=localized_pinout(b["text"], t)))
        return out
    return lookup


def localized_pinout(text: str, t) -> str:
    """The note of a built-in pinout in the user's language."""
    return re.sub(r"(?m)^note: (.*)$", lambda m: "note: " + t(m.group(1)), text)


def with_pinouts(found: list[Candidate], t) -> list[Candidate]:
    """A part found at a distributor (ATMEGA328P-PU at Mouser) gets the built-in pinout that fits it."""
    for cand in found:
        if not cand.pinout and cand.source != "pinouts":
            text = pinout.lookup(f"{cand.ref} {cand.title}") or pinout.lookup(cand.title)
            if text:
                cand.pinout = localized_pinout(text, t)
    return found


# ------------------------------------------------- iFixit: repair guides and teardowns

def _ifixit(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    from urllib.parse import quote
    data = _get(f"https://www.ifixit.com/api/2.0/search/{quote(query)}", params={"filter": "guide", "limit": 6}) or {}
    out = []
    for g in data.get("results") or []:
        if not g.get("title") or not g.get("url"):
            continue
        facts = _facts_from([(t("Device"), g.get("category")), (t("Difficulty"), g.get("difficulty")),
                             (t("Repair guide") if g.get("type") != "teardown" else "Teardown", g["url"])])
        out.append(Candidate(source="ifixit", ref=str(g.get("guideid") or g["url"]), title=g["title"], description=g.get("summary") or "",
                             facts=facts, image_url=(g.get("image") or {}).get("standard") or (g.get("image") or {}).get("medium") or "",
                             url=g["url"]))
    return out


# ------------------------------------------------- Wikidata: general facts (manufacturer, kind, since when, website)

def _wikidata(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    api = "https://www.wikidata.org/w/api.php"
    if is_barcode(query):
        hits = (_get(api, params={"action": "query", "list": "search", "srsearch": f"haswbstatement:P3962={query}",
                                  "format": "json", "srlimit": 3}) or {}).get("query", {}).get("search", [])
        ids = [h["title"] for h in hits]
    else:
        hits = (_get(api, params={"action": "wbsearchentities", "search": query, "language": lang, "uselang": lang,
                                  "format": "json", "limit": 5}) or {}).get("search", [])
        ids = [h["id"] for h in hits]
    if not ids:
        return []
    ents = (_get(api, params={"action": "wbgetentities", "ids": "|".join(ids), "props": "labels|descriptions|claims|sitelinks/urls",
                              "languages": f"{lang}|en", "format": "json"}) or {}).get("entities", {})

    def claim(e, prop):
        out = []
        for c in (e.get("claims") or {}).get(prop, [])[:3]:
            v = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(v, dict) and "id" in v:
                out.append(v["id"])
            elif isinstance(v, dict) and "time" in v:
                out.append(v["time"].lstrip("+")[:4])
            elif v is not None:
                out.append(str(v))
        return out
    refs = {i for e in ents.values() for p in ("P31", "P176", "P178", "P495") for i in claim(e, p) if i.startswith("Q")}
    names = {}
    if refs:
        more = (_get(api, params={"action": "wbgetentities", "ids": "|".join(list(refs)[:40]), "props": "labels",
                                  "languages": f"{lang}|en", "format": "json"}) or {}).get("entities", {})
        names = {k: (v.get("labels", {}).get(lang) or v.get("labels", {}).get("en") or {}).get("value", k) for k, v in more.items()}

    def label(e, key):
        d = e.get(key) or {}
        return (d.get(lang) or d.get("en") or {}).get("value", "")
    out = []
    for qid in ids:
        e = ents.get(qid) or {}
        title = label(e, "labels")
        if not title:
            continue
        facts = _facts_from([(t("Kind"), ", ".join(names.get(i, i) for i in claim(e, "P31"))),
                             (t("Manufacturer"), ", ".join(names.get(i, i) for i in claim(e, "P176") + claim(e, "P178"))),
                             (t("Country of origin"), ", ".join(names.get(i, i) for i in claim(e, "P495"))),
                             (t("Since"), ", ".join(claim(e, "P571") + claim(e, "P577"))[:20]),
                             (t("Website"), (claim(e, "P856") or [""])[0])])
        image = (claim(e, "P18") or [""])[0]
        wiki = ((e.get("sitelinks") or {}).get(f"{lang}wiki") or (e.get("sitelinks") or {}).get("enwiki") or {}).get("url", "")
        if wiki:
            facts.append(("Wikipedia", wiki))
        out.append(Candidate(source="wikidata", ref=query if is_barcode(query) else qid, title=title, description=label(e, "descriptions"),
                             facts=facts, image_url=f"https://commons.wikimedia.org/wiki/Special:FilePath/{image.replace(' ', '_')}?width=800" if image else "",
                             url=f"https://www.wikidata.org/wiki/{qid}", barcode=query if is_barcode(query) else ""))
    return out


# ------------------------------------------------- Open EAN Database (opengtindb.org): German barcodes, needs a free user id

def _opengtindb(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    import httpx
    uid, = _need(settings, "user_id")
    try:
        r = httpx.get("http://opengtindb.org/", params={"ean": query, "cmd": "query", "queryid": uid},
                      headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise SourceError("not reachable") from e
    text = r.content.decode("iso-8859-1", "replace")
    head = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    code = head.get("error", "")
    if code in ("1", "") and not head.get("name"):
        return []
    if code in ("5", "6", "7"):
        raise SourceError("the API key was rejected")
    if code not in ("0",):
        raise SourceError(f"error {code}")
    name = " ".join(x for x in (head.get("name", ""), head.get("detailname", "")) if x).strip()
    facts = _facts_from([(t("Brand"), head.get("vendor")), (t("Category"), " › ".join(x for x in (head.get("maincat"), head.get("subcat")) if x)),
                         (t("Origin"), head.get("origin")), (t("Net quantity"), head.get("packsize"))])
    return [Candidate(source="opengtindb", ref=query, title=name or query, brand=head.get("vendor", ""), description=head.get("descr", ""),
                      facts=facts, barcode=query)] if name else []


# ------------------------------------------------- Rebrickable: LEGO sets

def _rebrickable(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    key, = _need(settings, "api_key")
    data = _get("https://rebrickable.com/api/v3/lego/sets/", params={"search": query, "page_size": 6},
                headers={"Authorization": f"key {key}"}) or {}
    out = []
    for s in data.get("results") or []:
        facts = _facts_from([(t("Set number"), s.get("set_num")), (t("Year"), s.get("year")), (t("Parts"), s.get("num_parts"))])
        out.append(Candidate(source="rebrickable", ref=s.get("set_num", ""), title=f"LEGO {s.get('set_num', '')} {s.get('name', '')}".strip(),
                             brand="LEGO", facts=facts, tags=["lego"], image_url=s.get("set_img_url") or "", url=s.get("set_url") or ""))
    return out


# ------------------------------------------------- Rebrickable: single LEGO parts and minifigures

def _rebrickable_parts(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    key, = _need(settings, "api_key")
    head = {"Authorization": f"key {key}"}
    parts = (_get("https://rebrickable.com/api/v3/lego/parts/", params={"search": query, "page_size": 5}, headers=head) or {}).get("results") or []
    figs = (_get("https://rebrickable.com/api/v3/lego/minifigs/", params={"search": query, "page_size": 3}, headers=head) or {}).get("results") or []
    out = []
    for p in parts:
        bl = ((p.get("external_ids") or {}).get("BrickLink") or [""])[0]
        out.append(Candidate(source="rebrickable_parts", ref=p.get("part_num", ""), title=f"LEGO {p.get('name', '')}".strip(), brand="LEGO",
                             facts=_facts_from([(t("Part number"), p.get("part_num")), (t("BrickLink number"), bl if bl != p.get("part_num") else "")]),
                             tags=["lego"], image_url=p.get("part_img_url") or "", url=p.get("part_url") or ""))
    for f in figs:
        out.append(Candidate(source="rebrickable_parts", ref=f.get("set_num", ""), title=f"LEGO {f.get('name', '')}".strip(), brand="LEGO",
                             facts=_facts_from([(t("Minifigure number"), f.get("set_num")), (t("Parts"), f.get("num_parts"))]),
                             tags=["lego", t("minifigure")], image_url=f.get("set_img_url") or "", url=f.get("set_url") or ""))
    if re.match(r"^fig-\d+$", query.strip(), re.I):
        out = out[len(parts):] + out[:len(parts)]
    return out


def _price(x) -> str:
    """A price with two decimals and a decimal comma: 849.99 -> "849,99"; empty for nothing or zero."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return ""
    return f"{v:.2f}".replace(".", ",") if v else ""


# ------------------------------------------------- Brickset: LEGO sets with theme, retail price, barcode

def _brickset(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    key, = _need(settings, "api_key")
    params = {"query": query, "pageSize": 6, "extendedData": 1}
    data = _get("https://brickset.com/api/v3.asmx/getSets", params={"apiKey": key, "userHash": "", "params": json.dumps(params)}) or {}
    if data.get("status") == "error":
        message = str(data.get("message") or "").lower()
        raise SourceError("the API key was rejected" if "key" in message else "too many requests, try again later" if "limit" in message
                          else "no usable answer")
    market = {"de": "DE", "en": "UK"}.get(lang, "DE" if lang in ("fr", "it", "es", "nl", "at") else "US")
    currency = {"DE": "€", "UK": "£", "US": "$", "CA": "CA$"}
    out = []
    for s in data.get("sets") or []:
        number = f"{s.get('number', '')}-{s.get('numberVariant') or 1}"
        price = ((s.get("LEGOCom") or {}).get(market) or {}).get("retailPrice")
        age = s.get("ageRange") or {}
        barcode = (s.get("barcode") or {}).get("EAN") or (s.get("barcode") or {}).get("UPC") or ""
        facts = _facts_from([(t("Set number"), number), (t("LEGO theme"), " › ".join(x for x in (s.get("theme"), s.get("subtheme")) if x)),
                             (t("Year"), s.get("year")), (t("Parts"), s.get("pieces")), (t("Minifigures"), s.get("minifigs")),
                             (t("Age"), f"{age['min']}+" if age.get("min") else ""),
                             (t("Retail price"), f"{_price(price)} {currency[market]}" if _price(price) else "")])
        description = re.sub(r"<[^>]+>", " ", ((s.get("extendedData") or {}).get("description") or ""))
        out.append(Candidate(source="brickset", ref=number, title=f"LEGO {number} {s.get('name', '')}".strip(), brand="LEGO",
                             description=_cap(description, 800), facts=facts, tags=["lego"] + ([s["theme"].lower()] if s.get("theme") else []),
                             image_url=(s.get("image") or {}).get("imageURL") or "", url=s.get("bricksetURL") or "", barcode=barcode))
    return out


# ------------------------------------------------- BrickLink: sets, parts and minifigures by their number (OAuth 1.0)

BRICKLINK = "https://api.bricklink.com/api/store/v1"
BRICKLINK_PAGE = {"SET": "S", "PART": "P", "MINIFIG": "M", "GEAR": "G", "BOOK": "B"}


def _oauth1(method: str, url: str, params: dict, consumer_key: str, consumer_secret: str, token: str, token_secret: str) -> str:
    """The Authorization header of an OAuth 1.0 request signed with HMAC-SHA1 (RFC 5849)."""
    enc = lambda s: quote(str(s), safe="~-._")
    oauth = {"oauth_consumer_key": consumer_key, "oauth_token": token, "oauth_signature_method": "HMAC-SHA1",
             "oauth_timestamp": str(int(time.time())), "oauth_nonce": secrets.token_hex(16), "oauth_version": "1.0"}
    pairs = sorted((enc(k), enc(v)) for k, v in {**params, **oauth}.items())
    base = "&".join((method.upper(), enc(url), enc("&".join(f"{k}={v}" for k, v in pairs))))
    digest = hmac.new(f"{enc(consumer_secret)}&{enc(token_secret)}".encode(), base.encode(), hashlib.sha1).digest()
    oauth["oauth_signature"] = base64.b64encode(digest).decode()
    return 'OAuth realm="", ' + ", ".join(f'{enc(k)}="{enc(v)}"' for k, v in oauth.items())


def _bricklink_numbers(query: str) -> list[tuple[str, str]]:
    """What a number can be at BrickLink: 75192 or 75192-1 a set (or a part), sw0001a a minifigure, 3001 a part."""
    q = query.strip()
    if re.match(r"^\d{3,7}-\d{1,2}$", q):
        return [("SET", q)]
    if re.match(r"^\d{3,7}$", q):
        return [("SET", f"{q}-1"), ("PART", q)]
    if re.match(r"^[a-z]{2,5}\d{3,4}[a-z]?$", q, re.I):
        return [("MINIFIG", q.lower()), ("PART", q.lower())]
    return [("PART", q.lower())]


def _bricklink(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    keys = _need(settings, "consumer_key", "consumer_secret", "token_value", "token_secret")

    def call(path: str, params: dict | None = None):
        url = BRICKLINK + path
        data = _get(url, params=params or None, headers={"Authorization": _oauth1("GET", url, params or {}, *keys)}) or {}
        code = (data.get("meta") or {}).get("code", 200)
        if code in (401, 403):
            raise SourceError("the access was rejected: are the keys right and is the address of this server allowed for the token?")
        return data.get("data") if code == 200 else None
    currency = "EUR" if lang in ("de", "fr", "it", "es", "nl") else "USD"
    out = []
    for kind, number in _bricklink_numbers(query):
        it = call(f"/items/{kind}/{quote(number, safe='')}")
        if not it or not it.get("name"):
            continue
        price = call(f"/items/{kind}/{quote(number, safe='')}/price", {"guide_type": "sold", "new_or_used": "N", "currency_code": currency}) or {}
        image = it.get("image_url") or it.get("thumbnail_url") or ""
        name = re.sub(r"<[^>]+>", "", html.unescape(it["name"]))
        facts = _facts_from([({"SET": t("Set number"), "MINIFIG": t("Minifigure number")}.get(kind, t("Part number")), it.get("no")),
                             (t("Year"), it.get("year_released")), (t("Weight"), f"{_num(it['weight'])} g" if _num(it.get("weight")) not in ("", "0") else ""),
                             (t("Average price (new, sold)"), f"{_price(price['avg_price'])} {price.get('currency_code') or currency}"
                              if _price(price.get("avg_price")) else "")])
        out.append(Candidate(source="bricklink", ref=f"{kind}:{it.get('no', number)}", title=f"LEGO {it.get('no', number)} {name}".strip(), brand="LEGO",
                             description=_cap(re.sub(r"<[^>]+>", " ", html.unescape(it.get("description") or "")), 600),
                             facts=facts, tags=["lego"], image_url=("https:" + image) if image.startswith("//") else image,
                             url=f"https://www.bricklink.com/v2/catalog/catalogitem.page?{BRICKLINK_PAGE.get(kind, 'P')}={quote(it.get('no', number))}"))
        if kind == "SET":
            break                      # a set number that exists means the set, not a part of the same number
    return out


# ------------------------------------------------- Discogs: records and CDs (barcode or title)

def _discogs(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    token, = _need(settings, "token")
    params = {"barcode": query} if is_barcode(query) else {"q": query, "type": "release"}
    data = _get("https://api.discogs.com/database/search", params={**params, "per_page": 6},
                headers={"Authorization": f"Discogs token={token}"}) or {}
    out = []
    for r in data.get("results") or []:
        if not r.get("title"):
            continue
        facts = _facts_from([(t("Year"), r.get("year")), (t("Label"), ", ".join((r.get("label") or [])[:2])),
                             (t("Format"), ", ".join(dict.fromkeys(r.get("format") or []))), (t("Genre"), ", ".join((r.get("genre") or []) + (r.get("style") or [])[:3])),
                             (t("Country"), r.get("country")), (t("Catalogue number"), r.get("catno"))])
        out.append(Candidate(source="discogs", ref=str(r.get("id", "")), title=r["title"], facts=facts,
                             tags=[g.lower() for g in (r.get("genre") or [])[:2]], image_url=r.get("cover_image") or "",
                             url="https://www.discogs.com" + r["uri"] if (r.get("uri") or "").startswith("/") else "",
                             barcode=query if is_barcode(query) else ""))
    return out


# ------------------------------------------------- TMDB: films and series (DVD, Blu-ray) by title

def _tmdb(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    key, = _need(settings, "api_key")
    params = {"query": query, "language": {"de": "de-DE"}.get(lang, lang), "include_adult": "false"}
    headers = {}
    if key.startswith("eyJ"):                 # a read access token (v4) instead of an API key (v3)
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key
    data = _get("https://api.themoviedb.org/3/search/multi", params=params, headers=headers) or {}
    out = []
    for r in data.get("results") or []:
        kind = r.get("media_type")
        if kind not in ("movie", "tv"):
            continue
        title = r.get("title") or r.get("name") or ""
        year = (r.get("release_date") or r.get("first_air_date") or "")[:4]
        facts = _facts_from([(t("Kind"), t("Film") if kind == "movie" else t("Series")), (t("Year"), year),
                             (t("Original title"), (r.get("original_title") or r.get("original_name")) if (r.get("original_title") or r.get("original_name")) != title else "")])
        out.append(Candidate(source="tmdb", ref=f"{kind}/{r.get('id')}", title=title + (f" ({year})" if year else ""),
                             description=r.get("overview") or "", facts=facts, tags=[t("film") if kind == "movie" else t("series")],
                             image_url=f"https://image.tmdb.org/t/p/w500{r['poster_path']}" if r.get("poster_path") else "",
                             url=f"https://www.themoviedb.org/{kind}/{r.get('id')}"))
        if len(out) >= 6:
            break
    return out


# ------------------------------------------------- Perenual: plants (care, light, water)

def _perenual(query: str, settings: dict, t, lang: str) -> list[Candidate]:
    key, = _need(settings, "api_key")
    data = _get("https://perenual.com/api/v2/species-list", params={"key": key, "q": query}) or {}
    out = []
    for p in (data.get("data") or [])[:6]:
        name = p.get("common_name") or ""
        latin = ", ".join(p.get("scientific_name") or [])
        if not name and not latin:
            continue
        sun = p.get("sunlight")
        facts = _facts_from([(t("Botanical name"), latin), (t("Family"), p.get("family")), (t("Cycle"), p.get("cycle")),
                             (t("Watering"), p.get("watering")), (t("Light"), ", ".join(sun) if isinstance(sun, list) else sun)])
        image = p.get("default_image") or {}
        out.append(Candidate(source="perenual", ref=str(p.get("id", "")), title=(name or latin).capitalize(), facts=facts, tags=[t("plant")],
                             image_url=image.get("regular_url") or image.get("medium_url") or image.get("original_url") or "",
                             url=f"https://perenual.com/plant-species-database-search-finder/species/{p.get('id')}" if p.get("id") else ""))
    return out

CATALOG: dict[str, Source] = {s.id: s for s in (
    # food and household
    Source("openfoodfacts", "Open Food Facts", "Food and drinks: brand, nutrition table, ingredients, allergens, photo. Free.",
           by_barcode=True, by_name=True, lookup=_off_lookup("openfoodfacts", "world.openfoodfacts.org"), group="Food and household"),
    Source("openpetfoodfacts", "Open Pet Food Facts", "Pet food: brand, ingredients, analysis, photo. Free.",
           by_barcode=True, by_name=False, lookup=_off_lookup("openpetfoodfacts", "world.openpetfoodfacts.org"), group="Food and household"),
    Source("openbeautyfacts", "Open Beauty Facts", "Cosmetics and care products: brand, ingredients, photo. Free.",
           by_barcode=True, by_name=False, lookup=_off_lookup("openbeautyfacts", "world.openbeautyfacts.org"), group="Food and household"),
    Source("openproductsfacts", "Open Products Facts", "Other products (tools, household, electronics devices). Free.",
           by_barcode=True, by_name=False, lookup=_off_lookup("openproductsfacts", "world.openproductsfacts.org"), group="Food and household"),
    Source("opengtindb", "Open EAN Database", "German barcode database: name, brand, category. Free user id from opengtindb.org.",
           by_barcode=True, by_name=False, lookup=_opengtindb, secrets=(("user_id", "User id (queryid) from opengtindb.org"),), group="Food and household"),
    Source("upcitemdb", "UPCitemdb", "Barcodes of all kinds of products: name, brand, photo. Free, 100 lookups a day.",
           by_barcode=True, by_name=False, lookup=_upcitemdb, group="Food and household"),
    # electronics
    Source("mouser", "Mouser", "Electronic parts by part number: manufacturer, values, datasheet PDF, photo.",
           by_barcode=False, by_name=True, lookup=_mouser, secrets=(("api_key", "Search API key from mouser.com › My Account › APIs"),), group="Electronics"),
    Source("digikey", "DigiKey", "Electronic parts by part number: manufacturer, parameters, datasheet PDF, photo.",
           by_barcode=False, by_name=True, lookup=_digikey, group="Electronics",
           secrets=(("client_id", "Client ID of an app at developer.digikey.com (Product Information v4)"), ("client_secret", "Client secret"))),
    Source("nexar", "Nexar (Octopart)", "Electronic parts of all distributors: specs, datasheet, photo. 1000 parts a month free.",
           by_barcode=False, by_name=True, lookup=_nexar, group="Electronics",
           secrets=(("client_id", "Client ID of an app at portal.nexar.com"), ("client_secret", "Client secret"))),
    Source("pinouts", "Pinouts", "Pin assignment of common microcontrollers and boards (ATmega, ATtiny, STM32, Arduino, Raspberry Pi Pico, RP2040-Zero, ESP32, ESP8266), drawn as a picture. Built in, works offline.",
           by_barcode=False, by_name=True, lookup=_pinouts, group="Electronics"),
    Source("circuitbase", "CircuitBase", "Pinouts of about 20 common boards (Arduino, ESP32, Pico, Blue Pill, Nucleo) with every pin function. Free, CC BY 4.0.",
           by_barcode=False, by_name=True, lookup=_web_pinouts("circuitbase", pinout_web.circuitbase, "CircuitBase (circuitbase.tech), CC BY 4.0"), group="Electronics"),
    Source("esp32pin", "esp32pin", "Pinouts of ESP32 and ESP8266 boards (DevKit, SuperMini, XIAO, LOLIN, Waveshare) with the functions of each GPIO. Free.",
           by_barcode=False, by_name=True, lookup=_web_pinouts("esp32pin", pinout_web.esp32pin, "esp32pin.com"), group="Electronics"),
    Source("wokwi", "Wokwi boards", "Boards of the Wokwi simulator (Pico, ESP32, Blue Pill, Nucleo, XIAO …) with the place of every pin to scale. Free.",
           by_barcode=False, by_name=True, lookup=_web_pinouts("wokwi", pinout_web.wokwi, "Wokwi (github.com/wokwi/wokwi-boards)"), group="Electronics"),
    Source("stmdb", "STM32 chips", "Every STM8 and STM32 chip by part number (STM32F103C8T6): package, all pins with their functions, flash, RAM. Free.",
           by_barcode=False, by_name=True, lookup=_web_pinouts("stmdb", pinout_web.stmdb), group="Electronics",
           accepts=lambda q: bool(re.search(r"STM(?:8|32)[A-Z0-9]{3,}", q.upper()))),
    Source("lcsc", "LCSC", "Parts by LCSC number (C14663, e.g. from a JLCPCB order): values, datasheet, photo. Free.",
           by_barcode=False, by_name=True, lookup=_lcsc, accepts=lambda q: bool(LCSC_CODE.match(q.strip())), group="Electronics"),
    # media and hobby
    Source("openlibrary", "Open Library", "Books by ISBN or title: author, publisher, year, pages, cover. Free.",
           by_barcode=True, by_name=True, lookup=_openlibrary, group="Media and hobby"),
    Source("discogs", "Discogs", "Records and CDs by barcode or title: label, year, format, genre, cover.",
           by_barcode=True, by_name=True, lookup=_discogs, secrets=(("token", "Personal access token from discogs.com › Settings › Developers"),), group="Media and hobby"),
    Source("tmdb", "TMDB", "Films and series (DVD, Blu-ray) by title: year, plot, poster.",
           by_barcode=False, by_name=True, lookup=_tmdb, secrets=(("api_key", "API key or read access token from themoviedb.org › Settings › API"),), group="Media and hobby"),
    # LEGO
    Source("rebrickable", "Rebrickable", "LEGO sets by number or name: year, parts, picture.",
           by_barcode=False, by_name=True, lookup=_rebrickable, secrets=(("api_key", "API key from rebrickable.com › Account › Settings › API"),), group="LEGO"),
    Source("rebrickable_parts", "Rebrickable (parts and minifigures)", "Single LEGO parts and minifigures by number or name: BrickLink number, picture.",
           by_barcode=False, by_name=True, lookup=_rebrickable_parts, secrets=(("api_key", "API key from rebrickable.com › Account › Settings › API"),), group="LEGO"),
    Source("brickset", "Brickset", "LEGO sets by number or name: theme, year, parts, minifigures, age, retail price, barcode, picture.",
           by_barcode=False, by_name=True, lookup=_brickset, secrets=(("api_key", "API key from brickset.com/tools/webservices/requestkey"),), group="LEGO"),
    Source("bricklink", "BrickLink", "LEGO sets, parts and minifigures by their number (75192, 3001, sw0001a): name, year, weight, average price, picture.",
           by_barcode=False, by_name=True, lookup=_bricklink, group="LEGO", accepts=lambda q: bool(re.match(r"^[A-Za-z]{0,5}\d[\w-]{0,19}$", q.strip())),
           secrets=(("consumer_key", "Consumer key from bricklink.com › My BrickLink › API (needs a seller account)"), ("consumer_secret", "Consumer secret"),
                    ("token_value", "Token value (the token is bound to the address of this server)"), ("token_secret", "Token secret"))),
    Source("perenual", "Perenual", "Plants by name: botanical name, watering, light, picture.",
           by_barcode=False, by_name=True, lookup=_perenual, secrets=(("api_key", "API key from perenual.com/docs/api"),), group="Media and hobby"),
    # general
    Source("ifixit", "iFixit", "Repair guides and teardowns of devices, linked to the thing. Free.",
           by_barcode=False, by_name=True, lookup=_ifixit, group="General"),
    Source("wikidata", "Wikidata", "General facts by name or barcode: kind, manufacturer, since when, website, picture. Free.",
           by_barcode=True, by_name=True, lookup=_wikidata, group="General"),
    Source("aiweb", "AI web search", "The AI searches the web: facts, datasheet or manual, picture – for anything. Needs Claude or Gemini.",
           by_barcode=True, by_name=True, lookup=_aiweb, group="General"),
)}


# ------------------------------------------------- plugins: more sources without changing Kramkiste
#
# A Python file in data/sources/ (see docs/SOURCES.md):
#
#     from app.sources import source, get_json, Candidate
#
#     @source("mysource", "My source", "What it knows.", name=True, group="Other")
#     def lookup(query, settings, t, lang):
#         data = get_json("https://api.example.org/search", params={"q": query})
#         return [Candidate(source="mysource", ref=str(x["id"]), title=x["name"]) for x in data["items"]]

get_json = _get            # GET, answer as JSON; None for 404; SourceError for other problems
post_json = _post          # POST a JSON body, answer as JSON
PLUGIN_ERRORS: list[str] = []


def register(src: Source) -> Source:
    if not re.match(r"^[a-z0-9_]{2,40}$", src.id):
        raise ValueError(f"source id {src.id!r}: 2-40 of a-z, 0-9, _")
    if src.id in CATALOG:
        raise ValueError(f"source id {src.id!r} is taken")
    if not (src.by_barcode or src.by_name):
        raise ValueError(f"source {src.id!r} finds neither by barcode nor by name")
    CATALOG[src.id] = src
    return src


def source(id: str, title: str, info: str, *, barcode: bool = False, name: bool = False,
           secrets: tuple | list = (), group: str = "Other", accepts: Callable | None = None):
    """Decorator that adds a lookup function to the catalog. barcode=True: it answers EAN/UPC/ISBN codes;
    name=True: names and part numbers. secrets: [("api_key", "where to get it")] become fields in the settings,
    the function gets their values in `settings`. accepts: optional test which name queries it can answer.
    The function is called as fn(query, settings, t, lang) and returns a list of Candidate."""
    def wrap(fn: Callable) -> Callable:
        register(Source(id, title, info, by_barcode=barcode, by_name=name, lookup=fn,
                        secrets=tuple(tuple(s) for s in secrets), group=group, accepts=accepts))
        return fn
    return wrap


def load_plugins(folder) -> list[str]:
    """Load every *.py in the folder. A broken file is skipped and named in PLUGIN_ERRORS (and the log)."""
    import importlib.util
    import logging
    from pathlib import Path
    loaded = []
    folder = Path(folder)
    for path in sorted(folder.glob("*.py")) if folder.is_dir() else []:
        if path.name.startswith("_"):
            continue
        before = set(CATALOG)
        try:
            spec = importlib.util.spec_from_file_location(f"kramkiste_source_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except Exception as e:                      # a plugin must never stop the app
            for sid in set(CATALOG) - before:
                CATALOG.pop(sid, None)
            PLUGIN_ERRORS.append(f"{path.name}: {type(e).__name__}: {e}")
            logging.getLogger("kramkiste").error("source plugin %s: %s", path.name, e)
            continue
        loaded += sorted(set(CATALOG) - before)
    return loaded


def find(source_settings: list[dict], query: str, t, lang: str) -> tuple[list[Candidate], list[str]]:
    """Ask the sources in order. Returns the candidates and the problems ("Mouser: needs an API key")."""
    found, problems = [], []
    for entry in source_settings:
        src = CATALOG.get(entry["source"])
        if not src:
            continue
        try:
            found += with_pinouts(lookup(src.id, query, entry.get("settings") or {}, t, lang), t)
        except SourceError as e:
            problems.append(f"{src.name}: {t(str(e))}")
    return found, problems


def _public_host(host: str) -> bool:
    """Only addresses on the internet: a source must not make the server fetch from the home network."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)


def download(url: str, limit: int) -> bytes | None:
    """A picture or PDF a source points to; None if it is not there, too large or not on the internet."""
    import httpx
    from urllib.parse import urljoin, urlsplit
    for _hop in range(4):
        parts = urlsplit(url or "")
        if parts.scheme not in ("http", "https") or not parts.hostname or not _public_host(parts.hostname):
            return None
        try:
            with httpx.stream("GET", url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=False) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers.get("location", ""))
                    continue
                if r.status_code != 200:
                    return None
                data = b""
                for chunk in r.iter_bytes():
                    data += chunk
                    if len(data) > limit:
                        return None
                return data
        except httpx.HTTPError:
            return None
    return None


def lookup(source_id: str, query: str, settings: dict, t, lang: str) -> list[Candidate]:
    src = CATALOG.get(source_id)
    query = " ".join((query or "").split())[:120]
    if not src or not query or (is_barcode(query) and not src.by_barcode) or (not is_barcode(query) and not src.by_name):
        return []
    if src.accepts and not is_barcode(query) and not src.accepts(query):
        return []
    key = (source_id, query.casefold(), lang, json.dumps(settings or {}, sort_keys=True))
    hit = _CACHE.get(key)
    if hit and hit[0] > time.time():          # "Take over" asks again: no second (paid, changing) search
        return hit[1]
    found = src.lookup(query, settings, t, lang)
    _CACHE[key] = (time.time() + 900, found)
    if len(_CACHE) > 300:
        for k in sorted(_CACHE, key=lambda k: _CACHE[k][0])[:100]:
            _CACHE.pop(k, None)
    return found


_CACHE: dict[tuple, tuple[float, list]] = {}

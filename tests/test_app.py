"""End-to-end test of the app without AI, using a throw-away data directory."""
import io
import json
from urllib.parse import unquote
import os
import re
import tempfile

import pytest

os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ.pop("ANTHROPIC_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402

from app import db, outline  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app, follow_redirects=False) as c:
        r = c.post("/setup", data={"name": "anna", "password": "secret1", "locale": "en"})
        assert r.status_code == 303
        yield c


@pytest.fixture(autouse=True)
def clean_inventory():
    """Every test starts with an empty inventory (the user and the settings stay), so tests cannot
    trip over each other's items."""
    yield
    if not db.DB_PATH.is_file():
        return
    con = db.connect()
    for table in ("item", "code", "collection", "collection_source", "trash", "log", "vtemplate", "choice_list", "api_token", "shop"):
        con.execute(f"DELETE FROM {table}")
    con.execute("DELETE FROM setting WHERE key='templates_seeded'")
    con.commit()
    con.close()


def test_outline_parser():
    nodes = outline.parse(
        "Compartment 1: pot 1k linear\nFach 2: Poti 10k; 5x Knopf\nBag screws\n  M3 12 mm\n")
    assert [n["kind"] for n in nodes] == ["compartment", "compartment", "container"]
    assert nodes[0]["children"][0]["name"] == "pot 1k linear"
    assert nodes[1]["children"][1] == {"kind": "thing", "name": "Knopf", "quantity": "5", "children": []}
    assert nodes[2]["children"][0]["name"] == "M3 12 mm"


def test_nesting_search_and_path(client):
    # shelf -> box 19 -> organizer with 8 compartments holding pots
    r = client.post("/new", data={"kind": "place", "name": "Shelf A"})
    shelf = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    r = client.post("/new", data={"kind": "container", "name": "Box 19", "parent_id": str(shelf)})
    box = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    r = client.post("/new", data={
        "kind": "container", "name": "Pot organizer", "parent_id": str(box),
        "contents": "Compartment 1: pot 1k linear\nCompartment 2: pot 10k linear\nCompartment 3: pot 1M log"})
    organizer = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    page = client.get(f"/i/{organizer}").text
    assert "Compartment 2" in page and "pot 10k linear" in page

    hits = client.get("/api/search", params={"q": "pot 10k"}).json()
    assert hits and hits[0]["name"] == "pot 10k linear"
    assert hits[0]["path"] == "Shelf A › Box 19 › Pot organizer › Compartment 2"

    # moving a box into itself is refused
    r = client.post(f"/i/{shelf}/move", data={"target_id": str(organizer)})
    assert "msg=" in r.headers["location"]


def test_free_text_codes_and_labels(client):
    r = client.post("/new", data={"kind": "thing", "name": "Chicken, 23.10.16", "quantity": "2"})
    item = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    client.post(f"/i/{item}/code", data={"code": "hn-23"})
    assert client.get("/c/HN23").headers["location"] == f"/i/{item}"
    assert client.get("/search", params={"q": "chicken 23.10"}).text.count("Chicken, 23.10.16") >= 1
    # typing a code into search jumps to the item
    assert client.get("/search", params={"q": "hn 23"}).status_code in (200, 303)

    pdf = client.post("/labels/pdf", data={"format_id": "1", "count": "40", "source": "new"})
    assert pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF")
    pdf = client.post("/labels/pdf", data={"format_id": "3", "items": str(item), "with_name": "1"})
    assert pdf.content.startswith(b"%PDF")
    assert client.get("/qr/HN23.svg").headers["content-type"] == "image/svg+xml"


def test_unknown_code_offers_creation(client):
    assert "not in use" in client.get("/c/ZZZ9").text


def test_collections_are_separate_areas_that_share_the_places(client):
    con = db.connect()
    food = con.execute("INSERT INTO collection(name) VALUES('Zzfood')").lastrowid
    elec = con.execute("INSERT INTO collection(name) VALUES('Zzelectro')").lastrowid
    con.commit(); con.close()
    client.post("/collections/switch", data={"cid": str(food), "back": "/"})
    r = client.post("/new", data={"kind": "place", "name": "Freezer top"})
    freezer = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    client.post("/new", data={"kind": "thing", "name": "Peas", "parent_id": str(freezer), "tags": "frozen"})
    client.post("/templates", data={"name": "Zzsoup", "kind": "thing", "fields": "Taste: tomato"})
    con = db.connect()
    peas = con.execute("SELECT id FROM item WHERE name='Peas'").fetchone()[0]
    assert db.item(con, freezer)["collection_id"] is None and db.item(con, peas)["collection_id"] == food     # places are shared
    assert "Peas" in client.get("/search", params={"q": "peas"}).text and "Zzsoup" in client.get("/templates").text
    assert re.search(r'class="item-col"[^>]*>.*?Zzfood</p>', client.get(f"/i/{peas}").text, re.S)   # the collection, small under the name
    # in another collection: the place is there, the peas, their tag and the template are not
    r = client.post("/collections/switch", data={"cid": str(elec), "back": f"/i/{peas}"})
    assert r.headers["location"] == "/"                                      # a page of the old collection is left
    page = client.get("/search", params={"q": "peas"}).text
    assert "Nothing found" in page and "1 more in other collections" in page
    assert "Zzsoup" not in client.get("/templates").text and "frozen" not in client.get(f"/i/{freezer}").text
    assert "Freezer top" in client.get("/inventory?by=place").text and "Peas" not in client.get("/inventory?by=place").text
    client.post("/new", data={"kind": "thing", "name": "Resistor", "parent_id": str(freezer)})
    resistor = db.connect().execute("SELECT id FROM item WHERE name='Resistor'").fetchone()[0]
    assert db.item(db.connect(), resistor)["collection_id"] == elec
    page = client.get(f"/i/{resistor}").text                                 # no tag of the food is offered here
    assert 'id="known-tags"' in page and '<option value="frozen">' not in page
    # the extended search finds it and names the collection; opening it switches there
    page = client.get("/search", params={"q": "peas", "everything": 1}).text
    assert "Peas" in page and "Zzfood" in page and "other-col" in page
    r = client.get(f"/i/{peas}")
    assert r.status_code == 303 and "Zzfood" in unquote(r.headers["location"])
    assert db.connect().execute("SELECT collection_id FROM users WHERE name='anna'").fetchone()[0] == food
    # moved into another collection, it goes along; a collection with things in it is not deleted
    client.post(f"/i/{peas}/collection", data={"collection_id": str(elec)})
    assert db.item(db.connect(), peas)["collection_id"] == elec
    client.post(f"/collections/{elec}/delete")
    assert db.connect().execute("SELECT 1 FROM collection WHERE id=?", (elec,)).fetchone()
    client.post(f"/collections/{food}/delete")
    assert not db.connect().execute("SELECT 1 FROM collection WHERE id=?", (food,)).fetchone()     # empty: it goes


def test_old_collections_become_separate_areas(client):
    con = db.connect()
    con.execute("DELETE FROM setting WHERE key='tenants_v1'")
    food = con.execute("INSERT INTO collection(name) VALUES('Zzvorrat')").lastrowid
    shelf = db.create(con, "place", "Zzregal"); box = db.create(con, "container", "Zzkiste", shelf)
    soup = db.create(con, "thing", "Zzsuppe", shelf)
    con.execute("UPDATE item SET collection_id=? WHERE id IN (?, ?)", (food, shelf, soup))
    con.execute("UPDATE item SET collection_id=NULL WHERE id=?", (box,))
    tid = con.execute("INSERT INTO vtemplate(collection_id,name,data) VALUES(NULL,'Zzdose','{\"collection_id\": \"\"}')").lastrowid
    con.execute("UPDATE item SET vtemplate_id=? WHERE id=?", (tid, soup))
    con.execute("CREATE TABLE IF NOT EXISTS hidden(user_id INTEGER, collection_id INTEGER)")
    db.collections_as_tenants(con); con.commit()
    assert db.item(con, shelf)["collection_id"] is None and db.item(con, soup)["collection_id"] == food
    general = db.item(con, box)["collection_id"]
    assert general and con.execute("SELECT name FROM collection WHERE id=?", (general,)).fetchone()[0] in ("General", "Allgemein")
    assert con.execute("SELECT collection_id FROM vtemplate WHERE id=?", (tid,)).fetchone()[0] == food      # where it is used
    assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='hidden'").fetchone()


def test_photo_upload_and_validation(client):
    r = client.post("/new", data={"kind": "thing", "name": "Magnet"})
    item = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    png = (b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    client.post(f"/i/{item}/photo", files={"photo": ("a.png", io.BytesIO(png), "image/png")})
    assert "/media/" in client.get(f"/i/{item}").text
    r = client.post(f"/i/{item}/photo", files={"photo": ("a.txt", io.BytesIO(b"hello"), "text/plain")})
    assert "msg=" in r.headers["location"]


def test_translation_layers(client):
    for locale, expected in (("de", "Suchen"), ("de-sie", "Suchen"), ("de-kinder", "Was suchst du?")):
        client.post("/settings/profile", data={"locale": locale})
        assert expected in client.get("/").text
    client.post("/settings/profile", data={"locale": "de-sie"})
    assert 'data-aim="Halten Sie die Kamera' in client.get("/scan").text
    client.post("/settings/profile", data={"locale": "de"})
    assert 'data-aim="Halte die Kamera' in client.get("/scan").text
    client.post("/settings/profile", data={"locale": "en"})


def test_ai_is_optional(client):
    assert client.get("/identify").status_code == 405          # the old photo page is gone
    r = client.post("/api/structure", data={"text": "box of pots"})
    assert r.status_code == 503
    r = client.post("/identify", files={"photo": ("a.png", io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"\0" * 32), "image/png")})
    assert r.status_code == 200 and "Stored in" in r.text


def test_auth_required():
    with TestClient(app, follow_redirects=False) as anon:
        assert anon.get("/").headers["location"] == "/login"
        assert anon.get("/api/search?q=x").status_code == 303


def test_label_layouts_and_mark(client):
    for layout in ("notes", "compact", "qr", "tiny", "side"):
        for mark in ("k", ""):
            for fmt in ("1", "3", "7"):  # square, wide sheet, single wide label
                r = client.post("/labels/pdf", data={"format_id": fmt, "count": "5", "pages": "1", "source": "new",
                                                     "layout": layout, "mark": mark})
                assert r.content.startswith(b"%PDF"), (layout, mark, fmt)
    page = client.get("/labels").text
    assert "Compact: code below the QR code" in page and "QR code only" in page
    from app import labels
    assert labels.code_uri("HOME42", "ABCD") == "kramkiste://HOME42/ABCD"
    from app import db
    con = db.connect()
    assert len(db.instance_id(con)) == 6 and db.instance_id(con) == db.instance_id(con)  # stable
    assert b">K</text>" in labels.qr_svg("kramkiste://HOME42/ABCD")
    assert b">K</text>" not in labels.qr_svg("kramkiste://HOME42/ABCD", mark=False)
    # compartment labels and labels with text beside the code have their own size on cut sheets
    cut = dict(db.connect().execute("SELECT * FROM label_format WHERE cut_lines=1 ORDER BY id").fetchone())
    assert labels.per_page(cut, "tiny") == 135 and labels.per_page(cut, "side") == 24
    assert labels.pack(cut, "side")["cols"] == 3
    names = [("ABCD", "Widerstände 10 kΩ"), ("EFGH", "")]
    for layout in ("tiny", "side"):
        assert labels.sheet_pdf(cut, names, "HOME42", 0, layout, False).startswith(b"%PDF")


def test_label_previews(client):
    for layout in ("notes", "compact", "qr", "tiny", "side"):
        for mark in ("k", "none"):
            r = client.get(f"/labels/preview.svg?layout={layout}&mark={mark}")
            assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg")
    assert 'type="radio" name="layout"' in client.get("/labels").text


def test_packed_cut_sheets(client):
    import re
    from app import db, labels
    fmt = db.connect().execute("SELECT * FROM label_format WHERE id=1").fetchone()
    pages = lambda pdf: len(re.findall(rb"/Type\s*/Page[^s]", pdf))
    codes = [(f"AB{i:03d}", "") for i in range(100)]
    assert pages(labels.sheet_pdf(fmt, codes, "HOME42", 0, "notes")) == 4   # 32 per sheet
    assert pages(labels.sheet_pdf(fmt, codes, "HOME42", 0, "qr")) == 1      # 117 per sheet
    assert pages(labels.sheet_pdf(fmt, codes, "HOME42", 0, "compact")) == 2  # 90 per sheet
    single = db.connect().execute("SELECT * FROM label_format WHERE id=7").fetchone()
    assert labels.pack(single, "qr")["width"] == single["width"]            # single labels stay as they are


def test_footer_shows_version(client):
    from app import version
    page = client.get("/").text
    assert "<footer>" in page and version.VERSION in page and f"Kramkiste {version.RELEASE} ·" in page and version.RELEASE == "0.2.1"


def test_building_tree_outline():
    from app import outline
    tree = outline.parse("Etage 1\n  Raum 3\n    Regal 4\n      Regalboden 2\n        Kiste 1 von links\n"
                         "          Fach 5: Potis 10k; Potis 20k\nGartenhäuschen\n  Regal links")
    kinds = lambda n: [n["kind"]] + [k for c in n["children"] for k in kinds(c)]
    assert kinds(tree[0]) == ["place", "place", "place", "compartment", "container", "compartment", "thing", "thing"]
    assert [n["kind"] for n in tree] == ["place", "place"] and tree[1]["children"][0]["kind"] == "place"


def test_adjust_quantity(client):
    from app import db
    con = db.connect()
    thing = db.create(con, "thing", "Pot 1M", None, "", "5 pcs")
    other = db.create(con, "thing", "Chicken", None, "", "")
    con.commit()
    assert db.adjust_quantity(con, thing, -1) == ("5 pcs", "4 pcs")
    assert db.adjust_quantity(con, thing, 2.5) == ("4 pcs", "6.5 pcs")
    assert db.adjust_quantity(con, thing, -100) == ("6.5 pcs", "0 pcs")       # never below zero
    assert db.adjust_quantity(con, other, 2) == ("", "2")                       # empty counts as zero
    odd = db.create(con, "thing", "Rope", None, "", "plenty")
    assert db.adjust_quantity(con, odd, 1) is None
    con.commit()
    r = client.post(f"/i/{thing}/adjust", data={"amount": "3", "direction": "+"})
    assert r.status_code == 303 and "0%20pcs" in r.headers["location"] or "3" in r.headers["location"]
    assert "3 pcs" in client.get(f"/i/{thing}").text
    assert 'class="stepper"' in client.get(f"/i/{thing}").text and "data-stepper" in client.get(f"/i/{thing}").text
    assert client.post(f"/i/{thing}/adjust", data={"amount": "x", "direction": "-"}).status_code == 303


JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


def test_multiple_photos(client, monkeypatch):
    from app import ai, db
    seen = {}

    def fake_recognize(images, language, text="", **kw):
        seen["n"], seen["text"] = len(images), text
        return ai.Recognition(kind="container", compartments=8, contents="Compartment 1: pot 10k", name="Pot box", description="blue",
                              quantity="", visible_text="POTS", search_terms=["pot"], tags=[], values=[])

    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", fake_recognize)
    monkeypatch.setattr(ai, "match", lambda found, candidates, language: ai.Match(verdict="new", item_id=0, reason="x"))
    two = [("photo", ("a.jpg", JPEG, "image/jpeg")), ("photo", ("b.jpg", JPEG, "image/jpeg"))]
    r = client.post("/api/structure", data={"text": "my note"}, files=two)
    data = r.json()
    assert r.status_code == 200 and seen == {"n": 2, "text": "my note"}
    assert data["kind"] == "container" and data["contents"].startswith("Compartment 1") and len(data["photos"]) == 2
    assert "POTS" in data["description"]
    # saving attaches both photos that the AI call stored
    r = client.post("/new", data={"kind": "container", "name": "Pot box", "pending_photo": ",".join(data["photos"])},
                    follow_redirects=False)
    item = int(r.headers["location"].rsplit("/", 1)[1])
    con = db.connect()
    assert con.execute("SELECT COUNT(*) FROM photo WHERE item_id=?", (item,)).fetchone()[0] == 2
    # identify with two photos: form is prefilled and the kind follows the AI
    page = client.post("/identify", files=two + [("photo", ("c.jpg", JPEG, "image/jpeg"))]).text
    assert seen["n"] == 3 and "Pot box" in page and "Compartment 1: pot 10k" in page
    # plain upload of several photos with the form, and onto an existing item
    r = client.post("/new", data={"kind": "place", "name": "Shelf"}, files=two, follow_redirects=False)
    shelf = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/i/{shelf}/photo", files=two)
    assert con.execute("SELECT COUNT(*) FROM photo WHERE item_id=?", (shelf,)).fetchone()[0] == 4


def test_label_pages_and_unused_codes(client):
    import re
    from app import db, labels
    con = db.connect()
    pages = lambda pdf: len(re.findall(rb"/Type\s*/Page[^s]", pdf))
    fmt = con.execute("SELECT * FROM label_format WHERE id=1").fetchone()
    size = labels.per_page(fmt, "notes")
    assert size == 32 and labels.per_page(fmt, "qr") == 117
    before = con.execute("SELECT COUNT(*) FROM code").fetchone()[0]
    r = client.post("/labels/pdf", data={"format_id": "1", "pages": "2", "source": "new", "layout": "notes"})
    assert pages(r.content) == 2
    assert db.connect().execute("SELECT COUNT(*) FROM code").fetchone()[0] == before + 64
    # with positions already used the first page has fewer labels
    r = client.post("/labels/pdf", data={"format_id": "1", "pages": "1", "skip": "10", "source": "new", "layout": "notes"})
    assert db.connect().execute("SELECT COUNT(*) FROM code").fetchone()[0] == before + 64 + 22
    # unused codes come first and fill up
    free = db.connect().execute("SELECT COUNT(*) FROM code WHERE item_id IS NULL").fetchone()[0]
    client.post("/labels/pdf", data={"format_id": "1", "pages": "1", "source": "free", "layout": "qr"})
    assert db.connect().execute("SELECT COUNT(*) FROM code").fetchone()[0] == before + 64 + 22 + max(0, 117 - free)
    client.post("/labels/unused/delete")
    assert db.connect().execute("SELECT COUNT(*) FROM code WHERE item_id IS NULL").fetchone()[0] == 0


def test_new_place_shortcuts(client):
    home = client.get("/").text
    assert 'href="/new"' in home and 'href="/new?kind=place"' not in home          # one "New", it asks what
    what = client.get("/new").text          # one start page: kind, then photo, text or the form by hand
    assert 'action="/assistant"' in what and 'action="/new"' in what and 'name="nocode"' in what and 'href="/templates/new"' in what
    assert 'value="place"' in what and 'value="container"' in what and 'value="thing"' in what
    page = client.get("/new?kind=place").text
    assert '<option value="place" selected>' in page and 'name="code"' in page    # the form at once, no label step
    thing = client.get("/new?kind=thing").text
    assert thing.index('name="name"') < thing.index('name="quantity"') < thing.index('name="parent_text"') < thing.index('name="tags"')


def test_path_aware_search_and_inventory(client):
    from app import db, outline
    con = db.connect()
    room = db.create(con, "place", "Cellar zq", None, "", "")
    db.create_tree(con, outline.parse("Shelf zq4\n  Box zqbox\n    Compartment 2: zqthing 10k\nShelf other"), room)
    con.commit()
    names = lambda q: [h["name"] for h in db.search(con, q)]
    assert "zqthing 10k" in names("cellar zq shelf zq4")             # found by the places above it
    assert "zqthing 10k" not in names("cellar zq other")
    assert names("shelf zq4")[0] == "Shelf zq4"                       # the place itself comes first
    page = client.get("/inventory?by=place").text
    assert "Cellar zq" in page and "zqthing 10k" in page and 'href="/inventory"' in page


def test_places_tab(client):
    con = db.connect()
    cellar = db.create(con, "place", "Cellar zq"); shelf = db.create(con, "place", "Shelf zq4", cellar)
    box = db.create(con, "container", "Box zqbox", shelf); db.create(con, "thing", "zqthing 10k", box); con.commit(); con.close()
    assert client.get("/places").headers["location"] == "/inventory?by=place"
    page = client.get("/inventory?by=place").text
    assert "Cellar zq" in page and "Shelf zq4" in page and "/places/add" in page
    assert "Box zqbox" in page and "zqthing" in page and "data-mover" in page          # everything by place, movable


def test_add_places_form(client):
    from app import db
    r = client.post("/places/add", data={"names": "House zp\n  Ground floor\n    Shelf zp 4"})
    assert r.status_code == 303
    con = db.connect()
    kinds = {row["name"]: row["kind"] for row in con.execute("SELECT name,kind FROM item WHERE name LIKE '%zp%' OR name='Ground floor'")}
    assert kinds == {"House zp": "place", "Ground floor": "place", "Shelf zp 4": "place"}
    house = con.execute("SELECT id FROM item WHERE name='House zp'").fetchone()[0]
    floor = con.execute("SELECT parent_id FROM item WHERE name='Ground floor'").fetchone()[0]
    assert floor == house
    client.post("/places/add", data={"names": "Garage zp", "parent_text": "House zp"})
    assert con.execute("SELECT parent_id FROM item WHERE name='Garage zp'").fetchone()[0] == house


def test_parent_by_name_stays_unambiguous(client):
    from app import db
    con = db.connect()
    db.create(con, "place", "Ground floor", db.create(con, "place", "House zp")); con.commit()
    hits = db.search(con, "house zp", None, True, storage_only=True)
    assert db.unique_hit(con, hits)["name"] == "House zp"
    hits = db.search(con, "house zp ground floor", None, True, storage_only=True)
    assert db.unique_hit(con, hits)["name"] == "Ground floor"


def test_instance_info_is_public(client):
    from fastapi.testclient import TestClient
    from app import db
    with TestClient(client.app, follow_redirects=False) as anonymous:   # no session cookie
        r = anonymous.get("/instance.json")
    assert r.status_code == 200
    data = r.json()
    assert data["app"] == "kramkiste" and data["id"] == db.instance_id(db.connect())


def test_landing_page_tiles(client):
    page = client.get("/").text
    for href in ("/scan", "/new", "/inventory", "/shopping", "/settings"):
        assert f'class="tile' in page and f'href="{href}"' in page, href


def test_storage_list_and_quantity_only_for_things(client):
    from app import db
    con = db.connect(); db.create(con, "place", "Ground floor", db.create(con, "place", "House zp")); con.commit(); con.close()
    data = client.get("/api/storage").json()
    names = [e["name"] for e in data]
    assert "House zp" in names and all(e["id"] for e in data)
    house = next(e for e in data if e["name"] == "House zp")
    floor = next(e for e in data if e["name"] == "Ground floor")
    assert floor["depth"] == house["depth"] + 1 and floor["path"] == "House zp › Ground floor"
    assert names.index("House zp") < names.index("Ground floor")
    con = db.connect()
    box = db.create(con, "container", "Qty box", None, "", "5")
    assert con.execute("SELECT quantity FROM item WHERE id=?", (box,)).fetchone()[0] == ""
    thing = db.create(con, "thing", "Qty thing", None, "", "5")
    db.update(con, thing, "container", "Qty thing", "", "5")
    assert con.execute("SELECT quantity FROM item WHERE id=?", (thing,)).fetchone()[0] == ""
    con.commit()


def test_chooser_texts_on_new_page(client):
    page = client.get("/new?nocode=1").text
    assert 'data-top="Top level (no place)"' in page and 'data-title="Where does it belong?"' in page
    con = db.connect(); some = db.create(con, "container", "Chooser box"); con.commit(); con.close()
    assert 'data-top=""' in client.get(f"/i/{some}").text      # no "top level" choice when moving


def test_rename_and_editor_markup(client):
    from app import db
    con = db.connect()
    box = db.create(con, "container", "Edit box", None, "", "")
    fach = db.create(con, "compartment", "Compartment 1", box, "", "")
    con.commit()
    page = client.get(f"/i/{box}").text
    assert "data-comp-editor" in page and f"/i/{fach}/rename" in page and f"/i/{fach}/delete" in page and 'class="icon-btn edit"' in page
    r = client.post(f"/i/{fach}/rename", data={"name": "Potis 1k"})
    assert r.status_code == 303 and r.headers["location"] == f"/i/{box}"
    assert con.execute("SELECT name FROM item WHERE id=?", (fach,)).fetchone()[0] == "Potis 1k"
    assert "data-comp-editor" in client.get("/new?nocode=1").text


def test_name_is_optional_and_save_and_next(client):
    from app import db
    con = db.connect()
    name_of = lambda r: con.execute("SELECT name, description FROM item WHERE id=?", (int(r.headers["location"].rsplit("/", 1)[1]),)).fetchone()
    r = client.post("/new", data={"kind": "container"})
    assert name_of(r)["name"] == "Container"                                    # nameless box named by its kind
    r = client.post("/new", data={"kind": "container", "description": "Blue box\nwith a lid"})
    row = name_of(r)
    assert row["name"] == "Blue box" and row["description"] == "with a lid"     # name from the description
    long_line = "x" * 100
    r = client.post("/new", data={"kind": "thing", "description": long_line})
    row = name_of(r)
    assert row["name"].endswith("…") and len(row["name"]) <= 60 and row["description"] == long_line
    r = client.post("/new", data={"kind": "thing", "tags": "keepme", "quantity": "12", "parent_text": ""})   # a thing needs something
    assert r.status_code == 422 and "A name or description is required." in r.text
    assert 'value="keepme"' in r.text and 'value="12"' in r.text                 # what was typed stays in the form
    r = client.post("/new", data={"kind": "thing", "name": "Lost washer", "parent_text": "no such place anywhere"})
    assert r.status_code == 422 and 'value="Lost washer"' in r.text and 'value="no such place anywhere"' in r.text
    shelf = db.create(con, "place", "Next shelf", None, "", "")
    con.commit()
    r = client.post("/new", data={"kind": "thing", "name": "Washer", "parent_id": str(shelf), "again": "1"})
    assert r.headers["location"].startswith(f"/new?kind=thing&parent={shelf}&msg=") and f"lastplace={shelf}" in r.headers["set-cookie"]
    client.cookies.set("lastplace", str(shelf))
    assert "Next shelf" in client.get("/new?kind=thing").text                    # the place used last is remembered
    client.cookies.delete("lastplace")


def test_identify_keeps_what_the_user_entered(client, monkeypatch):
    from app import ai
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="container", compartments=4, contents="Compartment 2: screws", name="AI box", description="AI says blue",
        quantity="", visible_text="", search_terms=["box"], tags=[], values=[]))
    monkeypatch.setattr(ai, "match", lambda f, c, l: ai.Match(verdict="new", item_id=0, reason="x"))
    jpg = ("photo", ("a.jpg", JPEG, "image/jpeg"))
    page = client.post("/identify", files=[jpg]).text                           # fresh: AI fills everything
    assert "AI box" in page and 'data-total="4"' in page and '<option value="container" selected>' in page
    page = client.post("/identify", data={"name": "My own name", "kind": "place"}, files=[jpg]).text
    assert "My own name" in page and "AI box" not in page and '<option value="place" selected>' in page
    assert "AI says blue" in page                                               # empty fields still get suggestions


def test_assistant_makes_a_draft_and_finish_fills_it(client, monkeypatch):
    import re
    from app import ai, db
    jpg = lambda n: ("photo", (n, JPEG, "image/jpeg"))
    page = client.post("/assistant", files=[jpg("a.jpg")]).text
    ids = re.findall(r'/i/(\d+)/recognize', page)
    assert len(ids) == 1 and "Finish" in page and 'name="text"' in page
    item_id = int(ids[0])
    row = db.item(db.connect(), item_id)
    assert row["draft"] == 1 and row["kind"] == "thing"
    assert "Drafts" in client.get("/").text and "Draft" in client.get("/drafts").text
    seen = {}
    monkeypatch.setattr(ai, "enabled", lambda: True)

    def fake(images, language, text="", **kw):
        seen["n"], seen["text"] = len(images), text
        return ai.Recognition(kind="thing", compartments=0, contents="", name="Gadget", description="blue",
                              quantity="20", visible_text="", search_terms=["gadget"], tags=[], values=[])

    monkeypatch.setattr(ai, "recognize", fake)
    r = client.post(f"/i/{item_id}/recognize", data={"finish": "1", "text": "20 pieces"}, files=[jpg("b.jpg")], follow_redirects=False)
    assert r.headers["location"].split("?")[0] == f"/i/{item_id}"
    assert seen["n"] == 2 and seen["text"] == "20 pieces"
    row = db.item(db.connect(), item_id)
    assert (row["name"], row["quantity"], row["draft"]) == ("Gadget", "20", 1)
    assert "Finish draft" in client.get(f"/i/{item_id}").text and "Delete draft" in client.get(f"/i/{item_id}").text and 'name="finish"' in client.get(f"/i/{item_id}/edit").text
    client.post(f"/i/{item_id}/edit", data={"kind": "thing", "name": "Gadget", "description": "blue", "quantity": "20"})
    assert db.item(db.connect(), item_id)["draft"] == 1                         # plain saving keeps the draft
    client.post(f"/i/{item_id}/edit", data={"kind": "thing", "name": "Gadget", "description": "blue", "quantity": "20", "finish": "1"})
    assert db.item(db.connect(), item_id)["draft"] == 0


def test_save_form_as_draft(client):
    from app import db
    before = db.connect().execute("SELECT COUNT(*) FROM item WHERE draft=1").fetchone()[0]
    client.post("/new", data={"kind": "thing", "name": "", "draft": "1"})
    assert db.connect().execute("SELECT COUNT(*) FROM item WHERE draft=1").fetchone()[0] == before + 1


def test_no_duplicate_question_for_boxes(client, monkeypatch):
    from app import ai, db
    con = db.connect()
    db.create(con, "container", "Zzbox grey", None, "", "")
    db.create(con, "thing", "Zzwasher M4", None, "", "")
    con.commit()
    asked = []
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "match", lambda f, c, l: asked.append(1) or ai.Match(verdict="same", item_id=c[0]["id"], reason="x"))
    jpg = ("photo", ("a.jpg", JPEG, "image/jpeg"))

    def recognise(kind, name):
        monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
            kind=kind, compartments=0, contents="", name=name, description="", quantity="", visible_text="", search_terms=[name], tags=[], values=[]))

    recognise("container", "Zzbox grey")
    page = client.post("/identify", files=[jpg]).text
    assert "Already in the inventory?" not in page and "Schon im Inventar?" not in page and not asked
    recognise("thing", "Zzwasher M4")
    page = client.post("/identify", files=[jpg]).text
    assert "Already in the inventory?" in page and asked


def test_scanned_box_is_named_after_its_contents(client, monkeypatch):
    import re
    from app import ai, db
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="container", compartments=3, contents="Compartment 2: M3 screws", name="M3 screws", description="",
        quantity="", visible_text="", search_terms=["screws"], tags=[], values=[]))
    jpg = ("photo", ("a.jpg", JPEG, "image/jpeg"))
    # a free code and its kind go into the draft the assistant creates from the first photo
    page = client.post("/assistant", data={"kind": "container", "code": "QQ77"}, files=[jpg]).text
    draft_id = int(re.findall(r'/i/(\d+)/recognize', page)[0])
    assert db.item(db.connect(), draft_id)["kind"] == "container" and db.codes_of(db.connect(), draft_id) == ["QQ77"]
    # the photo of the box with its label stays the draft's first photo; a second one (the contents) is added
    assert db.connect().execute("SELECT COUNT(*) FROM photo WHERE item_id=?", (draft_id,)).fetchone()[0] == 1
    client.post(f"/i/{draft_id}/recognize", data={"finish": "1"}, files=[jpg])
    first = db.connect().execute("SELECT id FROM photo WHERE item_id=? ORDER BY id", (draft_id,)).fetchall()
    assert len(first) == 2 and f"/photo/{first[1][0]}/main" in client.get(f"/i/{draft_id}").text
    # a photo of a label already in use opens its item, no draft is made
    before = db.connect().execute("SELECT COUNT(*) FROM item").fetchone()[0]
    r = client.post("/assistant", data={"code": "QQ77"}, files=[jpg], follow_redirects=False)
    assert r.headers["location"].endswith("/c/QQ77") and db.connect().execute("SELECT COUNT(*) FROM item").fetchone()[0] == before
    # a nameless box gets named after its contents; a box with its own name keeps it
    con = db.connect()
    generic = db.create(con, "container", "Container", None, "", "")
    named = db.create(con, "container", "Grandpa's box", None, "", "")
    con.commit()
    client.post(f"/i/{generic}/recognize", files=[jpg])
    client.post(f"/i/{named}/recognize", files=[jpg])
    # things the AI saw are only proposed; the button makes them
    assert db.connect().execute("SELECT COUNT(*) FROM item WHERE kind='thing' AND name='M3 screws'").fetchone()[0] == 0
    assert "Add these things" in client.get(f"/i/{generic}").text
    client.post(f"/i/{generic}/proposal", data={"action": "apply"})
    client.post(f"/i/{named}/proposal", data={"action": "discard"})
    assert "Add these things" not in client.get(f"/i/{generic}").text and "Add these things" not in client.get(f"/i/{named}").text
    names = {r["id"]: r["name"] for r in db.connect().execute("SELECT id,name FROM item WHERE id IN (?,?)", (generic, named))}
    assert names[generic] == "M3 screws" and names[named] == "Grandpa's box"
    kids = [r["name"] for r in db.connect().execute("SELECT name FROM item WHERE parent_id=? ORDER BY id", (generic,))]
    assert kids == ["Compartment 1", "Compartment 2", "Compartment 3"]          # no doubled number 2
    two = db.connect().execute("SELECT i.id FROM item i WHERE i.parent_id=? AND i.name='Compartment 2'", (generic,)).fetchone()[0]
    assert [r["name"] for r in db.connect().execute("SELECT name FROM item WHERE parent_id=?", (two,))] == ["M3 screws"]
    assert db.connect().execute("SELECT COUNT(*) FROM photo WHERE item_id=?", (generic,)).fetchone()[0] == 1


def test_pages_know_the_instance_for_qr_in_photos(client):
    from app import db
    page = client.get("/").text
    assert f'data-instance="{db.instance_id(db.connect())}"' in page and "data-qr-redirect" in client.get("/assistant").text
    assert "data-qr-code" in client.get("/new?nocode=1").text and "data-qr-code" in client.post("/assistant", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))]).text


def test_rename_from_item_page(client):
    from app import db
    con = db.connect(); box = db.create(con, "container", "Kiste", None, "", ""); t = db.create(con, "thing", "Poti", box, "", "5"); con.commit()
    assert "title-rename" in client.get(f"/i/{t}").text
    r = client.post(f"/i/{t}/rename", data={"name": "Poti 10k", "stay": "1"}, follow_redirects=False)
    assert r.headers["location"].split("?")[0] == f"/i/{t}"
    assert db.item(db.connect(), t)["name"] == "Poti 10k"


def test_things_list(client):
    from app import db
    con = db.connect(); b = db.create(con, "container", "Kiste", None, "", ""); db.create(con, "thing", "Zzpoti", b, "", "5"); con.commit()
    page = client.get("/inventory?by=thing").text
    assert "By thing" in page and "/inventory?by=thing" in client.get("/things", follow_redirects=False).headers["location"]
    assert "Zzpoti" in page and "Kiste" in page and "Kiste</strong>" not in page


def test_thing_in_several_places_and_tags(client):
    from app import db
    con = db.connect()
    a = db.create(con, "container", "Zzsortierkasten", None, "", ""); b = db.create(con, "container", "Zzbeutel", None, "", "")
    t = db.create(con, "thing", "Zzpoti 10k", a, "", "40"); con.commit()
    client.post(f"/i/{t}/stock/add", data={"target_id": str(b), "quantity": "100"})
    page = client.get(f"/i/{t}").text
    assert "Zzbeutel" in page and "140" in page                       # both places, summed quantity
    assert "Zzpoti 10k" in client.get(f"/i/{a}").text and "Zzpoti 10k" in client.get(f"/i/{b}").text
    assert "100" in client.get(f"/i/{b}").text                         # the quantity lying there
    hits = db.search(db.connect(), "zzbeutel zzpoti", None, True)
    assert any(h["id"] == t for h in hits)                             # found through its second place
    assert not any(h["id"] == t for h in db.search(db.connect(), "zzbeutel", None, True))      # the bag alone does not list its contents
    client.post(f"/i/{t}/adjust", data={"amount": "30", "direction": "-", "place": str(b)})
    assert db.connect().execute("SELECT quantity FROM stock WHERE item_id=?", (t,)).fetchone()[0] == "70"
    assert db.item(db.connect(), t)["quantity"] == "40"
    client.post(f"/i/{t}/tags", data={"tags": "Electronics, 3D Printing"})
    assert db.tags_of(db.connect(), t) == ["3d printing", "electronics"]
    assert any(h["id"] == t for h in db.search(db.connect(), "electronics", None, True))
    assert "Zzpoti 10k" in client.get("/inventory?by=thing&tag=electronics").text
    page = client.get("/inventory?by=thing&tag=electronics").text          # the page filters; the address preselects the tag
    assert 'data-tagfilter data-selected="electronics"' in page and 'data-tags="3d printing|electronics"' in page
    assert page.index('class="searchbar searchbox"') < page.index("data-tagfilter") < page.index('id="thing-list"')
    client.post(f"/i/{t}/tags/remove", data={"tag": "electronics"})
    assert db.tags_of(db.connect(), t) == ["3d printing"]
    client.post(f"/i/{t}/stock/{a}/remove")                             # first place removed: second takes over
    assert db.item(db.connect(), t)["parent_id"] == b
    assert "Zzpoti 10k" in client.get("/inventory").text


def test_stepper_sets_the_total(client):
    from app import db
    con = db.connect(); t = db.create(con, "thing", "Zzpoti", None, "", "40 pcs"); con.commit()
    page = client.get(f"/i/{t}").text
    assert 'name="value" value="40"' in page
    client.post(f"/i/{t}/count", data={"value": "37"})
    assert db.item(db.connect(), t)["quantity"] == "37 pcs"
    client.post(f"/i/{t}/count", data={"value": "-5"})                       # not below zero
    assert db.item(db.connect(), t)["quantity"] == "0 pcs"


def test_new_form_has_one_tags_field_and_saves_tags(client):
    from app import db
    assert client.get("/new?nocode=1").text.count('name="tags"') == 1
    client.post("/new", data={"kind": "thing", "name": "Zzx", "tags": "Alpha, beta"})
    t = db.connect().execute("SELECT id FROM item WHERE name='Zzx'").fetchone()[0]
    assert db.tags_of(db.connect(), t) == ["alpha", "beta"]


def test_values_on_things_are_searchable(client, monkeypatch):
    from app import db
    client.post("/new", data={"kind": "thing", "name": "Zzwiderstand", "values": "Resistance: 10 kOhm\nPower: 0.25 W"})
    t = db.connect().execute("SELECT id FROM item WHERE name='Zzwiderstand'").fetchone()[0]
    assert db.props_of(db.connect(), t) == [{"name": "Resistance", "value": "10 kΩ"}, {"name": "Power", "value": "250 mW"}]     # one way of writing
    assert any(h["id"] == t for h in db.search(db.connect(), "10000 Ohm", None, True))
    client.post(f"/i/{t}/props", data={"name": "Tolerance", "value": "5 %"})
    client.post(f"/i/{t}/props/remove", data={"name": "Power"})
    page = client.get(f"/i/{t}").text
    assert "Tolerance" in page and "Resistance" in page and "250 mW" not in page


def test_value_templates(client):
    from app import db
    client.post("/templates", data={"name": "Zzresistor", "fields": "Resistance: 1 kOhm | 10 kOhm\nPower"})
    tpl = [t for t in db.templates(db.connect()) if t["name"] == "Zzresistor"][0]
    assert tpl["fields"][0] == {"name": "Resistance", "unit": "", "options": ["1 kOhm", "10 kOhm"], "shown": ["1 kΩ", "10 kΩ"], "free": False} and tpl["fields"][1]["options"] == []
    page = client.get("/new?nocode=1").text
    assert "data-tplbox" in page and "Zzresistor" in page
    client.post("/new", data={"kind": "thing", "name": "Zzr1", "tplvalues": "Resistance: 10 kOhm"})
    t = db.connect().execute("SELECT id FROM item WHERE name='Zzr1'").fetchone()[0]
    assert db.props_of(db.connect(), t) == [{"name": "Resistance", "value": "10 kΩ"}]
    assert "props-box" in client.get(f"/i/{t}").text and "Zzresistor" in client.get("/templates").text
    client.post(f"/templates/{tpl['id']}/delete")
    assert not [t for t in db.templates(db.connect()) if t["name"] == "Zzresistor"]


def test_template_name_and_seed(client):
    from app import db
    con = db.connect(); db.set_setting(con, "templates_seeded", ""); con.commit()
    assert "Potentiometer" in client.get("/templates").text and db.templates(db.connect())
    client.post("/new", data={"kind": "thing", "name": "", "tplname": "Potentiometer", "tplvalues": "Curve: B\nResistance: 10 kΩ"})
    assert db.connect().execute("SELECT 1 FROM item WHERE name='Potentiometer B 10 kΩ'").fetchone()
    assert "Resistor" in client.get("/templates").text


def test_assistant_start_page_and_text_draft(client):
    import re
    from app import db
    page = client.get("/assistant?kind=container").text
    assert 'capture="environment"' in page and 'name="text"' in page and 'value="container"' in page
    assert 'capture=' not in client.get("/").text.split("AI assistant")[0][-400:]       # the tile no longer opens the camera
    r = client.post("/assistant", data={"text": "20 pots B10K, workshop"})
    item_id = int(re.findall(r'/i/(\d+)/recognize', r.text)[0])
    row = db.item(db.connect(), item_id)
    assert row["draft"] == 1 and row["description"] == "20 pots B10K, workshop"


def test_item_templates(client):
    from app import db
    con = db.connect()
    box = db.create(con, "container", "Zzsortierkasten", None, "Kleinteile", ""); c1 = db.create(con, "compartment", "Fach 1", box, "", ""); db.create(con, "thing", "Poti", c1, "", "5")
    db.create(con, "compartment", "Fach 2", box, "", ""); con.commit()
    client.post(f"/i/{box}/tags", data={"tags": "kleinteile"}); client.post(f"/i/{box}/props", data={"name": "Fächer", "value": "2"})
    client.post(f"/i/{box}/savetpl", data={"name": "Zzkasten"})
    tpl = db.template_by_name(db.connect(), "Zzkasten")          # there is one kind of template
    assert tpl["data"]["kind"] == "container" and tpl["data"]["compartments"] == 2
    assert "Fach 1: 5x Poti" in tpl["data"]["contents"] and tpl["data"]["tags"] == "kleinteile"
    assert [f["name"] for f in tpl["fields"]] == ["Fächer"] and tpl["fields"][0]["options"] == ["2"]
    assert "data-itemtpl" not in client.get("/new?nocode=1").text and "Zzkasten" in client.get("/templates").text
    assert "data-apply" in client.get(f"/new?kind=container&tpl={tpl['id']}").text      # "New from it" fills the form
    client.post(f"/templates/{tpl['id']}/delete")
    assert db.template_by_name(db.connect(), "Zzkasten") is None


def test_template_pattern_names_things_and_follows_changes(client):
    from app import db
    client.post("/templates", data={"name": "Zzpoti", "fields": "Resistance: 10 kOhm\nCurve: lin | log\nDiameter", "pattern": "Zzpoti {Resistance} {Curve} {Diameter}"})
    tid = [t for t in db.templates(db.connect()) if t["name"] == "Zzpoti"][0]["id"]
    client.post("/new", data={"kind": "thing", "name": "", "tplid": str(tid), "tplname": "Zzpoti", "tplvalues": "Resistance: 10 kOhm\nCurve: log"})
    t = db.connect().execute("SELECT id, name, autoname, vtemplate_id FROM item WHERE vtemplate_id=?", (tid,)).fetchone()
    assert t["name"] == "Zzpoti 10 kΩ log" and t["autoname"] == 1
    client.post(f"/i/{t['id']}/props", data={"name": "", "value": "", "tplid": str(tid), "tplvalues": "Diameter: 16 mm"})
    assert db.item(db.connect(), t["id"])["name"] == "Zzpoti 10 kΩ log 16 mm"
    # the template changes: every item of it is renamed
    r = client.post("/templates", data={"name": "Zzpoti", "fields": "Resistance\nCurve\nDiameter", "pattern": "Poti {Diameter} {Resistance}"}, follow_redirects=False)
    assert db.item(db.connect(), t["id"])["name"] == "Poti 16 mm 10 kΩ"
    # a name typed by hand stops the automatic name
    client.post(f"/i/{t['id']}/rename", data={"name": "My poti"})
    client.post(f"/i/{t['id']}/props", data={"name": "", "value": "", "tplid": str(tid), "tplvalues": "Diameter: 9 mm"})
    assert db.item(db.connect(), t["id"])["name"] == "My poti"


def test_search_filter_by_kind(client):
    from app import db
    con = db.connect(); db.create(con, "place", "Zzmagnet shelf", None, "", ""); db.create(con, "container", "Zzmagnet box", None, "", ""); db.create(con, "thing", "Zzmagnet round", None, "", ""); con.commit()
    both = client.get("/search?q=zzmagnet").text
    assert "Zzmagnet shelf" in both and "Zzmagnet box" in both and "Zzmagnet round" in both
    assert both.count('class="tag check" data-kind=') == 3 and 'data-kind="thing"' in both and 'data-kindfilter' in both      # check buttons, the page filters
    things = client.get("/search?q=zzmagnet&kind=thing").text
    assert 'class="tag check on" data-kind="thing"' in things and "Zzmagnet box" in things                          # kind only preselects
    page = client.get("/inventory").text
    assert 'class="searchbar searchbox"' in page and 'name="kind"' not in page and "search-go" in page        # no dropdown: the tabs do that


def test_contents_are_objects_and_existing_things_are_linked(client):
    from app import db
    con = db.connect(); other = db.create(con, "container", "Zzbag", None, "", ""); poti = db.create(con, "thing", "Zzpoti B10K", other, "", "40"); con.commit()
    client.post("/new", data={"kind": "container", "name": "Zzsortbox", "rows_mode": "1", "compartments": "2",
                              "contents": "Left: 5x Zzpoti B10K; Box of screws\nFach 2: 3x Zzmagnet",
                              "objects": "2x Zzloose"})
    con = db.connect()
    box = con.execute("SELECT id FROM item WHERE name='Zzsortbox'").fetchone()[0]
    left = con.execute("SELECT id FROM item WHERE parent_id=? AND name='Left'", (box,)).fetchone()[0]
    names = {r["name"]: r for r in con.execute("SELECT * FROM item WHERE parent_id=?", (left,))}
    assert names["Box of screws"]["kind"] == "thing"                       # everything in a row is a thing, whatever its first word
    assert con.execute("SELECT kind FROM item WHERE id=?", (left,)).fetchone()[0] == "compartment"
    assert con.execute("SELECT COUNT(*) FROM item WHERE name='Zzpoti B10K'").fetchone()[0] == 1       # not made twice
    assert con.execute("SELECT quantity FROM stock WHERE item_id=? AND parent_id=?", (poti, left)).fetchone()[0] == "5"
    assert con.execute("SELECT kind, quantity FROM item WHERE parent_id=? AND name='Zzloose'", (box,)).fetchone()[:] == ("thing", "2")
    assert "Zzpoti B10K" in client.get("/api/thing-names").text


def test_new_form_values_field_is_empty_not_a_method(client):
    page = client.get("/new?nocode=1").text
    assert "built-in method" not in page and 'name="values"' in page


def test_add_and_remove_things_in_the_compartment_list(client):
    from app import db
    con = db.connect(); box = db.create(con, "container", "Zzcab", None, "", ""); f1 = db.create(con, "compartment", "Fach 1", box, "", ""); con.commit()
    page = client.get(f"/i/{box}").text
    assert f"/i/{f1}/addobject" in page                                  # even an empty compartment can take things
    client.post(f"/i/{f1}/addobject", data={"qty": "12", "name": "Zzinline", "back": str(box)})
    con = db.connect(); t = con.execute("SELECT id, quantity FROM item WHERE name='Zzinline'").fetchone()
    assert t["quantity"] == "12" and f"/i/{t['id']}/leave" in client.get(f"/i/{box}").text
    client.post(f"/i/{f1}/addobject", data={"qty": "5", "name": "zzinline", "back": str(box)})   # same thing: not made twice
    assert db.connect().execute("SELECT COUNT(*) FROM item WHERE name='Zzinline' COLLATE NOCASE").fetchone()[0] == 1
    client.post(f"/i/{t['id']}/leave", data={"parent_id": str(f1), "back": str(box)})
    assert db.connect().execute("SELECT COUNT(*) FROM item WHERE name='Zzinline'").fetchone()[0] == 0   # its only place: gone


def test_inventory_switch_marks_the_active_view(client):
    con = db.connect(); db.create(con, "thing", "Swthing"); db.create(con, "container", "Swbox"); db.create(con, "container", "Swbox 2"); con.commit(); con.close()
    by_thing = client.get("/inventory").text                    # the list of things is the default
    assert 'class="on" href="/inventory">By thing (1)</a>' in by_thing and 'class="" href="/inventory?by=place"' in by_thing
    assert "By container (2)" in by_thing and "Swthing" in by_thing
    by_place = client.get("/inventory?by=place").text
    assert 'class="on" href="/inventory?by=place"' in by_place and 'class="" href="/inventory">By thing (1)</a>' in by_place
    assert 'class="on" href="/inventory?by=container">By container (2)</a>' in client.get("/inventory?by=container").text


def test_change_the_place_of_a_thing(client):
    from app import db
    con = db.connect()
    a = db.create(con, "container", "Zzfrom", None, "", ""); b = db.create(con, "container", "Zzto", None, "", ""); c2 = db.create(con, "container", "Zzthird", None, "", "")
    t = db.create(con, "thing", "Zzmovable", a, "", "4"); con.commit()
    assert "Change this place" in client.get(f"/i/{t}").text
    client.post(f"/i/{t}/stock/move", data={"parent_id": str(a), "target_id": str(b)})
    assert db.item(db.connect(), t)["parent_id"] == b
    client.post(f"/i/{t}/stock/add", data={"target_id": str(a), "quantity": "9"})          # also lies in a
    client.post(f"/i/{t}/stock/move", data={"parent_id": str(a), "target_id": str(c2)})     # that second place moves to c2
    con = db.connect()
    assert con.execute("SELECT parent_id, quantity FROM stock WHERE item_id=?", (t,)).fetchone()[:] == (c2, "9")
    assert db.item(con, t)["parent_id"] == b


def test_templates_are_seeded_and_item_template_from_scratch(client, monkeypatch):
    from app import db
    con = db.connect(); db.set_setting(con, "templates_seeded", ""); con.execute("DELETE FROM vtemplate"); con.commit()
    page = client.get("/new?nocode=1").text                               # any page seeds them for the first user
    assert "data-tplbox" in page and db.templates(db.connect())
    client.post("/templates", data={"name": "Zzbox24", "kind": "container", "compartments": "24", "tags": "Kleinteile", "contents": "Fach 1: 5x Schraube"})
    tpl = db.template_by_name(db.connect(), "Zzbox24")
    assert tpl["data"]["compartments"] == 24 and tpl["data"]["tags"] == "kleinteile" and "Schraube" in tpl["data"]["contents"]
    overview = client.get("/templates").text
    assert "Zzbox24" in overview and "Potentiometer" in overview and f"/templates/{tpl['id']}\"" in overview, overview[overview.find("<main"):][:600]
    assert "Zzbox24" in client.get(f"/templates/{tpl['id']}").text
    client.post("/templates", data={"tid": str(tpl["id"]), "name": "Zzbox24 renamed", "kind": "container"})      # renaming keeps the template
    assert db.template_by_name(db.connect(), "Zzbox24 renamed")["id"] == tpl["id"]
    assert "/templates" in client.get("/settings").text and "/templates" in client.get("/new").text


def test_scan_result_codes_barcodes_and_text(client, monkeypatch):
    from app import ai, db
    con = db.connect()
    thing = db.create(con, "thing", "Zzglue", None, "", "1"); db.set_props(con, thing, [("Barcode", "4006381333931")])
    code = db.ensure_code(con, thing); con.commit()
    go = lambda url: client.get(url, follow_redirects=False)
    assert go(f"/scan/result?kk=1&value={code}").headers["location"] == f"/c/{code}"          # one of our labels
    assert go("/scan/result?value=4006381333931").headers["location"] == f"/i/{thing}"       # a known barcode opens its thing
    unknown = client.get("/scan/result?value=5012345678900").text
    assert "5012345678900" in unknown and "barcode=5012345678900" in unknown and "/scan/assign" in unknown
    assert "Barcode: 5012345678900" in client.get("/new?nocode=1&barcode=5012345678900").text  # prefilled as a value
    con = db.connect(); other = db.create(con, "thing", "Zztape", None, "", ""); con.commit(); con.close()
    client.post("/scan/assign", data={"value": "5012345678900", "target_id": str(other)})
    assert go("/scan/result?value=5012345678900").headers["location"] == f"/i/{other}"
    # analyze: the AI names the thing and reads its text, the inventory says whether it is there
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="thing", compartments=0, contents="", name="Wood glue", description="A bottle of glue", quantity="2", visible_text="Zzglue",
        search_terms=["glue"], tags=["workshop"], values=["Size: 250 ml"]))
    monkeypatch.setattr(ai, "match", lambda found, candidates, language: ai.Match(verdict="same", item_id=thing, reason="Same glue."))
    page = client.post("/scan/analyze", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))]).text
    assert "Wood glue" in page and f"/i/{thing}" in page and "already stored" in page and "Same glue." in page
    assert 'name="name" value="Wood glue"' in page and 'name="tags" value="workshop"' in page and 'name="values" value="Size: 250 ml"' in page
    form = client.get("/new", params={"nocode": 1, "name": "Wood glue", "tags": "workshop", "values": "Size: 250 ml", "quantity": "2"}).text
    assert 'value="Wood glue"' in form and "Size: 250 ml" in form and "workshop" in form
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="thing", compartments=0, contents="", name="Qqunknownthing", description="", quantity="", visible_text="",
        search_terms=["qqnothing"], tags=[], values=[]))
    page = client.post("/scan/analyze", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))]).text
    assert "not in the inventory yet" in page and "Qqunknownthing" in page
    scan = client.get("/scan").text
    assert "/scan/analyze" in scan


def test_forms_save_themselves(client):
    """Changes are saved without a Save button: the forms carry data-autosave, Save is only for browsers without scripts."""
    from app import db
    con = db.connect()
    place = db.create(con, "place", "Zzshelf", None, "", "")
    thing = db.create(con, "thing", "Zzauto", place, "", "2")
    draft = db.create(con, "thing", "Zzdraft", None, "", ""); con.execute("UPDATE item SET draft=1 WHERE id=?", (draft,)); con.commit(); con.close()
    page = client.get(f"/i/{thing}").text
    assert 'class="stack stock-add" data-autosave' in page and "data-choice" in page and 'stock/move" class="stack stock-move" hidden data-autosave' in page
    edit = client.get(f"/i/{thing}/edit").text
    assert 'data-autosave="quiet"' in edit and "data-done" in edit and "Save, keep as draft" not in edit
    assert 'name="finish"' in client.get(f"/i/{draft}/edit").text
    drafts = client.get("/drafts").text
    assert 'data-autosave="quiet"' in drafts and "data-reload" in drafts and "Finish all" in drafts
    # the quiet save is an ordinary post: it saves and leaves the draft a draft
    client.post(f"/i/{thing}/edit", data={"name": "Zzauto2", "kind": "thing", "quantity": "3", "has_place": "1", "parent_id": str(place),
                                          "parent_text": "Zzshelf", "description": "d", "has_warning": "1", "warning": ""}, headers={"X-Fetch": "1"})
    con = db.connect(); it = db.item(con, thing); con.close()
    assert (it["name"], it["quantity"], it["parent_id"]) == ("Zzauto2", "3", place)


def test_scan_same_thing_asks_to_put_it_where_it_lies(client, monkeypatch):
    from app import ai, db
    con = db.connect()
    box = db.create(con, "container", "Zzgluebox", None, "", ""); code = db.ensure_code(con, box)
    thing = db.create(con, "thing", "Zzsamething", box, "", "3"); con.commit(); con.close()
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="thing", compartments=0, contents="", name="Zzsamething", description="", quantity="", visible_text="",
        search_terms=["Zzsamething"], tags=[], values=[]))
    monkeypatch.setattr(ai, "match", lambda found, candidates, language: ai.Match(verdict="same", item_id=thing, reason="Same."))
    page = client.post("/scan/analyze", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))]).text
    # where it lies, with the box's code, and a question whether the recognised one goes there too
    assert "same-thing" in page and "Zzgluebox" in page and code in page and "/scan/same" in page
    assert "“Zzsamething” already lies in" in page and "&lt;strong&gt;" not in page
    assert "No, create it as a new item" in page                       # a new item stays possible
    r = client.post("/scan/same", data={"item_id": str(thing), "place": str(box)}, follow_redirects=False)
    assert r.headers["location"].startswith(f"/i/{thing}")
    con = db.connect(); assert db.item(con, thing)["quantity"] == "4"; con.close()
    # a verdict that is only "similar" asks nothing
    monkeypatch.setattr(ai, "match", lambda found, candidates, language: ai.Match(verdict="similar", item_id=thing, reason=""))
    assert "/scan/same" not in client.post("/scan/analyze", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))]).text


def test_series_mode_drafts_table_and_place_by_exact_name(client):
    from app import db
    con = db.connect()
    box_a = db.create(con, "container", "Qbox A"); box_b = db.create(con, "container", "Qbox B"); con.commit(); con.close()
    assert "Series mode" in client.get(f"/i/{box_a}").text
    r = client.post("/series/start", data={"item_id": box_a})
    assert r.headers["location"] == "/assistant" and "series=" in r.headers["set-cookie"]
    client.cookies.set("series", str(box_a))
    assert "every photo becomes a draft in" in client.get("/assistant").text
    r = client.post("/assistant", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))])
    assert r.status_code == 303 and r.headers["location"].startswith("/assistant?msg=")      # straight on to the next photo
    con = db.connect()
    draft = con.execute("SELECT * FROM item WHERE draft=1 AND parent_id=?", (box_a,)).fetchone(); con.close()
    assert draft is not None
    client.post("/series/stop"); client.cookies.delete("series")
    page = client.get("/drafts").text
    assert f'name="name_{draft["id"]}"' in page and "Finish all" in page and "data-autosave" in page and "Qbox B" in page
    # "Qbox B" is found although "Qbox A" shares a word with it
    r = client.post("/drafts", data={"ids": str(draft["id"]), f"name_{draft['id']}": "Qthing one", f"kind_{draft['id']}": "thing",
                                     f"qty_{draft['id']}": "7", f"place_{draft['id']}": "Qbox B", f"done_{draft['id']}": "1"})
    assert r.status_code == 303
    con = db.connect(); it = db.item(con, draft["id"]); con.close()
    assert (it["name"], it["quantity"], it["parent_id"], it["draft"]) == ("Qthing one", "7", box_b, 0)


def test_quick_adjust_minimum_history_trash_and_export(client):
    from app import db
    con = db.connect()
    box = db.create(con, "container", "Wbox"); thing = db.create(con, "thing", "Wscrew", box, "", "5")
    db.set_props(con, thing, [("Thread", "M3")]); db.add_tags(con, thing, ["wtag"]); code = db.ensure_code(con, thing); con.commit(); con.close()
    assert 'data-quick' in client.get(f"/i/{box}").text
    r = client.post(f"/i/{thing}/adjust", data={"direction": "-", "place": str(box)}, headers={"X-Fetch": "1"})
    assert r.json() == {"quantity": "4"}
    client.post(f"/i/{thing}/min", data={"value": "10"})
    assert "Wscrew" in client.get("/shopping?c=0").text and "6 missing" in client.get("/shopping?c=0").text and "Running low" in client.get("/").text
    client.post(f"/i/{thing}/min", data={"value": "2"})
    assert "Wscrew" not in client.get("/shopping?c=0").text
    history = client.get("/history").text
    assert "Wscrew" in history and "5 → 4" in history and "anna" in history
    assert "5 → 4" in client.get(f"/i/{thing}").text
    csv_text = client.get("/export.csv").text
    assert "Wscrew" in csv_text and "Thread: M3" in csv_text and code in csv_text
    exported = [i for i in client.get("/export.json").json()["items"] if i["name"] == "Wscrew"][0]
    assert exported["values"] == {"Thread": "M3"} and exported["tags"] == ["wtag"] and exported["path"] == "Wbox"
    # deleting the box moves it and the thing to the trash; restoring brings everything back
    r = client.post(f"/i/{box}/delete")
    assert "trash" in r.headers["location"]
    assert client.get(f"/i/{box}").status_code == 303 and "Wbox" in client.get("/trash").text
    con = db.connect(); tid = con.execute("SELECT id FROM trash WHERE name='Wbox'").fetchone()["id"]; con.close()
    new_box = int(client.post(f"/trash/{tid}/restore").headers["location"].split("?")[0].rsplit("/", 1)[1])
    con = db.connect()
    back = con.execute("SELECT * FROM item WHERE name='Wscrew'").fetchone()
    assert back["parent_id"] == new_box and back["quantity"] == "4" and back["min_quantity"] == "2"
    assert db.tags_of(con, back["id"]) == ["wtag"] and db.props_of(con, back["id"])[0]["value"] == "M3" and db.codes_of(con, back["id"]) == [code]
    con.close()
    assert "Wbox" not in client.get("/trash").text


def test_ask_answers_from_the_inventory(client, monkeypatch):
    from app import ai, db
    con = db.connect(); thing = db.create(con, "thing", "Ypot 10k", None, "", "3"); con.commit(); con.close()
    seen = {}
    def fake(question, listing, language):
        seen["listing"] = listing
        return ai.Answer(answer="Yes, three of them.", item_ids=[thing, 999999])
    monkeypatch.setattr(ai, "enabled", lambda: True); monkeypatch.setattr(ai, "answer", fake)
    page = client.get("/ask", params={"q": "Do I have 10k pots?"}).text
    assert "Yes, three of them." in page and f"/i/{thing}" in page and "Ypot 10k" in seen["listing"]
    assert 'formaction="/ask"' in client.get("/").text


def test_object_from_template_links_and_ai_uses_templates(client, monkeypatch):
    from app import ai, db
    con = db.connect()
    con.execute("INSERT INTO vtemplate(name,fields,pattern) VALUES('Vvpot','Resistance: 10k | 100k\nCurve: A | B','Vvpot {Resistance} {Curve}')")
    tid = con.execute("SELECT id FROM vtemplate WHERE name='Vvpot'").fetchone()["id"]
    box = db.create(con, "container", "Vvbox"); c1 = db.create(con, "compartment", "Fach 1", box); c2 = db.create(con, "compartment", "Fach 2", box); con.commit(); con.close()
    page = client.get(f"/i/{box}").text
    assert f'data-tpl-add="{c1}"' in page and 'id="tpl-add"' in page
    # an object described by a template: named by the pattern, linked to the template
    client.post(f"/i/{c1}/addobject", data={"tplid": str(tid), "tplvalues": "Resistance: 10k\nCurve: B", "qty": "4", "back": str(box)})
    con = db.connect(); pot = con.execute("SELECT * FROM item WHERE name='Vvpot 10k B'").fetchone()
    assert pot["vtemplate_id"] == tid and pot["parent_id"] == c1 and pot["quantity"] == "4"
    # the same object again elsewhere is not made twice: it also lies there
    client.post(f"/i/{c2}/addobject", data={"tplid": str(tid), "tplvalues": "Resistance: 10k\nCurve: B", "qty": "2"})
    assert con.execute("SELECT COUNT(*) FROM item WHERE name='Vvpot 10k B'").fetchone()[0] == 1
    assert con.execute("SELECT quantity FROM stock WHERE item_id=? AND parent_id=?", (pot["id"], c2)).fetchone()["quantity"] == "2"
    # the template is maintained in one place: a new pattern renames the thing
    client.post("/templates", data={"tid": str(tid), "name": "Vvpot", "fields": "Resistance\nCurve", "pattern": "Vvpoti {Curve}{Resistance}"})
    assert db.item(db.connect(), pot["id"])["name"] == "Vvpoti B10k"
    # free link, seen from both sides
    knob = db.create(con, "thing", "Vvknob"); con.commit(); con.close()
    client.post(f"/i/{pot['id']}/link", data={"target_text": "Vvknob"})
    assert "Vvknob" in client.get(f"/i/{pot['id']}").text and "Vvpoti B10k" in client.get(f"/i/{knob}").text
    client.post(f"/i/{knob}/unlink", data={"other": str(pot["id"])})
    assert db.links_of(db.connect(), pot["id"]) == []
    # the AI names the template for the things it finds in a box
    monkeypatch.setattr(ai, "enabled", lambda: True)
    seen = {}
    def fake(images, language, text="", **kw):
        seen["templates"] = [t["name"] for t in kw.get("templates") or []]
        return ai.Recognition(kind="container", compartments=0, contents="Fach 9: 3x Vvfound pot", name="Pots", description="", quantity="",
                              visible_text="", search_terms=[], tags=[], values=[],
                              parts=[ai.Part(name="Vvfound pot", template="vvpot", values=["Resistance: 100k", "Curve: A"])])
    monkeypatch.setattr(ai, "recognize", fake)
    client.post(f"/i/{box}/recognize", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))])
    assert 'value="new:1">' in client.get(f"/i/{box}").text      # things are stored here: compared, the new one is offered
    client.post(f"/i/{box}/proposal", data={"action": "apply", "pick": "new:1"})
    found = db.connect().execute("SELECT * FROM item WHERE name='Vvpoti A100k'").fetchone()
    assert "Vvpot" in seen["templates"] and found is not None and found["vtemplate_id"] == tid and found["quantity"] == "3"


def test_log_file_and_backups(client):
    import zipfile
    client.post("/places/add", data={"names": "Logged place"})
    log = (db.DATA_DIR / "kramkiste.log").read_text()
    assert "POST /places/add -> 303" in log and "started, version" in log
    made = db.backup_database(force=True)
    assert made.is_file() and made.parent.name == "backups"
    r = client.get("/backup.zip")
    assert r.status_code == 200 and "kramkiste.db" in zipfile.ZipFile(io.BytesIO(r.content)).namelist()


def test_inventory_by_container(client):
    con = db.connect()
    shelf = db.create(con, "place", "Kshelf"); box = db.create(con, "container", "Kbox", shelf); comp = db.create(con, "compartment", "Fach 1", box)
    db.create(con, "thing", "Kscrew", comp, "", "5"); db.create(con, "container", "Kempty"); code = db.ensure_code(con, box); con.commit(); con.close()
    page = client.get("/inventory?by=container").text
    assert "Kbox" in page and "Kshelf" in page and "Kscrew" in page and code in page and "Kempty" in page and "empty" in page
    assert 'class="on" href="/inventory?by=container"' in page
    for url in ("/inventory", "/inventory?by=place"):
        assert 'href="/inventory?by=container"' in client.get(url).text


def test_header_tabs_are_icons_and_mark_the_current_page(client):
    page = client.get("/templates").text           # templates live under Settings
    assert 'href="/settings" data-tip="Settings" aria-label="Settings" class=" on" aria-current="page"' in page
    assert 'href="/inventory" data-tip="Inventory" aria-label="Inventory" class="">' in page
    assert "data-burger" not in page and 'href="/places"' not in page and 'href="/assistant"' not in page and 'href="/categories"' not in page
    assert 'href="/new" data-tip="New" aria-label="New" class=" on"' in client.get("/assistant").text
    assert page.count('aria-current="page"') == 1 and "<h1>Inventory</h1>" in client.get("/inventory").text


def test_instance_takes_over_ids_of_old_systems(client):
    con = db.connect(); own = db.instance_id(con); con.commit(); con.close()
    client.post("/settings/system", data={"instance_id": own, "code_length": "4", "aliases": "fuf655, abc123 ; " + own})
    info = client.get("/instance.json").json()
    assert info["id"] == own and info["aliases"] == ["FUF655", "ABC123"]            # normalised, the own ID is no alias
    assert f'data-instance="{own},FUF655,ABC123"' in client.get("/scan").text and "FUF655, ABC123" in client.get("/settings").text
    client.post("/settings/system", data={"instance_id": "NEW222", "code_length": "4", "aliases": "FUF655, ABC123"})
    info = client.get("/instance.json").json()
    assert info["id"] == "NEW222" and own in info["aliases"]                         # the replaced ID keeps working
    client.post("/settings/system", data={"instance_id": own, "code_length": "4", "aliases": ""})


def test_template_values_have_name_suggestions_and_unit(client):
    client.post("/templates", data={"name": "Ucap", "kind": "thing", "fields": "Capacity [µF]: 10 | 100\nVoltage [V]\nType: Elko | Folie",
                                    "pattern": "Ucap {Capacity} {Voltage}"})
    tpl = db.template_by_name(db.connect(), "Ucap")
    assert tpl["fields"][0] == {"name": "Capacity", "unit": "µF", "options": ["10", "100"], "shown": ["10 µF", "100 µF"], "free": False}
    assert tpl["fields"][1] == {"name": "Voltage", "unit": "V", "options": [], "shown": [], "free": True} and tpl["fields"][2]["unit"] == ""
    page = client.get(f"/templates/{tpl['id']}").text
    assert 'data-valrows="fields"' in page and "Capacity [µF]: 10 | 100" in page
    assert 'data-valrows="values"' in client.get("/new?kind=thing").text
    con = db.connect(); thing = db.create(con, "thing", "Uthing"); con.commit(); con.close()
    assert 'name="unit"' in client.get(f"/i/{thing}").text
    client.post(f"/i/{thing}/props", data={"name": "Capacity", "value": "47", "unit": "µF"})
    assert db.props_of(db.connect(), thing)[0]["value"] == "47 µF"


def test_own_value_becomes_a_suggestion(client):
    client.post("/templates", data={"name": "Ores", "kind": "thing", "fields": "Value [Ω]: 100 | 1k | …", "pattern": "Ores {Value}"})
    tid = db.template_by_name(db.connect(), "Ores")["id"]
    assert 'data-own="own value"' in client.get("/new?kind=thing").text
    client.post("/new", data={"kind": "thing", "tplid": str(tid), "tplname": "Ores", "tplvalues": "Value: 4k7 Ω"})     # an odd value typed by hand
    con = db.connect()
    assert con.execute("SELECT 1 FROM item WHERE name='Ores 4.7 kΩ'").fetchone()                     # written one way
    assert db.template_by_name(con, "Ores")["fields"][0]["options"] == ["100", "1k", "4.7k"]
    client.post("/new", data={"kind": "thing", "tplid": str(tid), "tplname": "Ores", "tplvalues": "Value: 1k Ω"})      # a known one is not added twice
    assert db.template_by_name(db.connect(), "Ores")["fields"][0]["options"] == ["100", "1k", "4.7k"]
    client.post("/new", data={"kind": "thing", "tplid": str(tid), "tplname": "Ores", "tplvalues": "Value: 1000 Ohm"})  # the same number
    assert db.template_by_name(db.connect(), "Ores")["fields"][0]["options"] == ["100", "1k", "4.7k"]


def test_listed_values_are_fixed_unless_own_values_are_allowed(client):
    client.post("/templates", data={"name": "Fpot", "kind": "thing", "pattern": "Fpot {Resistance} {Curve}",
                                    "fields": "Curve: A (log) | B (lin)\nResistance [Ω]: 10k | …\nNote\nDiameter [mm]: 9 | 16"})
    tpl = db.template_by_name(db.connect(), "Fpot")
    assert [f["free"] for f in tpl["fields"]] == [False, True, True, False]       # listed values are fixed, "…" opens a field
    assert tpl["fields"][1]["options"] == ["10k"] and "data-l-free=" in client.get(f"/templates/{tpl['id']}").text
    client.post("/new", data={"kind": "thing", "tplid": str(tpl["id"]), "tplname": "Fpot", "tplvalues": "Curve: W\nResistance: 4k7 Ω"})
    fields = db.template_by_name(db.connect(), "Fpot")["fields"]
    assert fields[0]["options"] == ["A (log)", "B (lin)"] and fields[1]["options"] == ["10k", "4.7k"] and fields[1]["free"] is True
    assert "Resistance [Ω]: 10k | 4.7k | …" in db.template_by_name(db.connect(), "Fpot")["text"]


def test_empty_value_stands_for_the_unit_alone(client):
    client.post("/templates", data={"name": "Eunit", "kind": "thing", "fields": "Scale [Ω]: (null) | k | M\nValue", "pattern": "Eunit {Value} {Scale}"})
    tpl = db.template_by_name(db.connect(), "Eunit")
    assert tpl["fields"][0] == {"name": "Scale", "unit": "Ω", "options": ["∅", "k", "M"], "shown": ["Ω", "kΩ", "MΩ"], "free": False}
    assert "Scale [Ω]: (null) | k | M" in client.get(f"/templates/{tpl['id']}").text
    client.post("/new", data={"kind": "thing", "tplid": str(tpl["id"]), "tplname": "Eunit", "tplvalues": "Value: 470\nScale: Ω"})
    assert db.connect().execute("SELECT 1 FROM item WHERE name='Eunit 470 Ω'").fetchone()


def test_rename_in_place_answers_without_a_page(client):
    con = db.connect(); box = db.create(con, "container", "Rbox"); comp = db.create(con, "compartment", "Fach 1", box); con.commit(); con.close()
    r = client.post(f"/i/{comp}/rename", data={"name": "Oben links"}, headers={"X-Fetch": "1"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert db.connect().execute("SELECT name FROM item WHERE id=?", (comp,)).fetchone()[0] == "Oben links"


def test_labelled_compartments_take_the_label_as_name():
    from app import outline
    nodes = outline.numbered_compartments(outline.parse("Fach 2 = M3 Schrauben\nFach 4: 5x Mutter M3\nFach 1 = Dioden: 3x 1N4148"), 4, "Fach")
    assert [n["name"] for n in nodes] == ["Dioden", "M3 Schrauben", "Fach 3", "Fach 4"]
    assert all(n["kind"] == "compartment" for n in nodes) and nodes[1]["children"] == []       # the label is the name, no thing is made
    assert nodes[0]["children"][0]["name"] == "1N4148" and nodes[3]["children"][0]["quantity"] == "5"
    assert outline.parse_rows("Fach 2 = LEDs rot")[0]["name"] == "LEDs rot"


def test_container_shows_its_compartments_as_a_grid(client):
    r = client.post("/new", data={"kind": "container", "name": "Gridbox", "compartments": "8", "grid": "4 x 2", "rows_mode": "1", "contents": ""}, follow_redirects=False)
    con = db.connect(); box = con.execute("SELECT id, grid FROM item WHERE name='Gridbox'").fetchone(); con.close()
    assert box["grid"] == "4x2"
    page = client.get(f"/i/{box['id']}").text
    assert "--cols: 4;" in page and page.count('class="cell empty"') == 8 and page.count("data-cell-rename=") == 8
    client.post(f"/i/{box['id']}/grid", data={"grid": "2x4"})
    assert "--cols: 2;" in client.get(f"/i/{box['id']}").text
    client.post(f"/i/{box['id']}/grid", data={"grid": ""})
    assert "compgrid" not in client.get(f"/i/{box['id']}").text
    con = db.connect(); con.execute("UPDATE item SET description='Sortierkasten 2x4 Fächer, 120 x 80 mm' WHERE id=?", (box["id"],)); con.commit(); con.close()
    assert "--cols: 2;" in client.get(f"/i/{box['id']}").text        # found in the description
    assert db.norm_grid("8×4") == "8x4" and db.norm_grid("abc") == "" and db.norm_grid("99x99") == ""


def test_ai_takes_labels_as_compartment_names_and_only_proposes_things(client, monkeypatch):
    from app import ai
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="container", compartments=4, columns=2, rows=2, contents="Compartment 1 = Diodes\nCompartment 3: 5x Lbl nut M3", name="Lblbox",
        description="", quantity="", visible_text="", search_terms=[], tags=[], values=[]))
    con = db.connect(); box = db.create(con, "container", "Container"); con.commit(); con.close()
    client.post(f"/i/{box}/recognize", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))])
    con = db.connect()
    assert [r["name"] for r in con.execute("SELECT name FROM item WHERE parent_id=? ORDER BY pos, id", (box,))] == ["Diodes", "Compartment 2", "Compartment 3", "Compartment 4"]
    assert con.execute("SELECT grid FROM item WHERE id=?", (box,)).fetchone()[0] == "2x2"
    assert con.execute("SELECT COUNT(*) FROM item WHERE name='Lbl nut M3'").fetchone()[0] == 0
    con.close()
    client.post(f"/i/{box}/proposal", data={"action": "apply"})
    con = db.connect(); nut = con.execute("SELECT * FROM item WHERE name='Lbl nut M3'").fetchone()
    assert nut["quantity"] == "5" and con.execute("SELECT name FROM item WHERE id=?", (nut["parent_id"],)).fetchone()[0] == "Compartment 3"
    assert con.execute("SELECT COUNT(*) FROM item WHERE parent_id=? AND kind='compartment'", (box,)).fetchone()[0] == 4      # no doubled compartments


def test_grid_cell_shows_pieces_and_kinds(client):
    con = db.connect(); box = db.create(con, "container", "Pcbox 2x1")
    a = db.create(con, "compartment", "Fach 1", box); db.create(con, "compartment", "Fach 2", box)
    db.create(con, "thing", "Pc pot 10k", a, "", "12"); db.create(con, "thing", "Pc pot 100k", a, "", "3 Stk"); db.create(con, "thing", "Pc knob", a)
    con.commit(); con.close()
    assert ">16/3</small>" in client.get(f"/i/{box}").text        # 12 + 3 + one without a number, three different things


def test_compartment_page_shows_contents_first(client):
    con = db.connect(); box = db.create(con, "container", "Cfbox"); comp = db.create(con, "compartment", "Cffach", box, "cf description text")
    db.create(con, "thing", "Cf thing", comp); con.commit(); con.close()
    page = client.get(f"/i/{comp}").text
    assert page.index("<h2>Contents ") < page.index("More about this compartment") < page.index("cf description text") < page.index("Code and label")
    page = client.get(f"/i/{box}").text
    assert page.index("<h2>Contents ") < page.index("More about this container") < page.index("tagbar")
    con = db.connect(); place = db.create(con, "place", "Cfplace"); db.create(con, "thing", "Cf other", place); con.commit(); con.close()
    page = client.get(f"/i/{place}").text
    assert "More about this" not in page and page.index("tagbar") < page.index("<h2>Contents ")


def test_web_addresses_are_values_shown_as_links(client):
    con = db.connect(); thing = db.create(con, "thing", "Urlthing"); con.commit(); con.close()
    url = "https://www.example.com/docs/parts/ne555.pdf?rev=3"
    client.post(f"/i/{thing}/props", data={"name": "Datasheet", "value": url, "unit": "V"})
    client.post(f"/i/{thing}/props", data={"value": "https://shop.example.org/item/42"})
    client.post(f"/i/{thing}/props", data={"name": "https://example.net/recipe"})           # pasted into the name field
    props = {p["name"]: p["value"] for p in db.props_of(db.connect(), thing)}
    assert props == {"Datasheet": url, "Web link": "https://shop.example.org/item/42", "Web link 2": "https://example.net/recipe"}
    page = client.get(f"/i/{thing}").text
    assert f'href="{url}" target="_blank" rel="noopener noreferrer"' in page and "example.com/…/ne555.pdf ↗" in page
    assert db.parse_props("https://example.com/a\nManual: https://example.com/" + "x" * 400)[1][1].endswith("x" * 400)


def test_variable_grid_merge_split_swap(client):
    client.post("/new", data={"kind": "container", "name": "Vgbox", "compartments": "6", "grid": "3x2", "rows_mode": "1", "contents": ""})
    con = db.connect(); box = con.execute("SELECT id FROM item WHERE name='Vgbox'").fetchone()[0]
    ids = [r[0] for r in con.execute("SELECT id FROM item WHERE parent_id=? ORDER BY pos, id", (box,))]
    db.update(con, ids[1], "compartment", "Vg screws", "", ""); thing = db.create(con, "thing", "Vg nut", ids[1], "", "7"); con.commit(); con.close()
    lay = lambda: {r["id"]: r["cell"] for r in db.connect().execute("SELECT id, cell FROM item WHERE parent_id=? AND kind='compartment'", (box,))}
    # 1 and 2 lie next to each other: one compartment two wide; it takes the telling name and the contents
    client.post(f"/i/{box}/layout", data={"action": "merge", "a": str(ids[0]), "b": str(ids[1])})
    con = db.connect()
    assert lay()[ids[0]] == "1,1,2,1" and ids[1] not in lay() and db.item(con, ids[0])["name"] == "Vg screws" and db.item(con, thing)["parent_id"] == ids[0]
    assert "grid-column: 1 / span 2; grid-row: 1 / span 1;" in client.get(f"/i/{box}").text
    # the wide one and compartment 6 (bottom right) do not form a rectangle
    r = client.post(f"/i/{box}/layout", data={"action": "merge", "a": str(ids[0]), "b": str(ids[5])}, follow_redirects=False)
    assert "rectangle" in r.headers["location"].replace("+", " ").replace("%20", " ") and len(lay()) == 5
    # same size: 3 and 4 change places; different size is refused
    client.post(f"/i/{box}/layout", data={"action": "swap", "a": str(ids[2]), "b": str(ids[3])})
    assert lay()[ids[2]] == "1,2,1,1" and lay()[ids[3]] == "3,1,1,1"
    client.post(f"/i/{box}/layout", data={"action": "swap", "a": str(ids[0]), "b": str(ids[3])})
    assert lay()[ids[0]] == "1,1,2,1"
    # the wide one and the two below it form a 2x2 only together: merge 4+5 first (1x2 wide), then both
    client.post(f"/i/{box}/layout", data={"action": "merge", "a": str(ids[2]), "b": str(ids[4])})
    client.post(f"/i/{box}/layout", data={"action": "merge", "a": str(ids[0]), "b": str(ids[2])})
    assert lay()[ids[0]] == "1,1,2,2" and len(lay()) == 3
    # split: four single compartments again, the contents stay in the first
    client.post(f"/i/{box}/layout", data={"action": "split", "a": str(ids[0])})
    cells = lay()
    assert sorted(cells.values()) == ["1,1,1,1", "1,2,1,1", "2,1,1,1", "2,2,1,1", "3,1,1,1", "3,2,1,1"] and db.item(db.connect(), thing)["parent_id"] == ids[0]
    # rotate keeps the layout, a new size starts over
    client.post(f"/i/{box}/layout", data={"action": "merge", "a": str(ids[3]), "b": str(ids[5])})
    client.post(f"/i/{box}/grid", data={"rotate": "1"})
    assert lay()[ids[3]] == "1,3,2,1" and db.item(db.connect(), box)["grid"] == "2x3"
    client.post(f"/i/{box}/grid", data={"grid": "5x1"})
    assert set(lay().values()) == {""} and "--cols: 5;" in client.get(f"/i/{box}").text


def test_code_is_shown_next_to_the_name(client):
    con = db.connect(); box = db.create(con, "container", "Tcbox"); db.assign_code(con, "TC42", box); con.commit(); con.close()
    assert 'Tcbox <span class="code title-code">TC42</span>' in client.get(f"/i/{box}").text


def test_copy_of_a_templated_thing_with_one_other_value(client):
    client.post("/templates", data={"name": "Cpot", "kind": "thing", "fields": "Resistance: 10k | 100k\nChannels: Mono | Stereo", "pattern": "Cpot {Resistance}"})
    tid = db.template_by_name(db.connect(), "Cpot")["id"]
    con = db.connect(); box = db.create(con, "container", "Cpbox"); comp = db.create(con, "compartment", "Fach 1", box); con.commit(); con.close()
    add = lambda values: client.post(f"/i/{comp}/addobject", data={"tplid": str(tid), "tplvalues": values, "back": str(box)})
    add("Resistance: 10k\nChannels: Mono")
    page = client.get(f"/i/{box}").text
    assert "data-tpl-copy=" in page and "&#34;Channels&#34;: &#34;Mono&#34;" in page          # the copy button carries template and values
    add("Resistance: 10k\nChannels: Stereo")                                                 # the name pattern leaves the channels out
    add("Resistance: 10k\nChannels: Mono")                                                   # exactly the first one again: no third thing
    names = [r["name"] for r in db.connect().execute("SELECT name FROM item WHERE parent_id=? ORDER BY id", (comp,))]
    assert names == ["Cpot 10k", "Cpot 10k Stereo"]


def test_things_get_the_tags_of_their_template(client):
    client.post("/templates", data={"name": "Tgpot", "kind": "thing", "fields": "Resistance: 10k | 100k", "pattern": "Tgpot {Resistance}", "tags": "poti"})
    tid = db.template_by_name(db.connect(), "Tgpot")["id"]
    con = db.connect(); box = db.create(con, "container", "Tgbox"); loose = db.create(con, "thing", "Tg loose"); con.commit(); con.close()
    client.post(f"/i/{box}/addobject", data={"tplid": str(tid), "tplvalues": "Resistance: 10k"})
    client.post(f"/i/{loose}/props", data={"tplid": str(tid), "tplvalues": "Resistance: 100k"})           # an existing thing joins the template
    con = db.connect(); made = con.execute("SELECT id FROM item WHERE name='Tgpot 10k'").fetchone()[0]
    assert db.tags_of(con, made) == ["poti"] and db.tags_of(con, loose) == ["poti"]
    db.add_tags(con, made, ["own"]); con.commit(); con.close()
    # a tag added to the template later reaches every thing of the template; their own tags stay
    client.post("/templates", data={"tid": str(tid), "name": "Tgpot", "kind": "thing", "fields": "Resistance: 10k | 100k", "pattern": "Tgpot {Resistance}", "tags": "poti, audio"})
    con = db.connect()
    assert sorted(db.tags_of(con, made)) == ["audio", "own", "poti"] and sorted(db.tags_of(con, loose)) == ["audio", "poti"]


def test_search_needs_a_word_in_the_item_itself(client):
    con = db.connect()
    box = db.create(con, "container", "Sqbox", None, "labels read B10K A10K B20K A20K")
    c10 = db.create(con, "compartment", "B10K", box); c20 = db.create(con, "compartment", "B20K", box)
    p10 = db.create(con, "thing", "Sqpot 10k lin", c10); p20 = db.create(con, "thing", "Sqpot 20k lin", c20); con.commit()
    found = {h["id"] for h in db.search(con, "20k", None, True)}
    assert found == {box, c20, p20}                                      # not everything in a box that mentions 20k
    assert {h["id"] for h in db.search(con, "sqbox sqpot", None, True)} == {p10, p20}       # the place narrows, the thing matches


def test_thing_shows_container_and_where_the_container_stands(client):
    con = db.connect(); room = db.create(con, "place", "Lwroom"); shelf = db.create(con, "place", "Lwshelf", room)
    box = db.create(con, "container", "Lwbox", shelf); comp = db.create(con, "compartment", "B5K", box); t = db.create(con, "thing", "Lwpot", comp)
    loose = db.create(con, "container", "Lwloose"); t2 = db.create(con, "thing", "Lwpot2", loose); con.commit(); con.close()
    page = client.get(f"/i/{t}").text
    assert "<strong>Lwbox › B5K</strong>" in page and "stands in Lwroom › Lwshelf" in page
    assert "The container has no place yet" in client.get(f"/i/{t2}").text
    assert page.index("<h2>Place</h2>") < page.index("props-box") < page.index("<summary>Minimum stock")


def test_photo_can_be_turned(client):
    import io
    from PIL import Image
    buf = io.BytesIO(); img = Image.new("RGB", (40, 20), (200, 30, 30)); img.putpixel((0, 0), (0, 0, 255)); img.save(buf, "PNG")
    con = db.connect(); thing = db.create(con, "thing", "Rotthing"); con.commit(); con.close()
    client.post(f"/i/{thing}/photo", files=[("photo", ("a.png", buf.getvalue(), "image/png"))])
    row = db.connect().execute("SELECT id, file FROM photo WHERE item_id=?", (thing,)).fetchone()
    assert "Turn right" in client.get(f"/i/{thing}").text
    client.post(f"/photo/{row['id']}/rotate", data={"direction": "right"})
    new = db.connect().execute("SELECT file FROM photo WHERE id=?", (row["id"],)).fetchone()["file"]
    assert new != row["file"] and not (db.PHOTO_DIR / row["file"]).exists()
    with Image.open(db.PHOTO_DIR / new) as turned:
        assert turned.size == (20, 40) and turned.getpixel((19, 0)) == (0, 0, 255)      # top left went to top right
    client.post(f"/photo/{row['id']}/rotate", data={"direction": "left"})
    back = db.connect().execute("SELECT file FROM photo WHERE id=?", (row["id"],)).fetchone()["file"]
    with Image.open(db.PHOTO_DIR / back) as again:
        assert again.size == (40, 20) and again.getpixel((0, 0)) == (0, 0, 255)


def test_scanned_free_label_becomes_a_new_container_as_place(client):
    r = client.post("/new", data={"kind": "thing", "name": "Plthing 1", "parent_code": "PL77", "parent_text": "PL77"}, follow_redirects=False)
    con = db.connect(); box = con.execute("SELECT item_id FROM code WHERE code='PL77'").fetchone()["item_id"]
    assert db.item(con, box)["kind"] == "container" and "PL77" in db.item(con, box)["name"]
    assert con.execute("SELECT parent_id FROM item WHERE name='Plthing 1'").fetchone()[0] == box
    assert f"lastplace={box}" in r.headers.get("set-cookie", "")                     # the next thing goes there too
    con.close()
    client.post("/new", data={"kind": "thing", "name": "Plthing 2", "parent_code": "pl77"})            # the label is in use now: same box
    con = db.connect()
    assert con.execute("SELECT parent_id FROM item WHERE name='Plthing 2'").fetchone()[0] == box
    assert con.execute("SELECT COUNT(*) FROM item WHERE kind='container' AND name LIKE '%PL77%'").fetchone()[0] == 1
    # typed by hand: an unknown code is a mistake, not a new container
    assert client.post("/new", data={"kind": "thing", "name": "Plthing 3", "parent_text": "ZZ99"}).status_code == 422
    assert "Scan the label of the place" in client.get("/new?kind=thing").text


def test_free_label_in_the_place_chooser_makes_a_container(client):
    con = db.connect(); shelf = db.create(con, "place", "Nbshelf"); thing = db.create(con, "thing", "Nbthing"); con.commit(); con.close()
    page = client.get(f"/i/{thing}").text                 # "Scan the box" at "Add a place" of a thing
    assert "data-l-newbox-title" in page and "data-scan=" in page
    r = client.post("/api/newbox", data={"code": "nb55", "name": "Nbbox", "parent_id": str(shelf), "compartments": "3"}).json()
    con = db.connect()
    assert r["path"] == "Nbshelf › Nbbox" and r["compartments"] == 3 and db.codes_of(con, r["id"]) == ["NB55"]
    assert db.item(con, r["id"])["kind"] == "container" and db.item(con, r["id"])["parent_id"] == shelf
    assert con.execute("SELECT COUNT(*) FROM item WHERE parent_id=? AND kind='compartment'", (r["id"],)).fetchone()[0] == 3
    # it shows up in the chooser with its code
    assert any(i["id"] == r["id"] and i["codes"] == ["NB55"] for i in client.get("/api/storage").json())
    # a code in use, a bad code and a thing as the place are refused
    assert client.post("/api/newbox", data={"code": "NB55"}).status_code == 409
    assert client.post("/api/newbox", data={"code": "x"}).status_code == 409
    assert client.post("/api/newbox", data={"code": "NB66", "parent_id": str(thing)}).status_code == 400
    plain = client.post("/api/newbox", data={"code": "NB77"}).json()
    assert db.item(db.connect(), plain["id"])["name"] == "Container NB77" and db.item(db.connect(), plain["id"])["parent_id"] is None


def test_important_note_shows_on_top_and_in_lists(client):
    con = db.connect(); box = db.create(con, "container", "Wbox"); place = db.create(con, "place", "Wroom"); con.commit(); con.close()
    assert "Important" not in client.get(f"/i/{box}").text.split("<main")[1].split('class="title"')[0]
    assert 'name="warning"' in client.get(f"/i/{box}/edit").text and 'name="warning"' not in client.get(f"/i/{place}/edit").text
    client.post(f"/i/{box}/edit", data={"kind": "container", "name": "Wbox", "has_warning": "1",
                                         "warning": "Label says M4 <b>but</b> these are M3 – Lithium-Akkus enthält"})
    page = client.get(f"/i/{box}").text
    assert 'class="banner warning"' in page and "Label says M4 &lt;b&gt;but&lt;/b&gt; these are M3 – Lithium-Akkus enthält" in page
    assert "warn-mark" in client.get("/search?q=Wbox").text
    assert client.get(f"/i/{box}").status_code == 200
    con = db.connect()
    assert con.execute("SELECT COUNT(*) FROM log WHERE item_id=? AND detail LIKE '⚠%'", (box,)).fetchone()[0] == 1
    # a form without the field (rename only) keeps the note; emptying it removes it
    client.post(f"/i/{box}/edit", data={"kind": "container", "name": "Wbox 2"})
    assert db.item(db.connect(), box)["warning"].startswith("Label says")
    client.post(f"/i/{box}/edit", data={"kind": "container", "name": "Wbox 2", "has_warning": "1", "warning": " "})
    assert db.item(db.connect(), box)["warning"] == "" and 'class="banner warning"' not in client.get(f"/i/{box}").text


def test_places_of_every_collection_and_the_question_where_the_thing_belongs(client):
    con = db.connect()
    general = db.default_collection(con)
    tools = con.execute("INSERT INTO collection(name) VALUES('Zztools')").lastrowid
    room = db.create(con, "place", "Xcroom")
    box = db.create(con, "container", "Xcbox", room, collection_id=tools)
    a = db.create(con, "thing", "Xcthing a", room, collection_id=general)
    b = db.create(con, "thing", "Xcthing b", room, collection_id=general)
    c = db.create(con, "thing", "Xcthing c", room, collection_id=general)
    con.commit(); con.close()
    client.post("/collections/switch", data={"cid": str(general), "back": "/"})
    # the chooser shows the box of the other collection, named with it
    entry = next(i for i in client.get("/api/storage").json() if i["id"] == box)
    assert entry["collection"] == "Zztools" and entry["collection_id"] == tools
    assert any(h["id"] == box and h["collection"] == "Zztools" for h in client.get("/api/search?storage=1&q=Xcbox").json())
    col = lambda i: db.item(db.connect(), i)["collection_id"]
    # kept: the thing lies in the box and stays in its collection; the box shows it with its collection
    client.post(f"/i/{a}/move", data={"target_id": str(box), "collection_choice": "keep"})
    assert db.item(db.connect(), a)["parent_id"] == box and col(a) == general
    client.post("/collections/switch", data={"cid": str(tools), "back": "/"})
    page = client.get(f"/i/{box}").text
    assert "Xcthing a" in page and 'class="pill other-col"' in page
    client.post("/collections/switch", data={"cid": str(general), "back": "/"})
    # moved along: an additional place in the box takes the thing into the box's collection
    client.post(f"/i/{b}/stock/add", data={"target_id": str(box), "quantity": "2", "collection_choice": "move"})
    assert col(b) == tools
    client.post(f"/i/{c}/stock/add", data={"target_id": str(box), "quantity": "2", "collection_choice": "keep"})
    assert col(c) == general
    # without an answer (old forms, the API) the thing follows the box as before
    client.post(f"/i/{c}/move", data={"target_id": str(box)})
    assert col(c) == tools
    # a new thing in the box, kept in the collection worked in
    client.post("/new", data={"kind": "thing", "name": "Xcthing d", "parent_id": str(box), "collection_choice": "keep"})
    assert db.connect().execute("SELECT collection_id FROM item WHERE name='Xcthing d'").fetchone()[0] == general


def test_instance_id_is_fixed_from_the_start():
    a = db.connect(); first = db.setting(a, "instance_id"); a.close()
    assert first and db.instance_id(db.connect()) == first


def test_main_photo_can_be_chosen(client):
    con = db.connect(); box = db.create(con, "container", "Mpbox"); con.commit(); con.close()
    for _ in range(2):
        client.post(f"/i/{box}/photo", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))])
    first, second = [dict(r) for r in db.connect().execute("SELECT id, file FROM photo WHERE item_id=? ORDER BY id", (box,))]
    image = lambda: db.children(db.connect(), None, "AND i.id=?", (box,))[0]["image"]
    assert image() == first["file"] and "Make main photo" in client.get(f"/i/{box}").text
    client.post(f"/photo/{second['id']}/main")
    page = client.get(f"/i/{box}").text
    assert image() == second["file"] and page.index(second["file"]) < page.index(first["file"])      # in lists and first on the page
    assert f'class="main-photo" href="/media/{second["file"]}"' in page and page.index('class="main-photo"') < page.index("More about this container")
    client.post(f"/photo/{first['id']}/main")
    assert image() == first["file"] and db.connect().execute("SELECT SUM(main) FROM photo WHERE item_id=?", (box,)).fetchone()[0] == 1


def test_thing_with_code_or_serial_is_a_single_piece(client):
    con = db.connect()
    a, b = db.create(con, "container", "Raum A"), db.create(con, "container", "Raum B")
    m1 = db.create(con, "thing", "Multimeter UT61", a); con.commit(); con.close()
    client.post(f"/i/{m1}/props", data={"name": "Seriennummer", "value": "C123"})
    # the same name again in another room: a second piece, not more stock of the first
    client.post(f"/i/{b}/addobject", data={"name": "Multimeter UT61"})
    con = db.connect()
    rows = con.execute("SELECT id, parent_id FROM item WHERE kind='thing' AND name='Multimeter UT61' ORDER BY id").fetchall()
    assert [r["parent_id"] for r in rows] == [a, b] and not con.execute("SELECT 1 FROM stock WHERE item_id=?", (m1,)).fetchone()
    assert db.ident(con, m1) == "SN C123" and db.ident(con, rows[1]["id"]) == ""
    assert db.add_stock(con, m1, b, "1")                       # one piece cannot lie in two places
    con.close()
    page = client.get(f"/i/{m1}").text
    assert "SN C123" in page and "/stock/add" not in page
    assert "SN C123" in client.get(f"/i/{a}").text             # tells the two apart in the list
    assert "/stock/add" in client.get(f"/i/{rows[1]['id']}").text


def test_edit_form_moves_the_item(client):
    con = db.connect(); room = db.create(con, "place", "Studierkammer"); shelf = db.create(con, "place", "Regal X"); con.commit(); con.close()
    assert 'name="parent_text"' in client.get(f"/i/{shelf}/edit").text
    parent = lambda: db.connect().execute("SELECT parent_id FROM item WHERE id=?", (shelf,)).fetchone()[0]
    client.post(f"/i/{shelf}/edit", data={"kind": "place", "name": "Regal X", "parent_id": str(room), "parent_text": "Studierkammer", "has_place": "1"})
    assert parent() == room and "Studierkammer" in client.get(f"/i/{shelf}/edit").text
    client.post(f"/i/{shelf}/edit", data={"kind": "place", "name": "Regal X"})          # form without the place: stays
    assert parent() == room
    client.post(f"/i/{shelf}/edit", data={"kind": "place", "name": "Regal X", "parent_id": str(room), "parent_text": "", "has_place": "1"})
    assert parent() is None                                                             # emptied: top level


def test_places_tab_moves_entries(client):
    con = db.connect(); room = db.create(con, "place", "Kammer Z"); shelf = db.create(con, "place", "Regal Z"); nut = db.create(con, "thing", "Mutter Z", shelf); con.commit(); con.close()
    page = client.get("/inventory?by=place").text
    assert "data-mover" in page and f'data-node="{nut}"' in page and "data-pick" in page
    fetch = {"X-Fetch": "1"}
    assert client.post(f"/i/{shelf}/move", data={"target_id": str(room)}, headers=fetch).json() == {"ok": True, "error": ""}
    assert db.connect().execute("SELECT parent_id FROM item WHERE id=?", (shelf,)).fetchone()[0] == room
    assert client.post(f"/i/{room}/move", data={"target_id": str(shelf)}, headers=fetch).json()["ok"] is False      # not into itself
    assert client.post(f"/i/{shelf}/move", data={"to_top": "1"}, headers=fetch).json()["ok"]
    assert db.connect().execute("SELECT parent_id FROM item WHERE id=?", (shelf,)).fetchone()[0] is None


def test_thing_page_shows_container_code_and_photo_on_top(client):
    con = db.connect(); room = db.create(con, "place", "Raum Q"); box = db.create(con, "container", "Kiste Q", room)
    comp = db.create(con, "compartment", "Fach Q1", box); nut = db.create(con, "thing", "Mutter Q", comp); db.assign_code(con, "QQ77", box); con.commit(); con.close()
    page = client.get(f"/i/{nut}").text
    assert 'Kiste Q <span class="code row-ident">QQ77</span> › Fach Q1' in page and 'class="main-photo"' not in page
    client.post(f"/i/{nut}/photo", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))])
    page = client.get(f"/i/{nut}").text
    assert page.index('class="main-photo"') < page.index('class="stepper"')


def test_shelf_view_of_a_place(client):
    con = db.connect(); shelf = db.create(con, "place", "Regal S")
    a, b = db.create(con, "container", "Box SA", shelf), db.create(con, "container", "Box SB", shelf); db.create(con, "thing", "Lose S", shelf)
    con.commit(); con.close()
    assert 'id="shelf"' not in client.get(f"/i/{shelf}").text and "Slots (columns x rows)" in client.get(f"/i/{shelf}").text
    client.post(f"/i/{shelf}/grid", data={"grid": "2x3"})
    page = client.get(f"/i/{shelf}").text
    assert 'id="shelf"' in page and page.count('class="cell empty slot"') == 4 and "Lose S</span>" not in page.split('id="shelf"')[1].split("layout-bar")[0]
    cell = lambda i: db.connect().execute("SELECT cell FROM item WHERE id=?", (i,)).fetchone()[0]
    client.post(f"/i/{shelf}/shelf", data={"a": str(a), "x": "2", "y": "3"})          # into a free slot
    assert cell(a) == "2,3,1,1" and cell(b) == "2,1,1,1"
    client.post(f"/i/{shelf}/shelf", data={"a": str(a), "x": "2", "y": "1"})          # onto another box: they swap
    assert cell(a) == "2,1,1,1" and cell(b) == "2,3,1,1"
    client.post(f"/i/{shelf}/shelf", data={"a": str(a), "x": "9", "y": "9"})          # outside: nothing happens
    assert cell(a) == "2,1,1,1"


def test_place_hints_for_a_thing_without_place(client):
    con = db.connect(); box = db.create(con, "container", "Potikiste H"); comp = db.create(con, "compartment", "Fach H1", box)
    db.create(con, "thing", "Hpoti 10kB (lin)", comp); new = db.create(con, "thing", "Hpoti 5kB (lin)"); con.commit()
    hints = db.place_hints(con, new)
    assert hints and hints[0]["place_id"] == comp and hints[0]["like"] == "Hpoti 10kB (lin)"
    assert db.at_least_one("") == "1" and db.at_least_one("0") == "1" and db.at_least_one("0 pcs") == "1 pcs" and db.at_least_one("12") == "12" and db.at_least_one("a few") == "a few"
    con.close()
    page = client.get(f"/i/{new}").text
    assert "Similar things lie here:" in page and "Potikiste H › Fach H1" in page
    client.post(f"/i/{new}/move", data={"target_id": str(comp)})
    assert "Similar things lie here:" not in client.get(f"/i/{new}").text


def test_search_by_template(client):
    client.post("/templates", data={"name": "Tplpoti", "fields": "Wert: 10k | 5k\nKurve: A | B", "pattern": "Tplpoti {Wert} {Kurve}"})
    con = db.connect(); tid = db.template_by_name(con, "Tplpoti")["id"]; box = db.create(con, "container", "Tplbox")
    a = db.thing_from_template(con, tid, [("Wert", "10k"), ("Kurve", "B")], box, "2"); b = db.thing_from_template(con, tid, [("Wert", "5k"), ("Kurve", "A")], box, "1")
    db.create(con, "thing", "Tplpoti lose", box); con.commit(); con.close()
    page = client.get("/inventory").text
    assert "By template" in page and f'href="/search?tpl={tid}"' in page
    only = client.get(f"/search?tpl={tid}").text                       # no words: every thing of the template
    assert f'/i/{a}"' in only and f'/i/{b}"' in only and "Tplpoti lose" not in only and "data-valuefilter" in only and "&#34;Wert&#34;: &#34;10k&#34;" in only
    both = client.get(f"/search?q=10k&tpl={tid}").text                 # words and template
    assert f'/i/{a}"' in both and f'/i/{b}"' not in both
    assert f'tpl={tid}' in client.get("/search?q=tplpoti").text and "By template" in client.get("/search").text


def test_assistant_draft_takes_a_code(client):
    page = client.post("/assistant", data={"text": "Sortierkasten mit Schrauben", "kind": "container"}).text
    assert 'name="code"' in page and "data-code-scan" in page and "data-code-check" in page
    draft = db.connect().execute("SELECT id FROM item WHERE draft=1 ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert client.get(f"/api/code-free?item_id={draft}&code=ak77").json() == {"ok": True, "code": "AK77", "error": ""}
    client.post(f"/i/{draft}/recognize", data={"finish": "1", "code": "ak77", "text": "x"})
    assert db.codes_of(db.connect(), draft) == ["AK77"]
    assert client.get("/api/code-free?code=AK77").json()["ok"] is False and client.get(f"/api/code-free?item_id={draft}&code=AK77").json()["ok"]
    assert client.get("/api/code-free?code=!!").json()["ok"] is False


def test_copy_a_container(client):
    con = db.connect(); room = db.create(con, "place", "Raum K"); box = db.create(con, "container", "Kasten K", room, "8 Fächer")
    c1 = db.create(con, "compartment", "M3", box); c2 = db.create(con, "compartment", "M4", box)
    db.set_grid(con, box, "2x1"); db.add_tags(con, box, ["schrauben"]); db.assign_code(con, "KK11", box)
    nut = db.create(con, "thing", "Mutter K3", c1, "", "40"); con.commit(); con.close()
    r = client.post(f"/i/{box}/copy", follow_redirects=False)
    new = int(r.headers["location"].split("/i/")[1].split("?")[0])
    con = db.connect(); copy = db.item(con, new)
    assert copy["name"] == "Kasten K (copy)" and copy["parent_id"] == room and copy["grid"] == "2x1" and copy["description"] == "8 Fächer"
    kids = con.execute("SELECT id, name FROM item WHERE parent_id=? ORDER BY pos, id", (new,)).fetchall()
    assert [k["name"] for k in kids] == ["M3", "M4"] and db.tags_of(con, new) == ["schrauben"] and db.codes_of(con, new) == []
    assert not con.execute("SELECT 1 FROM stock WHERE parent_id=?", (kids[0]["id"],)).fetchone()          # empty by default
    con.close()
    r = client.post(f"/i/{box}/copy", data={"contents": "1"}, follow_redirects=False)
    new2 = int(r.headers["location"].split("/i/")[1].split("?")[0])
    con = db.connect(); first = con.execute("SELECT id FROM item WHERE parent_id=? ORDER BY pos, id", (new2,)).fetchone()[0]
    assert con.execute("SELECT quantity FROM stock WHERE item_id=? AND parent_id=?", (nut, first)).fetchone()[0] == "40"   # the same thing also lies there
    assert con.execute("SELECT COUNT(*) FROM item WHERE name='Mutter K3'").fetchone()[0] == 1
    assert "Copy" in client.get(f"/i/{box}").text and 'action="/i/%d/copy"' % nut not in client.get(f"/i/{nut}").text


def test_marks_on_photos_point_to_boxes_and_things(client):
    con = db.connect(); shelf = db.create(con, "place", "Regal M"); box = db.create(con, "container", "Kiste M", shelf)
    comp = db.create(con, "compartment", "Fach M1", box); nut = db.create(con, "thing", "Mutter M", comp); con.commit(); con.close()
    import io
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (40, 20), (90, 90, 90)).save(buf, "PNG")
    client.post(f"/i/{shelf}/photo", files=[("photo", ("a.png", buf.getvalue(), "image/png"))])
    pid = db.connect().execute("SELECT id FROM photo WHERE item_id=?", (shelf,)).fetchone()[0]
    page = client.get(f"/photo/{pid}/marks").text
    assert "data-marking" in page and f'<option value="{box}">' in page and "Mutter M" in page
    client.post(f"/photo/{pid}/marks", data={"pick": str(box), "x": "0.25", "y": "0.75"})
    client.post(f"/photo/{pid}/marks", data={"pick": str(box), "x": "0.3", "y": "0.7"})          # again: the mark moves
    con = db.connect(); assert [(m["item_id"], m["x"], m["y"]) for m in db.marks_on(con, pid)] == [(box, 0.3, 0.7)]
    found = db.marks_for(con, nut)                     # the thing is not marked: the box it lies in is
    assert found and found[0]["marked_id"] == box and not found[0]["own"] and found[0]["photo_of"] == shelf
    con.close()
    page = client.get(f"/i/{nut}").text
    assert "Kiste M on the photo of Regal M" in page and "left: 30.0%" in page
    assert "On the photo of Regal M" in client.get(f"/i/{box}").text
    client.post(f"/photo/{pid}/marks", data={"item_text": "Mutter M", "x": "0.5", "y": "0.5"})     # by name
    assert db.marks_for(db.connect(), nut)[0]["own"]
    client.post(f"/photo/{pid}/rotate", data={"direction": "right"})                                 # marks turn with the photo
    m = {r["item_id"]: (round(r["x"], 3), round(r["y"], 3)) for r in db.marks_on(db.connect(), pid)}
    assert m[box] == (0.3, 0.3)
    mid = db.marks_on(db.connect(), pid)[0]["id"]
    client.post(f"/photo/mark/{mid}/delete")
    assert len(db.marks_on(db.connect(), pid)) == 1


def test_choose_what_to_create(client):
    page = client.get("/c/ZQ88").text
    assert page.count('class="tag check') == 2 and 'value="container" checked' in page and 'action="/new"' in page
    start = client.get("/assistant").text
    assert 'value="place"' in start and 'value="container"' in start and 'value="thing"' in start and "data-kindscope" in start
    assert 'value="container" checked' in client.get("/assistant?kind=container&code=ZQ88").text
    client.post("/assistant", data={"text": "Schraubendreher", "kind": "thing"})
    con = db.connect(); row = con.execute("SELECT kind, kindset FROM item WHERE draft=1 ORDER BY id DESC LIMIT 1").fetchone()
    assert (row["kind"], row["kindset"]) == ("thing", 1)
    client.post("/assistant", data={"text": "Irgendwas", "kind": ""})
    row = db.connect().execute("SELECT kind, kindset FROM item WHERE draft=1 ORDER BY id DESC LIMIT 1").fetchone()
    assert (row["kind"], row["kindset"]) == ("thing", 0)                    # the AI may still decide


def test_shopping_list_per_collection_with_forecast(client):
    con = db.connect()
    col = con.execute("INSERT INTO collection(name) VALUES('Werkstatt S')").lastrowid
    box = db.create(con, "container", "Kasten S", None, "", "", col)
    low = db.create(con, "thing", "Mutter S", box, "", "3"); con.execute("UPDATE item SET min_quantity='10' WHERE id=?", (low,))
    fast = db.create(con, "thing", "Kabelbinder S", box, "", "50")
    calm = db.create(con, "thing", "Schraube S", box, "", "500")
    for age, old, new in ((28, 100, 80), (14, 80, 65), (1, 65, 50)):            # 50 taken out in 28 days
        con.execute("INSERT INTO log(ts,item_id,name,action,detail) VALUES(datetime('now', ?),?,?,'quantity',?)", (f"-{age} days", fast, "Kabelbinder S", f"{old} → {new}"))
    con.execute("INSERT INTO log(ts,item_id,name,action,detail) VALUES(datetime('now','-20 days'),?,?,'quantity','510 → 500')", (calm, "Schraube S"))
    con.commit()
    con.collection = col
    g = db.running_low(con)
    assert [(i["name"], i["missing"]) for i in g["low"]] == [("Mutter S", "7")]
    assert [i["name"] for i in g["soon"]] == ["Kabelbinder S"] and g["soon"][0]["days"] == 28 and g["soon"][0]["until"] == "empty"
    con.collection = col + 1000                                               # another collection: nothing of it
    assert db.running_low(con) == {"low": [], "soon": []}
    con.close()
    client.post("/collections/switch", data={"cid": str(col)})
    page = client.get("/shopping").text
    assert "Shopping list" in page and "Werkstatt S" in page and "7 missing" in page and "empty in about 28 days" in page and "Schraube S" not in page


def test_values_are_kept_in_the_main_unit_and_found_by_number(client):
    from app import units
    assert units.parse("4k7", "Ω").shown == "4.7 kΩ" and units.parse("1000 Ohm").value == 1000
    assert units.parse("100n", "F").shown == "100 nF" and units.parse("1/4 W").shown == "1/4 W"
    assert units.parse("M3") is None and units.parse("10 mm", "Ω") is None
    client.post("/new", data={"kind": "thing", "name": "Zzkohm", "values": "Resistance: 1k Ohm"})
    t = db.connect().execute("SELECT id FROM item WHERE name='Zzkohm'").fetchone()[0]
    assert db.props_of(db.connect(), t) == [{"name": "Resistance", "value": "1 kΩ"}]
    for q in ("1000 Ohm", "1k", "1000Ω", "1 kΩ"):
        assert any(h["id"] == t for h in db.search(db.connect(), q, None, True)), q
    assert not any(h["id"] == t for h in db.search(db.connect(), "10k", None, True))


def test_categories_of_older_versions_become_tags(client):
    con = db.connect()
    con.execute("CREATE TABLE category(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE)")
    if not any(r[1] == "category_id" for r in con.execute("PRAGMA table_info(item)")):
        con.execute("ALTER TABLE item ADD COLUMN category_id INTEGER")
    cid = con.execute("INSERT INTO category(name) VALUES('Widerstände')").lastrowid
    t = db.create(con, "thing", "Zzalt"); con.execute("UPDATE item SET category_id=? WHERE id=?", (cid, t))
    con.execute("""INSERT INTO vtemplate(name,fields,pattern,data) VALUES('Zzaltvorlage','','','{"kind": "thing", "tags": "teile", "category": "Bauteile"}')""")
    db.categories_to_tags(con); con.commit()
    assert db.tags_of(con, t) == ["widerstände"] and any(h["id"] == t for h in db.search(con, "widerstände", None, True))
    assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='category'").fetchone()
    assert db.template_by_name(con, "Zzaltvorlage")["data"]["tags"] == "teile, bauteile"
    assert client.get("/categories").status_code == 404 and "Category" not in client.get(f"/i/{t}").text


def test_search_suggestions_while_typing(client):
    client.post("/new", data={"kind": "thing", "name": "Zzpotentiometer", "values": "Resistance: 5 kΩ", "quantity": "3"})
    client.post("/new", data={"kind": "thing", "name": "Zzpotentiometer", "values": "Resistance: 10 kΩ"})
    hits = client.get("/api/suggest", params={"q": "zzpotentiometer 5k"}).json()
    assert len(hits) == 1 and hits[0]["name"] == "Zzpotentiometer" and hits[0]["quantity"] == "3"
    assert client.get("/api/suggest", params={"q": "z"}).json() == []


def test_a_value_with_prefix_is_not_learned_twice_without_unit(client):
    client.post("/templates", data={"name": "Upot", "kind": "thing", "fields": "Widerstand: 1k | 5k | …"})
    tid = db.template_by_name(db.connect(), "Upot")["id"]
    client.post("/new", data={"kind": "thing", "tplid": str(tid), "tplname": "Upot", "tplvalues": "Widerstand: 1 k"})
    client.post("/new", data={"kind": "thing", "tplid": str(tid), "tplname": "Upot", "tplvalues": "Widerstand: 25k"})
    assert db.template_by_name(db.connect(), "Upot")["fields"][0]["options"] == ["1k", "5k", "25k"]


def test_home_shows_the_boxes_and_things_of_the_collection(client):
    con = db.connect()
    cid = con.execute("INSERT INTO collection(name) VALUES('Yynahrung')").lastrowid
    other = con.execute("INSERT INTO collection(name) VALUES('Yyanderes')").lastrowid
    freezer = db.create(con, "place", "Yygefrier", db.create(con, "place", "Yykeller", db.create(con, "place", "Yyhaus")))
    db.create(con, "container", "Yyschublade", freezer, collection_id=cid); db.create(con, "thing", "Yyfremd", freezer, collection_id=other)
    con.commit()
    client.post("/collections/switch", data={"cid": str(cid)})
    page = client.get("/").text
    section = page[page.find("<h2>Yynahrung"):]
    assert "Yyschublade" in section and "Yygefrier" in section and "Yyfremd" not in page   # shown with its path


def test_units_can_be_edited(client):
    from app import units
    assert "Einheiten" in client.get("/units").text or "Units" in client.get("/units").text
    client.post("/new", data={"kind": "thing", "name": "Zzschraube", "values": "Menge: 20 Stück\nDrehmoment: 2 Nm"})
    t = db.connect().execute("SELECT id FROM item WHERE name='Zzschraube'").fetchone()[0]
    assert db.props_of(db.connect(), t)[0]["value"] == "20 Stk"                      # a built-in spelling
    client.post("/units", data={"name": "Nm", "si": "1", "aliases": "newtonmeter"})     # a new unit with prefixes
    assert "Nm" in units.UNITS
    client.post("/new", data={"kind": "thing", "name": "Zzschlüssel", "values": "Drehmoment: 2000 mNm"})
    k = db.connect().execute("SELECT id FROM item WHERE name='Zzschlüssel'").fetchone()[0]
    assert db.props_of(db.connect(), k)[0]["value"] == "2 Nm"
    assert any(h["id"] == k for h in db.search(db.connect(), "2 newtonmeter", None, True))
    assert any(h["id"] == t for h in db.search(db.connect(), "2Nm", None, True))      # the old value was read again
    uid = db.connect().execute("SELECT id FROM unit_def WHERE name='Stk'").fetchone()[0]
    client.post("/units", data={"uid": str(uid), "name": "Stück", "aliases": "pcs"})     # renamed: values follow
    assert db.props_of(db.connect(), t)[0]["value"] == "20 Stück"
    client.post(f"/units/{db.connect().execute('SELECT id FROM unit_def WHERE name=?', ('Nm',)).fetchone()[0]}/delete")
    assert "Nm" not in units.UNITS and db.props_of(db.connect(), k)[0]["value"] == "2 Nm"


def test_converted_units_keep_their_writing_and_are_found_by_the_main_unit(client):
    from app import units
    client.post("/new", data={"kind": "thing", "name": "Zzzollschraube", "values": 'Gewinde: 1/4"\nLänge: 1 1/4 inch'})
    t = db.connect().execute("SELECT id FROM item WHERE name='Zzzollschraube'").fetchone()[0]
    assert [p["value"] for p in db.props_of(db.connect(), t)] == ["1/4 Zoll", "1 1/4 Zoll"]           # kept as written
    assert "≈ 6.35 mm" in client.get(f"/i/{t}").text
    for q in ("6.35 mm", "6.3mm", '1/4"', "0.25 Zoll"):
        assert any(h["id"] == t for h in db.search(db.connect(), q, None, True)), q
    client.post("/new", data={"kind": "thing", "name": "Zzmetrisch", "values": "Länge: 25.4 mm"})
    m = db.connect().execute("SELECT id FROM item WHERE name='Zzmetrisch'").fetchone()[0]
    assert any(h["id"] == m for h in db.search(db.connect(), "1 Zoll", None, True))
    # an own conversion; a wrong one is refused
    client.post("/units", data={"name": "yd", "aliases": "yard", "factor": "3", "of_unit": "ft"})
    assert abs(units.CONVERTED["yd"][0] - 0.9144) < 1e-9
    r = client.post("/units", data={"name": "zz", "factor": "2", "of_unit": "nonsense"}, follow_redirects=False)
    assert "zz" not in units.CONVERTED and "zz" not in {u["name"] for u in db.unit_defs(db.connect())}


def test_quantities_can_be_a_range_or_about(client):
    con = db.connect()
    bag = db.create(con, "thing", "Zztüte Hähnchen", None, "", "10-12")
    con.commit()
    assert db.adjust_quantity(con, bag, -1) == ("10-12", "9-11")                   # the range moves as a whole
    assert db.stocks(con, bag)[0]["num"] == "9-11"
    assert db.total_quantity(["10-12 Stk", "5"]) == "15-17 Stk"
    con.commit()
    client.post(f"/i/{bag}/count", data={"value": "8-10"})
    assert db.item(db.connect(), bag)["quantity"] == "8-10"
    client.post(f"/i/{bag}/count", data={"value": "ca. 9"})
    assert db.item(db.connect(), bag)["quantity"] == "ca. 9"
    con = db.connect()
    assert db.adjust_quantity(con, bag, 1) == ("ca. 9", "ca. 10")
    con.rollback()
    con = db.connect()
    box = db.create(con, "container", "Zztüte ohne Code")                           # a container needs no code
    con.commit()
    assert db.codes_of(con, box) == []


def test_a_range_in_the_contents_of_a_new_container(client):
    client.post("/new", data={"kind": "container", "name": "Zztüte Hähnchen", "objects": "10-12x Zzschenkel; ca. 5x Zzflügel"})
    con = db.connect()
    assert con.execute("SELECT quantity FROM item WHERE name='Zzschenkel'").fetchone()[0] == "10-12"
    assert con.execute("SELECT quantity FROM item WHERE name='Zzflügel'").fetchone()[0] == "ca. 5"


def test_new_thing_with_a_range(client):
    client.post("/new", data={"kind": "thing", "name": "Zztüte Hähnchen", "quantity": "10-12"})
    t = db.connect().execute("SELECT id, quantity FROM item WHERE name='Zztüte Hähnchen'").fetchone()
    assert t["quantity"] == "10-12"
    assert 'name="value" value="10-12"' in client.get(f"/i/{t['id']}").text


def test_inventory_lists_only_the_collection(client):
    con = db.connect()
    food = con.execute("INSERT INTO collection(name) VALUES('Zznahrung')").lastrowid
    tools = con.execute("INSERT INTO collection(name) VALUES('Zzwerkzeug')").lastrowid
    freezer = db.create(con, "place", "Zzgefrierer")
    chicken = db.create(con, "thing", "Zzhähnchen", freezer, "", "10-12", food)
    other = db.create(con, "thing", "Zzhähnchenzange", freezer, "", "", tools)
    con.commit()
    client.post("/collections/switch", data={"cid": str(food)})
    for page in (client.get("/inventory?by=thing").text, client.get("/search", params={"q": "zzhähnchen"}).text):
        assert f'/i/{chicken}"' in page and f'/i/{other}"' not in page
    assert "Zzgefrierer" in client.get("/inventory?by=place").text


def test_theme_per_user(client):
    assert 'data-theme="gruvbox"' in client.get("/settings").text
    client.post("/settings/profile", data={"locale": "en", "theme": "dracula"})
    page = client.get("/settings").text
    assert 'data-theme="dracula"' in page and 'content="#282a36"' in page
    client.post("/settings/profile", data={"locale": "en", "theme": "nonsense"})       # unknown: kept
    assert 'data-theme="dracula"' in client.get("/").text
    client.post("/settings/profile", data={"locale": "en", "theme": "gruvbox"})



def test_login_name_and_display_name(client):
    client.post("/settings/users", data={"name": "zzanna", "password": "geheim123"})
    con = db.connect()
    assert con.execute("SELECT display_name FROM users WHERE name='zzanna'").fetchone()[0] == "Zzanna"   # capitalised
    client.post("/settings/profile", data={"locale": "en", "display_name": "Der Admin"})
    page = client.get("/settings").text
    assert "Der Admin" in page and "Zzanna" in page
    t = db.create(con, "thing", "Zzwho"); db.log(con, t, "created"); con.commit()
    who = con.execute("SELECT user FROM log WHERE item_id=?", (t,)).fetchone()[0]
    assert who == "" or db.shown_names(con).get(who, who) in ("Der Admin", who)


def test_thing_choices_are_the_things_of_the_collection(client):
    con = db.connect()
    food = con.execute("INSERT INTO collection(name) VALUES('Zzküche')").lastrowid
    tools = con.execute("INSERT INTO collection(name) VALUES('Zzwerk')").lastrowid
    shelf = db.create(con, "place", "Zzvorrat")
    t = db.create(con, "thing", "Zzmehl", shelf, collection_id=food); db.add_tags(con, t, ["backen"])
    db.create(con, "thing", "Zzhammer", shelf, collection_id=tools)
    con.commit()
    client.post("/collections/switch", data={"cid": str(food)})
    data = client.get("/api/thing-choices").json()
    e = next(x for x in data["things"] if x["name"] == "Zzmehl")
    assert "backen" in e["words"] and not any(x["name"] == "Zzhammer" for x in data["things"])


def test_mass_editing(client):
    con = db.connect()
    food = con.execute("INSERT INTO collection(name) VALUES('Zzmassen')").lastrowid
    shelf = db.create(con, "place", "Zzmassregal")
    a = db.create(con, "thing", "Zzmasse1"); b = db.create(con, "thing", "Zzmasse2"); box = db.create(con, "container", "Zzmassbox")
    con.commit()
    assert "data-bulk" in client.get("/inventory?by=thing&col=0").text
    r = client.post("/bulk", data={"ids": f"{a},{b},{box}", "collection": str(food), "tags": "massig",
                                   "target_text": "Zzmassregal", "back": "/inventory?by=thing&col=0"}, follow_redirects=False)
    assert r.headers["location"].startswith("/inventory?by=thing&col=0")
    con = db.connect()
    for i in (a, b, box):
        it = db.item(con, i)
        assert it["collection_id"] == food and it["parent_id"] == shelf and "massig" in db.tags_of(con, i)
    client.post("/bulk", data={"ids": f"{a}", "collection": ""})   # empty: unchanged
    assert db.item(db.connect(), a)["collection_id"] == food
    assert client.post("/bulk", data={"ids": f"{a}", "back": "//evil"}, follow_redirects=False).headers["location"].startswith("/inventory")


def test_collection_fields_on_every_thing(client):
    con = db.connect()
    elec = con.execute("INSERT INTO collection(name) VALUES('Zzelektro')").lastrowid
    rest = con.execute("INSERT INTO collection(name) VALUES('Zzrest')").lastrowid
    shelf = db.create(con, "place", "Zzelektroregal")
    t = db.create(con, "thing", "Zzlötkolben", shelf, collection_id=elec)
    other = db.create(con, "thing", "Zzanderes", collection_id=rest)
    con.commit()
    client.post(f"/collections/{elec}/fields", data={"fields": "Bestellnummer\nAkku [mAh]\nStecker: USB-C | Euro | …"})
    page = client.get(f"/i/{t}").text
    assert 'data-field="Bestellnummer"' in page and 'data-field="Akku"' in page and '<option value="USB-C">' in page
    assert 'data-field=' not in client.get(f"/i/{other}", follow_redirects=True).text      # not in the collection
    client.post(f"/i/{t}/props", data={"values": "Bestellnummer: R-12345\nAkku: 2000"})
    vals = {p["name"]: p["value"] for p in db.props_of(db.connect(), t)}
    assert vals == {"Bestellnummer": "R-12345", "Akku": "2000 mAh"}             # the field's unit
    client.post(f"/i/{t}/props", data={"values": "Akku: 2000", "clear": "Bestellnummer"})
    assert {p["name"] for p in db.props_of(db.connect(), t)} == {"Akku"}
    assert "Bestellnummer" in client.get("/collections").text


def test_ask_books_what_was_taken_out(client, monkeypatch):
    import json as _json
    from app import ai
    con = db.connect()
    box = db.create(con, "container", "Zzpotikiste"); other = db.create(con, "container", "Zzpotikiste2")
    pot = db.create(con, "thing", "Zzpoti 10k lin", box, quantity="6 Stk")
    db.add_stock(con, pot, other, "3")
    con.commit()
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "answer", lambda q, listing, lang: ai.Answer(
        answer="2 entnommen", item_ids=[pot], bookings=[ai.Booking(item_id=pot, place_id=other, delta=-2), ai.Booking(item_id=99999, place_id=0, delta=-1)]))
    page = client.get("/ask", params={"q": "Zwei Potis 10k Lin entnommen"}).text
    assert "3 → 1" in page and 'action="/ask/book"' in page and "99999" not in page
    assert db.item(db.connect(), pot)["quantity"] == "6 Stk"             # nothing booked before confirming
    proposal = [{"item_id": pot, "place_id": other, "delta": -2, "primary": False}, {"item_id": pot, "place_id": 0, "delta": -1, "primary": True}]
    client.post("/ask/book", data={"bookings": _json.dumps(proposal)})
    con = db.connect()
    assert db.item(con, pot)["quantity"] == "5 Stk"
    assert con.execute("SELECT quantity FROM stock WHERE item_id=? AND parent_id=?", (pot, other)).fetchone()[0] == "1"
    client.post("/ask/book", data={"bookings": _json.dumps([{"item_id": pot, "place_id": box + 12345, "delta": -1, "primary": False}])})
    assert db.item(db.connect(), pot)["quantity"] == "5 Stk"             # a place the thing is not in: ignored


def test_repeatable_collection_fields(client):
    con = db.connect()
    elec = con.execute("INSERT INTO collection(name) VALUES('Zzwiederhol')").lastrowid
    t = db.create(con, "thing", "Zzpoti wiederholt"); db.set_collection(con, t, elec)
    con.commit()
    client.post(f"/collections/{elec}/fields", data={"fields": "", "repeat_fields": "Bezugsquelle + = Händler, Bestellnummer, URL\nLieferung = Lieferant, Bestellnummer2"})
    page = client.get(f"/i/{t}").text
    assert 'data-field="Händler"' in page and 'data-field="Lieferant"' in page and page.count("col-row-add") == 1
    client.post(f"/i/{t}/props", data={"values": "Händler: Firma1\nBestellnummer: 12345\nURL: https://firma1.example/12345\n"
                                                 "Händler 2: Firma2\nBestellnummer 2: 54321\nURL 2: https://firma2.example/54321"})
    page = client.get(f"/i/{t}").text
    assert 'data-field="Bestellnummer 2" data-base="Bestellnummer"' in page and 'value="54321"' in page
    assert 'href="https://firma2.example/54321"' in page
    rows = db.collection_rows(db.connect(), t)[0]["rows"]
    assert [[f["value"] for f in r] for r in rows] == [["Firma1", "12345", "https://firma1.example/12345"], ["Firma2", "54321", "https://firma2.example/54321"]]


def test_files_attached_to_things(client):
    import io as _io
    con = db.connect()
    t = db.create(con, "thing", "Zzdatenblatt-ding"); con.commit()
    pdf = b"%PDF-1.4\n" + b"x" * 2000
    zipped = b"PK\x03\x04" + b"\0" * 600
    r = client.post(f"/i/{t}/files", files=[("file", ("Datenblatt.pdf", _io.BytesIO(pdf), "application/pdf")),
                                            ("file", ("Gerber.zip", _io.BytesIO(zipped), "application/zip")),
                                            ("file", ("boese.html", _io.BytesIO(b"<script>alert(1)</script>"), "text/html"))], follow_redirects=False)
    assert "boese.html" in r.headers["location"] or "boese" in r.headers["location"]
    files = db.attachments_of(db.connect(), t)
    assert [f["name"] for f in files] == ["Datenblatt.pdf", "Gerber.zip"]
    page = client.get(f"/i/{t}").text
    assert "Datenblatt.pdf" in page and "/files" in page
    pdf_id, zip_id = files[0]["id"], files[1]["id"]
    got = client.get(f"/file/{pdf_id}/Datenblatt.pdf")
    assert got.content == pdf and got.headers["content-type"] == "application/pdf" and got.headers["content-disposition"].startswith("inline")
    assert client.get(f"/file/{zip_id}/Gerber.zip").headers["content-disposition"].startswith("attachment")
    # trash and back: the files come along
    stored = files[0]["stored"]
    client.post(f"/i/{t}/delete")
    con = db.connect()
    assert (db.FILE_DIR / stored).is_file()
    trash_id = con.execute("SELECT id FROM trash ORDER BY id DESC LIMIT 1").fetchone()[0]
    new = db.restore(con, trash_id); con.commit()
    assert [f["name"] for f in db.attachments_of(db.connect(), new)] == ["Datenblatt.pdf", "Gerber.zip"]
    nid = db.attachments_of(db.connect(), new)[0]["id"]
    client.post(f"/file/{nid}/delete")
    assert not (db.FILE_DIR / stored).exists()


def test_tables_and_fields_are_saved_separately(client):
    con = db.connect()
    cid = con.execute("INSERT INTO collection(name, fields) VALUES('Zzgetrennt', 'Akku')").lastrowid
    con.commit()
    client.post(f"/collections/{cid}/fields", data={"repeat_fields": "Bezugsquelle + = Händler, URL"})
    r = db.connect().execute("SELECT fields, repeat_fields FROM collection WHERE id=?", (cid,)).fetchone()
    assert r["fields"] == "Akku" and r["repeat_fields"] == "Bezugsquelle + = Händler, URL"
    client.post(f"/collections/{cid}/fields", data={"fields": "Stecker"})
    r = db.connect().execute("SELECT fields, repeat_fields FROM collection WHERE id=?", (cid,)).fetchone()
    assert r["fields"] == "Stecker" and r["repeat_fields"] == "Bezugsquelle + = Händler, URL"
    assert "col-tables" in client.get("/collections").text


def test_photo_crop_keeps_the_whole_picture(client):
    import io
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (100, 50), (10, 20, 30)).save(buf, "PNG")
    con = db.connect(); shelf = db.create(con, "place", "Zzcropregal"); box = db.create(con, "container", "Zzcropbox", shelf)
    other = db.create(con, "container", "Zzcropweg", shelf); con.commit(); con.close()
    client.post(f"/i/{shelf}/photo", files=[("photo", ("a.png", buf.getvalue(), "image/png"))])
    con = db.connect()
    pid, whole = con.execute("SELECT id, file FROM photo WHERE item_id=?", (shelf,)).fetchone()
    con.execute("INSERT INTO photo_mark(photo_id,item_id,x,y) VALUES(?,?,?,?)", (pid, box, 0.6, 0.6))
    con.execute("INSERT INTO photo_mark(photo_id,item_id,x,y) VALUES(?,?,?,?)", (pid, other, 0.1, 0.1))
    con.commit()
    assert "Crop" in client.get(f"/i/{shelf}").text and "cropbox" in client.get(f"/photo/{pid}/crop").text
    client.post(f"/photo/{pid}/crop", data={"x": "0.5", "y": "0.5", "w": "0.5", "h": "0.5"})
    con = db.connect()
    p = con.execute("SELECT * FROM photo WHERE id=?", (pid,)).fetchone()
    assert p["original"] == whole and (db.PHOTO_DIR / whole).is_file()
    with Image.open(db.PHOTO_DIR / p["file"]) as part:
        assert part.size == (50, 25)
    marks = {r["item_id"]: (round(r["x"], 3), round(r["y"], 3)) for r in con.execute("SELECT * FROM photo_mark WHERE photo_id=?", (pid,))}
    assert marks == {box: (0.2, 0.2)}                                    # the other one was outside the part
    # a second crop starts from the whole picture again
    client.post(f"/photo/{pid}/crop", data={"x": "0", "y": "0", "w": "1", "h": "1", "whole": "1"})
    p = db.connect().execute("SELECT * FROM photo WHERE id=?", (pid,)).fetchone()
    assert p["file"] == whole and p["original"] == ""
    m = db.connect().execute("SELECT x, y FROM photo_mark WHERE photo_id=? AND item_id=?", (pid, box)).fetchone()
    assert (round(m["x"], 3), round(m["y"], 3)) == (0.6, 0.6)


def test_ai_answer_links_items(client, monkeypatch):
    from app import ai
    con = db.connect()
    box = db.create(con, "container", "Zzlinkkiste"); thing = db.create(con, "thing", "Zzlinkding", box)
    con.commit()
    seen = {}
    def fake(q, listing, lang):
        seen["listing"] = listing
        return ai.Answer(answer=f"Ja: [Zzlinkding](#{thing}) in [Zzlinkkiste](#{box}), nicht [weg](#999999) <script>x</script>", item_ids=[thing])
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "answer", fake)
    page = client.get("/ask", params={"q": "wo ist zzlinkding"}).text
    assert f'<a href="/i/{thing}">Zzlinkding</a>' in page and f'<a href="/i/{box}">Zzlinkkiste</a>' in page
    assert "weg" in page and 'href="/i/999999"' not in page and "<script>x" not in page
    assert f"Zzlinkkiste#{box}" in seen["listing"]


def test_drawing_helpers():
    from app import drawing
    assert drawing._digits(220, 2)["code"] == "221" and drawing._digits(100e-9 * 1e12, 2)["code"] == "104"
    assert drawing._digits(10e-9 * 1e12, 2)["code"] == "103" and drawing._digits(4700, 2)["digits"] == [4, 7]
    assert drawing._digits(0.47, 2)["exponent"] == -2 and drawing._digits(0, 2) is None and drawing._digits(None) is None
    assert [drawing._rkm(x) for x in (0.47, 4.7, 220, 4700, 1e6)] == ["R47", "4R7", "220R", "4K7", "1M0"]
    assert drawing._si(100e-9, "F") == "100nF" and drawing._si(4700, "Ω") == "4.7kΩ"


def test_drawings_of_templates(client):
    from app.drawing_examples import EXAMPLES
    client.post("/templates", data={"name": "Zzwiderstand", "fields": "Wert [Ω]\nToleranz: 1 % | 5 %"})
    con = db.connect()
    tid = con.execute("SELECT id FROM vtemplate WHERE name='Zzwiderstand'").fetchone()[0]
    client.post("/templates", data={"tid": str(tid), "name": "Zzwiderstand", "fields": "Wert [Ω]\nToleranz: 1 % | 5 %",
                                    "drawing_code": EXAMPLES["Resistor, 4 bands"]})
    t = db.create(con, "thing", "Zzr220"); db.link_template(con, t, tid, True); db.set_props(con, t, [("Wert", "220"), ("Toleranz", "5 %")])
    con.commit()
    r = client.get(f"/i/{t}/drawing.svg")
    assert r.headers["content-type"].startswith("image/svg+xml") and "default-src 'none'" in r.headers["content-security-policy"]
    bands = re.findall(r'fill="(#[0-9a-f]{6})"', r.text)
    assert bands[1:5] == ["#e53935", "#e53935", "#8b4513", "#d4af37"]          # red red brown, gold
    assert f"/i/{t}/drawing.svg" in client.get(f"/i/{t}").text
    assert "data-drawing-editor" in client.get(f"/templates/{tid}").text
    # preview, sandbox and a script that stays text inside a picture
    cap = client.post("/templates/drawing-preview", data={"code": EXAMPLES["Ceramic capacitor (104)"], "sample": "Kapazität: 100 nF"}).text
    assert ">104</text>" in cap
    bad = client.post("/templates/drawing-preview", data={"code": "<svg>{{ ''.__class__ }}{{ ''.__class__.__mro__ }}</svg>"}).text
    assert "SecurityError" in bad and "&lt;class" not in bad and "mro" not in bad.split("unsafe")[-1]   # refused, nothing given away
    esc = client.post("/templates/drawing-preview", data={"code": "<svg>{{ text('X') }}</svg>", "sample": "X: <script>alert(1)</script>"}).text
    assert "<script>" not in esc


def test_units_have_spoken_names(client):
    import html as _html, json
    page = client.get("/units").text
    assert 'placeholder="Ohm"' in page and 'placeholder="Farad"' in page
    units_json = lambda: json.loads(_html.unescape(re.search(r'data-units="([^"]*)"', client.get("/").text).group(1)))
    shown = dict(map(tuple, units_json()))
    assert shown["Ω"] == "Ohm" and shown["kΩ"] == "Kiloohm" and shown["mm"] == "Millimetre"
    row = db.connect().execute("SELECT id, aliases FROM unit_def WHERE name='Ω'").fetchone()
    client.post("/units", data={"uid": str(row[0]), "name": "Ω", "si": "1", "aliases": row[1], "label": "Widerstandseinheit"})
    assert dict(map(tuple, units_json()))["Ω"] == "Widerstandseinheit"


def test_template_export_import_and_catalogue(client, monkeypatch):
    import io, json as _json
    client.post("/templates", data={"name": "Zzexport", "fields": "Wert [Ω]: 1k | 10k", "pattern": "Zzexport {Wert}", "tags": "zzkat"})
    doc = client.get("/templates/export.json").json()
    assert doc["format"] == "kramkiste-templates" and any(t["name"] == "Zzexport" and t["data"]["tags"] == "zzkat" for t in doc["templates"])
    doc["templates"] = [dict(t, data=dict(t["data"], category="Zzalt")) for t in doc["templates"]]       # files of older versions
    # import: same name is skipped, a new one added; rubbish is refused
    doc["templates"] = [dict(t, name="Zzimportiert") if t["name"] == "Zzexport" else t for t in doc["templates"]]
    r = client.post("/templates/import", files={"file": ("t.json", io.BytesIO(_json.dumps(doc).encode()), "application/json")}, follow_redirects=False)
    assert "1" in r.headers["location"]
    con = db.connect()
    assert con.execute("SELECT pattern FROM vtemplate WHERE name='Zzimportiert'").fetchone()[0] == "Zzexport {Wert}"
    assert db.template_by_name(con, "Zzimportiert")["data"]["tags"] == "zzkat, zzalt"
    r = client.post("/templates/import", files={"file": ("t.json", io.BytesIO(b"nonsense"), "application/json")}, follow_redirects=False)
    assert "No%20templates" in r.headers["location"]
    # default catalogue: electronics with drawings, chosen ones are added
    page = client.get("/templates/catalog").text
    assert "Film capacitor" in page and "data:image/svg+xml;base64," in page
    client.post("/templates/catalog", data={"names": ["Film capacitor", "Crystal"]})
    names = {r[0] for r in db.connect().execute("SELECT name FROM vtemplate")}
    assert {"Film capacitor", "Crystal"} <= names
    drawing_code = db.connect().execute("SELECT drawing FROM vtemplate WHERE name='Film capacitor'").fetchone()[0]
    assert "104J" in drawing_code or "letters" in drawing_code
    # a catalogue from the web (fetched by the server)
    import urllib.request
    class Fake:
        def __init__(self, data): self.data = data
        def read(self, n=-1): return self.data
        def __enter__(self): return self
        def __exit__(self, *a): return False
    web = {"format": "kramkiste-templates", "version": 1, "templates": [{"name": "Zzwebvorlage", "fields": "Länge [mm]", "pattern": "", "data": {}}]}
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=10: Fake(_json.dumps(web).encode()))
    assert "Zzwebvorlage" in client.get("/templates/catalog", params={"url": "https://example.org/t.json"}).text
    client.post("/templates/catalog", data={"url": "https://example.org/t.json", "names": ["Zzwebvorlage"]})
    assert db.connect().execute("SELECT 1 FROM vtemplate WHERE name='Zzwebvorlage'").fetchone()
    assert "http://" in client.get("/templates/catalog", params={"url": "file:///etc/passwd"}).text   # only web addresses


def test_shopping_list_filters_by_tag_and_template(client):
    con = db.connect()
    tid = con.execute("INSERT INTO vtemplate(name,fields,pattern) VALUES('Zzwiderstand','Wert [Ω]','')").lastrowid
    r1 = db.create(con, "thing", "Zz 220 Ohm", None, "", "2")
    r2 = db.create(con, "thing", "Zz Schrumpfschlauch", None, "", "1")
    r3 = db.create(con, "thing", "Zz Kabel", None, "", "0")
    con.execute("UPDATE item SET min_quantity='10'")
    con.execute("UPDATE item SET vtemplate_id=? WHERE id=?", (tid, r1))
    con.execute("INSERT INTO tag(item_id, tag) VALUES(?, 'zzlöten')", (r2,))
    con.commit(); con.close()
    page = client.get("/shopping?c=0").text
    assert all(n in page for n in ("Zz 220 Ohm", "Zz Schrumpfschlauch", "Zz Kabel")) and "Zzwiderstand" in page and "zzlöten" in page
    page = client.get("/shopping", params={"c": 0, "tpl": tid}).text
    assert "Zz 220 Ohm" in page and "Zz Schrumpfschlauch" not in page and "Zz Kabel" not in page and "Show everything" in page
    page = client.get("/shopping", params={"c": 0, "tag": "zzlöten"}).text
    assert "Zz Schrumpfschlauch" in page and "Zz 220 Ohm" not in page
    assert "Nothing to buy with this filter" in client.get("/shopping", params={"c": 0, "tag": "zzlöten", "tpl": tid}).text


def test_shopping_list_per_collection_is_kept_by_hand(client):
    con = db.connect()
    col = con.execute("INSERT INTO collection(name) VALUES('Zzelektronik')").lastrowid
    box = db.create(con, "container", "Zzkasten", None, "", "", col)
    poti = db.create(con, "thing", "Zzpoti", box, "", "1")
    con.execute("UPDATE item SET min_quantity='5' WHERE id=?", (poti,))
    con.commit(); con.close()
    # below the minimum: suggested under Running low, but not on the list by itself
    page = client.get(f"/shopping?c={col}").text
    assert "Zzelektronik" in page and "Zzpoti" in page and "Put on the shopping list" in page
    assert db.connect().execute("SELECT COUNT(*) FROM shop WHERE item_id=?", (poti,)).fetchone()[0] == 0
    assert client.get("/low").headers["location"] == "/shopping"
    # from Running low: with the missing quantity, back to where it came from; twice is still one entry
    r = client.post("/shopping/add", data={"item_id": poti, "quantity": "4", "back": f"/shopping?c={col}"}, follow_redirects=False)
    assert r.headers["location"].startswith(f"/shopping?c={col}")
    client.post("/shopping/add", data={"item_id": poti, "back": f"/i/{poti}"})
    rows = db.connect().execute("SELECT id, collection_id, quantity, done FROM shop WHERE item_id=?", (poti,)).fetchall()
    assert [(r[1], r[2], r[3]) for r in rows] == [(col, "4", 0)]
    assert "On the shopping list" in client.get(f"/i/{poti}").text
    # free text on the list of a collection, ticking and clearing
    client.post("/shopping/add", data={"name": "Zz Lötzinn", "collection": col, "quantity": "1"})
    page = client.get(f"/shopping?c={col}").text
    assert "Zzpoti" in page and "Zz Lötzinn" in page and "Zzkasten" in page
    entry = rows[0][0]
    client.post(f"/shopping/{entry}/quantity", data={"quantity": "10"})
    client.post(f"/shopping/{entry}/done", data={"done": "1"})
    assert "Put on the shopping list" in client.get(f"/i/{poti}").text       # bought: it can go on again
    client.post("/shopping/clear", data={"collection": col})
    names = [r[0] for r in db.connect().execute("SELECT name FROM shop WHERE collection_id=?", (col,))]
    assert names == ["Zz Lötzinn"]
    # a thing that goes keeps its line as text
    client.post("/shopping/add", data={"item_id": poti})
    con = db.connect(); con.execute("DELETE FROM item WHERE id=?", (poti,)); con.commit()
    assert "Zzpoti" in client.get(f"/shopping?c={col}").text


def test_description_is_edited_on_the_item_page(client):
    con = db.connect(); t = db.create(con, "thing", "Zzbeschrieben", None, "alt", "1"); con.commit(); con.close()
    assert 'name="description"' in client.get(f"/i/{t}").text
    assert client.post(f"/i/{t}/description", data={"description": "Drei Potis\nmit Mutter"}, headers={"x-fetch": "1"}).json() == {"ok": True}
    assert db.item(db.connect(), t)["description"] == "Drei Potis\nmit Mutter"
    assert any(h["id"] == t for h in db.search(db.connect(), "Mutter", None, True))


def test_attached_pictures_and_pdfs_show_a_preview(client):
    from PIL import Image
    from reportlab.pdfgen import canvas
    con = db.connect(); t = db.create(con, "thing", "Zzdatenblatt"); con.commit(); con.close()
    png = io.BytesIO(); Image.new("RGB", (1200, 800), "red").save(png, "PNG")
    pdf = io.BytesIO(); doc = canvas.Canvas(pdf); doc.drawString(100, 750, "Datenblatt"); doc.save()
    client.post(f"/i/{t}/files", files=[("file", ("bild.png", png.getvalue(), "image/png")), ("file", ("blatt.pdf", pdf.getvalue(), "application/pdf")),
                                        ("file", ("pack.zip", b"PK\x05\x06" + b"\0" * 18, "application/zip"))])
    rows = {r["name"]: r for r in db.connect().execute("SELECT * FROM attachment WHERE item_id=?", (t,))}
    page = client.get(f"/i/{t}").text
    for name in ("bild.png", "blatt.pdf"):
        assert f'src="/file/{rows[name]["id"]}/thumb"' in page, name
        r = client.get(f"/file/{rows[name]['id']}/thumb")
        assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
        assert max(Image.open(io.BytesIO(r.content)).size) <= 320
    assert f'src="/file/{rows["pack.zip"]["id"]}/thumb"' not in page and client.get(f"/file/{rows['pack.zip']['id']}/thumb").status_code == 404
    thumb = db.THUMB_DIR / (rows["bild.png"]["stored"].rsplit(".", 1)[0] + ".webp")
    assert thumb.is_file()
    client.post(f"/file/{rows['bild.png']['id']}/delete")
    assert not thumb.is_file()


def test_table_column_from_a_list_links_to_the_supplier(client):
    client.post("/lists", data={"name": "Zzhändler", "entries": "Reichelt | https://www.reichelt.de/index.html?ACTION=446&SEARCH={}\nAmazon | https://www.amazon.de/s?k={Bestellnummer}\nFlohmarkt"})
    lst = next(l for l in db.choice_lists(db.connect()) if l["name"] == "Zzhändler")
    assert [e["name"] for e in lst["entries"]] == ["Reichelt", "Amazon", "Flohmarkt"]
    con = db.connect()
    col = con.execute("INSERT INTO collection(name, repeat_fields) VALUES('Zzlabor', 'Bezug + = Händler @Zzhändler, Bestellnummer, Preis [€]')").lastrowid
    t = db.create(con, "thing", "Zzpoti", None, collection_id=col); con.commit(); con.close()
    client.post("/collections/switch", data={"cid": str(col)})
    assert "Zzhändler" in client.get("/collections").text and "Zzhändler" in client.get("/lists").text
    client.post(f"/i/{t}/props", data={"values": "Händler: Reichelt\nBestellnummer: RK09 10K\nHändler 2: Amazon\nBestellnummer 2: B01\nHändler 3: Flohmarkt"})
    page = client.get(f"/i/{t}").text
    assert '<select data-field="Händler"' in page and '<option value="Reichelt" data-url=' in page
    assert 'href="https://www.reichelt.de/index.html?ACTION=446&amp;SEARCH=RK09%2010K"' in page
    assert 'href="https://www.amazon.de/s?k=B01"' in page
    # renamed: the tables follow; deleted: the values entered stay and can still be chosen
    client.post("/lists", data={"lid": str(lst["id"]), "name": "Zzlieferanten", "entries": "Amazon | https://www.amazon.de/s?k={}"})
    assert "@Zzlieferanten" in db.connect().execute("SELECT repeat_fields FROM collection WHERE id=?", (col,)).fetchone()[0]
    page = client.get(f"/i/{t}").text
    assert '<option value="Reichelt" data-url="" selected>' in page and "reichelt.de" not in page
    client.post(f"/lists/{lst['id']}/delete")
    assert not db.choice_lists(db.connect()) or all(l["name"] != "Zzlieferanten" for l in db.choice_lists(db.connect()))


def test_each_user_can_hide_collections_from_the_switch(client):
    con = db.connect()
    a = con.execute("INSERT INTO collection(name) VALUES('Zzsichtbar')").lastrowid
    b = con.execute("INSERT INTO collection(name) VALUES('Zzversteckt')").lastrowid
    db.create(con, "thing", "Zzgeheimding", collection_id=b); con.commit(); con.close()
    client.post("/collections/switch", data={"cid": str(b)})
    client.post(f"/collections/{b}/hide")                                     # the one worked in: away from it
    page = client.get("/collections").text
    assert "hidden for you" in page and 'value="0"' in page
    header = page[page.find('class="colbar"'):page.find("</form>", page.find('class="colbar"'))]
    assert "Zzsichtbar" in header and "Zzversteckt" not in header
    assert db.connect().execute("SELECT collection_id FROM users WHERE name='anna'").fetchone()[0] != b
    assert "Zzgeheimding" in client.get("/search", params={"q": "zzgeheimding", "everything": 1}).text
    for col in db.connect().execute("SELECT id FROM collection").fetchall():  # never all of them
        client.post(f"/collections/{col[0]}/hide")
    assert len(db.hidden_collections(db.connect(), 1)) == db.connect().execute("SELECT COUNT(*) FROM collection").fetchone()[0] - 1
    for col in db.connect().execute("SELECT id FROM collection").fetchall():
        client.post(f"/collections/{col[0]}/hide", data={"hide": "0"})
    assert not db.hidden_collections(db.connect(), 1)


def test_api_with_access_keys(client, monkeypatch):
    from app import ai
    con = db.connect()
    elec = con.execute("INSERT INTO collection(name) VALUES('Zzapi-elektro')").lastrowid
    food = con.execute("INSERT INTO collection(name) VALUES('Zzapi-essen')").lastrowid
    shelf = db.create(con, "place", "Zzapiregal")
    box = db.create(con, "container", "Zzapikiste", shelf, collection_id=elec)
    pot = db.create(con, "thing", "Zzapipoti 10k", box, "", "12", elec)
    db.create(con, "thing", "Zzapierbsen", shelf, "", "3", food)
    con.commit(); con.close()
    # no key, a wrong key: no entry, as JSON
    assert client.get("/api/v1/me").status_code == 401
    r = client.get("/api/v1/me", headers={"Authorization": "Bearer kk_wrong"})
    assert r.status_code == 401 and "error" in r.json()
    # a key made on the page is shown once; only its hash is kept
    page = client.post("/keys", data={"name": "Home Assistant", "collection_id": str(elec)}).text
    key = re.search(r'value="(kk_[\w-]+)"', page).group(1)
    assert db.connect().execute("SELECT COUNT(*) FROM api_token WHERE hash=?", (key,)).fetchone()[0] == 0
    assert key not in client.get("/keys").text and "Home Assistant" in client.get("/keys").text
    h = {"Authorization": f"Bearer {key}"}
    me = client.get("/api/v1/me", headers=h).json()
    assert me["user"]["name"] == "anna" and me["collection"]["id"] == elec
    # search in the collection of the key; another one by name; the user's own choice stays
    before = db.connect().execute("SELECT collection_id FROM users WHERE name='anna'").fetchone()[0]
    items = client.get("/api/v1/search", params={"q": "zzapi"}, headers=h).json()["items"]
    assert {i["name"] for i in items} >= {"Zzapipoti 10k", "Zzapikiste"} and "Zzapierbsen" not in {i["name"] for i in items}
    other = client.get("/api/v1/search", params={"q": "zzapierbsen", "collection": "zzapi-essen"}, headers=h).json()
    assert [i["name"] for i in other["items"]] == ["Zzapierbsen"] and other["collection"]["id"] == food
    assert client.get("/api/v1/search", params={"q": "x", "collection": "nope"}, headers=h).status_code == 404
    assert db.connect().execute("SELECT collection_id FROM users WHERE name='anna'").fetchone()[0] == before
    # one item in detail, then booked
    detail = client.get(f"/api/v1/items/{pot}", headers=h).json()
    assert detail["quantity"] == "12" and "Zzapikiste" in detail["path"] and detail["places"][0]["quantity"] == "12"
    r = client.post(f"/api/v1/items/{pot}/quantity", json={"delta": -2}, headers=h).json()
    assert (r["before"], r["after"]) == ("12", "10") and db.item(db.connect(), pot)["quantity"] == "10"
    assert client.post(f"/api/v1/items/{box}/quantity", json={"delta": 1}, headers=h).status_code == 400
    assert client.get("/api/v1/items/999999", headers=h).status_code == 404
    # shopping list of the collection: add, tick off, delete
    e = client.post("/api/v1/shopping", json={"name": "Lötzinn", "quantity": "1"}, headers=h)
    assert e.status_code == 201 and e.json()["collection"]["id"] == elec
    t = client.post("/api/v1/shopping", json={"item_id": pot}, headers=h).json()
    lst = client.get("/api/v1/shopping", headers=h).json()
    assert {x["name"] for x in lst["entries"]} == {"Lötzinn", "Zzapipoti 10k"} and lst["open"] == 2
    assert client.patch(f"/api/v1/shopping/{t['id']}", json={"done": True}, headers=h).json()["done"] is True
    assert client.get("/api/v1/shopping", headers=h).json()["open"] == 1
    assert client.patch(f"/api/v1/shopping/{t['id']}", json={"done": True}, headers=h, params={"collection": str(food)}).status_code == 404
    assert client.delete(f"/api/v1/shopping/{e.json()['id']}", headers=h).json() == {"ok": True}
    # a question: plain text to read out, the links separately; bookings only proposed
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "answer", lambda q, listing, lang: ai.Answer(answer=f"Ja, 10 Stück in [Zzapikiste](#{box}).", item_ids=[pot]))
    a = client.post("/api/v1/ask", json={"q": "Habe ich noch 10k-Potis?"}, headers=h).json()
    assert a["answer"] == "Ja, 10 Stück in Zzapikiste." and f"(#{box})" in a["answer_markdown"] and a["items"][0]["id"] == pot
    # revoked: no more entry
    kid = db.connect().execute("SELECT id FROM api_token").fetchone()[0]
    client.post(f"/keys/{kid}/delete")
    assert client.get("/api/v1/me", headers=h).status_code == 401


def test_ai_over_gemini_and_openai_compatible_servers(monkeypatch):
    import httpx
    from app import ai
    calls = []

    class Reply:
        def __init__(self, status, content=""):
            self.status_code, self._content = status, content

        def json(self):
            return {"choices": [{"message": {"content": self._content}}]}

    answers = []

    def post(url, json, headers, timeout):
        calls.append({"url": url, "body": json, "headers": headers})
        return answers.pop(0)
    monkeypatch.setattr(httpx, "post", post)
    # Gemini: Google's OpenAI-compatible address, the key as bearer, pictures as data URLs, $refs inlined
    monkeypatch.setattr(ai, "PROVIDER", "gemini"); monkeypatch.setattr(ai, "MODEL", "gemini-test")
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    assert ai.enabled() and "Gemini" in ai.label()
    answers[:] = [Reply(200, '{"answer": "Ja, drei.", "item_ids": [4], "bookings": []}')]
    got = ai._ask(ai.Answer, "system", [{"type": "text", "text": "Frage"},
                                         {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}])
    assert got.answer == "Ja, drei." and got.item_ids == [4]
    c = calls[-1]
    assert c["url"] == ai.GEMINI_URL + "/chat/completions" and c["headers"]["Authorization"] == "Bearer g-key"
    assert c["body"]["model"] == "gemini-test" and c["body"]["response_format"]["type"] == "json_schema"
    assert "$ref" not in json.dumps(c["body"]["response_format"]) and "$defs" not in json.dumps(c["body"]["response_format"])
    assert c["body"]["messages"][1]["content"][1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
    # LocalAI & co.: own address, no key; json_schema unknown (400) -> json_object; an answer in a ```json fence
    monkeypatch.setattr(ai, "PROVIDER", "openai"); monkeypatch.setattr(ai, "MODEL", "local-model")
    monkeypatch.setenv("AI_BASE_URL", "http://localai:8080/v1/"); monkeypatch.delenv("AI_API_KEY", raising=False)
    calls.clear()
    answers[:] = [Reply(400), Reply(200, 'Hier:\n```json\n{"answer": "Nein.", "item_ids": []}\n```')]
    assert ai._ask(ai.Answer, "system", "Frage").answer == "Nein."
    assert [x["body"]["response_format"]["type"] for x in calls] == ["json_schema", "json_object"]
    assert calls[0]["url"] == "http://localai:8080/v1/chat/completions" and "Authorization" not in calls[0]["headers"]
    # an answer that does not fit the schema is sent back once with the error
    calls.clear()
    answers[:] = [Reply(200, '{"antwort": "?"}'), Reply(200, '{"answer": "Zwei.", "item_ids": [1]}')]
    assert ai._ask(ai.Answer, "system", "Frage").answer == "Zwei."
    assert "does not fit the JSON schema" in calls[1]["body"]["messages"][-1]["content"]
    # errors are told in words
    answers[:] = [Reply(401)]
    with pytest.raises(ai.AIError, match="rejected the API key"):
        ai._ask(ai.Answer, "system", "Frage")
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(httpx.ReadTimeout("slow")))
    with pytest.raises(ai.AIError, match="too long"):
        ai._ask(ai.Answer, "system", "Frage")


PNG_1PX = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                        "1f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")


def _fake_off(monkeypatch, product):
    """Open Food Facts answering with one product (or none) without the internet."""
    import httpx
    asked = []

    class Reply:
        status_code = 200

        def __init__(self, data):
            self._data = data

        def json(self):
            return self._data

    def get(url, params=None, **kw):
        asked.append(url)
        if "/api/v2/product/" in url:
            return Reply({"status": 1, "product": product} if product else {"status": 0})
        return Reply({"hits": [product] if product else []})
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr("app.sources.download", lambda url, limit: PNG_1PX if url else None)
    return asked


PIZZA = {"code": "4001724819806", "product_name": "Pizza Margherita", "brands": "Gutfroster", "quantity": "350 g",
         "nutriments": {"energy-kcal_100g": 231, "fat_100g": 8.5, "salt_100g": 1.1}, "allergens_tags": ["en:gluten", "en:milk"],
         "ingredients_text_en": "wheat flour, tomatoes, cheese", "image_front_url": "https://images.example/pizza.jpg"}


def test_fact_sources_per_collection(client, monkeypatch):
    from app import sources
    assert sources.is_barcode("4001724819806") and not sources.is_barcode("4001724819807") and not sources.is_barcode("NE555")
    con = db.connect()
    food = con.execute("INSERT INTO collection(name) VALUES('Zzfood')").lastrowid
    elec = con.execute("INSERT INTO collection(name) VALUES('Zzelectro')").lastrowid
    con.commit(); con.close()
    # chosen in the settings of the collection; a key is kept when its field is left empty and never shown
    client.post(f"/collections/{elec}/sources", data={"source": ["mouser"], "key_mouser_api_key": "secret-mouser-key"})
    client.post(f"/collections/{elec}/sources", data={"source": ["mouser", "openlibrary"], "key_mouser_api_key": ""})
    client.post(f"/collections/{food}/sources", data={"source": ["openfoodfacts", "nonsense"]})
    con = db.connect()
    assert db.collection_sources(con, elec) == [{"source": "mouser", "settings": {"api_key": "secret-mouser-key"}},
                                                {"source": "openlibrary", "settings": {}}]
    assert [e["source"] for e in db.collection_sources(con, food)] == ["openfoodfacts"]
    page = client.get("/collections").text
    assert "Fact sources" in page and "Open Food Facts" in page and "secret-mouser-key" not in page
    # a thing in the food collection with a barcode: looked up, the ticked parts are taken over
    client.post("/collections/switch", data={"cid": str(food), "back": "/"})
    asked = _fake_off(monkeypatch, PIZZA)
    client.post("/new", data={"kind": "thing", "name": "Pizza", "values": "Barcode: 4001724819806"})
    pizza = db.connect().execute("SELECT id FROM item WHERE name='Pizza'").fetchone()[0]
    assert "Look up facts" in client.get(f"/i/{pizza}").text
    page = client.get(f"/i/{pizza}/facts").text
    assert asked[-1].endswith("/api/v2/product/4001724819806.json")             # by its barcode, not its name
    assert "Pizza Margherita (350 g)" in page and "Gutfroster" in page and "Salt per 100 g" in page and "gluten, milk" in page
    r = client.post(f"/i/{pizza}/facts", data={"source": "openfoodfacts", "ref": "4001724819806", "q": "4001724819806",
                                               "take": ["name", "desc", "photo", "fact:0", "fact:2"]})
    assert r.status_code == 303
    con = db.connect()
    it = db.item(con, pizza)
    props = {p["name"]: p["value"] for p in db.props_of(con, pizza)}
    assert it["name"] == "Pizza Margherita (350 g)" and "Ingredients: wheat flour" in it["description"]
    assert props["Brand"] == "Gutfroster" and props["Energy per 100 g"] == "231 kcal" and "Net quantity" not in props
    assert con.execute("SELECT COUNT(*) FROM photo WHERE item_id=?", (pizza,)).fetchone()[0] == 1
    # the electronics collection does not ask Open Food Facts
    client.post("/collections/switch", data={"cid": str(elec), "back": "/"})
    client.post("/new", data={"kind": "thing", "name": "NE555"})
    timer = db.connect().execute("SELECT id FROM item WHERE name='NE555'").fetchone()[0]
    import httpx
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("offline")))
    asked.clear()
    page = client.get(f"/i/{timer}/facts").text
    assert "Mouser: not reachable" in page and not [u for u in asked if "openfoodfacts" in u]


def test_unknown_barcode_is_found_at_a_source_and_suggests_its_collection(client, monkeypatch):
    con = db.connect()
    food = con.execute("INSERT INTO collection(name) VALUES('Zzfood')").lastrowid
    elec = con.execute("INSERT INTO collection(name) VALUES('Zzelectro')").lastrowid
    con.commit(); con.close()
    client.post(f"/collections/{food}/sources", data={"source": ["openfoodfacts"]})
    client.post("/collections/switch", data={"cid": str(elec), "back": "/"})
    _fake_off(monkeypatch, PIZZA)
    page = client.get("/scan/result", params={"value": "4001724819806"}).text
    assert "Known at the fact sources" in page and "Pizza Margherita" in page and "goes to Zzfood" in page
    link = re.search(r'href="(/new\?[^"]+fsrc=openfoodfacts)"', page).group(1).replace("&amp;", "&")
    page = client.get(link).text
    assert 'value="Pizza Margherita (350 g)"' in page and "Suggested: Zzfood" in page
    assert re.search(rf'<option value="{food}" selected>Zzfood', page)
    assert "Brand: Gutfroster" in page and "Barcode: 4001724819806" in page
    photo = re.search(r'name="pending_photo" value="([0-9a-f]{32}\.png)"', page).group(1)
    r = client.post("/new", data={"kind": "thing", "name": "Pizza Margherita", "collection_id": str(food),
                                  "values": "Barcode: 4001724819806", "pending_photo": photo})
    new = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    assert db.item(db.connect(), new)["collection_id"] == food
    # nothing known at the sources: no cards
    _fake_off(monkeypatch, None)
    assert "Known at the fact sources" not in client.get("/scan/result", params={"value": "4006381333931"}).text


def test_new_thing_suggests_the_collection_of_similar_things(client):
    con = db.connect()
    food = con.execute("INSERT INTO collection(name) VALUES('Zzfood')").lastrowid
    elec = con.execute("INSERT INTO collection(name) VALUES('Zzelectro')").lastrowid
    con.commit(); con.close()
    client.post("/collections/switch", data={"cid": str(food), "back": "/"})
    for name in ("Pizza Salami", "Frozen pizza dough", "Spinach"):
        client.post("/new", data={"kind": "thing", "name": name})
    client.post("/collections/switch", data={"cid": str(elec), "back": "/"})
    for name in ("Resistor 10k", "Capacitor 100n"):
        client.post("/new", data={"kind": "thing", "name": name})
    page = client.get("/new", params={"nocode": 1, "name": "Pizza Hawaii"}).text
    assert "Suggested: Zzfood" in page and "Pizza" in page and re.search(rf'<option value="{food}" selected>', page)
    page = client.get("/new", params={"nocode": 1, "name": "Resistor 4k7"}).text      # already the right one
    assert "Suggested:" not in page and re.search(rf'<option value="{elec}" selected>', page)
    page = client.get("/new", params={"nocode": 1, "name": "Something else"}).text
    assert "Suggested:" not in page


def test_sources_with_keys_read_their_answers(monkeypatch):
    """The sources that need a key, with answers as their documentation shows them (no internet)."""
    import httpx

    from app import ai, sources
    sources._CACHE.clear()
    sources._TOKENS.clear()
    t = lambda s, **k: s.format(**k) if k else s       # noqa: E731
    seen = []

    class Reply:
        def __init__(self, data, status=200, content=b""):
            self._data, self.status_code, self.content = data, status, content

        def json(self):
            return self._data

    answers = {
        "api.digikey.com/v1/oauth2/token": {"access_token": "dk-token", "expires_in": 600},
        "api.digikey.com/products/v4/search/keyword": {"Products": [{
            "ManufacturerProductNumber": "NE555P", "Manufacturer": {"Name": "Texas Instruments"},
            "Description": {"ProductDescription": "IC OSC SINGLE TIMER", "DetailedDescription": "555 Type, Timer/Oscillator"},
            "DatasheetUrl": "//www.ti.com/lit/ds/symlink/ne555.pdf", "PhotoUrl": "https://mm.digikey.com/ne555.jpg",
            "ProductUrl": "https://www.digikey.de/de/products/detail/NE555P", "Category": {"Name": "Clock/Timing"},
            "Parameters": [{"ParameterText": "Voltage - Supply", "ValueText": "4.5V ~ 16V"}]}]},
        "identity.nexar.com/connect/token": {"access_token": "nx-token", "expires_in": 600},
        "api.nexar.com/graphql": {"data": {"supSearch": {"results": [{"part": {
            "mpn": "NE555DR", "shortDescription": "Timer", "manufacturer": {"name": "TI"}, "category": {"name": "Timers"},
            "bestDatasheet": {"url": "https://datasheet.octopart.com/NE555DR.pdf"}, "bestImage": {"url": "https://img/ne555.png"},
            "octopartUrl": "https://octopart.com/ne555dr", "specs": [{"attribute": {"name": "Case/Package"}, "displayValue": "SOIC"}]}}]}}},
        "api.discogs.com/database/search": {"results": [{"id": 249504, "title": "Rick Astley - Never Gonna Give You Up", "year": "1987",
            "label": ["RCA"], "format": ["Vinyl", "7\""], "genre": ["Pop"], "style": ["Synth-pop"], "country": "UK", "catno": "PB 41447",
            "cover_image": "https://i.discogs.com/c.jpg", "uri": "/release/249504"}]},
        "api.themoviedb.org/3/search/multi": {"results": [{"media_type": "movie", "id": 603, "title": "Matrix", "original_title": "The Matrix",
            "release_date": "1999-03-30", "overview": "Thomas Anderson …", "poster_path": "/p.jpg"}, {"media_type": "person", "name": "Keanu"}]},
        "rebrickable.com/api/v3/lego/sets/": {"results": [{"set_num": "10497-1", "name": "Galaxy Explorer", "year": 2022, "num_parts": 1254,
            "set_img_url": "https://cdn.rebrickable.com/10497-1.jpg", "set_url": "https://rebrickable.com/sets/10497-1/"}]},
        "rebrickable.com/api/v3/lego/parts/": {"results": [{"part_num": "3001", "name": "Brick 2 x 4", "part_img_url": "https://cdn.rebrickable.com/3001.jpg",
            "part_url": "https://rebrickable.com/parts/3001/", "external_ids": {"BrickLink": ["3001"]}}]},
        "rebrickable.com/api/v3/lego/minifigs/": {"results": [{"set_num": "fig-000001", "name": "Luke Skywalker", "num_parts": 4,
            "set_img_url": "https://cdn.rebrickable.com/fig1.jpg", "set_url": "https://rebrickable.com/minifigs/fig-000001/"}]},
        "brickset.com/api/v3.asmx/getSets": {"status": "success", "matches": 1, "sets": [{"number": "75192", "numberVariant": 1,
            "name": "Millennium Falcon", "year": 2017, "theme": "Star Wars", "subtheme": "Ultimate Collector Series", "pieces": 7541, "minifigs": 8,
            "image": {"imageURL": "https://images.brickset.com/sets/images/75192-1.jpg"}, "bricksetURL": "https://brickset.com/sets/75192-1",
            "LEGOCom": {"DE": {"retailPrice": 849.99}}, "barcode": {"EAN": "5702015869935"}, "ageRange": {"min": 16},
            "extendedData": {"description": "<p>The <b>biggest</b> Falcon</p>"}}]},
        "api.bricklink.com/api/store/v1/items/SET/75192-1/price": {"meta": {"code": 200}, "data": {"avg_price": "712.5000", "currency_code": "EUR"}},
        "api.bricklink.com/api/store/v1/items/SET/75192-1": {"meta": {"code": 200}, "data": {"no": "75192-1", "name": "Millennium Falcon - UCS (2nd edition)",
            "type": "SET", "year_released": 2017, "weight": "13140.00", "image_url": "//img.bricklink.com/SL/75192-1.jpg", "description": ""}},
        "api.bricklink.com/api/store/v1/items/MINIFIG/sw0001a": {"meta": {"code": 401, "message": "BAD_OAUTH_REQUEST"}},
        "perenual.com/api/v2/species-list": {"data": [{"id": 1, "common_name": "european silver fir", "scientific_name": ["Abies alba"],
            "family": "Pinaceae", "default_image": {"medium_url": "https://perenual.com/fir.jpg"}}]},
    }

    def answer(url, kw):
        seen.append((url, kw))
        if "opengtindb.org" in url:
            return Reply(None, content="error=0\n---\nname=Club-Mate\ndetailname=Original\nvendor=Loscher\nmaincat=Getränke\n---\n".encode("iso-8859-1"))
        for part, data in answers.items():
            if part in url:
                return Reply(data)
        return Reply({}, 404)
    monkeypatch.setattr(httpx, "get", lambda url, **kw: answer(url, kw))
    monkeypatch.setattr(httpx, "post", lambda url, **kw: answer(url, kw))

    def first(sid, q, settings):
        return sources.lookup(sid, q, settings, t, "de")[0]
    with pytest.raises(sources.SourceError, match="needs an API key"):
        sources.lookup("digikey", "NE555", {"client_id": "x"}, t, "de")
    dk = first("digikey", "NE555", {"client_id": "cid", "client_secret": "sec"})
    assert dk.title == "Texas Instruments NE555P" and ("Voltage - Supply", "4.5V ~ 16V") in dk.facts
    assert dk.files == [("NE555P datasheet.pdf", "https://www.ti.com/lit/ds/symlink/ne555.pdf")]
    search = next(kw for url, kw in seen if "keyword" in url)
    assert search["headers"]["Authorization"] == "Bearer dk-token" and search["headers"]["X-DIGIKEY-Client-Id"] == "cid"
    nx = first("nexar", "NE555", {"client_id": "a", "client_secret": "b"})
    assert nx.title == "TI NE555DR" and nx.files[0][1].endswith("NE555DR.pdf") and ("Case/Package", "SOIC") in nx.facts
    dc = first("discogs", "Never gonna", {"token": "tok"})
    assert dc.url == "https://www.discogs.com/release/249504" and ("Format", "Vinyl, 7\"") in dc.facts
    assert next(kw for url, kw in seen if "discogs" in url)["headers"]["Authorization"] == "Discogs token=tok"
    films = sources.lookup("tmdb", "Matrix", {"api_key": "v3key"}, t, "de")
    assert len(films) == 1 and films[0].title == "Matrix (1999)" and films[0].image_url.endswith("/w500/p.jpg")
    assert next(kw for url, kw in seen if "themoviedb" in url)["params"]["api_key"] == "v3key"
    assert first("rebrickable", "Galaxy Explorer", {"api_key": "k"}).title == "LEGO 10497-1 Galaxy Explorer"
    parts = sources.lookup("rebrickable_parts", "fig-000001", {"api_key": "k"}, t, "de")
    assert [p.title for p in parts] == ["LEGO Luke Skywalker", "LEGO Brick 2 x 4"] and ("Part number", "3001") in parts[1].facts
    falcon = first("brickset", "Millennium Falcon", {"api_key": "bs"})
    assert falcon.title == "LEGO 75192-1 Millennium Falcon" and falcon.barcode == "5702015869935" and falcon.description == "The biggest Falcon"
    assert ("LEGO theme", "Star Wars › Ultimate Collector Series") in falcon.facts and ("Retail price", "849,99 €") in falcon.facts
    assert json.loads(next(kw for url, kw in seen if "brickset" in url)["params"]["params"])["query"] == "Millennium Falcon"
    keys = {"consumer_key": "ck", "consumer_secret": "cs", "token_value": "tv", "token_secret": "ts"}
    bl = sources.lookup("bricklink", "75192", keys, t, "de")
    assert len(bl) == 1 and bl[0].title == "LEGO 75192-1 Millennium Falcon - UCS (2nd edition)" and bl[0].image_url == "https://img.bricklink.com/SL/75192-1.jpg"
    assert ("Weight", "13140 g") in bl[0].facts and ("Average price (new, sold)", "712,50 EUR") in bl[0].facts
    assert bl[0].url == "https://www.bricklink.com/v2/catalog/catalogitem.page?S=75192-1"
    auth = next(kw for url, kw in seen if "bricklink" in url)["headers"]["Authorization"]
    assert auth.startswith('OAuth realm=""') and 'oauth_consumer_key="ck"' in auth and 'oauth_token="tv"' in auth and "oauth_signature=" in auth
    assert sources._oauth1("GET", "https://x.example/a", {"b": "c d"}, "k", "s", "t", "u") != sources._oauth1("GET", "https://x.example/a", {"b": "c"}, "k", "s", "t", "u")
    with pytest.raises(sources.SourceError, match="address of this server"):
        sources.lookup("bricklink", "sw0001a", keys, t, "de")
    assert sources.lookup("bricklink", "Millennium Falcon", keys, t, "de") == []                 # numbers only
    fir = first("perenual", "fir", {"api_key": "k"})
    assert fir.title == "European silver fir" and ("Botanical name", "Abies alba") in fir.facts
    mate = first("opengtindb", "4029764001807", {"user_id": "400000000"})
    assert mate.title == "Club-Mate Original" and ("Category", "Getränke") in mate.facts
    assert sources.lookup("opengtindb", "Club-Mate", {"user_id": "1"}, t, "de") == []          # barcodes only
    assert sources.lookup("lcsc", "NE555", {}, t, "de") == []                                    # LCSC numbers only
    # the AI web search: its answer becomes a candidate with the datasheet; asked twice, searched once
    calls = []

    def web_lookup(query, language):
        calls.append(query)
        return ai.WebFacts(items=[ai.WebItem(title="NE555 Timer", manufacturer="TI", values=["Supply: 4.5–16 V", "nonsense"],
                                             datasheet_url="https://www.ti.com/lit/ds/symlink/ne555.pdf", page_url="https://www.ti.com/product/NE555")])
    monkeypatch.setattr(ai, "web_search_possible", lambda: True)
    monkeypatch.setattr(ai, "web_lookup", web_lookup)
    web = first("aiweb", "NE555", {})
    assert web.facts == [("Manufacturer", "TI"), ("Supply", "4.5–16 V")] and web.files[0][1].endswith("ne555.pdf")
    first("aiweb", "NE555", {})
    assert calls == ["NE555"]


def test_own_fact_sources_as_plugins(client, monkeypatch, tmp_path):
    from app import sources
    (tmp_path / "shelf.py").write_text(
        "from app.sources import Candidate, SourceError, get_json, source\n"
        "@source('zzshelf', 'Zz Shelf DB', 'Shelves by name.', name=True, secrets=[('token', 'from zz')])\n"
        "def lookup(query, settings, t, lang):\n"
        "    if not settings.get('token'):\n"
        "        raise SourceError('needs an API key')\n"
        "    data = get_json('https://zz.example/api', params={'q': query})\n"
        "    return [Candidate(source='zzshelf', ref=str(r['id']), title=r['name'], facts=[(t('Brand'), r['brand'])]) for r in data['rows']]\n")
    (tmp_path / "broken.py").write_text("raise RuntimeError('kaputt')\n")
    (tmp_path / "_helper.py").write_text("raise RuntimeError('never loaded')\n")
    (tmp_path / "taken.py").write_text("from app.sources import source\n"
                                       "@source('mouser', 'Again', 'x', name=True)\ndef f(*a):\n    return []\n")
    monkeypatch.setattr(sources, "PLUGIN_ERRORS", [])
    try:
        assert sources.load_plugins(tmp_path) == ["zzshelf"]
        assert [e.split(":")[0] for e in sources.PLUGIN_ERRORS] == ["broken.py", "taken.py"]
        assert sources.CATALOG["mouser"].name == "Mouser"                       # a plugin cannot replace a source
        import httpx

        class Reply:
            status_code = 200

            def json(self):
                return {"rows": [{"id": 7, "name": "IVAR 2x", "brand": "IKEA"}]}
        monkeypatch.setattr(httpx, "get", lambda url, **kw: Reply())
        con = db.connect()
        cid = con.execute("INSERT INTO collection(name) VALUES('Zzhome')").lastrowid
        con.commit(); con.close()
        client.post(f"/collections/{cid}/sources", data={"source": ["zzshelf"], "key_zzshelf_token": "tok"})
        page = client.get("/collections").text
        assert "Zz Shelf DB" in page and "broken.py: RuntimeError: kaputt" in page
        client.post("/collections/switch", data={"cid": str(cid), "back": "/"})
        client.post("/new", data={"kind": "thing", "name": "IVAR"})
        shelf = db.connect().execute("SELECT id FROM item WHERE name='IVAR'").fetchone()[0]
        page = client.get(f"/i/{shelf}/facts").text
        assert "IVAR 2x" in page and "IKEA" in page
        client.post(f"/i/{shelf}/facts", data={"source": "zzshelf", "ref": "7", "q": "IVAR", "take": ["fact:0"]})
        assert {p["name"]: p["value"] for p in db.props_of(db.connect(), shelf)}["Brand"] == "IKEA"
    finally:
        sources.CATALOG.pop("zzshelf", None)


def test_an_existing_draft_can_be_filled_by_the_ai_later(client, monkeypatch):
    import re
    from app import ai
    page = client.post("/assistant", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))]).text
    item_id = int(re.findall(r'/i/(\d+)/recognize', page)[0])               # left without "Finish"
    assert "Let the AI fill it in" not in client.get(f"/i/{item_id}").text   # no AI set up: no button
    seen = {}
    monkeypatch.setattr(ai, "enabled", lambda: True)

    def fake(images, language, text="", **kw):
        seen["n"], seen["text"] = len(images), text
        return ai.Recognition(kind="thing", compartments=0, contents="", name="Soldering iron", description="TS101",
                              quantity="1", visible_text="", search_terms=[], tags=[], values=[])
    monkeypatch.setattr(ai, "recognize", fake)
    page = client.get(f"/i/{item_id}").text
    assert "Let the AI fill it in" in page and "looks at the photo of the draft" in page
    r = client.post(f"/i/{item_id}/recognize", data={"finish": "1"})          # just the button: the photos it has
    assert r.status_code == 303 and seen["n"] == 1
    row = db.item(db.connect(), item_id)
    assert (row["name"], row["draft"]) == ("Soldering iron", 1)
    client.post(f"/i/{item_id}/recognize", data={"finish": "1", "text": "Pinecil"}, files=[("photo", ("b.jpg", JPEG, "image/jpeg"))])
    assert seen == {"n": 2, "text": "Pinecil"}                                 # another photo and a hint


def test_photos_of_a_new_item_can_be_turned_and_cut_before_saving(client):
    import uuid as _uuid

    from PIL import Image
    name = f"{_uuid.uuid4().hex}.png"
    img = Image.new("RGB", (40, 20), "white")
    img.putpixel((0, 0), (255, 0, 0))                      # red corner top left
    img.save(db.PHOTO_DIR / name)
    page = client.get("/new", params={"nocode": 1, "photo": name}).text
    assert f'data-pending-photo="{name}"' in page and 'id="photo-editor"' in page
    # a quarter to the right: 20 wide, 40 high, the red corner now top right; then the upper half
    r = client.post("/photos/pending/edit", data={"name": name, "turns": 1, "x": 0, "y": 0, "w": 1, "h": 0.5}).json()
    new = r["name"]
    assert new != name and not (db.PHOTO_DIR / name).exists()
    with Image.open(db.PHOTO_DIR / new) as out:
        assert out.size == (20, 20) and out.getpixel((19, 0))[:3] == (255, 0, 0)
    client.post("/new", data={"kind": "thing", "name": "Turned", "pending_photo": new})
    con = db.connect()
    thing = con.execute("SELECT id FROM item WHERE name='Turned'").fetchone()[0]
    assert con.execute("SELECT file FROM photo WHERE item_id=?", (thing,)).fetchone()[0] == new
    # a photo that belongs to an item, or a name from outside, is not touched here
    assert client.post("/photos/pending/edit", data={"name": new, "turns": 1}).status_code == 404
    assert client.post("/photos/pending/edit", data={"name": "../db.sqlite", "turns": 1}).status_code == 404


def test_containers_are_found_by_code_in_the_place_choosers(client):
    r = client.post("/new", data={"kind": "container", "name": "Red crate", "code": "AB7K"})
    crate = int(r.headers["location"].rsplit("/", 1)[1])
    client.post("/new", data={"kind": "thing", "name": "Screw", "parent_id": str(crate), "code": "AB7M"})
    # the chooser list carries the codes, the typing field takes the beginning of a code
    entry = next(e for e in client.get("/api/storage").json() if e["id"] == crate)
    assert entry["codes"] == ["AB7K"]
    assert [h["name"] for h in client.get("/api/search", params={"q": "ab7", "storage": 1}).json()] == ["Red crate"]
    assert [h["name"] for h in client.get("/api/search", params={"q": "AB7K", "storage": 1}).json()] == ["Red crate"]


def test_a_code_scanned_on_a_draft_puts_it_into_the_box(client):
    con = db.connect()
    new = lambda **f: int(client.post("/new", data=f).headers["location"].rsplit("/", 1)[1])
    plain = new(kind="container", name="Plain box", code="PB11")
    drawers = new(kind="container", name="Drawer cabinet", code="DC22")
    top = new(kind="compartment", name="Top drawer", parent_id=str(drawers))
    new(kind="compartment", name="Left part", parent_id=str(top))
    screw = new(kind="thing", name="Lone screw", code="LS33")
    draft = new(kind="thing", name="Mystery part", draft="1")
    page = client.get(f"/i/{draft}").text
    assert "data-draft-scan" in page and "data-code-scan" not in page and f'action="/i/{draft}/scanned"' in page
    # a box without compartments: straight in
    r = client.get(f"/i/{draft}/scanned", params={"code": "pb11"})
    assert r.headers["location"].startswith(f"/i/{draft}")
    assert con.execute("SELECT parent_id FROM item WHERE id=?", (draft,)).fetchone()[0] == plain
    # a box with compartments: the choice, the inner ones with their path
    page = client.get(f"/i/{draft}/scanned", params={"code": "kramkiste://X/DC22"}).text
    assert "Into Drawer cabinet itself" in page and "Top drawer › Left part" in page and f'value="{top}"' in page
    client.post(f"/i/{draft}/move", data={"target_id": str(top)})
    assert con.execute("SELECT parent_id FROM item WHERE id=?", (draft,)).fetchone()[0] == top
    # the code of a thing is no place; a free code becomes the draft's own
    client.get(f"/i/{draft}/scanned", params={"code": "LS33"})
    assert con.execute("SELECT parent_id FROM item WHERE id=?", (draft,)).fetchone()[0] == top
    page = client.get(f"/i/{draft}/scanned", params={"code": "FR44"}).text      # free: asks first
    assert "Code FR44 is still free" in page and f'action="/i/{draft}/scanned/box"' in page and not db.codes_of(con, draft)
    client.get(f"/i/{draft}/scanned", params={"code": "FR44", "own": "1"})
    assert db.codes_of(con, draft) == ["FR44"] and screw
    # or a new box with the code: the thing goes in; it stands where it is said
    client.post(f"/i/{draft}/scanned/box", data={"code": "nb55", "name": "Red box", "parent_id": str(drawers)})
    box = con.execute("SELECT item_id FROM code WHERE code='NB55'").fetchone()[0]
    assert db.item(con, box)["name"] == "Red box" and db.item(con, box)["parent_id"] == drawers
    assert con.execute("SELECT parent_id FROM item WHERE id=?", (draft,)).fetchone()[0] == box
    # with compartments: they are made and offered
    r = client.post(f"/i/{draft}/scanned/box", data={"code": "NB66", "compartments": "3"})
    assert r.headers["location"] == f"/i/{draft}/scanned?code=NB66"
    page = client.get(r.headers["location"]).text
    assert "Compartment 3" in page and "Into Container NB66 itself" in page
    assert "already in use" in client.post(f"/i/{draft}/scanned/box", data={"code": "NB66"}, follow_redirects=True).text
    # with a fact source in the collection, "Look up facts" sits next to "Let the AI fill it in"
    col = con.execute("SELECT collection_id FROM item WHERE id=?", (draft,)).fetchone()[0]
    client.post(f"/collections/{col}/sources", data={"source": ["openlibrary"]})
    page = client.get(f"/i/{draft}").text
    assert page.index(f'href="/i/{draft}/facts"') < page.index("data-draft-scan")
    client.post(f"/collections/{col}/sources", data={})


def test_compartments_and_names_sort_with_numbers_as_numbers(client):
    new = lambda **f: int(client.post("/new", data=f).headers["location"].rsplit("/", 1)[1])
    box = new(kind="container", name="Assorter", code="AS12")
    for n in range(1, 13):
        new(kind="compartment", name=f"Fach {n}", parent_id=str(box))
    draft = new(kind="thing", name="Loose part", draft="1")
    page = client.get(f"/i/{draft}/scanned", params={"code": "AS12"}).text
    shown = [page.index(f"Fach {n}<") for n in range(1, 13)]
    assert shown == sorted(shown)                          # 1, 2, … 10, 11, 12 as on the box page
    assert sorted(["Fach 10", "fach 2", "Fach 1"], key=db.natural_key) == ["Fach 1", "fach 2", "Fach 10"]
    for n in (10, 2, 1):
        new(kind="container", name=f"Kiste {n}")
    page = client.get("/inventory", params={"by": "container"}).text
    assert page.index(">Kiste 1<") < page.index(">Kiste 2<") < page.index(">Kiste 10<")


def test_scripts_of_the_scan_page_carry_the_version(client):
    # without it a phone's WebView keeps running an old scan.js after an update
    page = client.get("/scan").text
    assert "/static/scan.js?v=" in page and "/static/vendor/jsQR.js?v=" in page


def test_place_pickers_offer_scanning_the_box(client):
    r = client.post("/new", data={"kind": "thing", "name": "Movable"})
    thing = int(r.headers["location"].rsplit("/", 1)[1])
    page = client.get(f"/i/{thing}").text
    # no place yet: only "Set the place"; it fills the field, the quantity may still be typed
    assert page.count('data-scan="Scan the box"') == 1 and "data-scan-submit" not in page and "Set the place" in page
    box = int(client.post("/new", data={"kind": "container", "name": "Bin"}).headers["location"].rsplit("/", 1)[1])
    client.post(f"/i/{thing}/stock/add", data={"target_id": str(box), "quantity": "3"})
    page = client.get(f"/i/{thing}").text
    # one place: its row can be changed (⇄, moves right after the scan), and another place added
    assert page.count('data-scan="Scan the box"') == 2 and page.count("data-scan-submit") == 1
    assert "Add place" in page and 'summary>Move<' not in page


def test_move_an_amount_of_a_thing_to_another_place(client):
    con = db.connect()
    a = db.create(con, "container", "Tfa"); b = db.create(con, "container", "Tfb"); c3 = db.create(con, "container", "Tfc")
    t = db.create(con, "thing", "Tfscrews", a, "", "20 Stk"); con.commit()
    def places():
        it = db.item(con, t)
        return {it["parent_id"]: it["quantity"], **{r[0]: r[1] for r in con.execute("SELECT parent_id, quantity FROM stock WHERE item_id=?", (t,))}}
    page = client.get(f"/i/{t}").text
    assert f'formaction="/i/{t}/stock/transfer"' in page and "Move to this place" in page
    # 5 of 20 to a new place: 15 stay, the new place gets 5 with the unit
    client.post(f"/i/{t}/stock/transfer", data={"from_id": str(a), "target_id": str(b), "quantity": "5"})
    assert places() == {a: "15 Stk", b: "5 Stk"}
    # 3 more from a to b, a place it has already: added up
    client.post(f"/i/{t}/stock/transfer", data={"from_id": str(a), "target_id": str(b), "quantity": "3"})
    assert places() == {a: "12 Stk", b: "8 Stk"}
    # empty amount: the whole place b moves to c
    client.post(f"/i/{t}/stock/transfer", data={"from_id": str(b), "target_id": str(c3), "quantity": ""})
    assert places() == {a: "12 Stk", c3: "8 Stk"}
    # more than there is: everything; c joins a, which it has already
    client.post(f"/i/{t}/stock/transfer", data={"from_id": str(c3), "target_id": str(a), "quantity": "99"})
    assert places() == {a: "20 Stk"}
    r = client.post(f"/i/{t}/stock/transfer", data={"from_id": str(a), "target_id": str(b), "quantity": "viele"})
    assert "msg=" in r.headers["location"] and places() == {a: "20 Stk"}
    con.close()


def test_fill_in_an_existing_thing_with_new_information(client, monkeypatch):
    from app import ai
    con = db.connect()
    t = db.create(con, "thing", "Headphone amp", None, "Small board", "1")
    db.set_props(con, t, [("Supply", "12 V")]); con.commit()
    page = client.get(f"/i/{t}").text
    assert 'class="refill"' not in page                                       # nothing to do without AI or sources
    monkeypatch.setattr(ai, "enabled", lambda: True)
    asked = {}
    def fake(images, language, text="", **kw):
        asked.update(text=text, images=len(images))
        return ai.Recognition(kind="thing", compartments=0, contents="", name="Other name", description="AI text",
                              quantity="", visible_text="", search_terms=[], tags=["audio"], values=["Chip: TPA6120A2", "Supply: 15 V"])
    monkeypatch.setattr(ai, "recognize", fake)
    page = client.get(f"/i/{t}").text
    assert 'class="refill"' in page and 'name="finish" value="1"' in page
    client.post(f"/i/{t}/recognize", data={"finish": "1", "text": "the chip is a TPA6120A2"})
    assert "Headphone amp" in asked["text"] and "Supply: 12 V" in asked["text"] and "TPA6120A2" in asked["text"]
    it = db.item(con, t)
    assert it["name"] == "Headphone amp" and it["description"] == "Small board\n\nthe chip is a TPA6120A2"
    props = {p["name"]: p["value"] for p in db.props_of(con, t)}
    assert props == {"Supply": "12 V", "Chip": "TPA6120A2"}       # new values only, own ones stay
    # the words also go to "Look up facts" as the search
    col = it["collection_id"]
    client.post(f"/collections/{col}/sources", data={"source": ["openlibrary"]})
    page = client.get(f"/i/{t}").text
    assert f'formaction="/i/{t}/facts"' in page
    from app import sources
    seen = {}
    monkeypatch.setattr(sources, "find", lambda entries, q, t_, lang: (seen.update(q=q) or ([], [])))
    client.get(f"/i/{t}/facts", params={"text": "  TPA6120A2  amp "})
    assert seen["q"] == "TPA6120A2 amp"
    client.post(f"/collections/{col}/sources", data={})
    con.close()


def test_home_lists_the_one_changed_last_first(client):
    con = db.connect()
    old_box = db.create(con, "container", "Hlold box"); thing = db.create(con, "thing", "Hlthing"); new_box = db.create(con, "container", "Hlnew box")
    inner = db.create(con, "compartment", "Hlcomp", old_box)
    con.execute("UPDATE item SET updated='2001-01-01 00:00:00' WHERE id IN (?,?,?,?)", (old_box, thing, new_box, inner))
    con.execute("UPDATE item SET updated='2001-01-03 00:00:00' WHERE id=?", (new_box,))
    con.execute("UPDATE item SET updated='2001-01-02 00:00:00' WHERE id=?", (thing,))
    con.execute("DELETE FROM log WHERE item_id IN (?,?,?,?)", (old_box, thing, new_box, inner)); con.commit()
    page = client.get("/").text
    assert page.index("Hlnew box") < page.index("Hlthing") < page.index("Hlold box")
    db.log(con, inner, "edited", "x"); con.commit()              # a change inside the old box: it comes first
    page = client.get("/").text
    assert page.index("Hlold box") < page.index("Hlnew box") < page.index("Hlthing")
    con.close()


def test_web_addresses_in_texts_are_links(client):
    from app.web import _linkify
    out = str(_linkify('See https://example.com/a?b=1, or www.ti.com/lit/ds/tpa6120a2.pdf. <b>x</b>'))
    assert '<a href="https://example.com/a?b=1" target="_blank" rel="noopener noreferrer" title="https://example.com/a?b=1">https://example.com/a?b=1</a>, or' in out
    assert '<a href="https://www.ti.com/lit/ds/tpa6120a2.pdf"' in out and "tpa6120a2.pdf</a>. &lt;b&gt;x&lt;/b&gt;" in out
    assert ">reichelt.de/…/widerstand-10k-p12345.html</a>" in str(_linkify("https://www.reichelt.de/x/widerstand-10k-p12345.html"))
    assert '"><script>' not in str(_linkify('https://x.org/"><script>alert(1)</script>'))
    con = db.connect()
    t = db.create(con, "thing", "Lkamp", None, "Datasheet: https://www.ti.com/lit/ds/symlink/tpa6120a2.pdf (page 3)", "1")
    db.set_props(con, t, [("Source", "bought at shop.example.org/item/7 for 5 €")]); con.commit(); con.close()
    page = client.get(f"/i/{t}").text
    assert 'href="https://www.ti.com/lit/ds/symlink/tpa6120a2.pdf" target="_blank"' in page and "↗ ti.com/…/tpa6120a2.pdf" in page
    assert "bought at shop.example.org/item/7 for 5 €" in page              # no scheme, no www: plain text


def test_a_place_belongs_to_no_collection_even_when_its_kind_changes(client):
    from app import db
    con = db.connect()
    it = db.create(con, "thing", "Zzrollcontainer", None, "", "")
    assert db.item(con, it)["collection_id"]
    db.update(con, it, "place", "Zzrollcontainer", "", "")          # e.g. the AI recognised a place
    assert db.item(con, it)["collection_id"] is None
    db.update(con, it, "container", "Zzrollcontainer", "", "")      # and back: a box needs a collection
    assert db.item(con, it)["collection_id"]
    con.commit(); con.close()


def test_container_types_of_a_collection(client):
    con = db.connect()
    lego = con.execute("INSERT INTO collection(name) VALUES('Zzlego')").lastrowid
    con.commit()
    client.post("/collections/switch", data={"cid": str(lego), "back": "/"})
    new_id = lambda r: int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    old = new_id(client.post("/new", data={"kind": "container", "name": "Xt falcon"}))
    assert "By container" in client.get("/inventory?by=container").text
    # one type: it replaces the word container, for the containers that are there already too
    client.post(f"/collections/{lego}/types", data={"types": "Set | Sets"})
    assert "By Set (1)" in client.get("/inventory?by=container").text
    assert '<p class="muted">Set' in client.get(f"/i/{old}").text
    assert "New: Set" in client.get("/new?kind=container").text
    assert re.search(r'value="container"[^>]*> Set</label>', client.get("/new").text)
    # several types: one is chosen when creating and can be changed
    client.post(f"/collections/{lego}/types", data={"types": "Set | Sets\nBag | Bags"})
    page = client.get("/new?kind=container:Bag").text
    assert "New: Bag" in page and '<option value="container:Bag" selected>' in page
    bag = new_id(client.post("/new", data={"kind": "container:Bag", "name": "Xt spares"}))
    assert db.item(db.connect(), bag)["ctype"] == "Bag" and db.item(db.connect(), old)["ctype"] == "Set"
    assert '<p class="muted">Bag' in client.get(f"/i/{bag}").text
    listing = client.get("/inventory?by=container").text
    assert "By container (2)" in listing and '<span class="pill">Bag</span>' in listing
    client.post(f"/i/{bag}/edit", data={"kind": "container", "name": "Xt spares"})
    assert db.item(db.connect(), bag)["ctype"] == ""
    assert '<option value="container" selected>Set</option>' in client.get(f"/i/{bag}/edit").text
    # a renamed type takes its containers along; a thing has no type
    client.post(f"/i/{bag}/edit", data={"kind": "container:Bag", "name": "Xt spares"})
    client.post(f"/collections/{lego}/types", data={"types": "Set | Sets\nPouch"})
    assert db.item(db.connect(), bag)["ctype"] == "Pouch"
    client.post(f"/i/{bag}/edit", data={"kind": "thing", "name": "Xt spares"})
    assert db.item(db.connect(), bag)["ctype"] == ""
    # another collection keeps the plain word
    other = db.connect().execute("SELECT id FROM collection WHERE id!=?", (lego,)).fetchone()
    if other:
        client.post("/collections/switch", data={"cid": str(other[0]), "back": "/"})
        assert "By container" in client.get("/inventory?by=container").text


def test_parts_list_says_where_the_parts_lie(client, monkeypatch):
    from app import ai, bom
    assert bom.parse("10x resistor 10k\n100 nF capacitor\nLED red x3\n- 2 NE5532") == [
        {"qty": 10.0, "name": "resistor 10k", "refs": "", "mpn": ""}, {"qty": 1.0, "name": "100 nF capacitor", "refs": "", "mpn": ""},
        {"qty": 3.0, "name": "LED red", "refs": "", "mpn": ""}, {"qty": 2.0, "name": "NE5532", "refs": "", "mpn": ""}]
    rows = bom.parse('Reference,Value,Footprint,MPN\n"R1,R2,R3",10k,0805,\nU1,NE5532,DIP-8,NE5532P\n')
    assert [(r["qty"], r["name"], r["refs"], r["mpn"]) for r in rows] == [(3.0, "10k 0805", "R1,R2,R3", ""), (1.0, "NE5532 DIP-8", "U1", "NE5532P")]
    new_id = lambda r: int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    shelf = new_id(client.post("/new", data={"kind": "place", "name": "Xb shelf"}))
    box = new_id(client.post("/new", data={"kind": "container", "name": "Xb box", "parent_id": str(shelf), "code": "XB42"}))
    client.post("/new", data={"kind": "thing", "name": "Xbresistor 10k", "quantity": "4", "parent_id": str(box)})
    client.post("/new", data={"kind": "thing", "name": "Xbopamp NE5532", "quantity": "8", "parent_id": str(shelf)})
    page = client.post("/bom", data={"text": "10x Xbresistor 10k\n2x Xbopamp NE5532\n1x Xbopamp NE5532 SMD\n5x Xbnothing"}).text
    assert "4 parts: 1 in stock, 1 too few, 1 only similar, 1 missing." in page
    rows = re.findall(r'<div class="bom-row (\w+)">(.*?)</div>\s*(?=<div class="bom-row|</div>\s*<p|</div>\s*</main)', page, re.S)
    assert [r[0] for r in rows] == ["short", "ok", "similar", "missing"]
    assert "Xb shelf › Xb box" in rows[0][1] and "XB42" in rows[0][1] and "Xbresistor 10k</a>" in rows[0][1]
    # a CSV export as a file, and a photo read by the AI (it comes back as text to correct)
    csv_file = ("file", ("bom.csv", b"Qty;Value;Description\n2;NE5532;Xbopamp\n", "text/csv"))
    assert "1 parts: 1 in stock" in client.post("/bom", files=[csv_file]).text
    jpg = ("photo", ("a.jpg", b"\xff\xd8\xff" + b"0" * 64, "image/jpeg"))
    assert "needs the AI" in client.post("/bom", files=[jpg]).text
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "read_bom", lambda images, language: [{"quantity": "3", "name": "Xbresistor 10k", "reference": "R1 R2 R3"}])
    page = client.post("/bom", files=[jpg]).text
    assert "Qty;Name;Reference\n3;Xbresistor 10k;R1 R2 R3" in page and "1 parts: 1 in stock" in page and "R1 R2 R3</small>" in page
    assert "Parts list" in client.get("/bom").text and 'href="/bom"' in client.get("/").text


def _rsa_token(claims: dict, kid: str = "k1", key=None):
    """A Cloudflare Access style token (RS256) and the JWK of its key."""
    import base64

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    head = b64(json.dumps({"alg": "RS256", "kid": kid, "typ": "JWT"}).encode())
    body = b64(json.dumps(claims).encode())
    sig = key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
    pub = key.public_key().public_numbers()
    num = lambda n: b64(n.to_bytes((n.bit_length() + 7) // 8, "big"))
    return f"{head}.{body}.{b64(sig)}", {"kty": "RSA", "kid": kid, "n": num(pub.n), "e": num(pub.e)}, key


def test_sign_in_by_cloudflare_access(client, monkeypatch):
    import time as _time

    from app import proxyauth
    monkeypatch.setenv("CF_ACCESS_TEAM", "zzteam")
    monkeypatch.setenv("CF_ACCESS_AUD", "aud-123")
    monkeypatch.setenv("AUTH_CREATE_USERS", "")
    claims = {"aud": ["aud-123"], "email": "Bea@Example.org", "iss": "https://zzteam.cloudflareaccess.com",
              "exp": _time.time() + 600, "nbf": _time.time() - 5}
    token, jwk, key = _rsa_token(claims)
    fetched = []
    monkeypatch.setattr(proxyauth, "fetch_keys", lambda team: fetched.append(team) or {"keys": [jwk]})
    monkeypatch.setattr(proxyauth, "_KEYS", {})
    monkeypatch.setattr(proxyauth, "_KEYS_AT", 0.0)
    assert proxyauth.cloudflare_user(token) == "Bea@Example.org" and fetched == ["zzteam.cloudflareaccess.com"]
    # every part is checked: audience, issuer, time, signature, algorithm, another key
    for change in ({"aud": ["other"]}, {"iss": "https://evil.cloudflareaccess.com"}, {"exp": _time.time() - 600}, {"nbf": _time.time() + 600}):
        assert proxyauth.cloudflare_user(_rsa_token({**claims, **change}, key=key)[0]) == ""
    head, body, sig = token.split(".")
    forged_body = _rsa_token({**claims, "email": "admin@example.org"}, key=key)[0].split(".")[1]
    assert proxyauth.cloudflare_user(f"{head}.{forged_body}.{sig}") == ""
    assert proxyauth.cloudflare_user(f"{head}.{body}.{sig[:-4]}AAAA") == ""
    assert proxyauth.cloudflare_user(_rsa_token(claims)[0]) == ""                  # signed with an unknown key
    none_head = base64_url(json.dumps({"alg": "none", "kid": "k1"}))
    assert proxyauth.cloudflare_user(f"{none_head}.{body}.") == ""
    # in the app: an unknown e-mail gets no access, a user with this proxy login does; the session cookie loses
    plain = TestClient(client.app, follow_redirects=False)
    page = plain.get("/login", headers={"Cf-Access-Jwt-Assertion": token}).text
    assert "signed you in as Bea@Example.org" in page
    assert plain.get("/inventory", headers={"Cf-Access-Jwt-Assertion": token}).headers["location"] == "/login"
    con = db.connect()
    con.execute("INSERT INTO users(name,pw,locale) VALUES('bea','x','en')")
    con.commit()
    anna_id = con.execute("SELECT id FROM users WHERE name='anna'").fetchone()[0]
    bea_id = con.execute("SELECT id FROM users WHERE name='bea'").fetchone()[0]
    assert "Proxy login" in client.get("/settings").text
    client.post(f"/settings/users/{bea_id}/proxy-login", data={"proxy_login": "bea@example.org"})
    assert "belongs to another user" in unquote(client.post(f"/settings/users/{anna_id}/proxy-login", data={"proxy_login": "BEA@example.org"}).headers["location"])
    assert plain.get("/inventory", headers={"Cf-Access-Jwt-Assertion": token}).status_code == 200
    plain.cookies.set("CF_Authorization", token)
    settings = plain.get("/settings").text
    assert "Sign-in by proxy" not in settings                                    # bea is no administrator
    admin_view = client.get("/settings").text
    assert "Cloudflare Access signs users in" in admin_view and "without a proxy login (password sign-in)" in admin_view
    con.execute("UPDATE users SET admin=1 WHERE id=?", (bea_id,))
    con.commit()
    assert "signed in by the proxy as Bea@Example.org" in plain.get("/settings").text
    assert plain.post("/logout").headers["location"] == "/cdn-cgi/access/logout"
    assert client.post("/logout").headers["location"] == "/login"           # a password session: the normal way
    client.post("/login", data={"name": "anna", "password": "secret1"})
    con.execute("DELETE FROM users WHERE name='bea'")
    con.commit()


def base64_url(text: str) -> str:
    import base64
    return base64.urlsafe_b64encode(text.encode()).rstrip(b"=").decode()


def test_sign_in_by_a_header(client, monkeypatch):
    monkeypatch.delenv("CF_ACCESS_TEAM", raising=False)
    monkeypatch.setenv("AUTH_HEADER", "Remote-User")
    monkeypatch.setenv("AUTH_PROXY_SECRET", "s3cret")
    monkeypatch.setenv("AUTH_CREATE_USERS", "1")
    plain = TestClient(client.app, follow_redirects=False)
    # without the secret of the proxy the header counts for nothing
    assert plain.get("/inventory", headers={"Remote-User": "anna"}).headers["location"] == "/login"
    assert plain.get("/inventory", headers={"Remote-User": "anna", "X-Proxy-Secret": "wrong"}).headers["location"] == "/login"
    ok = {"X-Proxy-Secret": "s3cret"}
    assert plain.get("/inventory", headers={**ok, "Remote-User": "ANNA"}).status_code == 200      # login name, any case
    # an unknown user is created, not as administrator, with the proxy login kept
    assert plain.get("/settings", headers={**ok, "Remote-User": "carl.x@example.org"}).status_code == 200
    con = db.connect()
    row = con.execute("SELECT name, admin, proxy_login FROM users WHERE proxy_login='carl.x@example.org'").fetchone()
    assert tuple(row) == ("carl.x", 0, "carl.x@example.org")
    assert plain.get("/settings", headers={**ok, "Remote-User": "carl.x@example.org"}).status_code == 200
    assert con.execute("SELECT COUNT(*) FROM users WHERE proxy_login='carl.x@example.org'").fetchone()[0] == 1
    assert plain.post("/logout", headers={**ok, "Remote-User": "carl.x@example.org"}).headers["location"] == "/login"
    con.execute("DELETE FROM users WHERE name='carl.x'")
    con.commit()


def test_pinout_text_and_drawing():
    from app import pinout
    p = pinout.parse("package: DIP-8\n1: PB5 / RESET\n2: PB3\n3: PB4\n4: GND\n5: PB0 / MOSI\n6: PB1\n7: PB2 / SCK\n8: VCC")
    front = p.views["front"]
    assert [x.label for x in front.sides["left"]] == ["1", "2", "3", "4"]
    assert [x.label for x in front.sides["right"]] == ["8", "7", "6", "5"]          # up the right side
    assert not p.board and p.count == 8
    q = pinout.parse("package: QFN-8\n" + "\n".join(f"{i}: P{i}" for i in range(1, 10)))
    assert [x.name for x in q.views["front"].sides["pads"]] == ["P9"]                # the exposed pad lies on the face
    assert [x.name for x in q.views["front"].sides["top"]] == ["P8", "P7"]
    # a board with pins on both faces: edges and pads
    b = pinout.parse("package: board\n[left]\n5V\n29: GP29 / ADC3\n[right]\n0: GP0 / UART0 TX\n[bottom]\n13: GP13\n"
                     "[back pads]\nGP17\nGP18\n[back]\n[right]\nGP20")
    assert b.board and list(b.views) == ["front", "back"]
    assert [x.name for x in b.views["back"].sides["pads"]] == ["GP17", "GP18"]
    assert [x.name for x in b.views["back"].sides["right"]] == ["GP20"]
    assert b.views["front"].sides["left"][1].label == "29" and b.views["front"].sides["left"][1].functions == ["ADC3"]
    assert pinout.kind_of("GND", True)[0] == "ground" and pinout.kind_of("3V3", True)[0] == "power"
    assert pinout.kind_of("I2C0 SDA")[0] == "i2c" and pinout.kind_of("UART0 TX")[0] == "uart" and pinout.kind_of("flash")[0] == "other"
    svg = pinout.render(b, "RP2040-Zero <test>", {"back": "Rückseite"})
    assert svg.startswith("<svg") and "Rückseite" in svg and "&lt;test&gt;" in svg and "<script" not in svg
    assert pinout.parse("just words") is not None and pinout.parse("") is None
    # size, pitch, a first pin away from the corner, gaps in a row and parts on the board
    u = pinout.parse("package: board\nsize: 68.6 x 53.3 mm\npart: usb-b @ 0, 15\npart: jst BAT 6x4.5 @ bottom right\n"
                     "part: chip ATmega328P 35x7.5 @ center\n[top 18.8]\nD9\nD8\n- 0.6\nD7\n[back]\npart: button RESET @ 5, 5\n[pads]\nTP1")
    top = u.views["front"].sides["top"]
    assert u.size == (68.6, 53.3) and u.views["front"].start["top"] == 18.8 and [x.pos for x in top] == [0, 1, 2.6]
    assert [(x.kind, x.label) for x in u.views["front"].parts] == [("usb-b", ""), ("jst", "BAT"), ("chip", "ATmega328P")]
    assert u.views["front"].parts[1].size == (6.0, 4.5) and u.views["back"].parts[0].where == "5, 5"
    drawn = pinout.render(u, "Uno")
    assert 'width="648.2" height="503.6"' in drawn                     # 68.6 × 53.3 mm to scale
    assert "USB-B" in drawn and ">BAT<" in drawn and "68.6 × 53.3 mm" in drawn
    # every built-in pinout parses and is drawn; part numbers pick the package
    for e in pinout.LIBRARY:
        assert pinout.svg(e["text"], e["name"]).startswith("<svg"), e["name"]
    assert [e["name"] for e in pinout.match("ATMEGA328P-PU")] == ["ATmega328P (DIP-28)"]
    assert [e["name"] for e in pinout.match("ATmega328P-AU")] == ["ATmega328P (TQFP-32)"]
    assert pinout.match("RP2040-Zero")[0]["name"] == "RP2040-Zero" and not pinout.match("NE555")


def test_pinout_from_the_fact_search(client, monkeypatch):
    from app import sources
    con = db.connect()
    elec = con.execute("INSERT INTO collection(name) VALUES('Zzelectro')").lastrowid
    con.commit(); con.close()
    client.post(f"/collections/{elec}/sources", data={"source": ["pinouts"]})
    client.post("/collections/switch", data={"cid": str(elec), "back": "/"})
    client.post("/new", data={"kind": "thing", "name": "RP2040-Zero"})
    thing = db.connect().execute("SELECT id FROM item WHERE name='RP2040-Zero'").fetchone()[0]
    page = client.get(f"/i/{thing}/facts").text
    assert 'value="pinout"' in page and "data:image/svg+xml;base64," in page
    assert client.get(f"/i/{thing}/pinout.svg").status_code == 404
    r = client.post(f"/i/{thing}/facts", data={"source": "pinouts", "ref": "RP2040-Zero", "q": "RP2040-Zero", "take": ["pinout"]})
    assert r.status_code == 303
    text = db.item(db.connect(), thing)["pinout"]
    assert "[back]" in text and "part: usb-c @ top" in text and "GP29 / ADC3" in text
    assert 'id="pinout"' in client.get(f"/i/{thing}").text
    r = client.get(f"/i/{thing}/pinout.svg")
    assert r.headers["content-type"].startswith("image/svg+xml") and "GP17" in r.text and "default-src 'none'" in r.headers["content-security-policy"]
    # corrected by hand; text without pins is refused; empty removes it
    client.post(f"/i/{thing}/pinout", data={"text": "package: DIP-8\n1: A\n2: B"})
    assert db.item(db.connect(), thing)["pinout"].startswith("package: DIP-8")
    client.post(f"/i/{thing}/pinout", data={"text": "package: DIP-8"})
    assert db.item(db.connect(), thing)["pinout"].startswith("package: DIP-8\n1: A")
    client.post(f"/i/{thing}/pinout", data={"text": ""})
    assert db.item(db.connect(), thing)["pinout"] == ""
    # a part found at a distributor gets the built-in pinout that fits its part number
    found = sources.with_pinouts([sources.Candidate(source="mouser", ref="ATMEGA328P-PU", title="8-bit MCU")], lambda s, **k: s)
    assert "package: DIP-28" in found[0].pinout
    # it survives the trash
    client.post(f"/i/{thing}/pinout", data={"text": "1: X\n2: Y"})
    con = db.connect(); db.delete(con, thing); con.commit()
    tid = con.execute("SELECT id FROM trash ORDER BY id DESC").fetchone()[0]
    new = db.restore(con, tid); con.commit()
    assert db.item(con, new)["pinout"] == "1: X\n2: Y"


def test_ai_draft_gets_facts_name_and_pinout(client, monkeypatch):
    from app import ai, sources
    con = db.connect()
    elec = con.execute("INSERT INTO collection(name) VALUES('Zzelectro')").lastrowid
    con.commit(); con.close()
    client.post(f"/collections/{elec}/sources", data={"source": ["mouser"], "key_mouser_api_key": "k"})
    client.post("/collections/switch", data={"cid": str(elec), "back": "/"})
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="thing", compartments=0, contents="", name="Mikrocontroller im DIP-Gehäuse", description="Ein Chip",
        quantity="1", visible_text="ATMEGA328P-PU 1932", search_terms=["chip"], tags=[], values=["Pins: 28"]))
    monkeypatch.setattr(ai, "match", lambda f, c, l: ai.Match(verdict="new", item_id=0, reason="x"))
    asked = []

    def fake_mouser(query, settings, t, lang):
        asked.append(query)
        if "ATMEGA328P" not in query.upper():
            return []
        return [sources.Candidate(source="mouser", ref="ATMEGA328P-PU", title="Microchip ATMEGA328P-PU",
                                  facts=[("Manufacturer", "Microchip"), ("Pins", "28 (DIP)"), ("Flash", "32 kB")])]
    monkeypatch.setitem(sources.CATALOG, "mouser", sources.CATALOG["mouser"].__class__(
        **{**sources.CATALOG["mouser"].__dict__, "lookup": fake_mouser}))
    sources._CACHE.clear()
    jpg = ("photo", ("a.jpg", JPEG, "image/jpeg"))
    page = client.post("/assistant", files=[jpg]).text
    item_id = int(re.findall(r'/i/(\d+)/recognize', page)[0])
    client.post(f"/i/{item_id}/recognize", data={"finish": "1"})
    it = db.item(db.connect(), item_id)
    props = {p["name"]: p["value"] for p in db.props_of(db.connect(), item_id)}
    assert asked[0] == "ATMEGA328P-PU"                                     # the part number read on the chip first
    assert it["name"] == "Microchip ATMEGA328P-PU"                         # the name of the facts
    assert props["Flash"] == "32 kB" and props["Pins"] == "28"             # new values added, the AI's kept
    assert "package: DIP-28" in it["pinout"]
    # the AI's name can be taken back
    page = client.get(f"/i/{item_id}").text
    assert "Choose the name" in page and 'value="Mikrocontroller im DIP-Gehäuse"' in page and 'value="Microchip ATMEGA328P-PU" checked' in page
    client.post(f"/i/{item_id}/rename", data={"name": "Mikrocontroller im DIP-Gehäuse", "stay": "1"})
    assert db.item(db.connect(), item_id)["name"] == "Mikrocontroller im DIP-Gehäuse"
    assert "Choose the name" not in client.get(f"/i/{item_id}").text
    # "Recognise a thing": the form gets the name, the values and the pinout, saved with the thing
    sources._CACHE.clear()
    page = client.post("/identify", files=[jpg]).text
    assert 'value="Microchip ATMEGA328P-PU"' in page and "Flash: 32 kB" in page and 'name="pinout"' in page
    # nothing fits at the sources: the name of the AI stays, the built-in pinout is still found
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="thing", compartments=0, contents="", name="RP2040-Zero", description="", quantity="1", visible_text="",
        search_terms=[], tags=[], values=[]))
    page = client.post("/assistant", files=[jpg]).text
    other = int(re.findall(r'/i/(\d+)/recognize', page)[0])
    client.post(f"/i/{other}/recognize", data={"finish": "1"})
    it = db.item(db.connect(), other)
    assert it["name"] == "RP2040-Zero" and "[back]" in it["pinout"]


def test_pinout_read_from_a_picture(client, monkeypatch):
    from app import ai
    client.post("/new", data={"kind": "thing", "name": "Mystery board"})
    thing = db.connect().execute("SELECT id FROM item WHERE name='Mystery board'").fetchone()[0]
    monkeypatch.setattr(ai, "enabled", lambda: True)
    assert "Read a pinout picture" in client.get(f"/i/{thing}").text
    seen = {}

    def fake_read(images, language, hint=""):
        seen.update(n=len(images), hint=hint)
        return ai.PinoutReading(name="XIAO", pinout="package: board\nsize: 18 x 21 mm\npart: usb-c @ top\n[left]\nD0 / A0\nD1\n[right]\n5V\nGND")
    monkeypatch.setattr(ai, "read_pinout", fake_read)
    r = client.post(f"/i/{thing}/pinout/photo", files=[("photo", ("p.jpg", JPEG, "image/jpeg"))])
    assert r.status_code == 303 and "4%20pins" in r.headers["location"]
    con = db.connect()
    assert "size: 18 x 21 mm" in db.item(con, thing)["pinout"] and seen == {"n": 1, "hint": "Mystery board"}
    assert [f["name"] for f in db.attachments_of(con, thing)] == ["Pinout.jpg"]      # the picture stays
    assert "USB-C" in client.get(f"/i/{thing}/pinout.svg").text
    monkeypatch.setattr(ai, "read_pinout", lambda images, language, hint="": ai.PinoutReading(pinout=""))
    r = client.post(f"/i/{thing}/pinout/photo", files=[("photo", ("p.jpg", JPEG, "image/jpeg"))])
    assert "No%20pins" in r.headers["location"] and "size: 18 x 21 mm" in db.item(db.connect(), thing)["pinout"]


def test_new_draft_that_is_stored_already(client, monkeypatch):
    from app import ai
    r = client.post("/new", data={"kind": "place", "name": "Kiste Mikrocontroller"})
    box = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    r = client.post("/new", data={"kind": "thing", "name": "ESP32-S3 DevKitC-1 N16R8 Klon", "quantity": "2", "parent_id": str(box)})
    old = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="thing", compartments=0, contents="", name="ESP32-S3-DevKitC-1-N16R8 (2x USB-C)", description="Board",
        quantity="1", visible_text="", search_terms=["esp32", "devkitc"], tags=[], values=[]))
    offered = []

    def fake_match(found, candidates, language):
        offered.extend(h["id"] for h in candidates)
        return ai.Match(verdict="same", item_id=old, reason="Gleiches Board")
    monkeypatch.setattr(ai, "match", fake_match)
    page = client.post("/assistant", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))]).text
    draft = int(re.findall(r'/i/(\d+)/recognize', page)[0])
    r = client.post(f"/i/{draft}/recognize", data={"finish": "1"})
    assert "You%20have%20this%20already" in r.headers["location"] and offered == [old]
    page = client.get(f"/i/{draft}").text
    assert "You have this already:" in page and "ESP32-S3 DevKitC-1 N16R8 Klon" in page and "Kiste Mikrocontroller" in page
    # counted there: the stored one has one more, the draft goes to the trash
    r = client.post(f"/i/{draft}/known", data={"action": "add"})
    assert r.headers["location"].startswith(f"/i/{old}")
    con = db.connect()
    assert db.item(con, old)["quantity"] == "3" and db.item(con, draft) is None
    # the draft's old page (back button) leads to the thing it was counted at; its number is never given again
    r = client.get(f"/i/{draft}/facts")
    assert r.headers["location"].startswith(f"/i/{old}?msg=") and "counted" in unquote(r.headers["location"])
    r = client.post("/new", data={"kind": "thing", "name": "Another"})
    assert int(re.search(r"/i/(\d+)", r.headers["location"]).group(1)) > draft
    # only similar: the draft takes over the place (a thing of its own), or is counted there after all
    monkeypatch.setattr(ai, "match", lambda f, c, l: ai.Match(verdict="similar", item_id=old, reason="Auch ein Board"))
    page = client.post("/assistant", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))]).text
    other = int(re.findall(r'/i/(\d+)/recognize', page)[0])
    client.post(f"/i/{other}/recognize", data={"finish": "1"})
    page = client.get(f"/i/{other}").text
    assert "Something similar is there already:" in page and 'value="add"' in page
    assert re.search(r'class="primary" name="action" value="beside"', page)
    client.post(f"/i/{other}/known", data={"action": "beside"})
    assert db.item(db.connect(), other)["parent_id"] == box and db.item(db.connect(), old)["quantity"] == "3"
    monkeypatch.setattr(ai, "match", lambda f, c, l: ai.Match(verdict="same", item_id=old, reason="Gleiches Board"))
    # "a different one" keeps the draft and drops the hint
    page = client.post("/assistant", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))]).text
    draft = int(re.findall(r'/i/(\d+)/recognize', page)[0])
    client.post(f"/i/{draft}/recognize", data={"finish": "1"})
    client.post(f"/i/{draft}/known", data={"action": "keep"})
    assert "You have this already:" not in client.get(f"/i/{draft}").text and db.item(db.connect(), draft)


def test_facts_fit_only_real_part_numbers():
    from app import sources
    from app.routes import facts
    guide = sources.Candidate(source="ifixit", ref="1", title='MacBook Air 13" Late 2020 Screen Replacement')
    assert not facts.fits("2020", guide) and not facts.fits("Raspberry Pi Pico 2020", guide)
    part = sources.Candidate(source="mouser", ref="ATMEGA328P-PU", title="Microchip ATMEGA328P-PU")
    assert facts.fits("ATmega328P-PU", part) and facts.fits("Chip ATMEGA328P-PU 1932", part)
    # the marks printed next to the pins of a board are no part numbers
    assert facts.part_numbers("G G 3.3 R B11 B10 B1 B0 A7 PC13 BOOT1 BOOT0 RESET STM32 Y2 PWR GPIO21 TX0") == []
    assert facts.part_numbers("ATMEGA328P-PU 1932 NE555 N16R8") == ["ATMEGA328P-PU", "NE555"]
    family = sources.Candidate(source="mouser", ref="", title="STM32")
    assert not facts.fits("Blue Pill STM32F103C8T6 Mikrocontroller-Board", family) and facts.fits("STM32", family)


def test_scanned_thing_not_stored_becomes_a_draft_with_facts(client, monkeypatch):
    from app import ai
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="thing", compartments=0, contents="", name="RP2040-Zero", description="Kleines Board mit USB-C",
        quantity="", visible_text="RP2040-Zero", search_terms=["rp2040"], tags=["mikrocontroller"], values=["Flash: 2 MB"]))
    page = client.post("/scan/analyze", files={"photo": ("a.jpg", JPEG, "image/jpeg")}).text
    assert 'action="/scan/new"' in page and "This is not in the inventory yet." in page
    form = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', page.split('action="/scan/new"')[1].split("</form>")[0]))
    r = client.post("/scan/new", data=form)
    new = int(re.search(r"/i/(\d+)", r.headers["location"]).group(1))
    con = db.connect()
    it = db.item(con, new)
    assert it["draft"] == 1 and it["name"] == "RP2040-Zero" and it["quantity"] == "1" and "USB-C" in it["description"]
    assert {p["name"]: p["value"] for p in db.props_of(con, new)}["Flash"] == "2 MB" and "mikrocontroller" in db.tags_of(con, new)
    assert con.execute("SELECT file FROM photo WHERE item_id=?", (new,)).fetchone()[0] == form["photo"]
    assert "part: usb-c @ top" in it["pinout"]                                   # the built-in pinout came along
    assert "Finish draft" in client.get(f"/i/{new}").text


def test_pinouts_from_the_web(client, monkeypatch):
    """CircuitBase, esp32pin, Wokwi and the STM32 database become pinout texts; a board is only found by its name."""
    import time

    from app import pinout, sources
    from app import pinout_web as w
    now = time.time()
    monkeypatch.setattr(w, "_cache", {})
    cache = w._cache
    cache[w.CIRCUITBASE + "index.json"] = (now, {"boards": [
        {"slug": "uno", "name": "Arduino Uno R3", "manufacturer": "Arduino", "mcu": "ATmega328P", "canonicalUrl": "https://x/uno"},
        {"slug": "uno4", "name": "Arduino UNO R4 Minima", "manufacturer": "Arduino", "mcu": "RA4M1"}]})
    cache[w.CIRCUITBASE + "uno.json"] = (now, {"pins": [
        {"label": "SDA", "header": "digital_high", "pinNumber": 2, "mcuPin": "PC4",
         "capabilities": [{"type": "i2c", "subsystem": "TWI0", "signal": "SDA"}, {"type": "gpio"}]},
        {"label": "SCL", "header": "digital_high", "pinNumber": 1, "mcuPin": "PC5", "capabilities": []},
        {"label": "GND", "header": "power", "pinNumber": 1, "mcuPin": "GND", "capabilities": [{"type": "gnd"}]}]})
    found = w.circuitbase("Arduino Uno")
    assert [b["name"] for b in found] == ["Arduino Uno R3"]
    assert w.best("Arduino Uno R4", [("arduino-uno-r3", 3), ("arduino-uno-r4", 4)]) == [4]
    text = found[0]["text"]
    assert "[left]\nSCL: PC5\nSDA: PC4 / TWI0 SDA" in text and "[right]\nGND" in text and pinout.parse(text).count == 3

    cache[w.ESP32PIN_LIST] = (now, {"files": [{"name": "/contrib/boards/esp32-s3-zero.board.json"},
                                              {"name": "/contrib/boards/esp32-devkitc.board.json"}]})
    cache[w.ESP32PIN + "contrib/boards/esp32-s3-zero.board.json"] = (now, {
        "id": "esp32-s3-zero", "name": "Waveshare ESP32-S3-Zero", "baseChip": "esp32s3", "usbEdge": "top",
        "headers": {"left": [{"label": "5V"}, {"gpio": 1}], "right": [{"gpio": 16, "isSurfacePad": True}],
                    "bottom": [{"gpio": 45, "isBacksidePad": True}]},
        "overrides": {"1": {"label": "GP1"}}})
    cache[w.ESP32PIN + "contrib/boards/esp32-devkitc.board.json"] = (now, {"id": "esp32-devkitc", "name": "ESP32-DevKitC", "baseChip": "esp32", "headers": {}})
    cache[w.ESP32PIN + "src/data/chips/generated.ts"] = (now, 'export const S3_MINI_1_PINS: Pin[] = [\n'
                                                              '  { gpio: 1, names: ["GPIO1","TOUCH1","ADC1_CH0","FSPI"], x: 1 },\n]')
    assert w.esp32pin("ESP32 Entwicklungsboard") == [] and w.esp32pin("ESP32-S3 DevKitC") == []
    zero = w.esp32pin("Waveshare ESP32-S3-Zero mit USB-C")
    assert [b["name"] for b in zero] == ["Waveshare ESP32-S3-Zero"]
    text = zero[0]["text"]
    assert "GP1: GPIO1 / TOUCH1 / ADC1_CH0" in text and "FSPI" not in text and "[pads]\nGPIO16" in text and "[back]\n[bottom]\nGPIO45" in text

    cache[w.WOKWI_LIST] = (now, {"files": [{"name": "/boards/pi-pico/board.json"}, {"name": "/boards/pi-pico-w/board.json"},
                                           {"name": "/boards/wemos-s2-mini/board.json"}]})
    pins = ", ".join(f'"GP{i}": {{ "x": 1.6, "y": {2.4 + i * 2.54:.2f}, "target": "GP{i}" }}' for i in range(4))
    cache[w.WOKWI + "pi-pico/board.json"] = (now, '{ "name": "Raspberry Pi Pico", "width": 20.9, "height": 52.8, // the board\n'
                                                  f'"pins": {{ {pins}, "TP1": {{ "x": 10, "y": 30, "target": "GND" }}, '
                                                  '"VBUS": { "x": 19.3, "y": 2.4, "target": "power(5)" }, "GND.1": { "x": 19.3, "y": 7.48, "target": "GND" }, '
                                                  '"X": { "x": 19.3, "y": 9.0, "target": "" }, }, }')
    assert w.wokwi("Wemos D1 mini") == []
    pico = w.wokwi("Raspberry Pi Pico")
    assert [b["name"] for b in pico] == ["Raspberry Pi Pico"]
    text = pico[0]["text"]
    assert "size: 20.9 x 52.8 mm" in text and "[left 2.4]\nGP0\nGP1" in text and "[right 2.4]\nVBUS\n-\nGND" in text and "[pads]\nTP1" in text

    cache[w.STMDB_LIST] = (now, {"tree": [{"path": "data/STM32F103C8Tx.json"}, {"path": "data/STM32F103CBTx.json"}]})
    cache[w.STMDB + "STM32F103C8Tx.json"] = (now, {"names": {"rpn": "STM32F103C8", "name": "STM32F103C(8-B)Tx"}, "package": "LQFP48",
                                                    "silicon": {"core": "Arm Cortex-M3"}, "info": {"flash": 64, "ram": 20, "frequency": 72},
                                                    "pinout": [{"name": "PA9", "position": "30", "signals": ["USART1_TX", "GPIO"]},
                                                               {"name": "VBAT", "position": "1", "signals": []}]})
    assert w.stmdb("Blue Pill board") == []
    chip = w.stmdb("Blue Pill STM32F103C8T6")[0]
    assert chip["name"] == "STM32F103C8" and chip["text"] == "package: LQFP-48\n1: VBAT\n30: PA9 / USART1_TX"

    # as fact sources: name, values, the pinout and where it is from
    found = sources.lookup("circuitbase", "Arduino Uno", {}, lambda s, **k: s, "en")
    assert found[0].pinout and ("Pinout from", "CircuitBase (circuitbase.tech), CC BY 4.0") in found[0].facts
    assert sources.lookup("stmdb", "STM32F103C8T6", {}, lambda s, **k: s, "en")[0].facts[0] == ("Manufacturer", "STMicroelectronics")
    assert {"circuitbase", "esp32pin", "wokwi", "stmdb"} <= set(sources.CATALOG)


def test_pinout_double_rows():
    """A double row of pins: the second row of a side is [left inner] …, drawn a pitch further in."""
    from app import pinout
    text = ("package: board\nsize: 30 x 40 mm\n[right 4]\n2: 5V\n4: GND\n[right inner 4]\n1: 3V3\n3: GPIO2 / SDA\n"
            "[bottom 5]\n22: PA0\n24: PA2\n[bottom inner 5]\n23: PA1\n25: PA3")
    p = pinout.parse(text)
    sides = p.views["front"].sides
    assert [x.name for x in sides["right"]] == ["5V", "GND"] and [x.name for x in sides["right_in"]] == ["3V3", "GPIO2"]
    assert [x.label for x in sides["bottom_in"]] == ["23", "25"] and p.board
    svg = pinout.render(p)
    pads = re.findall(r'<circle cx="([\d.]+)" cy="([\d.]+)" r="5"', svg)
    mm = pinout.MM
    xs = {round(float(x)) for x, _y in pads}
    assert round(30 * mm - 9) in xs and round(30 * mm - 9 - 2.54 * mm) in xs        # the outer and the inner row
    ys = {round(float(y)) for _x, y in pads}
    assert round(40 * mm - 9) in ys and round(40 * mm - 9 - 2.54 * mm) in ys
    for name in ("5V", "3V3", "GPIO2", "SDA", "PA0", "PA1", "PA3"):
        assert f">{name}<" in svg
    # a header without size: the rows side by side, each place at the same height
    p = pinout.parse("package: header\n[left]\n1: 3V3\n3: GPIO2\n[left inner]\n2: 5V\n4: GND")
    pads = re.findall(r'<circle cx="([\d.]+)" cy="([\d.]+)" r="5"', pinout.render(p))
    rows = {}
    for x, y in pads:
        rows.setdefault(y, set()).add(x)
    assert len(rows) == 2 and all(len(v) == 2 for v in rows.values())


def test_box_tags_from_its_contents(client):
    """A box carries the tags most things in it have; they follow when things are sorted elsewhere, and one
    removed on the box's page stays away."""
    from app import db
    con = db.connect()
    box = db.create(con, "container", "Zzkiste A", None)
    comp = db.create(con, "compartment", "Fach 1", box)
    other = db.create(con, "container", "Zzkiste B", None)
    things = [db.create(con, "thing", f"Zzboard {i}", comp if i else box) for i in range(3)]
    for t in things:
        db.add_tags(con, t, ["mikrocontroller", "elektronik"])
    db.add_tags(con, things[0], ["usb"])                  # only one of three: not the box's
    con.commit()
    assert db.auto_tags_of(db.connect(), box) == ["elektronik", "mikrocontroller"]
    assert db.auto_tags_of(db.connect(), comp) == []    # compartments keep their names, not tags
    page = client.get(f"/i/{box}").text
    assert 'class="tag auto"' in page and ">mikrocontroller</a>" in page
    assert any(h["id"] == box for h in db.search(db.connect(), "mikrocontroller", None, True))
    assert db.tags_of(db.connect(), box) == []          # its own tags are untouched
    # sorted into another box: the tags go along
    con = db.connect()
    for t in things[:2]:
        db.move(con, t, other)
    con.commit()
    assert db.auto_tags_of(db.connect(), box) == [] and db.auto_tags_of(db.connect(), other) == ["elektronik", "mikrocontroller"]
    assert not any(h["id"] == box for h in db.search(db.connect(), "mikrocontroller", None, True))
    # removed on the page: stays away, the other stays
    client.post(f"/i/{other}/tags/remove", data={"tag": "elektronik"})
    con = db.connect()
    db.move(con, things[2], other)
    con.commit()
    assert db.auto_tags_of(db.connect(), other) == ["mikrocontroller"]
    # a tag the box has itself is not repeated
    client.post(f"/i/{other}/tags", data={"tags": "mikrocontroller"})
    assert db.auto_tags_of(db.connect(), other) == [] and db.tags_of(db.connect(), other) == ["mikrocontroller"]


def test_strip_labels_two_side_by_side(client):
    """A4 with two strips of 90 × 15 mm side by side: a strip format keeps its size for every layout, and an
    existing installation gets it once."""
    from app import db, labels
    con = db.connect()
    strip = dict(con.execute("SELECT * FROM label_format WHERE name=?", ("A4 cut sheet, 90 × 15 mm (2 × 18)",)).fetchone())
    assert (strip["cols"], strip["rows"], strip["width"], strip["height"]) == (2, 18, 90, 15)
    assert strip["margin_left"] * 2 + 2 * 90 == 210 and strip["margin_top"] * 2 + 18 * 15 == 297
    for layout in labels.LAYOUTS:
        assert labels.per_page(strip, layout) == 36
        assert labels.sheet_pdf(strip, [("ABCD", "Widerstände 10 kΩ, 0.25 W")], "HOME42", 0, layout).startswith(b"%PDF")
    # as a layout of its own: on any cut sheet two strips side by side, 36 on A4
    cut = dict(con.execute("SELECT * FROM label_format WHERE cut_lines=1 ORDER BY id").fetchone())
    packed = labels.pack(cut, "strip")
    assert (packed["cols"], packed["rows"], packed["width"], packed["height"]) == (2, 18, 90, 15)
    assert b"DYMO" in client.get("/labels/preview.svg?layout=strip&mark=k").content
    assert 'value="strip"' in client.get("/labels").text
    r = client.post("/labels/pdf", data={"format_id": str(cut["id"]), "pages": "1", "source": "new", "layout": "strip", "mark": "k"})
    assert r.content.startswith(b"%PDF")
    # deleted, it does not come back at the next start
    con.execute("DELETE FROM label_format WHERE id=?", (strip["id"],))
    con.commit()
    db.init()
    assert not db.connect().execute("SELECT 1 FROM label_format WHERE name=?", (strip["name"],)).fetchone()


def test_photo_of_a_stored_box_is_compared(client, monkeypatch):
    """A new photo of a box with things in it: what the photo shows is paired with what is stored, the grid is
    taken over, and only the ticked differences (moved, new, a label) are made; nothing is doubled."""
    from app import ai
    con = db.connect()
    box = db.create(con, "container", "Zzmikrokiste")
    comps = [db.create(con, "compartment", f"Fach {i}", box) for i in range(1, 5)]
    esp = db.create(con, "thing", "ESP32-C3 SuperMini Board", comps[0], "", "4")
    pico = db.create(con, "thing", "Raspberry Pi Pico", comps[1], "", "1")
    nano = db.create(con, "thing", "Arduino Nano", comps[2], "", "2")
    con.commit()
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="container", compartments=4, columns=2, rows=2, name="Mikrocontroller", description="", quantity="",
        contents="Compartment 1: 4x ESP32-C3 Super Mini\nCompartment 2 = Picos: Pi Pico\nCompartment 4: Arduino Nano; Zzdigispark",
        visible_text="", search_terms=[], tags=[], values=[]))
    asked = {}

    def reconcile(seen, stored):
        asked["seen"], asked["stored"] = seen, stored
        by_name = {"ESP32-C3 Super Mini": esp, "Pi Pico": pico, "Arduino Nano": nano}
        return {s["n"]: by_name[s["name"]] for s in seen if s["name"] in by_name}
    monkeypatch.setattr(ai, "reconcile", reconcile)
    r = client.post(f"/i/{box}/recognize", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))])
    assert "Compared" in unquote(r.headers["location"])
    con = db.connect()
    assert db.item(con, box)["grid"] == "2x2"                                       # the grid from the photo
    assert [s["compartment"] for s in asked["stored"]] == [1, 2]                  # the Nano was paired by its name
    assert {s["name"]: s["compartment"] for s in asked["seen"]} == {"ESP32-C3 Super Mini": 1, "Pi Pico": 2, "Zzdigispark": 4}
    assert con.execute("SELECT COUNT(*) FROM item WHERE kind='thing'").fetchone()[0] >= 3
    page = client.get(f"/i/{box}").text
    assert "Compared with the new photo" in page
    assert 'value="move:%d:%d" checked' % (nano, comps[2]) in page and 'value="new:4" checked' in page
    assert 'value="rename:%d" checked' % comps[1] in page and "2 things are where they are stored." in page
    # only what is ticked: the Nano moves, the Digispark is new, the label is not taken
    r = client.post(f"/i/{box}/proposal", data={"action": "apply", "pick": [f"move:{nano}:{comps[2]}", "new:4"]})
    assert "2 changes made" in unquote(r.headers["location"])
    con = db.connect()
    assert db.item(con, nano)["parent_id"] == comps[3] and db.item(con, comps[1])["name"] == "Fach 2"
    digi = con.execute("SELECT * FROM item WHERE name='Zzdigispark'").fetchone()
    assert digi["parent_id"] == comps[3] and digi["quantity"] == "1"
    assert con.execute("SELECT COUNT(*) FROM item WHERE name IN ('ESP32-C3 Super Mini', 'Pi Pico')").fetchone()[0] == 0   # nothing doubled
    assert "Compared with the new photo" not in client.get(f"/i/{box}").text


def test_box_compare_when_the_numbers_do_not_fit(client, monkeypatch):
    """A board across two cells is seen once; when most things sit in other compartments than stored, the numbers
    of the photo do not fit and nothing is ticked to move; new things are not ticked while stored ones went unseen."""
    from app import ai
    con = db.connect()
    box = db.create(con, "container", "Zzvariokiste")
    comps = [db.create(con, "compartment", f"Fach {i}", box) for i in range(1, 9)]
    a = db.create(con, "thing", "Zzboard A", comps[0]); b = db.create(con, "thing", "Zzboard B", comps[1])
    d = db.create(con, "thing", "Zzboard D", comps[2]); e = db.create(con, "thing", "Zzboard E", comps[3])
    con.commit()
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "recognize", lambda images, language, text="", **kw: ai.Recognition(
        kind="container", compartments=8, columns=4, rows=2, name="x", description="", quantity="", visible_text="",
        contents="Compartment 1: A\nCompartment 2: A\nCompartment 3: B\nCompartment 4: D\nCompartment 6: blue board",
        search_terms=[], tags=[], values=[]))
    monkeypatch.setattr(ai, "reconcile", lambda seen, stored: {s["n"]: {"A": a, "B": b, "D": d}[s["name"]] for s in seen if s["name"] in "ABD"})
    client.post(f"/i/{box}/recognize", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))])
    page = client.get(f"/i/{box}").text
    assert "Most things lie in other compartments" in page and 'value="photo"' in page
    assert 'value="move:%d:%d">' % (b, comps[1]) in page and 'value="move:%d:%d">' % (d, comps[2]) in page   # not ticked
    assert 'value="new:5">' in page and "Zzboard E" in page                     # the blue board might be E
    assert page.count('name="pick"') == 3                                        # A seen twice: once, in its place


def test_box_photo_takes_moved_dividers(client, monkeypatch):
    """The dividers were moved: the photo shows a compartment over two cells ("3+4") and things elsewhere.
    "Take the photo as it is" joins the cells (what lay in the other goes along) and moves every thing."""
    from app import ai, boxphoto
    assert boxphoto.split_spans("Fach 3+4: a\n  Fach 5+9 = Picos\nFach 6: b") == ("Fach 3: a\n  Fach 5+9 = Picos\nFach 6: b", {3: [3, 4]})
    con = db.connect()
    box = db.create(con, "container", "Zzvario")
    comps = [db.create(con, "compartment", f"Fach {i}", box) for i in range(1, 9)]
    db.set_grid(con, box, "4x2")
    names = ["Zznodemcu", "Zzpico", "Zznano", "Zzblue"]
    ids = [db.create(con, "thing", n, comps[i]) for i, n in enumerate(names)]
    con.commit()
    monkeypatch.setattr(ai, "enabled", lambda: True)
    asked = {}
    K = lambda w, *things, label="": ai.BoxCompartment(width=w, label=label, things=list(things))

    def box_rows(images, language, columns, rows, known, note=""):
        asked.update(columns=columns, rows=rows, known=known)
        return ai.BoxView(rows=[ai.BoxRow(compartments=[K(1), K(1), K(2, "Zznodemcu")]),
                                ai.BoxRow(compartments=[K(1, "Zzpico"), K(1, "Zznano"), K(2, "Zzblue")])])
    monkeypatch.setattr(ai, "box_rows", box_rows)
    monkeypatch.setattr(ai, "recognize", lambda *a, **k: (_ for _ in ()).throw(AssertionError("not asked")))
    monkeypatch.setattr(ai, "reconcile", lambda seen, stored: {})
    client.post(f"/i/{box}/recognize", files=[("photo", ("a.jpg", JPEG, "image/jpeg"))])
    assert asked == {"columns": 4, "rows": 2, "known": sorted(names)}
    page = client.get(f"/i/{box}").text
    assert "Compartments as on the photo" in page and "3+4, 7+8" in page and "Fach 3+4" in page and 'value="photo"' in page
    assert 'value="layout">' in page                                       # re-sorted: not ticked
    r = client.post(f"/i/{box}/proposal", data={"action": "photo"})
    assert "5 changes made" in unquote(r.headers["location"])
    con = db.connect()
    left = boxphoto.compartments(con, box)
    assert [k["name"] for k in left] == ["Fach 1", "Fach 2", "Fach 3", "Fach 5", "Fach 6", "Fach 7"]
    assert {k["name"]: k["cell"] for k in left}["Fach 3"] == "3,1,2,1" and {k["name"]: k["cell"] for k in left}["Fach 7"] == "3,2,2,1"
    where = {n: db.item(con, i)["parent_id"] for n, i in zip(names, ids)}
    by_name = {k["name"]: k["id"] for k in left}
    assert where == {"Zznodemcu": by_name["Fach 3"], "Zzpico": by_name["Fach 5"], "Zznano": by_name["Fach 6"], "Zzblue": by_name["Fach 7"]}


def test_move_a_thing_within_its_box(client):
    """In a box with compartments every thing has a button that opens the compartments; a tap moves it,
    also a second place of a thing, and the box page shows again."""
    con = db.connect()
    box = db.create(con, "container", "Zzschiebe")
    a, b = db.create(con, "compartment", "Fach 1", box), db.create(con, "compartment", "Fach 2", box)
    thing = db.create(con, "thing", "Zzschraube", a, "", "5")
    drawer = db.create(con, "container", "Zzlade")
    other = db.create(con, "thing", "Zzmutter", drawer, "", "1")
    db.add_stock(con, other, a, "3")
    con.commit()
    page = client.get(f"/i/{box}").text
    assert f'data-move-thing="{thing}" data-box="{box}" data-from="{a}"' in page and f'id="move-in-{box}"' in page
    r = client.post(f"/i/{thing}/stock/move", data={"parent_id": a, "target_id": b, "back": box})
    assert r.headers["location"].startswith(f"/i/{box}?msg=") and r.headers["location"].endswith("#contents")
    assert "Zzschraube → Fach 2" in unquote(r.headers["location"])
    client.post(f"/i/{other}/stock/move", data={"parent_id": a, "target_id": box, "back": box})
    con = db.connect()
    assert db.item(con, thing)["parent_id"] == b and db.item(con, thing)["quantity"] == "5"
    assert [tuple(r) for r in con.execute("SELECT parent_id, quantity FROM stock WHERE item_id=?", (other,))] == [(box, "3")]
    assert db.item(con, other)["parent_id"] == drawer
    own = client.get(f"/i/{thing}").text                                    # the same on the page of the thing
    assert "Move within the box" in own and f'id="move-in-{box}"' in own and f'data-from="{b}"' in own
    r = client.post(f"/i/{thing}/stock/move", data={"parent_id": b, "target_id": a})
    assert r.headers["location"].startswith(f"/i/{thing}?msg=") and db.item(db.connect(), thing)["parent_id"] == a
    assert "Move within the box" not in client.get(f"/i/{box}").text

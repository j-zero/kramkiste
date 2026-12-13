<p align="center">
  <img src="docs/logo.png" alt="Kramkiste: Because &quot;it's somewhere in the basement&quot; is not a storage system." width="720">
</p>

A small, self-hosted inventory for boxes, bags, sorting organizers and the things in them.
Stick a QR label on a box (or just give it a name), say what is inside, and find it again later:
*which box, which compartment, which shelf*.

- **One container, one SQLite file.** Photos are plain files next to it. Backup = copy `./data`.
- **No reverse proxy included.** It listens on plain HTTP on port 8000; put nginx or Apache in front.
- **AI is optional.** Everything works without it. With `ANTHROPIC_API_KEY` set, Claude can
  structure a description ("organizer, 8 compartments, linear pots 1k … 1M") and recognise a photo
  ("same part is already in box 19"). Every AI result lands in an editable form first.
- **Works on Android** in the browser or with the small app in `android/` (camera scan, photos).
- **Values with units** (`4k7`, `1000 Ohm`, `1/4"`) are searched by their number, things have free
  tags, and every user picks a colour theme.

## Screenshots

<p align="center">
  <img src="docs/images/item.png" alt="A pot organizer with eight compartments" width="49%">
  <img src="docs/images/search.png" alt="Search result with the full path" width="49%"><br>
  <img src="docs/images/home.png" alt="Home page with favorites and collections" width="49%">
  <img src="docs/images/label-sheet.png" alt="A4 cut sheet with QR labels and room for handwriting" width="49%">
</p>
<p align="center">
  <img src="docs/images/mobile.png" alt="The same pages on a phone" width="90%">
</p>

Every user picks a colour theme in the settings: Gruvbox Dark (default), Monokai, Dracula,
Catppuccin Mocha or Nord. The screenshots show demo data.

<p align="center">
  <img src="docs/images/themes.png" alt="A thing page in Gruvbox, Monokai, Dracula, Catppuccin and Nord" width="100%">
</p>

## Concepts

Everything is an *item* in one tree: **place** (room, shelf), **container** (box, bag, organizer),
**compartment** and **thing**. Containers can hold containers, any depth. A search hit shows its
full path: `Shelf A › Box 19 › Pot organizer › Compartment 2`.

*Codes*: a label carries a QR code and a short human-readable code (`F83G`). Codes are printed in
advance (blank sheets) and assigned later by scanning or typing them. A code can also be any
free text you type yourself (`HN-23` for "chicken, 23.10.16"); searching for text finds items by name.
*Collections* are separate areas in one database, for example *Electronics* and *Food*: their boxes,
things, tags, templates and shopping list are only seen in them, so the tag *resistor* never shows up
among the food. Only the places (rooms, shelves, the freezer) are shared. You always work in one
collection, chosen at the right of the top bar on every page; opening a thing of another collection
switches there. Each user can hide collections they don't use from that switch (*Settings ›
Collections*; one always stays).
The *extended search* ("All collections") looks into all of them and names the collection of each
hit, for what went into the wrong one; a thing's page moves it, with everything inside, to another
collection. Data from older versions without a collection goes into a new collection *General*.
Users have favorites.

*Sorts and pieces*: a thing is normally a sort ("pot 10k linear"); the same sort can lie in several
places, each with its own quantity. A thing with its own code or a value "Serial number" is one
particular piece instead: it lies in exactly one place, and two of them are never merged, so the
list tells them apart. Containers and places are always in one place only.

Contents are entered one line per item, indentation means "inside":

    Compartment 1: pot 1k linear
    Compartment 2: pot 10k linear; pot 20k linear
    Bag heat shrink
      3x heat shrink tube 6 mm red

## Working with it

**Everything is an object, and objects are linked.** A thing *lies in* a place (in several places
if you like, each with its own quantity), it *is a* kind of object described by a template, and it
can *belong to* any other object (accessory, spare part, project). Where something is added you
pick an existing object or create a new one; nothing is free text.

- **Container types.** A collection can name its containers: `Set | Sets` in a LEGO collection, or
  several types to choose from (*Collections › Container types*).
- **Parts list.** Paste a bill of materials, upload its CSV or photograph it, and get a list of which
  parts lie where, with what is short or missing (*Parts list* on the start page).
- **Templates.** A template lists the values of a kind of object with suggestions
  (`Resistance: 1 kΩ | 10 kΩ`), a name pattern (`Potentiometer {Resistance} {Curve}`) and what a new
  object starts with (kind, tags, compartments, contents). Change the template and everything made
  from it is renamed. Add an object from a template right in a compartment: pick the values, done.
- **Values.** Name, value and optional unit per row (`Resistance: 10 kΩ`); listed values of a template
  are fixed unless the field allows input. A web address becomes a link value. Every page can switch
  between the rows and a text view.
- **Units.** Values are kept in their main unit and written one way: `10k Ohm`, `10000 Ω` and `4k7`
  become `10 kΩ` and `4.7 kΩ`, and a search for `1000 Ohm` finds `1 kΩ`. Behind the unit a menu chooses
  the prefix (p … G). *Settings → Units* lists the units: add your own, say which take prefixes and
  which other spellings mean them (`Stück` for `Stk`); all values are read again after a change.
  A unit can be converted (`1 Zoll = 2.54 cm`; Zoll, ft, lb, oz and °F are there from the start):
  its values stay written as they are (`1/4 Zoll`), show the main unit next to them (`≈ 6.35 mm`) and
  are found by it within 1 % (`6.3 mm` finds `1/4"`).
- **Tags.** Things carry free tags, typed on their page, in the form or given by their template; the AI
  proposes some and reuses existing ones. A box gets the tags most things in it carry, by itself, and they
  follow when things are sorted elsewhere. (Categories of older versions became tags.)
- **Uncertain quantities.** A quantity can be a range (`10-12`) or about (`ca. 10`); − and + move it
  as a whole (`9-11`). Containers need no code: a name such as *Bag of chicken* is enough.
- **Fields per collection.** A collection can name fields every thing in it has (order number, plug,
  battery …, same notation as template fields); a thing's page shows them to fill in.
  A collection can also have *tables*: named columns such as *supplier | order number | URL* for electronics
  or *supplier | order number* for food; with *several rows allowed* a thing gets one row per supplier.
  A URL gets a link.
- **Lists for table columns.** *Settings › Lists* holds lists of choices such as *Suppliers*, one entry
  per line with an optional search address: `Reichelt | https://www.reichelt.de/index.html?ACTION=446&SEARCH={}`.
  A table column can then hold an entry of that list instead of free text (in the table editor, or
  written `Supplier @Suppliers`). `{}` takes the value of the next column (the order number), `{Column}`
  that of a named column: storing *Reichelt, RK09 10K* gives a link that searches it there, without
  copying any URL. Renaming a list renames it in the tables; values already entered are kept.
- **Template catalogue, export and import.** *From catalogue* offers ready-made templates for common electronic
  parts (resistor, pot, ceramic, film and electrolytic capacitor, LED, diode, transistor, IC, crystal, inductor),
  in the user's language and with drawings; a web address loads another catalogue. Templates export to a JSON
  file in the same format, which imports elsewhere or serves as a catalogue on the web.
- **Drawings from values.** A template can carry a drawing: SVG with placeholders that is filled from the values
  of each thing – colour bands of a resistor, the printed code of a capacitor (100 nF → 104), the marking of a
  pot (B10K) and so on. Examples for common parts come along, a live preview shows the result while editing.
  The drawing is rendered in a sandbox (no access to anything but the thing's values) and shown as a picture,
  so no script in it can run; nothing about resistors is built into the program.
- **Pinouts.** A microcontroller, chip or board gets its pin assignment drawn as a picture: pins in rows beside
  the body, each function in its own colour (supply, ground, GPIO, analog, SPI, I²C, UART …), pins on the
  bottom edge and pads on the face led out with lines, the underside as a second view. The pins come from the
  fact search – built in for common parts (ATmega328P, ATtiny85/84, STM32F103, Arduino Nano and Uno,
  Raspberry Pi Pico, RP2040-Zero, ESP32 DevKits, Wemos D1 mini, NodeMCU, the Raspberry Pi header), from the AI
  web search for anything else, the open collections CircuitBase, esp32pin, Wokwi boards and the STM32 chip
  database, or from a picture of a pinout the AI reads – and can be corrected as plain text
  on the thing's page. Boards with a size are drawn to scale with their connectors (USB, battery, Qwiic, DC),
  buttons, LEDs and chips.
- **Crop photos.** *Crop* shows only a part of a photo (drag a frame); the whole picture is kept and can be
  shown again, marks on the photo move along.
- **Files.** Datasheets, manuals, drawings and archives (PDF, pictures, ZIP/7z/RAR/tar…, up to 100 MB each)
  attach to any item; PDFs and pictures open in the browser. They go to the trash with the item and are part
  of the full backup.
- **Booking in plain words.** On *Ask*, "took two 10k lin pots" or "5 more AA batteries" makes the AI
  propose the booking (thing, place, quantity before and after); one tap on *Book* carries it out.
- **Mass editing.** In the inventory lists and the search, *Select* puts a box in front of every entry
  (*All shown* takes what the filters leave); one form then changes collection, tags or place
  of all of them; only what is filled in changes.
- **Search suggestions.** While typing in the search the matching things appear with photo, place and
  quantity (`Potentiometer 5k`).
- **Compartments and grids.** A box shows its compartments as a grid (`8x4`), with pieces / different
  things per cell. Compartments can be renamed in the grid, merged, split and swapped. With the AI a
  photo of a box creates its compartments and takes printed labels as their names; the things the AI
  believes to see are only proposed and added with one button. On a phone the grid fits the width;
  its size (`8x4`, rotate) is set under *Change the grid*. The contents below fold away, and each
  compartment opens its add field with *+ Add*, so a box with 32 compartments stays a short list.
- **Tree and shelf view.** *Inventory → By place* shows everything as a tree; tap ⇅ on an entry and
  then the place it belongs to (or drag it on a computer). A place can be set up as a shelf with
  slots (`4x5`) in which its boxes are rearranged by tapping or dragging.
- **Marks on photos.** On any photo you can tap where a box or thing is. Its page then shows the photo
  with a pin; a thing that is not marked itself shows the nearest marked box or place above it, so
  marking the boxes on a photo of the shelf is enough.
- **Copy.** A container, compartment or place is copied with its compartments, grid, tags and
  values, without code and photos; optionally the things inside also lie in the copy.
- **Drafts and series mode.** A photo or a few words create a draft at once, so you can start on
  the phone and finish on the PC. In series mode (start it on a box) every photo becomes a draft
  in that box without questions in between. The drafts page is a table: name, kind, quantity,
  template and place per row, saved and finished together.
- **Scan.** QR labels, barcodes (a known barcode opens its thing, an unknown one can be remembered
  on a thing or start a new one) and, with the AI, *Analyze*: a photo is recognised, its text is
  read and the inventory says whether it is already there. An unused code asks whether a container
  (default) or a thing is made. In the form *New* the label of the place can be scanned: a free code
  becomes a new container, and the next item starts there too.
- **Search.** Every word must match the item or a place above it, and at least one the item itself.
  Check buttons narrow the hits to things, containers or places, the tags below to the tags of the
  hits. *By template* lists the things of a template and offers its values as check buttons
  (10 kΩ, B (lin) …), alone or together with the words.
- **Place hints.** A thing without a place shows where similar things (same template, similar name)
  lie; one tap puts it there.
- **Quantities, running low and shopping lists.** +/- on the thing and directly in the contents list of a box.
  Every collection has its own *shopping list*. Below its entries, *Running low* proposes the things of the
  collection below their minimum (with how many are missing) and those that will get there within 30 days
  if they are taken out as fast as in the last 90 days (from the − buttons); the proposals narrow to
  templates and tags (only the resistors). Nothing lands on the list by itself: the cart button there
  (with the missing quantity) or on a thing's page puts it there, free text goes in with the field on
  top. Entries are ticked off when bought, bought ones are cleared, the open ones copy as text.
- **Ask.** With the AI: "Do I still have 10k pots, and where?" is answered from the inventory. The
  search field on the start page spans the width; *Search* (magnifier) and *Ask* (speech bubble)
  sit in it as icons.
- **History and trash.** Every change is logged with user and time. Deleted items stay in the
  trash for 30 days, with everything that was inside them.
- **Photos.** A photo opens in an overlay, can be turned and made the main photo (shown in lists and on
  the page of a box). In the overlay two fingers (or the mouse wheel, or a double tap) zoom, one finger
  moves the zoomed photo and a swipe goes to the next one; this also works in the Android app, whose
  WebView has no zoom of its own.
- **Export and backup.** CSV and JSON export of the whole inventory; a copy of the database is
  written to `data/backups` every day (the last 14 are kept), and Settings offers a full backup
  (database and photos) as one zip file.
- **Log file.** Changes and errors are written to `data/kramkiste.log`.
- **Fact sources.** Each collection chooses where its things are looked up (*Collections › Fact sources*):

  | Source | Finds by | Gives | Key |
  |---|---|---|---|
  | Open Food Facts | barcode, name | brand, net quantity, nutrition table per 100 g, Nutri-Score, allergens, ingredients, photo | – |
  | Open Pet Food Facts, Open Beauty Facts, Open Products Facts | barcode | pet food, cosmetics, other products: brand, ingredients, photo | – |
  | Open EAN Database (opengtindb.org) | barcode | German products: name, brand, category | free user id |
  | UPCitemdb | barcode | name, brand, model, photo of all kinds of products (100 lookups a day) | – |
  | Mouser | part number, name | manufacturer, values, **datasheet PDF**, photo | free API key |
  | DigiKey | part number, name | manufacturer, parameters, **datasheet PDF**, photo | free client id + secret |
  | Nexar (Octopart) | part number, name | specs, **datasheet**, photo from all distributors (1000 parts a month free) | client id + secret |
  | LCSC | LCSC number (C14663) | values, **datasheet PDF**, photo | – |
  | Pinouts (built in) | name, part number | **pinout** of common microcontrollers and boards, also for parts found at other sources | – |
  | CircuitBase | board name | **pinout** with every pin function (about 20 boards, CC BY 4.0) | – |
  | esp32pin | board name | **pinout** of ESP32/ESP8266 boards with GPIO functions | – |
  | Wokwi boards | board name | **pinout** with the place of every pin, to scale | – |
  | STM32 chips | part number (STM32F103C8T6) | **pinout** by package, core, flash, RAM, clock | – |
  | Open Library | ISBN, title | author, publisher, year, pages, cover | – |
  | Discogs | barcode, title | records and CDs: label, year, format, genre, cover | free token |
  | TMDB | title | films and series: year, plot, poster | free API key |
  | Rebrickable | set number, name | LEGO sets: year, parts, picture | free API key |
  | Rebrickable (parts and minifigures) | part number, name | single LEGO parts and minifigures: BrickLink number, picture | free API key |
  | Brickset | set number, name | LEGO sets: theme, year, parts, minifigures, age, retail price, barcode, picture | free API key |
  | BrickLink | set, part or minifigure number (75192, 3001, sw0001a) | name, year, weight, average price (new, sold), picture | seller account: 4 OAuth keys, token bound to the server's address |
  | Perenual | name | plants: botanical name, watering, light, picture | free API key |
  | iFixit | name | repair guides and teardowns (as links) | – |
  | Wikidata | name, barcode | kind, manufacturer, since when, website, Wikipedia, picture | – |
  | AI web search | anything | the AI (Claude or Gemini) searches the web: facts, datasheet or manual, picture | the AI's key |

  Keys are stored per collection and never shown again. Answers are kept for 15 minutes, so taking
  over a hit does not search again. **Own sources:** a Python file in `data/sources/` with an
  `@source(…)` function is loaded at start, see [docs/SOURCES.md](docs/SOURCES.md) and the example
  [contrib/sources/wikipedia.py](contrib/sources/wikipedia.py).

  *Look up facts* on a thing asks them by its barcode (else its name); you tick what is taken over:
  name, description, each value, tags, the photo, datasheets (attached as files) and the link to the
  source. A scanned barcode that is not in the inventory yet is looked up at the sources of all
  collections; *Create with these facts* fills in the new thing and suggests the collection whose
  source found it. Pictures and files are fetched only from addresses on the internet.
- **Suggested collection.** A new thing (typed, recognised on a photo, scanned) is offered for the
  collection that holds the most similar things ("pizza" → food), or the one whose source knew the
  barcode. It can be changed on the form; inside a box the box's collection wins.

## Run

    podman build -t kramkiste -f Containerfile .
    podman run -d --name kramkiste -p 127.0.0.1:8000:8000 -v ./data:/data:Z \
      -e BASE_URL=https://kram.example.org kramkiste

or `cp .env.example .env && podman compose up -d --build` with the included `compose.yaml`.
Open the page; the first account becomes the administrator. Check the instance ID under
*Settings* **before** printing labels, because it is in every QR code.

**[INSTALL.md](INSTALL.md)** describes the installation step by step: Podman Compose, a systemd
service with Quadlet (`contrib/podman/kramkiste.container`), HTTPS behind a reverse proxy, updates,
backups and troubleshooting.

Without a container: `pip install -r requirements.txt && DATA_DIR=./data uvicorn app.main:app`.

## Reverse proxy

The camera needs **HTTPS** on the phone. Pass the usual forwarded headers.

nginx:

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        client_max_body_size 20m;
        proxy_read_timeout 120s;
    }

Apache (`mod_proxy`, `mod_proxy_http`, `mod_headers`):

    ProxyPreserveHost On
    RequestHeader set X-Forwarded-Proto "https"
    ProxyPass / http://127.0.0.1:8000/
    ProxyPassReverse / http://127.0.0.1:8000/
    LimitRequestBody 20971520

## Sign-in by proxy

Behind a proxy that signs people in, Kramkiste takes the user from it, without a second password.
The password sign-in keeps working (for anyone who comes without the proxy's sign-in). Step by step
for Cloudflare Tunnel + Access, Authelia, authentik and oauth2-proxy:
[docs/SIGN-IN-BY-PROXY.md](docs/SIGN-IN-BY-PROXY.md).

**Cloudflare Access** (with a Cloudflare Tunnel or a proxied DNS record):

    CF_ACCESS_TEAM=myteam              # myteam.cloudflareaccess.com
    CF_ACCESS_AUD=4714c1358e65…        # Access › Applications › your app › Overview › Application Audience (AUD) Tag

Every request carries a token signed by Cloudflare; Kramkiste checks signature, audience, issuer and
time against the team's public keys, and takes the e-mail as the user. A forged header does not get
in, even past Cloudflare. *Sign out* goes to `/cdn-cgi/access/logout`.

**Any other proxy** (Authelia, authentik, oauth2-proxy, Caddy `forward_auth`, nginx `auth_request` …):

    AUTH_HEADER=Remote-User            # the header with the user name or e-mail
    AUTH_PROXY_SECRET=long-random-text # optional: the proxy also sends X-Proxy-Secret with this value
    AUTH_LOGOUT_URL=https://auth.example.org/logout   # optional: where Sign out leads

This header is believed as it comes. The proxy must overwrite it on every request, and Kramkiste must
be reachable only through the proxy (`BIND=127.0.0.1`), or use `AUTH_PROXY_SECRET`, e.g. in nginx
`proxy_set_header X-Proxy-Secret "long-random-text";`.

**Who is who.** A proxy user is the Kramkiste user whose login name or *proxy login* (Settings ›
Users, e.g. the e-mail) equals the value. With `AUTH_CREATE_USERS=1` unknown users are created
(not as administrators; on an empty system the first one is). Settings shows the administrator
which login the current request brought.

**Android app and API.** The app first reads `/instance.json`, and other programs call `/api/v1`
with their own keys: let those paths past the proxy's sign-in (Cloudflare: an Access policy with the
action *Bypass* for `/instance.json` and `/api/*`).

## Labels

*Labels* creates a PDF: blank sheets in advance, labels for existing items, or reprints of unused
codes. Formats are millimetre-exact and editable; included are A4 cut-out sheets (with cut lines)
and some common Avery/Herma sheets, plus single-label printer sizes. Define your own in the UI.
Print at 100 %. Use *positions already used* to continue a half-used sheet.

## QR codes and instances

A QR code contains only `kramkiste://INSTANCE/CODE`, for example `kramkiste://K7M2PX/F83G`: no
web address, so a stranger who scans a label learns nothing about your server. Every instance
has its own ID (Settings, admin). That way one phone can use several instances (home, work,
another household): the app keeps a list of name, address and ID, and a scanned code opens the
instance with the matching ID. The web app's scan page and the typed code field understand the
same format (and plain codes).

An instance can take over the IDs of an old one (*Settings*, admin: "IDs taken over"), so labels
printed for a previous installation keep working.

## Versions

The release number is in `app/RELEASE` and shown in the footer next to the commit; releases are
tagged `v0.1`, `v0.2` … `/instance.json` returns it as `release`. What changed is in [CHANGELOG.md](CHANGELOG.md).

## Android app

`android/` is a small WebView shell (no dependencies, Java, Android 10+). It stores your
instances, lets the web page use the camera (scanning, photos), opens `kramkiste://` links from
any camera app and shows label PDFs in a PDF viewer.

```
cd android && echo "sdk.dir=$HOME/Android/Sdk" > local.properties
gradle assembleDebug        # app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

On first start enter a name, the address of your server and the instance ID. Long press an
instance in the list to remove it.

Scanning inside the app uses Google's code scanner, so it works on plain `http://` too, where a
browser (and a WebView) refuses camera access. In a normal browser the scan page needs `https://`;
without it, it offers "take a photo of the code" and reads the QR code from the picture. On first
start only the address is needed, the app reads the instance ID from `/instance.json` itself.

Three layouts: **with room for handwriting** (small QR code, code beside it, ruled lines below),
**compact** (code directly below the QR code, nothing else) and **QR code only**. By default a
small **K** sits in the middle of every QR code, so a glance tells a Kramkiste code from any other.
The codes use the highest QR error correction, so they stay readable with the K in place
(checked with a decoder on all layouts, down to 38 × 21 mm labels).

## API

Other programs (Home Assistant, scripts) use Kramkiste through a JSON API under `/api/v1`, signed in with an
access key: *Settings › Access keys* makes one (shown once, only its hash is stored, can be revoked) and
optionally binds it to a collection. Send it as `Authorization: Bearer kk_…`. Every request works in one
collection: `?collection=` (id or name), else the key's, else the one the user works in.

| Request | Does |
|---|---|
| `GET /api/v1/me`, `GET /api/v1/collections` | the user, the collection worked in, all collections |
| `GET /api/v1/search?q=&kind=&everything=` | items by words, code or value (`everything=true`: all collections) |
| `GET /api/v1/items/{id}` | one item with places, quantities, values, tags, codes, contents |
| `POST /api/v1/items/{id}/quantity` `{"delta": -2, "place_id": 12}` | take out or put in |
| `GET/POST /api/v1/shopping`, `PATCH/DELETE /api/v1/shopping/{id}` | the collection's shopping list |
| `GET /api/v1/low` | running low and soon empty |
| `GET /api/v1/lookup?q=` | a barcode or name at the fact sources of the collection, with a suggested collection |
| `POST /api/v1/ask` `{"q": "…"}` | the AI's answer as plain text (to read out) and with links; bookings only proposed |

Errors come as `{"error": "…"}` with a status (401 without a valid key, 404, 400 …).


## AI (optional)

Three kinds of providers; the key that is set chooses one (or `AI_PROVIDER`):

| Provider | Set | Model (`AI_MODEL`) |
|---|---|---|
| **Claude** (Anthropic) | `ANTHROPIC_API_KEY` | default `claude-opus-5-5`; any vision-capable Claude model |
| **Google Gemini** (has a free tier) | `GEMINI_API_KEY` from Google AI Studio | default `gemini-3.6-flash` |
| **OpenAI-compatible server**: LocalAI, Ollama, OpenClaw, OpenRouter, LM Studio, OpenAI | `AI_BASE_URL` (e.g. `http://localai:8080/v1`), `AI_API_KEY` if the server wants one | required, as the server names it (OpenClaw: `openclaw/default` or `openclaw:<agent>`) |

| Variable | Default | |
|---|---|---|
| `AI_PROVIDER` | by the key | `anthropic`, `gemini` or `openai` |
| `AI_EFFORT` | `low` | Claude only: `low` … `max` |
| `AI_TIMEOUT` | `180` | seconds to wait for Gemini and OpenAI-compatible servers (local models can be slow) |

Gemini and the OpenAI-compatible servers are asked for answers in a JSON schema; a server that does not
know that gets the schema in the instructions, and an answer that does not fit is sent back once.
For photos the model has to understand images (e.g. a vision model in LocalAI or Ollama). Small local
models handle the questions and the structure of descriptions better than photo recognition.
OpenClaw serves its chat completions endpoint only after `gateway.http.endpoints.chatCompletions.enabled`
is switched on; its gateway token is the `AI_API_KEY`.

Photo flow: photo → recognised name/details/text → candidates from your inventory → "already
stored here" / "similar things are here" / "new" → editable form → save. Photos are sent to the
API only when you use *Photo* with AI enabled.

## Languages

The code and all source texts are English. `app/locales/*.json` map English text to a translation;
each user picks a locale in *Settings*, and the AI answers in that locale's style. Included:
`de` (du), `de-sie` (Sie, only the differing sentences on top of `de`), `de-kinder` (simple language
for children, on top of `de`). To add a language, copy a file, set `_name`, `_ai_language`
(and optionally `_base`), and translate; missing entries fall back to English.
`python tools/check_locales.py` fails if a source text is missing from `de.json`.

## Development

`tools/deploy.sh` runs the checks and tests, pushes and deploys to a podman host; it stops at the
first failing test. Its settings live in `.deploy.env` (see the script).

    pip install -r requirements-dev.txt && pytest

## License

MIT, see [LICENSE](LICENSE). The bundled jsQR scanner library is Apache-2.0, see
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

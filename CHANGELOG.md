# Changelog

## Unreleased

### Move within a box
- On the page of a box with compartments every thing has a ⇄ button: it shows the compartments as laid out in
  the box (empty ones dashed), a tap moves the thing there; also "loose in the box" or somewhere else.
- The page of a thing that lies in such a box has "Move within the box" at that place, which opens the same
  compartments.

### Box photo compared
- A new contents photo of a box with compartments is compared with what is stored. For a box with a grid the
  AI describes it row by row: every compartment from left to right with its width in cells (the widths of a
  row add up), its label and what lies in it, using the names of the things stored there when it is sure.
- The box page lists the differences to tick: the layout (cells joined or split, as dividers were moved),
  moved things, new things, the label of a compartment; things not seen are only listed, nothing is deleted.
  Only the ticked changes are made, nothing is doubled.
- When most things lie in other compartments than stored, nothing that moves is ticked; "Take the photo as it
  is" takes the layout and every move at once. Joined cells become one compartment (what lay in the others
  goes along), new ones are made for split cells.
- A box with compartments but no grid takes the grid from the photo, when the counts agree.

### Pinouts
- Microcontrollers, chips and boards show their pin assignment as a picture: name next to the pin,
  functions in columns, coloured by kind, a legend below. Pins on the bottom and top edge and pads on the
  face are led out with lines; the underside is a second view ([back]).
- The pins come from the fact search: the new built-in source *Pinouts* (ATmega328P in DIP and TQFP,
  ATtiny85/84, STM32F103C8, Arduino Nano and Uno, Raspberry Pi Pico, RP2040-Zero, ESP32 DevKitC and
  DevKit V1, Wemos D1 mini, NodeMCU, Raspberry Pi header), the AI web search for other parts, and parts found
  at Mouser, DigiKey and others get the built-in pinout that fits their part number.
- Boards are drawn to scale ("size: 18 x 23.5 mm", pins 2.54 mm apart, gaps and offsets in a row) with
  their parts: USB-C, Micro-, Mini-USB, USB-A/B, DC jack, battery connector (JST), Qwiic, SD, antenna,
  buttons, LEDs, chips and modules. The built-in boards bring their size and parts along.
- Double rows of pins (2 × 20 headers, the Morpho headers of a Nucleo): the second row of a side is written
  under [left inner] ([right inner], [top inner], [bottom inner]) and drawn a pitch further in; each place
  gets two label rows, the lines of the inner row run between the outer pads. Wokwi boards bring their
  double rows along.
- Four more sources for pinouts, asked live: *CircuitBase* (about 20 common boards with every pin function,
  CC BY 4.0), *esp32pin* (ESP32 and ESP8266 boards with the functions of each GPIO), *Wokwi boards* (boards of
  the Wokwi simulator with the place of every pin to scale) and *STM32 chips* (every STM8/STM32 chip by part
  number with package, pins and their functions, from librepcb/stm-db). A board is found only by its own name:
  "ESP32-S3 DevKitC" is not the ESP32 DevKitC, the Uno R4 not the Uno R3.
- *Read a pinout picture*: the AI reads the maker's pinout diagram, a datasheet page or a photo of the board
  into pins, size and parts; the picture stays as a file of the thing.
- The text behind the picture can be corrected or typed on the thing's page; it goes to the trash and the
  JSON export with the thing.

### Strip labels
- New layout *Strips 90 × 15 mm*: on any cut sheet two low strips side by side (36 on A4), the QR code at
  full height, the name beside it, the code at the right end.
- New label format *A4 cut sheet, 90 × 15 mm (2 × 18)*: two low strips side by side, so that a row of Dymo
  tape still fits beside one on a drawer front. Existing installations get it once. Strip formats (cells
  under 25 mm high) keep their size for every layout; on them the compartment label uses larger letters and
  *text beside the code* puts the QR code at full height with the code at the right end.

### Tags of a box from its contents
- A box carries the tags that at least half of the things in it have (two things at least, five tags at
  most); things in its compartments, in boxes inside it and things that lie there as a second place count
  too. They are shown with a dashed border, found by the search, and follow when things are sorted into
  other boxes. Removed on the box's page, such a tag stays away; the box's own tags are not touched.

### New things with the AI look up facts
- When the AI fills in a new thing (draft or *Recognise a thing*), the fact sources of the collection are
  asked right away, by the barcode, the part number read on the thing and the AI's name. A result that fits
  gives the name, the values not yet there, tags, datasheets and the pinout.

## 0.2.1

### Sign-in by proxy
- Behind Cloudflare Access, Kramkiste takes the user from Access: the signed token is checked on
  every request (signature, audience, issuer, time), the e-mail is the user.
- Behind another proxy (Authelia, authentik, oauth2-proxy …) from a header such as `Remote-User`,
  optionally secured with a secret the proxy sends along.
- Users are matched by login name or by their *proxy login* (Settings › Users); unknown ones can be
  created. Password sign-in keeps working.
- Guide for Cloudflare Tunnel + Access, Authelia, authentik and oauth2-proxy:
  [docs/SIGN-IN-BY-PROXY.md](docs/SIGN-IN-BY-PROXY.md).

### Android app 0.2.1
- The sign-in page of a proxy (another host the server redirects to) stays in the app instead of
  opening in the browser, so signing in by proxy works in the app. Links tapped on Kramkiste's own
  pages still open outside.

## 0.2

### Collections are separate areas
- You always work in one collection, chosen at the right of the top bar. Its boxes, things, tags,
  templates and shopping list are only seen in it; places (rooms, shelves) are shared by all.
- *Extended search* ("All collections") looks into every collection and names the collection of each hit.
  Opening a thing of another collection switches there.
- A thing or box moves to another collection from its page, or several at once from the inventory, with
  everything inside.
- Each user can hide collections from the switch; one always stays.
- A collection is deleted only when empty and not the last one.
- Data of older versions: places lose their collection, items without one go into a new collection
  *General* (*Allgemein*), and a template used in several collections is copied into each.

### Container types
- *Collections › Container types*: each collection names its containers, one type per line as
  `singular | plural`, e.g. `Set | Sets` for LEGO. One type replaces the word container; with several the
  type is chosen when a container is created and can be changed when editing.

### LEGO fact sources
- New group *LEGO* under *Collections › Fact sources*: Rebrickable (sets, and a second source for single
  parts and minifigures), Brickset (theme, retail price, barcode) and BrickLink (by number, with the
  average price of the last six months). Brick Owl is missing: its API has no search and gives details
  only to partners.

### Parts list
- *Parts list* on the start page: paste a bill of materials, upload it as CSV (KiCad, spreadsheet) or
  photograph it (read by the AI). The result lists every part with the things that fit, their quantities
  and where they lie, and marks what is short, only similar or missing.

### API and access keys
- *Settings › Access keys*: keys for other programs (Home Assistant, scripts). Shown once, stored as a
  hash, optionally bound to a collection, can be revoked.
- JSON API under `/api/v1`:
  - user and collections
  - search, items, booking quantities
  - shopping list, running low
  - questions to the AI, with the answer as plain text to read out
- See the README section *API*.

### Fact sources and suggested collection
- *Collections › Fact sources*: each collection chooses outside sources, grouped as food and household
  (Open Food/Pet Food/Beauty/Products Facts, Open EAN Database, UPCitemdb), electronics (Mouser, DigiKey,
  Nexar/Octopart, LCSC), media and hobby (Open Library, Discogs, TMDB, Rebrickable, Perenual) and general
  (iFixit, Wikidata, AI web search with Claude or Gemini). Keys are kept hidden.
- Own sources as plugins: a Python file in `data/sources/` with `@source(…)` (docs/SOURCES.md, example
  `contrib/sources/wikipedia.py`). A broken file is skipped and named in the settings.
- *Look up facts* on a thing: candidates by barcode or name; the ticked name, description, values, tags,
  photo, datasheet PDFs and source link are taken over.
- An unknown scanned barcode is looked up at the sources; *Create with these facts* fills in the form.
- New things get a suggested collection (similar things there, or the source that knew the barcode).
- API: `GET /api/v1/lookup?q=`.

### Other AI providers
- Besides Claude: Google Gemini (`GEMINI_API_KEY`, free tier) and OpenAI-compatible servers
  (`AI_BASE_URL`: LocalAI, Ollama, OpenClaw, OpenRouter …).

### Lists for table columns
- *Settings › Lists*: lists of choices such as *Suppliers*, each entry with an optional search address
  (`Reichelt | https://…SEARCH={}`).
- A table column can hold an entry of a list instead of free text. The thing then gets a link that
  searches the order number at that supplier.

### Simpler
- **Shopping list:** one list per collection, with *Running low* proposals on the same page.
- **New:** one page to start something new (photo, text, by hand).
- **Navigation:** fewer tabs (Inventory, Scan, New, Shopping list, Ask, Settings) and no burger menu.
- **Categories** became tags.
- **Code:** `main.py` split into `web.py` and one module per area in `app/routes/`.

### Phone
- **Drafts:** a draft that was left (or made in series mode) can be filled by the AI later: *Let the AI
  fill it in* on its page looks at all its photos, optionally with another photo or a hint.
- Box page:
  - The compartment grid fits the width.
  - The grid size is set under *Change the grid*.
  - The contents fold away, and each compartment opens its add field with *+ Add*.
  - *Photograph the contents* moved into *Add contents*.
- Photo overlay: pinch zoom, pan, double tap and swipe to the next photo. This also works in the
  Android app.
- Start page: the search field spans the width, with *Search* and *Ask* as icons inside it.
- Collections page: one card per collection.

### Drafts and scanning
- Photos are turned and cut before saving.
- *Scan the box* on a draft: a known code puts the thing into that box (compartment choice in the order
  of the box page); a free code asks whether it becomes a new box (name, place, compartments) with the
  thing in it, or the thing's own code.
- *Delete draft* in the red draft bar (asks first, goes to the trash).
- Scan page: *Scan a code* and *Recognize a thing (photo)* as two big buttons; in the app the scanner no
  longer starts by itself.
- Android app 0.2: own CA for https at home, a real code scanner for labels, switch servers.

### Labels
- Two new layouts: *Small compartments* (only a QR code of 8–13 mm, no code in letters, with text beside it; 32 × 10 mm on cut
  sheets, 135 on A4) and *QR code with the code below* and the name or free room beside it, no lines (66 × 33 mm, three
  side by side, 24 on A4).
- Without the K mark the QR code uses less error correction: fewer, bigger dots for very small codes.

### Places and quantities
- The places of a thing are one block: change, add or remove, each with its quantity.
- *Move to this place* moves part of a quantity elsewhere. Boxes, compartments and places show a visible
  *Place* block instead of *Move*.
- Box chooser: find a box by its code, or *Scan the box*.

### Existing things
- *Fill in with AI · Look up facts* takes new information (a hint, a photo): the AI adds what is missing,
  the words stay in the description, and the fact search looks for them.

### Smaller
- Numbers in names sort as numbers (compartment 2 before 10).
- Start page: boxes and things sorted by last change (changes inside a box count for it).
- Page of a thing or box: its collection in small type under the name (with several collections).
- After a form is sent the page keeps its position and opened sections stay open.
- Web addresses in values, AI answers, scans, facts and history are links; links of the description are
  listed clickable below it.
- Waiting hints on slow actions, with a little box being packed; a photo being prepared shows it as
  its placeholder.
- Search field in the top bar on every page (not on phones, the start page has one).
- A photo under *New* that shows a free label code keeps the photo: the draft gets the code and the
  photo as its first one (before, the page jumped to the code and the photo was lost). A code already in
  use still opens its item.
- Photo tools under each photo look alike and wrap below it.
- App and web app icon fit the round masks of Android.
- Attached pictures and PDFs show a preview (first page of a PDF).
- Thing page: the description is edited in place; the shopping cart is a small icon next to the star.

## 0.1
First release: places, containers, compartments and things with codes and labels, search, templates,
units, AI assistant, shopping list, history and trash, Android app. See the README.

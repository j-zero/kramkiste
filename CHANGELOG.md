# Changelog

## Unreleased (since 0.1)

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

### Smaller
- Attached pictures and PDFs show a preview (first page of a PDF).
- Thing page: the description is edited in place; the shopping cart is a small icon next to the star.

## 0.1
First release: places, containers, compartments and things with codes and labels, search, templates,
units, AI assistant, shopping list, history and trash, Android app. See the README.

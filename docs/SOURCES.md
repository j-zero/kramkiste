# Writing a fact source

A fact source looks a thing up by its barcode or name and returns what it knows about it: name,
description, values, tags, a picture, files (datasheets, manuals) and a link. Kramkiste ships the
sources listed in the README. You can add your own without changing Kramkiste: put a Python file
into `data/sources/` and restart.

## The smallest source

```python
# data/sources/brewery.py
from app.sources import Candidate, get_json, source


@source("brewery", "Open Brewery DB", "Breweries by name. Free.", name=True)
def lookup(query, settings, t, lang):
    rows = get_json("https://api.openbrewerydb.org/v1/breweries/search", params={"query": query, "per_page": 5}) or []
    return [Candidate(source="brewery", ref=r["id"], title=r["name"],
                      facts=[(t("City"), r.get("city") or ""), (t("Website"), r.get("website_url") or "")],
                      url=r.get("website_url") or "")
            for r in rows]
```

After a restart it appears under *Collections › Fact sources* in the group *Other*. Tick it for a
collection, then use *Look up facts* on a thing of that collection.

A complete example with two requests is in [`contrib/sources/wikipedia.py`](../contrib/sources/wikipedia.py).

## `@source(id, title, info, …)`

| Argument | Meaning |
|---|---|
| `id` | Unique, 2–40 of `a-z 0-9 _`. Stored with the collection; do not change it later. |
| `title` | Shown in the settings and on the hits. |
| `info` | One line for the settings: what it knows, whether it is free. |
| `barcode=True` | It answers barcodes (EAN-8/13, UPC-A, ISBN-13). Scanning an unknown barcode asks it too. |
| `name=True` | It answers names and part numbers. At least one of `barcode`, `name` is needed. |
| `secrets=[("api_key", "where to get it")]` | Fields in the settings (shown as password fields, never shown again). Their values arrive in `settings["api_key"]`. |
| `group="Other"` | Heading in the settings: `Food and household`, `Electronics`, `Media and hobby`, `General` or your own. |
| `accepts=lambda q: …` | Optional: only name queries for which this is true are sent (e.g. part numbers of one shop). |

## The lookup function

`lookup(query, settings, t, lang) -> list[Candidate]`

- `query`: the barcode or the name, spaces tidied.
- `settings`: the secrets of the collection (`{}` without).
- `t`: translates English words into the user's language, e.g. `t("Manufacturer")`. Words Kramkiste
  does not know come back unchanged.
- `lang`: two letters, e.g. `de`. Use it to ask the service in the user's language.

Return an empty list when nothing is found. For problems raise `SourceError("short reason")`: the
user sees *Your source: short reason*, other sources still answer. If a secret is missing, raise
`SourceError("needs an API key")`.

## `Candidate`

| Field | |
|---|---|
| `source` | the `id` of your source |
| `ref` | finds this hit again (barcode, part number, id at the service) |
| `title` | becomes the name if the user ticks it |
| `brand`, `description` | shown; the description can be appended to the thing's |
| `facts` | `[(name, value)]`, become values of the thing (a URL as value becomes a link) |
| `tags` | lower case |
| `image_url` | a picture; downloaded as a photo of the thing when ticked |
| `files` | `[(file name, URL)]`; PDFs, pictures or archives, attached when ticked |
| `url` | its page at the service; offered as a link |
| `barcode` | stored as *Barcode* value |
| `pinout` | pin assignment of a chip or board as text (format in `app/pinout.py`), drawn as a picture at the thing |

## Helpers

- `get_json(url, params=…, headers=…)`: GET, the answer as JSON; `None` on 404; `SourceError` on
  other errors (401/403 say "the API key was rejected").
- `post_json(url, body, headers=…, params=…)`: POST with a JSON body.
- `is_barcode(text)`: an EAN/UPC with a valid check digit.

Requests go out with the user agent `Kramkiste/<version>` and a 15 s timeout. Answers are kept 15
minutes, so taking a hit over does not ask the service again. Pictures and files are only fetched
from addresses on the internet, never from the home network.

## When it does not show up

A file that fails to load is skipped. *Collections › Fact sources* names it with the error, and
`data/kramkiste.log` has the details. Files starting with `_` are ignored (for shared helpers).

Plugins are ordinary Python code running inside Kramkiste with its rights: only put files there that
you have read.

In the container, `data/sources/` is inside the `./data` volume. To share a source with others,
send a pull request that adds it to `app/sources.py` or `contrib/sources/`.

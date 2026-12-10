"""Example fact source for Kramkiste: the summary of the Wikipedia article about a thing.

Copy this file to data/sources/ and restart Kramkiste; "Wikipedia" then appears under
Collections › Fact sources › Other. See docs/SOURCES.md.
"""
from urllib.parse import quote

from app.sources import Candidate, get_json, source


@source("wikipedia", "Wikipedia", "Summary and picture of the Wikipedia article. Free.", name=True, group="Other")
def lookup(query, settings, t, lang):
    # 1. find the article: the search API gives the best matching titles
    found = get_json(f"https://{lang}.wikipedia.org/w/api.php",
                     params={"action": "opensearch", "search": query, "limit": 3, "format": "json"}) or []
    titles = found[1] if len(found) > 1 else []
    out = []
    for title in titles:
        # 2. its summary: text, picture and address
        page = get_json(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'))}")
        if not page or page.get("type") == "disambiguation":
            continue
        url = (page.get("content_urls") or {}).get("desktop", {}).get("page", "")
        out.append(Candidate(
            source="wikipedia",                 # the id given to @source
            ref=title,                          # finds it again when the user takes it over
            title=page.get("title", title),
            description=page.get("extract", ""),
            facts=[("Wikipedia", url)] if url else [],      # values for the thing: (name, value)
            image_url=(page.get("originalimage") or page.get("thumbnail") or {}).get("source", ""),
            url=url,
        ))
    return out

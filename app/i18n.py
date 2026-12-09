"""Translation layer.

Source strings are English and double as lookup keys. A locale is a JSON file in
app/locales mapping English text to its translation; "_base" names a locale to
fall back to (so "de-sie" only lists what differs from "de"). Missing entries
fall back to English, so a new locale can be filled in step by step.

Each user picks a locale; it selects the UI text and the language the AI answers in.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

LOCALE_DIR = Path(__file__).parent / "locales"
DEFAULT = "en"


@lru_cache
def _load(locale: str) -> dict:
    file = LOCALE_DIR / f"{locale}.json"
    if locale == "en" or not file.is_file():
        return {"_name": "English", "_ai_language": "English"}
    data = json.loads(file.read_text(encoding="utf-8"))
    base = data.get("_base")
    return {**_load(base), **data} if base else data


def locales() -> dict[str, str]:
    """Code -> display name of every available locale."""
    codes = ["en", *sorted(f.stem for f in LOCALE_DIR.glob("*.json"))]
    return {c: _load(c).get("_name", c) for c in codes}


def translator(locale: str):
    table = _load(locale if locale in locales() else DEFAULT)

    def t(text: str, **values) -> str:
        out = table.get(text, text)
        return out.format(**values) if values else out

    return t


def ai_language(locale: str) -> str:
    """How the AI should phrase its output for this locale."""
    return _load(locale).get("_ai_language", "English")

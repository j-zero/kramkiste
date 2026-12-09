"""Fails if a source string used in templates or code is missing from locales/de.json."""
import json
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
pattern = re.compile(r"""\b_\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')""")
used = set()
for f in (root / "app").rglob("*"):
    if f.suffix in (".html", ".py") and "vendor" not in f.parts:
        for m in pattern.finditer(f.read_text(encoding="utf-8")):
            used.add(m.group(1) or m.group(2))
de = json.loads((root / "app/locales/de.json").read_text(encoding="utf-8"))
missing = sorted(k for k in used if k not in de)
for k in missing:
    print("missing:", k)
sys.exit(1 if missing else 0)

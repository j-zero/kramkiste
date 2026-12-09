"""Version shown in the footer: the release number (file RELEASE, raised by hand for every release) and the
git commit this build was made from."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


def _read() -> str:
    # 1. set when building the image (APP_VERSION build argument), 2. a VERSION file written
    # at deploy time, 3. a git checkout (local development), else "dev".
    if os.environ.get("APP_VERSION"):
        return os.environ["APP_VERSION"].strip()
    here = Path(__file__).parent
    try:
        text = (here / "VERSION").read_text().strip()
        if text:
            return text
    except OSError:
        pass
    try:
        out = subprocess.run(["git", "-C", str(here), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=3, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(here), "status", "--porcelain"],
                               capture_output=True, text=True, timeout=3).stdout.strip()
        return out + ("+" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "dev"


def _release() -> str:
    try:
        return (Path(__file__).parent / "RELEASE").read_text().strip() or "0"
    except OSError:
        return "0"


VERSION = _read()          # the build: a commit
RELEASE = _release()       # the release: 0.1, 0.2, ...

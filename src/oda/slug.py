from __future__ import annotations

import re
import unicodedata
from pathlib import Path


def slugify(text: str) -> str:
    """Convert arbitrary text into a stable, filesystem-safe ASCII slug."""
    # NFKD decomposition + drop non-ASCII bytes (e.g. "Café" → "Cafe")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    # Replace any run of non-alphanumeric chars with a single dash
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    text = text[:60]
    text = text.strip("-")  # re-trim after truncation in case cut landed on a dash
    return text or "opportunity"


def unique_output_dir(base: Path, run_date: str, run_type: str, slug: str) -> Path:
    """Return a Path that does not yet exist, appending -2/-3/... on collision."""
    folder_name = f"{run_date}_{run_type}_{slug}"
    candidate = base / folder_name
    if not candidate.exists():
        return candidate
    counter = 2
    while True:
        suffixed = base / f"{folder_name}-{counter}"
        if not suffixed.exists():
            return suffixed
        counter += 1

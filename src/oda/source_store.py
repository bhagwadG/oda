"""Canonical source store — SQLite-backed URL cache with TTL support."""
from __future__ import annotations

import sqlite3
import time
import urllib.parse
from pathlib import Path
from typing import Optional

# Tracking params to strip during canonicalization
_TRACKING_PARAMS = frozenset(
    [
        "ref",
        "ref_src",
        "gclid",
        "fbclid",
        "mc_cid",
        "mc_eid",
        "_ga",
        "igshid",
    ]
)

_TRACKING_PREFIXES = ("utm_",)


def canonicalize_url(url: str) -> str:
    """Return a stable, deterministic canonical form of a URL.

    Rules:
    - Lowercase scheme + hostname
    - Remove URL fragment (#...)
    - Strip common tracking params (utm_*, ref, ref_src, gclid, fbclid, etc.)
    - Sort remaining query params alphabetically
    - Remove default ports (80 for http, 443 for https)
    """
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return url

    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()
    port = parsed.port

    # Remove default ports
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None

    if port:
        netloc = f"{hostname}:{port}"
    else:
        netloc = hostname

    # Strip tracking params, sort remainder
    qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    cleaned: dict[str, list[str]] = {}
    for key, val in qs.items():
        key_lower = key.lower()
        if key_lower in _TRACKING_PARAMS:
            continue
        if any(key_lower.startswith(prefix) for prefix in _TRACKING_PREFIXES):
            continue
        cleaned[key] = val

    new_query = urllib.parse.urlencode(sorted(cleaned.items()), doseq=True)

    # Reconstruct — no fragment
    canonical = urllib.parse.urlunparse(
        (scheme, netloc, parsed.path, "", new_query, "")
    )
    return canonical


class SourceStore:
    """SQLite-backed canonical source store.

    Each record stores a fetched page's metadata, title, and extracted text
    keyed by canonical URL.  The store is append/upsert only.
    """

    _CREATE_TABLE = """
    CREATE TABLE IF NOT EXISTS sources (
        canonical_url  TEXT PRIMARY KEY,
        original_url   TEXT,
        domain         TEXT,
        fetched_at     REAL,
        status_code    INTEGER,
        etag           TEXT,
        last_modified  TEXT,
        content_hash   TEXT,
        content_type   TEXT,
        title          TEXT,
        text_content   TEXT
    )
    """

    def __init__(self, path: "str | Path") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute(self._CREATE_TABLE)
            # R0 migration: add outlinks_json column if it doesn't exist yet.
            # SQLite raises OperationalError when the column already exists.
            try:
                conn.execute("ALTER TABLE sources ADD COLUMN outlinks_json TEXT")
            except sqlite3.OperationalError:
                pass  # column already present
            conn.commit()

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def get(self, canonical_url: str) -> Optional[dict]:
        """Return the stored record for a canonical URL, or None."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM sources WHERE canonical_url = ?",
                (canonical_url,),
            ).fetchone()
        return dict(row) if row else None

    def is_fresh(self, canonical_url: str, ttl_seconds: int) -> bool:
        """Return True if the record exists and is younger than ttl_seconds."""
        row = self.get(canonical_url)
        if row is None:
            return False
        age = time.time() - float(row.get("fetched_at") or 0)
        return age < ttl_seconds

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def put(self, record: dict) -> None:
        """Upsert a record.  ``canonical_url`` key is required."""
        cols = list(record.keys())
        placeholders = ", ".join("?" * len(cols))
        col_names = ", ".join(cols)
        non_pk = [c for c in cols if c != "canonical_url"]
        updates = ", ".join(f"{c} = excluded.{c}" for c in non_pk)
        sql = (
            f"INSERT INTO sources ({col_names}) VALUES ({placeholders})"
            f" ON CONFLICT(canonical_url) DO UPDATE SET {updates}"
        )
        with self._conn() as conn:
            conn.execute(sql, list(record.values()))
            conn.commit()

    def patch(self, canonical_url: str, updates: dict) -> None:
        """Update specific columns for an existing record.  No-op if not found.

        Unlike ``put``, this does NOT overwrite columns that are not listed in
        ``updates``.  Use it to set ``outlinks_json`` after a live fetch without
        risking nulling out ``text_content`` or other fields.
        """
        if not updates:
            return
        cols = list(updates.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        values = [updates[c] for c in cols] + [canonical_url]
        with self._conn() as conn:
            conn.execute(
                f"UPDATE sources SET {set_clause} WHERE canonical_url = ?",
                values,
            )
            conn.commit()

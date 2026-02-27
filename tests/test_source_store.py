"""Tests for canonicalize_url() and SourceStore SQLite cache."""
from __future__ import annotations

import time

import pytest

from oda.source_store import SourceStore, canonicalize_url


# ---------------------------------------------------------------------------
# canonicalize_url
# ---------------------------------------------------------------------------

class TestCanonicalizeUrl:
    def test_strips_utm_params(self):
        url = "https://example.com/article?utm_source=twitter&utm_medium=social&id=42"
        assert canonicalize_url(url) == "https://example.com/article?id=42"

    def test_strips_fragment(self):
        url = "https://example.com/page#section-2"
        assert canonicalize_url(url) == "https://example.com/page"

    def test_strips_fbclid_and_gclid(self):
        url = "https://example.com/?p=1&fbclid=abc&gclid=xyz"
        assert canonicalize_url(url) == "https://example.com/?p=1"

    def test_strips_ref_params(self):
        url = "https://example.com/?ref=newsletter&q=hello"
        assert canonicalize_url(url) == "https://example.com/?q=hello"

    def test_sorts_query_params(self):
        url = "https://example.com/?z=last&a=first&m=middle"
        result = canonicalize_url(url)
        assert result == "https://example.com/?a=first&m=middle&z=last"

    def test_removes_default_http_port(self):
        url = "http://example.com:80/path"
        assert canonicalize_url(url) == "http://example.com/path"

    def test_removes_default_https_port(self):
        url = "https://example.com:443/path"
        assert canonicalize_url(url) == "https://example.com/path"

    def test_preserves_non_default_port(self):
        url = "http://localhost:8080/api"
        assert canonicalize_url(url) == "http://localhost:8080/api"

    def test_lowercases_scheme_and_host(self):
        url = "HTTPS://Example.COM/Path"
        result = canonicalize_url(url)
        assert result.startswith("https://example.com/")

    def test_strips_utm_and_fragment_together(self):
        url = "https://inc42.com/story/2026?utm_campaign=daily#comments"
        assert canonicalize_url(url) == "https://inc42.com/story/2026"

    def test_no_query_string(self):
        url = "https://openai.com/blog/gpt-4"
        assert canonicalize_url(url) == "https://openai.com/blog/gpt-4"

    def test_round_trip_stable(self):
        """Calling canonicalize twice returns the same result."""
        url = "https://example.com/?a=1&utm_source=x#frag"
        once = canonicalize_url(url)
        twice = canonicalize_url(once)
        assert once == twice


# ---------------------------------------------------------------------------
# SourceStore
# ---------------------------------------------------------------------------

class TestSourceStore:
    def test_round_trip_put_and_get(self, tmp_path):
        store = SourceStore(tmp_path / "test.sqlite")
        record = {
            "canonical_url": "https://example.com/",
            "original_url": "https://example.com/",
            "domain": "example.com",
            "fetched_at": time.time(),
            "status_code": 200,
            "etag": '"abc123"',
            "last_modified": "",
            "content_hash": "deadbeef",
            "content_type": "text/html",
            "title": "Example Domain",
            "text_content": "This domain is for use in examples.",
        }
        store.put(record)
        result = store.get("https://example.com/")
        assert result is not None
        assert result["title"] == "Example Domain"
        assert result["status_code"] == 200

    def test_get_missing_returns_none(self, tmp_path):
        store = SourceStore(tmp_path / "test.sqlite")
        assert store.get("https://nonexistent.example/") is None

    def test_upsert_updates_existing(self, tmp_path):
        store = SourceStore(tmp_path / "test.sqlite")
        url = "https://example.com/"
        store.put({"canonical_url": url, "fetched_at": time.time(), "title": "Old Title", "status_code": 200})
        store.put({"canonical_url": url, "fetched_at": time.time(), "title": "New Title", "status_code": 200})
        result = store.get(url)
        assert result["title"] == "New Title"

    def test_ttl_cache_hit_when_fresh(self, tmp_path):
        store = SourceStore(tmp_path / "test.sqlite")
        url = "https://example.com/"
        store.put({"canonical_url": url, "fetched_at": time.time(), "status_code": 200})
        assert store.is_fresh(url, ttl_seconds=3600) is True

    def test_ttl_cache_miss_when_stale(self, tmp_path):
        store = SourceStore(tmp_path / "test.sqlite")
        url = "https://example.com/"
        # Simulate a record fetched 7200 seconds ago
        store.put({"canonical_url": url, "fetched_at": time.time() - 7200, "status_code": 200})
        assert store.is_fresh(url, ttl_seconds=3600) is False

    def test_ttl_cache_miss_when_absent(self, tmp_path):
        store = SourceStore(tmp_path / "test.sqlite")
        assert store.is_fresh("https://nope.example/", ttl_seconds=86400) is False

    def test_multiple_domains(self, tmp_path):
        """Store correctly handles records for different domains."""
        store = SourceStore(tmp_path / "test.sqlite")
        for i in range(5):
            url = f"https://site{i}.example/page"
            store.put({"canonical_url": url, "fetched_at": time.time(), "title": f"Site {i}", "status_code": 200})
        for i in range(5):
            url = f"https://site{i}.example/page"
            assert store.get(url)["title"] == f"Site {i}"

    def test_db_file_created_on_init(self, tmp_path):
        db_path = tmp_path / "sub" / "another" / "sources.sqlite"
        SourceStore(db_path)
        assert db_path.exists()

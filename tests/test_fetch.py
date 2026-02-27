"""Tests for SafeFetcher helpers and behaviour (no live HTTP)."""
from __future__ import annotations

import io
import time
import urllib.error
import urllib.request
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest

import oda.fetch as _fetch_mod
from oda.config import FetchingConfig
from oda.fetch import (
    FetchResult,
    SafeFetcher,
    extract_links,
    extract_text_and_title,
)
from oda.source_store import SourceStore

# Grab the real SafeFetcher.fetch before conftest patches it.
_REAL_FETCH = _fetch_mod.SafeFetcher.fetch


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _minimal_config(**overrides) -> FetchingConfig:
    defaults = {
        "per_domain_concurrency": 1,
        "global_fetch_cap_per_run": 20,
        "jitter_seconds_min": 0,
        "jitter_seconds_max": 0,
        "timeout_seconds": 5,
        "max_retries": 1,
        "backoff_base_seconds": 1,
        "domain_cooldown_seconds": 10,
        "respect_robots_txt": False,
        "allow_paywalled_sources": False,
        "conditional_get": True,
    }
    defaults.update(overrides)
    return FetchingConfig(**defaults)


class _FakeResponse:
    """Minimal urllib response stand-in."""

    def __init__(self, status: int = 200, body: str = "<html><title>T</title><body>Hello</body></html>",
                 headers: Optional[dict] = None, etag: str = "", last_modified: str = "") -> None:
        self.status = status
        self._body = body.encode()
        self._headers = headers or {}
        if etag:
            self._headers["ETag"] = etag
        if last_modified:
            self._headers["Last-Modified"] = last_modified
        self.headers = MagicMock()
        self.headers.get = lambda k, d="": self._headers.get(k, d)

    def read(self, n: int = -1) -> bytes:
        return self._body[:n] if n != -1 else self._body


class _HTTP404Error(urllib.error.HTTPError):
    def __init__(self, url: str = "http://example.com"):
        super().__init__(url, 404, "Not Found", {}, None)


class _HTTP429Error(urllib.error.HTTPError):
    def __init__(self, url: str = "http://example.com"):
        super().__init__(url, 429, "Too Many Requests", {}, None)


# ---------------------------------------------------------------------------
# HTML parsing helpers (no HTTP needed — not patched)
# ---------------------------------------------------------------------------

class TestExtractTextAndTitle:
    def test_extracts_title(self):
        html = "<html><head><title>My Page</title></head><body>Some text here.</body></html>"
        text, title = extract_text_and_title(html)
        assert title == "My Page"
        assert "Some text here" in text

    def test_missing_title_returns_empty(self):
        html = "<html><body>Content only.</body></html>"
        _, title = extract_text_and_title(html)
        assert title == ""

    def test_script_and_style_stripped(self):
        html = "<html><body><script>var x=1;</script><p>Visible</p><style>.cls{}</style></body></html>"
        text, _ = extract_text_and_title(html)
        assert "Visible" in text
        assert "var x" not in text

    def test_empty_html(self):
        text, title = extract_text_and_title("")
        assert text == ""
        assert title == ""


class TestExtractLinks:
    def test_absolute_link(self):
        html = '<html><body><a href="https://example.com/page">Click</a></body></html>'
        links = extract_links(html, "https://base.com/")
        assert ("https://example.com/page", "Click") in links

    def test_relative_link_resolved(self):
        html = '<html><body><a href="/about">About</a></body></html>'
        links = extract_links(html, "https://base.com/blog/post")
        assert any(url == "https://base.com/about" for url, _ in links)

    def test_fragment_links_excluded(self):
        html = '<html><body><a href="#section">Jump</a></body></html>'
        links = extract_links(html, "https://base.com/")
        assert len(links) == 0

    def test_mailto_excluded(self):
        html = '<html><body><a href="mailto:hello@x.com">Email</a></body></html>'
        links = extract_links(html, "https://base.com/")
        assert len(links) == 0

    def test_multiple_links(self):
        html = """<html><body>
            <a href="https://a.com/">A</a>
            <a href="https://b.com/">B</a>
        </body></html>"""
        links = extract_links(html, "https://base.com/")
        urls = [u for u, _ in links]
        assert "https://a.com/" in urls
        assert "https://b.com/" in urls


# ---------------------------------------------------------------------------
# SafeFetcher behaviour tests (real SafeFetcher.fetch restored via monkeypatch)
# ---------------------------------------------------------------------------

class TestSafeFetcherBehaviour:
    """Uses the real SafeFetcher.fetch with injectable url_opener."""

    def _make_fetcher(self, tmp_path, url_opener, **config_overrides):
        config = _minimal_config(**config_overrides)
        store = SourceStore(tmp_path / "store.sqlite")
        return SafeFetcher(
            config=config,
            store=store,
            url_opener=url_opener,
            sleep_fn=lambda _: None,
        )

    def test_returns_none_when_global_cap_zero(self, monkeypatch, tmp_path):
        monkeypatch.setattr(_fetch_mod.SafeFetcher, "fetch", _REAL_FETCH)
        fetcher = self._make_fetcher(tmp_path, lambda *a, **kw: _FakeResponse(),
                                      global_fetch_cap_per_run=0)
        result = fetcher.fetch("https://example.com/", ttl=3600)
        assert result is None

    def test_successful_fetch_returns_result(self, monkeypatch, tmp_path):
        monkeypatch.setattr(_fetch_mod.SafeFetcher, "fetch", _REAL_FETCH)
        fetcher = self._make_fetcher(tmp_path, lambda *a, **kw: _FakeResponse())
        result = fetcher.fetch("https://example.com/", ttl=3600)
        assert result is not None
        assert result.status_code == 200
        assert result.from_cache is False
        assert result.title == "T"

    def test_cache_hit(self, monkeypatch, tmp_path):
        monkeypatch.setattr(_fetch_mod.SafeFetcher, "fetch", _REAL_FETCH)
        config = _minimal_config()
        store = SourceStore(tmp_path / "store.sqlite")
        url = "https://example.com/"
        # Pre-populate the store
        store.put({
            "canonical_url": url,
            "original_url": url,
            "domain": "example.com",
            "fetched_at": time.time(),
            "status_code": 200,
            "etag": "",
            "last_modified": "",
            "content_hash": "abc",
            "content_type": "text/html",
            "title": "Cached Page",
            "text_content": "Cached content.",
        })
        fetcher = SafeFetcher(config=config, store=store, sleep_fn=lambda _: None)
        result = fetcher.fetch(url, ttl=86400)
        assert result is not None
        assert result.from_cache is True
        assert result.title == "Cached Page"
        # No real HTTP requests should have been made
        assert fetcher.fetch_count == 0

    def test_404_returns_none(self, monkeypatch, tmp_path):
        monkeypatch.setattr(_fetch_mod.SafeFetcher, "fetch", _REAL_FETCH)

        def raise_404(req, **kw):
            raise _HTTP404Error(req.full_url if hasattr(req, "full_url") else str(req))

        fetcher = self._make_fetcher(tmp_path, raise_404)
        result = fetcher.fetch("https://example.com/", ttl=3600)
        assert result is None

    def test_429_triggers_backoff_and_eventually_returns_none(self, monkeypatch, tmp_path):
        """On persistent 429, SafeFetcher exhausts retries and returns None."""
        monkeypatch.setattr(_fetch_mod.SafeFetcher, "fetch", _REAL_FETCH)

        def always_429(req, **kw):
            raise _HTTP429Error(req.full_url if hasattr(req, "full_url") else str(req))

        fetcher = self._make_fetcher(tmp_path, always_429, max_retries=2, backoff_base_seconds=0)
        result = fetcher.fetch("https://example.com/", ttl=3600)
        assert result is None

    def test_fetch_count_increments(self, monkeypatch, tmp_path):
        monkeypatch.setattr(_fetch_mod.SafeFetcher, "fetch", _REAL_FETCH)
        fetcher = self._make_fetcher(tmp_path, lambda *a, **kw: _FakeResponse())
        fetcher.fetch("https://a.com/", ttl=3600)
        fetcher.fetch("https://b.com/", ttl=3600)
        assert fetcher.fetch_count == 2

    def test_fetch_count_by_domain(self, monkeypatch, tmp_path):
        monkeypatch.setattr(_fetch_mod.SafeFetcher, "fetch", _REAL_FETCH)
        fetcher = self._make_fetcher(tmp_path, lambda *a, **kw: _FakeResponse())
        fetcher.fetch("https://alpha.com/page1", ttl=3600)
        fetcher.fetch("https://alpha.com/page2", ttl=3600)
        fetcher.fetch("https://beta.com/page1", ttl=3600)
        assert fetcher.fetch_count_by_domain.get("alpha.com", 0) == 2
        assert fetcher.fetch_count_by_domain.get("beta.com", 0) == 1

    def test_global_cap_stops_further_fetches(self, monkeypatch, tmp_path):
        monkeypatch.setattr(_fetch_mod.SafeFetcher, "fetch", _REAL_FETCH)
        calls = [0]

        def opener_counting(*a, **kw):
            calls[0] += 1
            return _FakeResponse()

        fetcher = self._make_fetcher(tmp_path, opener_counting, global_fetch_cap_per_run=2)
        for i in range(5):
            fetcher.fetch(f"https://example.com/p{i}", ttl=3600)
        assert calls[0] == 2  # cap enforced

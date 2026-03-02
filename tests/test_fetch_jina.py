"""Tests for Jina AI Reader fallback in SafeFetcher."""
from __future__ import annotations

import urllib.error
import urllib.request
import urllib.robotparser
from unittest.mock import MagicMock, patch

import pytest

from oda.config import FetchingConfig
from oda.fetch import SafeFetcher
from oda.source_store import SourceStore, canonicalize_url


# ---------------------------------------------------------------------------
# Override autouse fixtures — these tests exercise SafeFetcher.fetch directly.
# The conftest _no_live_http patches SafeFetcher.fetch → None (which would
# prevent the real method from running). We override both to no-ops here.
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_live_http():
    """Override: let SafeFetcher.fetch run; url_opener mock controls HTTP."""
    yield


@pytest.fixture(autouse=True)
def _no_live_llm():
    """Override: no LLM calls in fetch tests."""
    yield


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_JINA_RESPONSE = (
    "Title: Full Article Title\n"
    "URL Source: https://example.com/article\n"
    "Published Time: 2026-01-15T10:00:00Z\n"
    "\n"
    "This is the full article body with lots of detail. "
    "Revenue grew 45% to $12M. Market size is $500M across 10 states."
)


def _make_jina_response(text: str = _JINA_RESPONSE) -> MagicMock:
    resp = MagicMock()
    resp.read.return_value = text.encode("utf-8")
    resp.status = 200
    resp.headers = {}
    return resp


def _make_fetcher(
    tmp_path,
    *,
    jina_enabled: bool = True,
    url_opener=None,
    blocked_domains: set | None = None,
    robots_disallow: bool = False,
) -> SafeFetcher:
    db_path = str(tmp_path / "sources.sqlite")
    store = SourceStore(db_path)
    config = FetchingConfig(
        jitter_seconds_min=0,
        jitter_seconds_max=0,
        global_fetch_cap_per_run=50,
        jina_reader_enabled=jina_enabled,
        respect_robots_txt=True,
        max_retries=1,
        max_retries_403=0,
    )
    fetcher = SafeFetcher(config=config, store=store, url_opener=url_opener, sleep_fn=lambda _: None)
    if blocked_domains:
        fetcher._blocked_domains = blocked_domains
    if robots_disallow:
        domain = "example.com"
        rp = urllib.robotparser.RobotFileParser()
        rp.parse(["User-agent: *", "Disallow: /"])
        fetcher._robots[domain] = rp
    return fetcher


# ---------------------------------------------------------------------------
# Test 1: Jina triggered on robots block
# ---------------------------------------------------------------------------


def test_jina_triggered_on_robots_block(tmp_path):
    """When robots.txt disallows a URL, _fetch_via_jina is called and returns content."""
    jina_calls = []

    def opener(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "r.jina.ai" in url:
            jina_calls.append(url)
            return _make_jina_response()
        raise RuntimeError("should not call direct URL")

    fetcher = _make_fetcher(tmp_path, url_opener=opener, robots_disallow=True)
    result = fetcher.fetch("https://example.com/article", ttl=86400)

    assert result is not None
    assert len(jina_calls) == 1
    assert "example.com/article" in jina_calls[0]
    assert "Full Article Title" in result.title or result.text_content


# ---------------------------------------------------------------------------
# Test 2: Jina triggered on domain blocked
# ---------------------------------------------------------------------------


def test_jina_triggered_on_domain_blocked(tmp_path):
    """When a domain is in _blocked_domains, Jina fallback is attempted."""
    jina_calls = []

    def opener(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "r.jina.ai" in url:
            jina_calls.append(url)
            return _make_jina_response()
        raise RuntimeError("direct call not expected")

    fetcher = _make_fetcher(
        tmp_path,
        url_opener=opener,
        blocked_domains={"example.com"},
    )
    result = fetcher.fetch("https://example.com/article", ttl=86400)

    assert result is not None
    assert len(jina_calls) == 1
    assert "Full Article Title" in result.title or result.text_content


# ---------------------------------------------------------------------------
# Test 3: Jina triggered on 403 exhaustion
# ---------------------------------------------------------------------------


def test_jina_triggered_on_403_exhaustion(tmp_path):
    """After 403 retries are exhausted, Jina fallback is attempted."""
    jina_calls = []

    def opener(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "r.jina.ai" in url:
            jina_calls.append(url)
            return _make_jina_response()
        # Simulate robots.txt fetch succeeding
        if "robots.txt" in url:
            resp = MagicMock()
            resp.read.return_value = b""
            resp.headers = {}
            return resp
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

    fetcher = _make_fetcher(tmp_path, url_opener=opener)
    # Pre-load permissive robots to skip the robots.txt fetch
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(["User-agent: *", "Allow: /"])
    fetcher._robots["example.com"] = rp

    result = fetcher.fetch("https://example.com/article", ttl=86400)

    assert result is not None
    assert len(jina_calls) == 1
    assert result.text_content  # has full article body


# ---------------------------------------------------------------------------
# Test 4: Jina disabled returns None on robots block
# ---------------------------------------------------------------------------


def test_jina_disabled_returns_none(tmp_path):
    """When jina_reader_enabled=False, robots block returns None (no Jina attempt)."""
    jina_calls = []

    def opener(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "r.jina.ai" in url:
            jina_calls.append(url)
            return _make_jina_response()
        raise RuntimeError("direct call not expected")

    fetcher = _make_fetcher(
        tmp_path,
        url_opener=opener,
        jina_enabled=False,
        robots_disallow=True,
    )
    result = fetcher.fetch("https://example.com/article", ttl=86400)

    assert result is None
    assert len(jina_calls) == 0


# ---------------------------------------------------------------------------
# Test 5: Jina caches result under original canonical URL (not Jina URL)
# ---------------------------------------------------------------------------


def test_jina_caches_under_original_url(tmp_path):
    """SourceStore entry from Jina is keyed to the original canonical URL."""
    def opener(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "r.jina.ai" in url:
            return _make_jina_response()
        raise RuntimeError("direct call not expected")

    fetcher = _make_fetcher(tmp_path, url_opener=opener, robots_disallow=True)
    article_url = "https://example.com/article"
    fetcher.fetch(article_url, ttl=86400)

    canon = canonicalize_url(article_url)
    row = fetcher.store.get(canon)

    assert row is not None
    # Must NOT be keyed to r.jina.ai
    assert row["canonical_url"] == canon
    assert "r.jina.ai" not in row["canonical_url"]
    assert row["text_content"]


# ---------------------------------------------------------------------------
# Test 6: Jina failure returns None gracefully
# ---------------------------------------------------------------------------


def test_jina_failure_returns_none(tmp_path):
    """When Jina raises an exception, _fetch_via_jina returns None (no crash)."""
    def opener(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "r.jina.ai" in url:
            raise RuntimeError("Jina API unreachable")
        raise RuntimeError("direct call not expected")

    fetcher = _make_fetcher(tmp_path, url_opener=opener, robots_disallow=True)
    result = fetcher.fetch("https://example.com/article", ttl=86400)

    assert result is None  # graceful failure

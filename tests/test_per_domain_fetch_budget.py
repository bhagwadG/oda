"""Tests for Change 5: per-domain HTTP fetch budget in SafeFetcher.

The autouse _no_live_http fixture patches SafeFetcher.fetch → None.
Tests here capture the real method at import time (before any pytest
fixtures run) so they can restore it in an inner patch for unit testing
the domain-cap code path.
"""
from __future__ import annotations

import datetime
from unittest.mock import MagicMock, patch

import pytest

import oda.fetch as _fetch_mod
from oda.config import OdaConfig, FetchingConfig
from oda.fetch import SafeFetcher

# Capture real (unpatched) SafeFetcher.fetch at module import time, before
# the autouse _no_live_http fixture replaces it with a MagicMock.
_REAL_FETCH = SafeFetcher.fetch

_TODAY = datetime.date.today().isoformat()


def _make_config(
    max_fetches_per_domain: int = 3,
    global_cap: int = 120,
) -> FetchingConfig:
    cfg = OdaConfig().fetching
    cfg.max_fetches_per_domain = max_fetches_per_domain
    cfg.global_fetch_cap_per_run = global_cap
    cfg.jitter_seconds_min = 0
    cfg.jitter_seconds_max = 0
    cfg.respect_robots_txt = False
    cfg.conditional_get = False
    cfg.max_retries = 0
    return cfg


def _make_fetcher(cfg: FetchingConfig, tmp_path, opener) -> SafeFetcher:
    from oda.fetch import SourceStore
    store = SourceStore(str(tmp_path / "sources.sqlite"))
    # Pass url_opener at construction time so self._opener is set
    return SafeFetcher(config=cfg, store=store, url_opener=opener, sleep_fn=lambda t: None)


def _make_200_opener():
    resp = MagicMock()
    resp.status = 200
    resp.headers = MagicMock()
    resp.headers.get = lambda k, d=None: d
    resp.read.return_value = b"<html><body>content</body></html>"
    return MagicMock(return_value=resp)


def _real_fetch(fetcher: SafeFetcher, url: str, ttl: int):
    """Call the real, unpatched SafeFetcher.fetch on a concrete instance."""
    return _REAL_FETCH(fetcher, url, ttl=ttl)


class TestPerDomainFetchBudget:
    """Change 5: per-domain cap blocks fetches when exhausted."""

    def test_fetches_up_to_cap_then_returns_none(self, tmp_path):
        """Fetches 1..N succeed; fetch N+1 returns None (domain cap exhausted)."""
        cap = 3
        cfg = _make_config(max_fetches_per_domain=cap, global_cap=120)
        opener = _make_200_opener()
        fetcher = _make_fetcher(cfg, tmp_path, opener)

        # Bypass autouse class-level patch by patching the INSTANCE
        with patch.object(fetcher, "fetch", new=lambda url, *, ttl=3600: _real_fetch(fetcher, url, ttl)):
            results = [
                _real_fetch(fetcher, f"https://aws.amazon.com/article-{i}", 3600)
                for i in range(cap)
            ]
            extra = _real_fetch(fetcher, "https://aws.amazon.com/article-9999", 3600)

        succeeded = sum(1 for r in results if r is not None)
        assert succeeded == cap, f"Expected {cap} successes, got {succeeded}"
        assert extra is None, "Expected None when domain budget exhausted"

    def test_other_domains_unaffected_when_one_exhausted(self, tmp_path):
        """Exhausting one domain does not block fetches for other domains."""
        cap = 2
        cfg = _make_config(max_fetches_per_domain=cap, global_cap=120)
        opener = _make_200_opener()
        fetcher = _make_fetcher(cfg, tmp_path, opener)

        # Exhaust aws.amazon.com by pre-populating the counter
        fetcher.fetch_count_by_domain["aws.amazon.com"] = cap

        # openai.com has not been fetched → should succeed
        result = _real_fetch(fetcher, "https://openai.com/blog/post", 3600)
        assert result is not None, "openai.com should be fetchable after aws exhausted"

    def test_domain_count_increments_per_fetch(self, tmp_path):
        """fetch_count_by_domain is incremented for each successful fetch."""
        cfg = _make_config(max_fetches_per_domain=10, global_cap=120)
        opener = _make_200_opener()
        fetcher = _make_fetcher(cfg, tmp_path, opener)

        for i in range(3):
            _real_fetch(fetcher, f"https://github.com/repo-{i}", 3600)

        github_count = fetcher.fetch_count_by_domain.get("github.com", 0)
        assert github_count == 3, f"Expected 3 fetches for github.com, got {github_count}"

    def test_exhausted_domain_also_blocks_jina(self, tmp_path):
        """Domain cap returns None before attempting Jina fallback."""
        cap = 1
        cfg = _make_config(max_fetches_per_domain=cap, global_cap=120)
        opener = _make_200_opener()
        fetcher = _make_fetcher(cfg, tmp_path, opener)

        # Prime the domain counter to exhaust it
        fetcher.fetch_count_by_domain["blocked-domain.com"] = cap

        with patch.object(fetcher, "_fetch_via_jina") as mock_jina:
            result = _real_fetch(fetcher, "https://blocked-domain.com/page", 3600)
            mock_jina.assert_not_called()

        assert result is None

    def test_global_cap_still_applies_independently(self, tmp_path):
        """Global cap is checked before per-domain cap; both are enforced."""
        cfg = _make_config(max_fetches_per_domain=100, global_cap=2)
        opener = _make_200_opener()
        fetcher = _make_fetcher(cfg, tmp_path, opener)

        _real_fetch(fetcher, "https://openai.com/a", 3600)
        _real_fetch(fetcher, "https://openai.com/b", 3600)
        # global cap now reached (2), next fetch should return None
        result = _real_fetch(fetcher, "https://openai.com/c", 3600)

        assert result is None, "Global cap should block after 2 fetches"


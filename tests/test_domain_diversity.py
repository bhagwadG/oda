"""Tests for Change 3: per-domain link diversity cap in build_evidence_digest."""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import Optional
from unittest.mock import patch

import pytest

import oda.fetch as _fetch_mod
from oda.config import OdaConfig
from oda.fetch import FetchResult
from oda.pipeline import RunContext
from oda.schemas.candidate import Candidate

_TODAY = datetime.date.today().isoformat()


def _make_candidate(**kw) -> Candidate:
    defaults = dict(
        id="cand-test",
        title="GST Automation for Indian SMEs",
        slug="gst-automation-india-sme",
        opportunity_type="digital",
        geography="india",
        why_now="e-invoicing mandate",
        buyer="SME finance teams",
        pain_point="40 hours/month on manual GST filing",
        wedge="AI zero-config filing",
    )
    defaults.update(kw)
    return Candidate(**defaults)


def _make_ctx(tmp_path: Path, max_links_per_domain: int = 3) -> RunContext:
    config = OdaConfig()
    config.app.source_store.path = str(tmp_path / "sources.sqlite")
    config.fetching.jitter_seconds_min = 0
    config.fetching.jitter_seconds_max = 0
    config.fetching.respect_robots_txt = False
    config.fetching.global_fetch_cap_per_run = 120
    config.quality_gates.evidence_pack.max_links_per_domain = max_links_per_domain
    config.reference_traversal.enabled = False
    return RunContext(
        run_type="digital",
        run_date=_TODAY,
        config=config,
        output_dir=tmp_path / "out",
        slug="gst-automation-india-sme",
    )


def _fetch_result(url: str, title: str, suffix: str = "") -> FetchResult:
    body = (
        f"<html><head><title>{title}</title></head>"
        f"<body>India GST compliance SME automation. "
        f"Analysis shows 42% cost reduction. {suffix}</body></html>"
    )
    from oda.fetch import extract_text_and_title
    text, page_title = extract_text_and_title(body)
    return FetchResult(
        canonical_url=url,
        original_url=url,
        status_code=200,
        content_type="text/html",
        etag="",
        last_modified="",
        content_hash=url,  # ensure unique per URL
        title=page_title or title,
        text_content=text or f"GST compliance India {suffix}",
        from_cache=False,
        raw_html=body,
    )


class TestDomainDiversityCap:
    """Change 3: enforce max_links_per_domain in evidence pack construction."""

    # Seed that returns 15 article links all from the same domain
    _MONO_DOMAIN_SEED = """
    <html><head><title>GST India seed</title></head><body>
    <a href="https://aws.amazon.com/gst-article-1-2025-01-01">AWS GST 1</a>
    <a href="https://aws.amazon.com/gst-article-2-2025-01-02">AWS GST 2</a>
    <a href="https://aws.amazon.com/gst-article-3-2025-01-03">AWS GST 3</a>
    <a href="https://aws.amazon.com/gst-article-4-2025-01-04">AWS GST 4</a>
    <a href="https://aws.amazon.com/gst-article-5-2025-01-05">AWS GST 5</a>
    <a href="https://aws.amazon.com/gst-article-6-2025-01-06">AWS GST 6</a>
    <a href="https://aws.amazon.com/gst-article-7-2025-01-07">AWS GST 7</a>
    <a href="https://aws.amazon.com/gst-article-8-2025-01-08">AWS GST 8</a>
    <a href="https://aws.amazon.com/gst-article-9-2025-01-09">AWS GST 9</a>
    <a href="https://aws.amazon.com/gst-article-10-2025-01-10">AWS GST 10</a>
    <a href="https://aws.amazon.com/gst-article-11-2025-01-11">AWS GST 11</a>
    <a href="https://aws.amazon.com/gst-article-12-2025-01-12">AWS GST 12</a>
    </body></html>
    """

    def _make_fetcher(self, seed_html: str):
        counter = [0]

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            counter[0] += 1
            if "entrackr.com" in url or "inc42.com" in url or "yourstory.com" in url:
                return _fetch_result(url, "Seed Page", seed_html)
            # Every article URL gets a unique body to prevent content-hash dedup
            return _fetch_result(url, f"Article {counter[0]}", f"Unique article {counter[0]}")

        return side_effect

    def test_at_most_three_links_per_domain(self, tmp_path):
        """20 links from aws.amazon.com in seed → at most 3 accepted in evidence pack."""
        from oda.stages.s5_evidence import build_evidence_digest

        fetcher = self._make_fetcher(self._MONO_DOMAIN_SEED)
        ctx = _make_ctx(tmp_path, max_links_per_domain=3)

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=fetcher):
            pack = build_evidence_digest(_make_candidate(), ctx)

        domain_counts: dict = {}
        for lnk in pack.links:
            from urllib.parse import urlparse
            d = urlparse(lnk.url).netloc
            domain_counts[d] = domain_counts.get(d, 0) + 1

        for domain, count in domain_counts.items():
            assert count <= 3, (
                f"Domain {domain} has {count} links (cap=3)"
            )

    def test_cap_of_one_limits_each_domain_to_one(self, tmp_path):
        """With max_links_per_domain=1, each domain contributes at most 1 link."""
        from oda.stages.s5_evidence import build_evidence_digest

        fetcher = self._make_fetcher(self._MONO_DOMAIN_SEED)
        ctx = _make_ctx(tmp_path, max_links_per_domain=1)

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=fetcher):
            pack = build_evidence_digest(_make_candidate(), ctx)

        from urllib.parse import urlparse
        domain_counts: dict = {}
        for lnk in pack.links:
            d = urlparse(lnk.url).netloc
            domain_counts[d] = domain_counts.get(d, 0) + 1

        for domain, count in domain_counts.items():
            assert count <= 1, (
                f"Domain {domain} has {count} links; expected ≤1 with cap=1"
            )

    def test_multiple_domains_each_get_up_to_cap(self, tmp_path):
        """Multiple domains each get up to cap=3 links; no domain exceeds it."""
        from oda.stages.s5_evidence import build_evidence_digest

        # Seed with 4 links per domain
        seed_html = """
        <html><body>
        <a href="https://openai.com/blog/gst-1-2025-01-01">OpenAI GST 1</a>
        <a href="https://openai.com/blog/gst-2-2025-01-02">OpenAI GST 2</a>
        <a href="https://openai.com/blog/gst-3-2025-01-03">OpenAI GST 3</a>
        <a href="https://openai.com/blog/gst-4-2025-01-04">OpenAI GST 4</a>
        <a href="https://arxiv.org/abs/2401.001-2025-01-01">Arxiv 1</a>
        <a href="https://arxiv.org/abs/2401.002-2025-01-02">Arxiv 2</a>
        <a href="https://arxiv.org/abs/2401.003-2025-01-03">Arxiv 3</a>
        <a href="https://arxiv.org/abs/2401.004-2025-01-04">Arxiv 4</a>
        </body></html>
        """
        fetcher = self._make_fetcher(seed_html)
        ctx = _make_ctx(tmp_path, max_links_per_domain=3)

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=fetcher):
            pack = build_evidence_digest(_make_candidate(), ctx)

        from urllib.parse import urlparse
        domain_counts: dict = {}
        for lnk in pack.links:
            d = urlparse(lnk.url).netloc
            domain_counts[d] = domain_counts.get(d, 0) + 1

        for domain, count in domain_counts.items():
            assert count <= 3, f"Domain {domain} exceeded cap: {count}"

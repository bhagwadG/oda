"""Tests for Stage 5: Evidence Digest (compute_sqs, gate, Jaccard, build_evidence_digest)."""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest

import oda.fetch as _fetch_mod
from oda.config import OdaConfig, load_config
from oda.fetch import FetchResult
from oda.pipeline import RunContext
from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidenceLink
from oda.stages.s5_evidence import (
    _candidate_tokens,
    _domain_meta,
    check_sqs_gate,
    compute_sqs,
    jaccard,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_TODAY = datetime.date.today().isoformat()


def _make_candidate(**kw) -> Candidate:
    defaults = dict(
        id="cand-test",
        title="GST Automation for Indian SMEs",
        slug="gst-automation-india-sme",
        opportunity_type="digital",
        geography="india",
        why_now="Mandatory e-invoicing deadline approaching",
        buyer="Indian SME finance teams",
        pain_point="40 hours per month lost to manual GST filing",
        wedge="Zero-config AI-powered filing",
    )
    defaults.update(kw)
    return Candidate(**defaults)


def _make_ctx(tmp_path: Path) -> RunContext:
    config = OdaConfig()
    config.app.source_store.path = str(tmp_path / "sources.sqlite")
    config.fetching.jitter_seconds_min = 0
    config.fetching.jitter_seconds_max = 0
    config.fetching.respect_robots_txt = False
    return RunContext(
        run_type="digital",
        run_date=_TODAY,
        config=config,
        output_dir=tmp_path / "out",
        slug="gst-automation-india-sme",
    )


def _make_evidence_link(url: str, sqs: int, tier: int = 3, source_type: str = "news") -> EvidenceLink:
    return EvidenceLink(
        url=url,
        title=f"Article at {url}",
        tier=tier,  # type: ignore[arg-type]
        source_type=source_type,
        sqs=sqs,
        gist="Some gist.",
        why_it_matters="Some reason.",
        published_date=_TODAY,
        from_cache=False,
    )


# ---------------------------------------------------------------------------
# jaccard()
# ---------------------------------------------------------------------------

class TestJaccard:
    def test_identical_sets(self):
        s = frozenset(["gst", "india", "sme", "compliance"])
        assert jaccard(s, s) == 1.0

    def test_disjoint_sets(self):
        a = frozenset(["gst", "india"])
        b = frozenset(["blockchain", "nft"])
        assert jaccard(a, b) == 0.0

    def test_partial_overlap(self):
        a = frozenset(["gst", "india", "sme"])
        b = frozenset(["gst", "tax", "sme"])
        # intersection=2 (gst, sme), union=4
        assert abs(jaccard(a, b) - 2 / 4) < 1e-9

    def test_empty_sets(self):
        assert jaccard(frozenset(), frozenset()) == 0.0

    def test_one_empty(self):
        a = frozenset(["gst"])
        assert jaccard(a, frozenset()) == 0.0


# ---------------------------------------------------------------------------
# compute_sqs()
# ---------------------------------------------------------------------------

class TestComputeSqs:
    def test_tier1_url_scores_high(self):
        # openai.com is tier 1, source_type=research
        score = compute_sqs(
            url="https://openai.com/blog/gpt-4",
            title="GPT-4 Technical Report",
            text="We trained GPT-4 on 100B tokens; it achieves 92% on MMLU.",
            published_date=_TODAY,
        )
        # authority(28) + primariness(20) + recency(15) + specificity>0 - penalties(0)
        assert score >= 60

    def test_tier4_forum_scores_lower_than_tier1(self):
        s4 = compute_sqs(
            url="https://news.ycombinator.com/item?id=123",
            title="Who is building GST for SMEs?",
            text="Great discussion about the space.",
            published_date=_TODAY,
        )
        s1 = compute_sqs(
            url="https://openai.com/blog/gpt-4",
            title="GPT-4 Technical Report",
            text="GPT-4 achieves 92% on MMLU in 1000 tokens.",
            published_date=_TODAY,
        )
        assert s1 > s4

    def test_old_article_has_lower_recency(self):
        old = compute_sqs(
            url="https://entrackr.com/old-article",
            title="Old Article",
            text="Some text",
            published_date="2019-01-01",
        )
        recent = compute_sqs(
            url="https://entrackr.com/new-article",
            title="New Article",
            text="Some text",
            published_date=_TODAY,
        )
        assert recent > old

    def test_score_bounded_0_to_100(self):
        extremes = [
            compute_sqs("https://openai.com/", "t", "x" * 5000, _TODAY),
            compute_sqs("https://spam.com/", "sign up for free trial", "click here", ""),
        ]
        for s in extremes:
            assert 0 <= s <= 100

    def test_promotional_content_penalised(self):
        with_promo = compute_sqs(
            url="https://example.com/",
            title="Download our free trial now",
            text="Click here to sign up for free and download our product.",
            published_date="",
        )
        no_promo = compute_sqs(
            url="https://example.com/",
            title="Research findings",
            text="We studied 500 SMEs across India and found the compliance cost is 12% revenue.",
            published_date=_TODAY,
        )
        assert no_promo > with_promo

    def test_unknown_domain_uses_defaults(self):
        score = compute_sqs("https://randomobscure.io/page", "Title", "Content", _TODAY)
        assert 0 <= score <= 100

    def test_empty_date_gives_minimal_recency(self):
        with_date = compute_sqs("https://openai.com/blog/x", "T", "Text 100%", _TODAY)
        without_date = compute_sqs("https://openai.com/blog/x", "T", "Text 100%", "")
        # no-date recency=5, today recency=15 → with_date should be higher
        assert with_date > without_date


# ---------------------------------------------------------------------------
# check_sqs_gate()
# ---------------------------------------------------------------------------

class TestCheckSqsGate:
    def _gate(self):
        return OdaConfig().quality_gates.evidence_pack

    def _build_pack(self, sqs_values, tiers=None, source_types=None):
        tiers = tiers or [3] * len(sqs_values)
        source_types = source_types or ["news"] * len(sqs_values)
        return [
            _make_evidence_link(
                f"https://site{i}.com/",
                sqs_values[i],
                tier=tiers[i],
                source_type=source_types[i],
            )
            for i in range(len(sqs_values))
        ]

    def test_passes_happy_path(self):
        # 10 links, 7 >= 70, 3 >= 85, 1 < 60, 3 distinct tiers, 3 distinct source_types
        links = (
            self._build_pack([85, 85, 85, 75, 75, 75, 71, 65, 65, 55],
                             tiers=[1, 1, 2, 3, 3, 3, 4, 4, 4, 5],
                             source_types=["research", "blog", "news", "news", "news",
                                           "policy", "forum", "forum", "forum", "marketplace"])
        )
        assert check_sqs_gate(links, self._gate()) is True

    def test_fails_too_few_links(self):
        links = self._build_pack([85, 85, 85, 75, 75, 71])  # only 6, need min 8
        assert check_sqs_gate(links, self._gate()) is False

    def test_fails_too_many_links(self):
        links = self._build_pack([75] * 13)  # 13, max is 12
        assert check_sqs_gate(links, self._gate()) is False

    def test_fails_min_links_sqs_70(self):
        # 8 links, only 4 have sqs >= 70 (need 6)
        links = self._build_pack(
            [85, 75, 70, 70, 59, 55, 50, 45],
            tiers=[1, 2, 3, 4, 3, 3, 4, 5],
            source_types=["research", "news", "news", "forum", "news", "blog", "forum", "marketplace"],
        )
        assert check_sqs_gate(links, self._gate()) is False

    def test_fails_min_links_sqs_85(self):
        # 8 links, only 1 has sqs >= 85 (need 2)
        links = self._build_pack(
            [85, 75, 70, 70, 71, 71, 70, 72],
            tiers=[1, 2, 3, 4, 3, 3, 4, 5],
            source_types=["research", "news", "news", "forum", "news", "blog", "forum", "marketplace"],
        )
        assert check_sqs_gate(links, self._gate()) is False

    def test_fails_max_links_below_60(self):
        # 8 links, 3 below 60 (max is 2)
        links = self._build_pack(
            [85, 85, 75, 72, 70, 55, 50, 45],
            tiers=[1, 1, 2, 3, 4, 3, 4, 5],
            source_types=["research", "blog", "news", "news", "forum", "news", "forum", "marketplace"],
        )
        assert check_sqs_gate(links, self._gate()) is False

    def test_fails_min_distinct_tiers(self):
        # All tier 3 — only 1 distinct tier, need 2
        links = self._build_pack([85, 85, 75, 75, 75, 72, 70, 71], tiers=[3] * 8)
        assert check_sqs_gate(links, self._gate()) is False

    def test_fails_min_distinct_source_types(self):
        # All "news" — only 1 distinct type, need 2; use 2 tiers to pass tier gate
        links = self._build_pack(
            [85, 85, 75, 75, 75, 72, 70, 71],
            tiers=[1, 1, 2, 2, 3, 3, 4, 4],
            source_types=["news"] * 8,
        )
        assert check_sqs_gate(links, self._gate()) is False


# ---------------------------------------------------------------------------
# build_evidence_digest — offline (conftest patches fetch → None)
# ---------------------------------------------------------------------------

class TestBuildEvidenceDigestOffline:
    """With all HTTP calls returning None, the evidence pack must be empty
    and sqs_gate_passed must be False."""

    def test_returns_evidence_pack_with_gate_false(self, tmp_path):
        # conftest._no_live_http fixture is active; SafeFetcher.fetch returns None
        from oda.stages.s5_evidence import build_evidence_digest

        candidate = _make_candidate()
        ctx = _make_ctx(tmp_path)
        pack = build_evidence_digest(candidate, ctx)
        assert pack.candidate_id == "cand-test"
        assert pack.links == []
        assert pack.sqs_gate_passed is False
        assert pack.refs_followed_total == 0

    def test_physical_run_type(self, tmp_path):
        from oda.stages.s5_evidence import build_evidence_digest

        candidate = _make_candidate(opportunity_type="physical")
        ctx = _make_ctx(tmp_path)
        ctx.run_type = "physical"
        pack = build_evidence_digest(candidate, ctx)
        assert pack.candidate_id == "cand-test"
        assert pack.sqs_gate_passed is False


# ---------------------------------------------------------------------------
# build_evidence_digest — mocked fetcher returning simulated pages
# ---------------------------------------------------------------------------

def _make_fetch_result(url: str, title: str, html: str = "", from_cache: bool = False) -> FetchResult:
    from oda.fetch import extract_text_and_title
    if not html:
        html = f"<html><head><title>{title}</title></head><body>{title} body text with numbers like 42%.</body></html>"
    text, page_title = extract_text_and_title(html)
    return FetchResult(
        canonical_url=url,
        original_url=url,
        status_code=200,
        content_type="text/html",
        etag="",
        last_modified="",
        content_hash="abc",
        title=page_title or title,
        text_content=text,
        from_cache=from_cache,
        raw_html=html,
    )


class TestBuildEvidenceDigestWithMockedFetcher:
    """Restore real SafeFetcher.fetch; mock url_opener via patching SafeFetcher init."""

    # HTML for the seed page — contains 12 outbound links that match candidate tokens
    _SEED_HTML = """<html><head><title>Entrackr India</title></head><body>
    <a href="https://openai.com/blog/gst-2025-01-15">GST compliance 2025</a>
    <a href="https://arxiv.org/abs/2025.01001">LLM invoice parsing research</a>
    <a href="https://www.meity.gov.in/policy-2025-01-01">MEITY e-invoicing policy</a>
    <a href="https://rbi.org.in/msme-compliance-2025-01-01">RBI MSME credit report</a>
    <a href="https://inc42.com/india-sme-gst-2025-01-01">SME fintech funding</a>
    <a href="https://entrackr.com/gst-automation-2025-01-01">GST automation startups</a>
    <a href="https://github.com/gst-sdk/gst-filing">Open-source GST SDK</a>
    <a href="https://news.ycombinator.com/item/gst-sme">HN: GST for small business</a>
    <a href="https://yourstory.com/india-sme-tax-2025-01-01">India SME tax burden</a>
    <a href="https://stripe.com/blog/india-tax-2025-01-01">Stripe India tax expansion</a>
    </body></html>"""

    def _make_url_fetcher(self, seed_html: str):
        """Return a fetch side_effect function that serves specific HTML per URL."""
        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            # Seed URLs → return seed HTML
            if any(seed in url for seed in ["entrackr.com/", "inc42.com/", "yourstory.com/",
                                             "news.ycombinator.com/"]):
                return _make_fetch_result(url, "Seed Page", seed_html)
            # Link URLs → return article pages
            return _make_fetch_result(
                url,
                f"Article: {url.split('/')[-1]}",
                f"<html><title>Article</title><body>India GST compliance costs {url.split('/')[-1]}. "
                f"Numbers: 42% reduction, 100 hours saved, INR 50000 per year. Analysis of SME tax burden.</body></html>",
            )
        return side_effect

    def test_returns_links_when_fetch_succeeds(self, monkeypatch, tmp_path):
        """With mocked fetch returning rich HTML, pack must have links and gate may pass."""
        side_effect = self._make_url_fetcher(self._SEED_HTML)

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            from oda.stages.s5_evidence import build_evidence_digest

            candidate = _make_candidate()
            ctx = _make_ctx(tmp_path)
            pack = build_evidence_digest(candidate, ctx)

        assert pack.candidate_id == "cand-test"
        assert len(pack.links) > 0, "Expected at least one evidence link"
        for lnk in pack.links:
            assert 0 <= lnk.sqs <= 100
            assert lnk.url
            assert lnk.title

    def test_cache_hits_counted_separately(self, monkeypatch, tmp_path):
        """links returned with from_cache=True are counted in cache_hits."""
        call_count = [0]

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            call_count[0] += 1
            # First call: cache miss; subsequent: cache hit
            from_cache = call_count[0] > 1
            return _make_fetch_result(url, "Page", self._SEED_HTML, from_cache=from_cache)

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            from oda.stages.s5_evidence import build_evidence_digest

            candidate = _make_candidate()
            ctx = _make_ctx(tmp_path)
            pack = build_evidence_digest(candidate, ctx)

        # After first call (miss), all subsequent fetches are cache hits
        total = pack.cache_hits + pack.cache_misses
        assert total == len(pack.links)

    def test_gate_fails_when_no_seed_links_returned(self, monkeypatch, tmp_path):
        """If seed returns no links, discovered list is empty → gate fails."""
        seed_result = _make_fetch_result(
            "https://entrackr.com/",
            "Seed",
            "<html><body>No outbound links here.</body></html>",
        )

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            return seed_result

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            from oda.stages.s5_evidence import build_evidence_digest

            candidate = _make_candidate()
            ctx = _make_ctx(tmp_path)
            pack = build_evidence_digest(candidate, ctx)

        assert pack.sqs_gate_passed is False

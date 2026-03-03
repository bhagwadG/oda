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
from oda.stages._utils import serialize_evidence_links
from oda.stages.s5_evidence import (
    _candidate_tokens,
    _domain_meta,
    _penalties,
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
        score, _ = compute_sqs(
            url="https://openai.com/blog/gpt-4",
            title="GPT-4 Technical Report",
            text="We trained GPT-4 on 100B tokens; it achieves 92% on MMLU.",
            published_date=_TODAY,
        )
        # authority(25) + primariness(15) + recency(15) + specificity>0 - penalties(0)
        assert score >= 55

    def test_tier4_forum_scores_lower_than_tier1(self):
        s4, _ = compute_sqs(
            url="https://news.ycombinator.com/item?id=123",
            title="Who is building GST for SMEs?",
            text="Great discussion about the space.",
            published_date=_TODAY,
        )
        s1, _ = compute_sqs(
            url="https://openai.com/blog/gpt-4",
            title="GPT-4 Technical Report",
            text="GPT-4 achieves 92% on MMLU in 1000 tokens.",
            published_date=_TODAY,
        )
        assert s1 > s4

    def test_old_article_has_lower_recency(self):
        old, _ = compute_sqs(
            url="https://entrackr.com/old-article",
            title="Old Article",
            text="Some text",
            published_date="2019-01-01",
        )
        recent, _ = compute_sqs(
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
        for sqs, _ in extremes:
            assert 0 <= sqs <= 100

    def test_promotional_content_penalised(self):
        with_promo, _ = compute_sqs(
            url="https://example.com/",
            title="Download our free trial now",
            text="Click here to sign up for free and download our product.",
            published_date="",
        )
        no_promo, _ = compute_sqs(
            url="https://example.com/",
            title="Research findings",
            text="We studied 500 SMEs across India and found the compliance cost is 12% revenue.",
            published_date=_TODAY,
        )
        assert no_promo > with_promo

    def test_unknown_domain_uses_defaults(self):
        score, _ = compute_sqs("https://randomobscure.io/page", "Title", "Content", _TODAY)
        assert 0 <= score <= 100

    def test_empty_date_gives_minimal_recency(self):
        with_date, _ = compute_sqs("https://openai.com/blog/x", "T", "Text 100%", _TODAY)
        without_date, _ = compute_sqs("https://openai.com/blog/x", "T", "Text 100%", "")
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
            # First call: cache miss (seed page); subsequent: cache hit with unique content
            from_cache = call_count[0] > 1
            # Each URL gets unique content to avoid content-hash dedup
            html = (
                f"<html><head><title>Page {call_count[0]}</title></head>"
                f"<body>Unique content {call_count[0]} for {url} about GST compliance.</body></html>"
            ) if from_cache else self._SEED_HTML
            return _make_fetch_result(url, f"Page {call_count[0]}", html, from_cache=from_cache)

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            from oda.stages.s5_evidence import build_evidence_digest

            candidate = _make_candidate()
            ctx = _make_ctx(tmp_path)
            pack = build_evidence_digest(candidate, ctx)

        # After first call (miss), all subsequent fetches are cache hits
        total = pack.cache_hits + pack.cache_misses
        # total fetches >= links (some fetches may be rejected by SQS/domain cap)
        assert total >= len(pack.links)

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


# ---------------------------------------------------------------------------
# compute_rvs
# ---------------------------------------------------------------------------

class TestComputeRvs:
    def test_primary_source_scores_higher_than_forum(self):
        from oda.stages.s5_evidence import compute_rvs
        gov_score = compute_rvs("https://dpiit.gov.in/reports/annual-2024", "Annual report")
        forum_score = compute_rvs("https://quora.com/What-is-GST", "My opinion on GST")
        assert gov_score > forum_score

    def test_numeric_anchor_bonus(self):
        from oda.stages.s5_evidence import compute_rvs
        base_url = "https://nasscom.in/report/sme-2024"
        no_num = compute_rvs(base_url, "Read more")
        with_num = compute_rvs(base_url, "42% reduction in compliance time")
        assert with_num > no_num

    def test_social_share_penalty(self):
        from oda.stages.s5_evidence import compute_rvs
        share_url = "https://twitter.com/share?url=https://example.com"
        blog_url = "https://randomtechblog.io/post/gst-software"
        share_score = compute_rvs(share_url, "Share this")
        blog_score = compute_rvs(blog_url, "GST software review")
        assert share_score <= blog_score


# ---------------------------------------------------------------------------
# extract_claim_signatures
# ---------------------------------------------------------------------------

class TestExtractClaimSignatures:
    def test_extracts_percentage_with_context(self):
        from oda.stages.s5_evidence import extract_claim_signatures
        text = "Companies report a 40% reduction in compliance hours after switching software."
        sigs = extract_claim_signatures(text)
        numbers = [s[0] for s in sigs]
        assert "40%" in numbers

    def test_requires_two_keywords(self):
        from oda.stages.s5_evidence import extract_claim_signatures
        # Only 1 keyword in window ("Revenue") → filtered out (<2 required)
        text = "Revenue 2025."
        sigs = extract_claim_signatures(text)
        numbers = [s[0] for s in sigs]
        assert "2025" not in numbers

    def test_normalises_comma_numbers(self):
        from oda.stages.s5_evidence import extract_claim_signatures
        text = "Over 50,000 businesses registered in India for e-invoicing compliance."
        sigs = extract_claim_signatures(text)
        numbers = [s[0] for s in sigs]
        assert "50000" in numbers


# ---------------------------------------------------------------------------
# apply_corroboration_bonus
# ---------------------------------------------------------------------------

class TestApplyCorroborationBonus:
    def test_bonus_awarded_cross_domain(self):
        from oda.stages.s5_evidence import apply_corroboration_bonus
        link_a = _make_evidence_link("https://nasscom.in/report", 60)
        link_b = _make_evidence_link("https://entrackr.com/article", 55)
        texts = {
            "https://nasscom.in/report": "SMEs report 42% reduction in GST compliance burden after switching to software.",
            "https://entrackr.com/article": "India SMEs see 42% drop in compliance hours due to GST automation software.",
        }
        result = apply_corroboration_bonus(
            [link_a, link_b], texts,
            bonus_per_hit=10, max_bonus=20, min_overlap=0.1,
        )
        sqs_values = {r.url: r.sqs for r in result}
        assert sqs_values["https://nasscom.in/report"] > 60
        assert sqs_values["https://entrackr.com/article"] > 55

    def test_no_bonus_same_domain(self):
        from oda.stages.s5_evidence import apply_corroboration_bonus
        link_a = _make_evidence_link("https://nasscom.in/report1", 60)
        link_b = _make_evidence_link("https://nasscom.in/report2", 58)
        texts = {
            "https://nasscom.in/report1": "SMEs see 42% reduction in GST compliance due to automation software.",
            "https://nasscom.in/report2": "India SMEs report 42% drop in compliance hours using GST automation software.",
        }
        result = apply_corroboration_bonus(
            [link_a, link_b], texts,
            bonus_per_hit=10, max_bonus=20, min_overlap=0.2,
        )
        sqs_values = {r.url: r.sqs for r in result}
        assert sqs_values["https://nasscom.in/report1"] == 60
        assert sqs_values["https://nasscom.in/report2"] == 58

    def test_bonus_capped_at_max(self):
        from oda.stages.s5_evidence import apply_corroboration_bonus
        links = [_make_evidence_link(f"https://domain{i}.com/page", 50) for i in range(6)]
        texts = {
            f"https://domain{i}.com/page": (
                "Study shows 99% improvement in GST compliance efficiency for Indian SMEs using automation software."
            )
            for i in range(6)
        }
        result = apply_corroboration_bonus(
            links, texts,
            bonus_per_hit=8, max_bonus=15, min_overlap=0.2,
        )
        for r in result:
            assert r.sqs <= 50 + 15

    def test_sqs_clamped_at_100(self):
        from oda.stages.s5_evidence import apply_corroboration_bonus
        link_a = _make_evidence_link("https://nasscom.in/report", 95)
        link_b = _make_evidence_link("https://entrackr.com/article", 70)
        texts = {
            "https://nasscom.in/report": "India SMEs reduce GST compliance burden by 42% using automation software.",
            "https://entrackr.com/article": "SMEs report 42% drop in GST compliance hours with software automation.",
        }
        result = apply_corroboration_bonus(
            [link_a, link_b], texts,
            bonus_per_hit=20, max_bonus=30, min_overlap=0.2,
        )
        for r in result:
            assert r.sqs <= 100


# ---------------------------------------------------------------------------
# TestReferenceTraversal — integration tests (depth-2)
# ---------------------------------------------------------------------------

class TestReferenceTraversal:
    """Tests for depth-2 reference traversal inside build_evidence_digest (R1/R2)."""

    _SEED_HTML = (
        "<html><body>"
        '<a href="https://nasscom.in/report">India GST compliance automation NASSCOM SME report 2025</a> '
        '<a href="https://entrackr.com/article">India SME GST automation startup filing Entrackr article</a>'
        "</body></html>"
    )

    _EVIDENCE_HTML_TEMPLATE = (
        "<html><body>"
        "GST automation software helps Indian SMEs reduce compliance burden by 42%."
        ' <a href="https://pib.gov.in/ref{i}a">PIB India GST filing compliance 40% reduction data 2025</a>'
        ' <a href="https://pib.gov.in/ref{i}b">PIB India SME GST secondary report</a>'
        ' <a href="https://pib.gov.in/ref{i}c">PIB India GST tertiary data</a>'
        ' <a href="https://quora.com/share?opinion={i}">Share this opinion</a>'
        "</body></html>"
    )

    def _build_pages(self):
        pages = {}
        pages["https://entrackr.com/"] = _make_fetch_result(
            "https://entrackr.com/", "Seed", self._SEED_HTML
        )
        for domain, idx in [("https://nasscom.in/report", 1), ("https://entrackr.com/article", 2)]:
            html = self._EVIDENCE_HTML_TEMPLATE.format(i=idx)
            pages[domain] = _make_fetch_result(domain, f"Evidence {idx}", html)
        for idx in [1, 2]:
            for suffix in ["a", "b", "c"]:
                ref_url = f"https://pib.gov.in/ref{idx}{suffix}"
                pages[ref_url] = _make_fetch_result(ref_url, f"PIB ref {idx}{suffix}")
        return pages

    def test_traversal_respects_per_doc_cap(self, tmp_path):
        """max_follow_links_per_document=2 → at most 2 depth-2 refs per depth-1 parent."""
        from oda.stages.s5_evidence import build_evidence_digest

        pages = self._build_pages()

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            return pages.get(url)

        config = OdaConfig()
        config.app.source_store.path = str(tmp_path / "s.sqlite")
        config.fetching.jitter_seconds_min = 0
        config.fetching.jitter_seconds_max = 0
        config.fetching.respect_robots_txt = False
        config.fetching.global_fetch_cap_per_run = 60
        config.reference_traversal.enabled = True
        config.reference_traversal.max_depth = 2
        config.reference_traversal.max_follow_links_per_document = 2
        config.reference_traversal.min_rvs_to_follow = 20
        config.reference_traversal.require_feasibility_pass = False

        ctx = RunContext(
            run_type="digital",
            run_date=_TODAY,
            config=config,
            output_dir=tmp_path / "out",
            slug="gst-auto",
        )

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            pack = build_evidence_digest(_make_candidate(), ctx)

        d1_urls = {"https://nasscom.in/report", "https://entrackr.com/article"}
        depth2_urls = {lk.url for lk in pack.links} - d1_urls
        assert pack.refs_followed_total <= 4        # 2 parents × 2 cap
        assert pack.max_depth_reached == 2
        assert len(depth2_urls) > 0

    def test_traversal_disabled_keeps_counters_zero(self, tmp_path):
        """reference_traversal.enabled=False → no depth-2 refs or traversal counters."""
        from oda.stages.s5_evidence import build_evidence_digest

        pages = self._build_pages()

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            return pages.get(url)

        config = OdaConfig()
        config.app.source_store.path = str(tmp_path / "s.sqlite")
        config.fetching.jitter_seconds_min = 0
        config.fetching.jitter_seconds_max = 0
        config.fetching.respect_robots_txt = False
        config.reference_traversal.enabled = False

        ctx = RunContext(
            run_type="digital",
            run_date=_TODAY,
            config=config,
            output_dir=tmp_path / "out",
            slug="gst-auto",
        )

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            pack = build_evidence_digest(_make_candidate(), ctx)

        assert pack.refs_followed_total == 0
        assert pack.refs_skipped_total == 0
        assert pack.max_depth_reached <= 1

    def test_r0_cache_hit_uses_persisted_outlinks(self, tmp_path):
        """Cache hit (from_cache=True, raw_html='') yields depth-2 refs via outlinks_json."""
        import json as _json
        from oda.source_store import SourceStore
        from oda.stages.s5_evidence import build_evidence_digest

        store_path = str(tmp_path / "s.sqlite")
        store = SourceStore(store_path)
        store.put(
            {
                "canonical_url": "https://nasscom.in/report",
                "original_url": "https://nasscom.in/report",
                "title": "NASSCOM report",
                "text_content": "GST automation benefit 42% for Indian SMEs software compliance.",
                "content_hash": "abc",
                "status_code": 200,
                "content_type": "text/html",
                "etag": "",
                "last_modified": "",
                "outlinks_json": _json.dumps([
                    ["https://pib.gov.in/persisted-ref", "India GST SME filing compliance 40% cost reduction official data"],
                ]),
            }
        )

        seed_html = '<html><body><a href="https://nasscom.in/report">India GST compliance automation NASSCOM SME report</a></body></html>'

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            if url == "https://entrackr.com/":
                return _make_fetch_result("https://entrackr.com/", "Seed", seed_html)
            if url == "https://nasscom.in/report":
                return _make_fetch_result(
                    "https://nasscom.in/report", "NASSCOM report", html="", from_cache=True
                )
            if url == "https://pib.gov.in/persisted-ref":
                return _make_fetch_result("https://pib.gov.in/persisted-ref", "PIB ref")
            return None

        config = OdaConfig()
        config.app.source_store.path = store_path
        config.fetching.jitter_seconds_min = 0
        config.fetching.jitter_seconds_max = 0
        config.fetching.respect_robots_txt = False
        config.fetching.global_fetch_cap_per_run = 60
        config.reference_traversal.enabled = True
        config.reference_traversal.max_depth = 2
        config.reference_traversal.max_follow_links_per_document = 3
        config.reference_traversal.min_rvs_to_follow = 0
        config.reference_traversal.require_feasibility_pass = False

        ctx = RunContext(
            run_type="digital",
            run_date=_TODAY,
            config=config,
            output_dir=tmp_path / "out",
            slug="gst-auto",
        )

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            pack = build_evidence_digest(_make_candidate(), ctx)

        urls = {lk.url for lk in pack.links}
        assert "https://pib.gov.in/persisted-ref" in urls, (
            "depth-2 ref from persisted outlinks_json should appear in evidence_links"
        )


# ---------------------------------------------------------------------------
# _penalties() fix — skip first 200 chars
# ---------------------------------------------------------------------------

class TestPenaltiesSkipFirst200:
    def test_promo_in_first_200_not_penalised(self):
        """Promotional text in first 200 chars (nav boilerplate) should not trigger penalty."""
        # "download our" is at position 0–50 (within first 200 chars)
        text = "download our app " + ("x " * 200)
        penalty = _penalties(text, "Normal Title")
        assert penalty == 0

    def test_promo_after_200_still_penalised(self):
        """Promotional text after position 200 still triggers penalty."""
        # Pad first 200 chars with neutral text, then include promo
        text = ("neutral content " * 15) + "download our premium product today"
        penalty = _penalties(text, "Normal Title")
        assert penalty >= 15


# ---------------------------------------------------------------------------
# Content-hash dedup
# ---------------------------------------------------------------------------

class TestContentHashDedup:
    def test_content_hash_dedup_skips_duplicate(self, tmp_path):
        """Same text from two different URLs → only first link added to pack."""
        from oda.stages.s5_evidence import build_evidence_digest

        identical_text = "India GST compliance 42% reduction SME automation " * 20

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            if "entrackr.com/" == url.rstrip("/") + "/":
                # Seed page with two outlinks pointing to different domains
                return _make_fetch_result(
                    url, "Seed",
                    '<html><body>'
                    '<a href="https://nasscom.in/report-gst-2025-01-01">NASSCOM GST</a>'
                    '<a href="https://dpiit.gov.in/report-gst-2025-01-01">DPIIT GST</a>'
                    '</body></html>',
                )
            # Both evidence URLs return identical text content
            return FetchResult(
                canonical_url=url,
                original_url=url,
                status_code=200,
                content_type="text/html",
                etag="",
                last_modified="",
                content_hash="abc",
                title="Article",
                text_content=identical_text,
                from_cache=False,
                raw_html="",
            )

        config = OdaConfig()
        config.app.source_store.path = str(tmp_path / "s.sqlite")
        config.fetching.jitter_seconds_min = 0
        config.fetching.jitter_seconds_max = 0
        config.fetching.respect_robots_txt = False
        config.fetching.global_fetch_cap_per_run = 60
        config.reference_traversal.enabled = False

        ctx = RunContext(
            run_type="digital",
            run_date=_TODAY,
            config=config,
            output_dir=tmp_path / "out",
            slug="gst-auto",
        )

        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            pack = build_evidence_digest(_make_candidate(), ctx)

        # Only one of the two identical-content URLs should survive
        urls = [lk.url for lk in pack.links]
        nasscom = [u for u in urls if "nasscom.in" in u]
        dpiit = [u for u in urls if "dpiit.gov.in" in u]
        assert len(nasscom) + len(dpiit) <= 1, (
            f"Content-hash dedup should skip duplicate; got nasscom={nasscom}, dpiit={dpiit}"
        )


# ---------------------------------------------------------------------------
# serialize_evidence_links
# ---------------------------------------------------------------------------

class TestSerializeEvidenceLinks:
    def test_includes_published_date_and_why(self):
        """Default serialization includes published_date and why_it_matters."""
        from oda.schemas.evidence import EvidencePack
        link = _make_evidence_link("https://example.com/", 80)
        pack = EvidencePack(candidate_id="c1", links=[link])
        result = serialize_evidence_links(pack)
        assert len(result) == 1
        assert "published_date" in result[0]
        assert "why_it_matters" in result[0]

    def test_body_text_when_requested(self):
        """include_body=True adds body_text field when non-empty."""
        from oda.schemas.evidence import EvidencePack
        link = EvidenceLink(
            url="https://example.com/",
            title="Test",
            tier=3,
            source_type="news",
            sqs=80,
            gist="A gist",
            why_it_matters="Reason",
            body_text="Full body text here for LLM context",
        )
        pack = EvidencePack(candidate_id="c1", links=[link])

        without = serialize_evidence_links(pack, include_body=False)
        assert "body_text" not in without[0]

        with_body = serialize_evidence_links(pack, include_body=True)
        assert with_body[0]["body_text"] == "Full body text here for LLM context"

    def test_body_text_omitted_when_empty(self):
        """include_body=True but empty body_text → key not included."""
        from oda.schemas.evidence import EvidencePack
        link = _make_evidence_link("https://example.com/", 80)
        pack = EvidencePack(candidate_id="c1", links=[link])
        result = serialize_evidence_links(pack, include_body=True)
        assert "body_text" not in result[0]


# ---------------------------------------------------------------------------
# _entity_retry_seeds (Change D)
# ---------------------------------------------------------------------------

class TestEntityRetrySeeds:
    """Unit tests for the Phase 2.5 rescue seed helper."""

    def _make_organic_candidate(self) -> Candidate:
        return Candidate(
            id="cand-organic",
            title="Organic Certification Traceability Platform India",
            slug="organic-cert-india",
            opportunity_type="physical",
            geography="india",
            why_now="APEDA digitisation mandate 2025",
            buyer="Organic farmers and exporters",
            pain_point="Opaque paper-based certification blocks export access",
            wedge="Blockchain traceability for organic certification",
        )

    def test_returns_list_of_https_urls(self):
        from oda.stages.s5_evidence import _entity_retry_seeds, _candidate_tokens
        cand = self._make_organic_candidate()
        cand_toks = _candidate_tokens(cand)
        seeds = _entity_retry_seeds(cand_toks, cand, set())
        assert isinstance(seeds, list)
        assert all(s.startswith("https://") for s in seeds)

    def test_skips_already_fetched_domains(self):
        from oda.stages.s5_evidence import _entity_retry_seeds, _candidate_tokens
        cand = self._make_organic_candidate()
        cand_toks = _candidate_tokens(cand)
        # Pre-populate fetched_domains with all possible _DOMAIN_META keys
        from oda.stages.s5_evidence import _DOMAIN_META
        all_domains = set(_DOMAIN_META.keys())
        seeds = _entity_retry_seeds(cand_toks, cand, all_domains)
        assert seeds == [], "All domains fetched → no rescue seeds returned"

    def test_agriculture_candidate_finds_apeda_or_icar(self):
        """An organic/agriculture candidate should discover agriculture-focused domains."""
        from oda.stages.s5_evidence import _entity_retry_seeds, _candidate_tokens
        cand = self._make_organic_candidate()
        cand_toks = _candidate_tokens(cand)
        seeds = _entity_retry_seeds(cand_toks, cand, set(), max_seeds=10)
        seed_domains = {s.split("/")[2] for s in seeds}  # extract hostname
        agriculture_domains = {"icar.org.in", "agmarknet.gov.in", "nabard.org",
                                "apeda.gov.in", "agfundernews.com", "icrisat.org"}
        assert seed_domains & agriculture_domains, (
            f"Agriculture candidate should find at least one agri domain; got {seed_domains}"
        )

    def test_max_seeds_limits_output(self):
        from oda.stages.s5_evidence import _entity_retry_seeds, _candidate_tokens
        cand = self._make_organic_candidate()
        cand_toks = _candidate_tokens(cand)
        seeds = _entity_retry_seeds(cand_toks, cand, set(), max_seeds=3)
        assert len(seeds) <= 3

    def test_unrelated_candidate_returns_empty_or_few(self):
        """A completely unrelated candidate (rugby) should get no rescue seeds."""
        from oda.stages.s5_evidence import _entity_retry_seeds, _candidate_tokens
        cand = Candidate(
            id="cand-rugby",
            title="Rugby World Cup Live Streaming Platform",
            slug="rugby-streaming",
            opportunity_type="digital",
            geography="global",
            why_now="2025 Rugby World Cup",
            buyer="Rugby fans",
            pain_point="No affordable streaming",
            wedge="Low-latency peer-to-peer streaming",
        )
        cand_toks = _candidate_tokens(cand)
        seeds = _entity_retry_seeds(cand_toks, cand, set(), max_seeds=5)
        # A rugby candidate's tokens (rugby, world, cup, streaming, fans, etc.) have near-zero
        # Jaccard with any _DOMAIN_META domain names (nasscom, apeda, icar, etc.)
        assert len(seeds) <= 2, (
            f"Unrelated candidate should get few rescue seeds, got {len(seeds)}: {seeds}"
        )


# ---------------------------------------------------------------------------
# Phase 2.5 rescue — integration test (Change D)
# ---------------------------------------------------------------------------

class TestPhase25Rescue:
    """Integration test: Phase 2.5 fires when pack is underfilled and finds rescue seeds."""

    def test_phase25_adds_links_from_rescue_seed(self, tmp_path):
        """Phase 2.5 should fetch rescue seeds and add links when pack is underfilled.

        Setup:
        - seed pages return no relevant outlinks (pack stays empty after Phase 2)
        - _entity_retry_seeds is mocked to return a specific rescue URL
        - That rescue URL returns a page with a relevant evidence link
        """
        from unittest.mock import patch as _patch
        from oda.stages.s5_evidence import build_evidence_digest

        rescue_seed_url = "https://apeda.gov.in/"
        rescue_article_url = "https://apeda.gov.in/organic-certification-india-2025-01-01"

        rescue_article_html = (
            "<html><head><title>APEDA Organic Cert India</title></head><body>"
            "APEDA organic certification traceability platform India farmers 42% export growth. "
            "Blockchain certification organic farmers India APEDA mandate compliance 2025."
            "</body></html>"
        )

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            # All normal seeds return minimal HTML with no relevant outlinks
            if url == rescue_seed_url:
                return _make_fetch_result(
                    rescue_seed_url, "APEDA seed",
                    f'<html><body><a href="{rescue_article_url}">'
                    "APEDA India organic certification farmers export traceability</a></body></html>",
                )
            if url == rescue_article_url:
                return _make_fetch_result(rescue_article_url, "APEDA Organic Cert India",
                                          rescue_article_html)
            # Seed page — returns empty outlinks (no relevant articles)
            return _make_fetch_result(url, "Seed", "<html><body>no links here</body></html>")

        config = OdaConfig()
        config.app.source_store.path = str(tmp_path / "s.sqlite")
        config.fetching.jitter_seconds_min = 0
        config.fetching.jitter_seconds_max = 0
        config.fetching.respect_robots_txt = False
        config.fetching.global_fetch_cap_per_run = 80
        config.reference_traversal.enabled = False

        candidate = Candidate(
            id="cand-organic",
            title="Organic Certification Traceability Platform India",
            slug="organic-cert-india",
            opportunity_type="physical",
            geography="india",
            why_now="APEDA digitisation mandate 2025",
            buyer="Organic farmers and exporters",
            pain_point="Opaque paper-based certification blocks export access",
            wedge="Blockchain traceability for organic certification",
        )

        ctx = RunContext(
            run_type="physical",
            run_date=_TODAY,
            config=config,
            output_dir=tmp_path / "out",
            slug="organic-cert-india",
        )

        # Patch _entity_retry_seeds to force return of our rescue seed
        with _patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect), \
             _patch(
                "oda.stages.s5_evidence._entity_retry_seeds",
                return_value=[rescue_seed_url],
             ):
            pack = build_evidence_digest(candidate, ctx)

        rescue_urls = [lk.url for lk in pack.links if "apeda.gov.in" in lk.url]
        assert len(rescue_urls) >= 1, (
            f"Phase 2.5 rescue should have added at least one apeda.gov.in link; "
            f"got pack links: {[lk.url for lk in pack.links]}"
        )

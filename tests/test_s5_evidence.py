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
        '<a href="https://nasscom.in/report">NASSCOM report</a> '
        '<a href="https://entrackr.com/article">Entrackr article</a>'
        "</body></html>"
    )

    _EVIDENCE_HTML_TEMPLATE = (
        "<html><body>"
        "GST automation software helps Indian SMEs reduce compliance burden by 42%."
        ' <a href="https://pib.gov.in/ref{i}a">PIB press release {i}a (40% reduction data)</a>'
        ' <a href="https://pib.gov.in/ref{i}b">PIB secondary report {i}b</a>'
        ' <a href="https://pib.gov.in/ref{i}c">PIB tertiary data {i}c</a>'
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
                    ["https://pib.gov.in/persisted-ref", "PIB official data 40% reduction"],
                ]),
            }
        )

        seed_html = '<html><body><a href="https://nasscom.in/report">NASSCOM report</a></body></html>'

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

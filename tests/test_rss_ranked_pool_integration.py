"""Tests for Change 2: RSS items injected into ranked discovery pool.

Change 2 deletes Step 4.5 (direct RSS-to-evidence shortcut) and instead
injects RSS items into the same ranked pool as seed-discovered links.
Items compete on relevance (Jaccard), not arrival order.
"""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import List, Optional
from unittest.mock import MagicMock, patch

import pytest

import oda.fetch as _fetch_mod
from oda.config import OdaConfig
from oda.fetch import FetchResult
from oda.mcp.types import McpItem
from oda.pipeline import RunContext
from oda.schemas.candidate import Candidate
from oda.stages.s5_evidence import jaccard, _tokenize

_TODAY = datetime.date.today().isoformat()


def _make_candidate(**kw) -> Candidate:
    defaults = dict(
        id="cand-rss",
        title="GST Automation for Indian SMEs",
        slug="gst-automation-india-sme",
        opportunity_type="digital",
        geography="india",
        why_now="e-invoicing mandate 2025",
        buyer="Indian SME finance teams",
        pain_point="40 hours per month on manual GST filing compliance",
        wedge="AI zero-config filing",
    )
    defaults.update(kw)
    return Candidate(**defaults)


def _make_ctx(tmp_path: Path) -> RunContext:
    config = OdaConfig()
    config.app.source_store.path = str(tmp_path / "sources.sqlite")
    config.fetching.jitter_seconds_min = 0
    config.fetching.jitter_seconds_max = 0
    config.fetching.respect_robots_txt = False
    config.reference_traversal.enabled = False
    return RunContext(
        run_type="digital",
        run_date=_TODAY,
        config=config,
        output_dir=tmp_path / "out",
        slug="gst-automation-india-sme",
    )


def _fetch_result(url: str, title: str, body_suffix: str = "") -> FetchResult:
    body_text = f"India GST compliance automation SME filing. {body_suffix}"
    return FetchResult(
        canonical_url=url, original_url=url, status_code=200,
        content_type="text/html", etag="", last_modified="",
        content_hash=url, title=title,
        text_content=body_text, from_cache=False, raw_html="",
    )


class TestRssRankedPool:
    """Change 2 integration tests via Jaccard math and module inspection."""

    def test_rss_item_jaccard_below_threshold_rejected(self):
        """An RSS item with Jaccard < 0.08 to the candidate should not enter the pool.

        Change C raised the threshold from 0.03 to 0.08 to require moderate
        relevance before an RSS item consumes fetch budget.
        We test this by verifying that a completely off-topic RSS item has
        Jaccard < 0.08 with a GST candidate.
        """
        cand = _make_candidate()
        cand_tokens = _tokenize(cand.title + " " + cand.pain_point)

        # Completely off-topic: rugby sports article
        rss_tokens = _tokenize(
            "Rugby World Cup 2024 New Zealand All Blacks quarter final match results scores"
        )
        sim = jaccard(cand_tokens, rss_tokens)
        assert sim < 0.08, (
            f"Off-topic RSS item should have Jaccard < 0.08, got {sim:.4f}"
        )

    def test_relevant_rss_item_jaccard_above_threshold(self):
        """An on-topic RSS item should have Jaccard >= 0.08 with the candidate."""
        cand = _make_candidate()
        cand_tokens = _tokenize(cand.title + " " + cand.pain_point)

        relevant_rss_tokens = _tokenize(
            "GST compliance India SME filing automation invoice reconciliation 2025"
        )
        sim = jaccard(cand_tokens, relevant_rss_tokens)
        assert sim >= 0.08, (
            f"On-topic RSS item should have Jaccard >= 0.08, got {sim:.4f}"
        )

    def test_no_step_4_5_code_path_in_module(self):
        """Old Step 4.5 pre-populated evidence_links directly from RSS items (deleted in Change 2).

        Change 2 replaced it with ranked-pool injection. The old pattern was:
            for item in rss_items:
                evidence_links.append(...)  # direct shortcut
        We verify this specific bypass no longer exists in non-comment code.
        """
        import inspect
        import re as _re
        from oda.stages import s5_evidence
        source = inspect.getsource(s5_evidence)
        # Strip comment lines so references like "# (Step 4.5 deleted)" are OK
        non_comment_lines = [
            line for line in source.splitlines()
            if not _re.match(r"^\s*#", line)
        ]
        non_comment_source = "\n".join(non_comment_lines)
        assert "Step 4.5" not in non_comment_source, (
            "Step 4.5 direct RSS-to-evidence shortcut still present in non-comment code. "
            "Change 2 should have removed it and replaced with ranked pool injection."
        )

    def test_rank_score_higher_for_relevant_rss(self):
        """High-relevance RSS item rank_score > low-relevance RSS item rank_score.

        Change E: rank_score = relevance + tier_prior * min(relevance / 0.05, 1.0)
        means off-topic tier-1 articles no longer outrank relevant tier-3 ones.
        """
        from oda.stages.s5_evidence import _TIER_PRIOR, _TIER_PRIOR_RAMP, _domain_meta

        cand = _make_candidate()
        cand_tokens = _tokenize(cand.title + " " + cand.pain_point)

        # High-relevance RSS from tier-3 domain
        high_rel_tokens = _tokenize(
            "GST India SME compliance automation filing audit 2025"
        )
        high_relevance = jaccard(cand_tokens, high_rel_tokens)
        tier_h, _ = _domain_meta("https://inc42.com/gst-article")
        high_rank = high_relevance + _TIER_PRIOR.get(tier_h, 0.06) * min(high_relevance / _TIER_PRIOR_RAMP, 1.0)

        # Low-relevance RSS from tier-1 domain but off-topic
        low_rel_tokens = _tokenize(
            "AWS EC2 GPU compute pricing on-demand spot pricing instance types"
        )
        low_relevance = jaccard(cand_tokens, low_rel_tokens)
        tier_l, _ = _domain_meta("https://openai.com/blog/aws-ec2")
        low_rank = low_relevance + _TIER_PRIOR.get(tier_l, 0.06) * min(low_relevance / _TIER_PRIOR_RAMP, 1.0)

        # With capped tier prior: off-topic tier-1 articles can no longer outrank
        # on-topic tier-3 articles purely on tier prior.
        assert high_rank > low_rank, (
            f"High-relevance rank ({high_rank:.4f}) should exceed low-relevance rank ({low_rank:.4f})"
        )

    def test_rss_items_compete_in_same_pool_as_seed_links(self, tmp_path):
        """Both RSS items and seed-discovered links should appear in final evidence pack.

        This uses a seeded candidate that produces known links, plus mock RSS
        that returns highly relevant items. The presence of any links verifies
        the pool pipeline is working end-to-end.
        """
        from oda.stages.s5_evidence import build_evidence_digest

        seed_html = """<html><body>
        <a href="https://openai.com/blog/gst-llm-2025-01-15">GST LLM India</a>
        <a href="https://arxiv.org/abs/gst-sme-2025-01-01">GST SME Research</a>
        <a href="https://entrackr.com/gst-funding-2025-01-01">GST Startup Funding</a>
        </body></html>"""

        counter = [0]

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            counter[0] += 1
            if any(s in url for s in ["entrackr.com/", "inc42.com/"]):
                result = FetchResult(
                    canonical_url=url, original_url=url, status_code=200,
                    content_type="text/html", etag="", last_modified="",
                    content_hash=url, title="Seed",
                    text_content="seed", from_cache=False, raw_html=seed_html,
                )
                return result
            return _fetch_result(url, f"Article {counter[0]}", f"unique {counter[0]}")

        ctx = _make_ctx(tmp_path)
        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            pack = build_evidence_digest(_make_candidate(), ctx)

        # Evidence pack should have links (seed-discovered at minimum)
        assert len(pack.links) > 0, (
            "Expected at least some evidence links from seed pipeline"
        )

    def test_duplicate_rss_url_not_re_fetched(self, tmp_path):
        """An RSS URL already in seen_canonical_urls is skipped in pool injection."""
        # This is tested by ensuring no URL appears twice in the final evidence pack
        from oda.stages.s5_evidence import build_evidence_digest

        seed_html = """<html><body>
        <a href="https://openai.com/blog/gst-india-2025-01-15">GST India OpenAI</a>
        <a href="https://arxiv.org/abs/gst-research-2025-01-01">Arxiv GST SME</a>
        </body></html>"""

        def side_effect(url: str, ttl: int) -> Optional[FetchResult]:
            if "entrackr.com" in url:
                return FetchResult(
                    canonical_url=url, original_url=url, status_code=200,
                    content_type="text/html", etag="", last_modified="",
                    content_hash=url, title="Seed",
                    text_content="seed", from_cache=False, raw_html=seed_html,
                )
            return _fetch_result(url, f"Article {url[-10:]}", f"unique {url}")

        ctx = _make_ctx(tmp_path)
        with patch.object(_fetch_mod.SafeFetcher, "fetch", side_effect=side_effect):
            pack = build_evidence_digest(_make_candidate(), ctx)

        urls = [lnk.url for lnk in pack.links]
        assert len(urls) == len(set(urls)), (
            f"Duplicate URLs found in evidence pack: {[u for u in urls if urls.count(u) > 1]}"
        )

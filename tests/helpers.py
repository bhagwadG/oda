"""Shared test helpers for CLI / pipeline integration tests."""
from __future__ import annotations

from typing import Any

from oda.llm import LlmResult, LlmUsage
from oda.schemas.candidate import Candidate
from oda.schemas.deep_synthesis import DeepSynthesisResult, FlaggedWeakness, ValidatedClaim
from oda.schemas.scoring import IcRubricScores, IcScoreResult
from oda.schemas.signal import SignalCard
from oda.stages.s1_collect import SignalList
from oda.stages.s3_synthesize import CandidateList
from oda.stages.s4_feasibility import FeasibilityResult
from oda.stages.s6_narrate import NarrativeArtifacts


def cli_signal() -> SignalCard:
    return SignalCard(
        id="sig-001", title="India GST compliance gap",
        source_url="https://example.com", source_tier=2, source_type="news",
        geography="india", signal_class="market_pain",
        summary="80%+ of Indian SMEs use manual invoicing.",
        tags=["india", "gst", "sme"],
    )


def cli_candidate() -> Candidate:
    return Candidate(
        id="cand-001", title="GST Co-pilot for Indian SMEs",
        slug="gst-copilot-india", opportunity_type="digital", geography="india",
        why_now="LLM maturity + mandatory e-invoicing.",
        buyer="Indian SME owners (10–200 employees)",
        pain_point="Manual GST filing: 40h/month, ₹10k/month in CA fees.",
        wedge="Start with reconciliation; upsell to filing automation.",
        signal_card_ids=["sig-001"],
        feasibility_notes="Validation in 5 days, $200. MVP in 10 days.",
    )


def cli_narrative() -> NarrativeArtifacts:
    return NarrativeArtifacts(
        exec_brief=(
            "# Executive Brief\n## The Opportunity\nGST Co-pilot for Indian SMEs.\n"
            "## Why Now\nLLMs are production-ready + mandatory e-invoicing.\n"
            "## Why India-First\nIndia has 63M+ MSMEs under a unified GST framework.\n"
            "## Tailwinds & Headwinds\n**Tailwinds:** e-invoicing mandate.\n"
            "**Headwinds:** ClearTax entrenched in urban SMEs."
        ),
        evidence=(
            "# Evidence Pack\n## Evidence Links\n"
            "| # | Title | Tier | Type | SQS | Gist |\n|---|---|---|---|---|---|\n"
            "## Source Quality Notes\nSQS gate passed."
        ),
        economics=(
            "# Economics\n## Revenue Model\nSaaS ₹999–₹2,999/month.\n"
            "## Unit Economics\nLTV/CAC = 12x.\n## Budget\nValidation: $300."
        ),
        competitors=(
            "# Competitors\n## Competitive Landscape\n"
            "| Competitor | Strengths | Weaknesses |\n|---|---|---|\n"
            "| ClearTax | Brand | Expensive |\n## Wedge\nGST reconciliation first."
        ),
        mvp_prd=(
            "# MVP PRD\n## Problem\nManual GST filing costs 40h/month.\n"
            "## Solution\nAI agent for invoice ingestion and GSTR draft.\n"
            "## MVP Scope\nReconciliation + GSTR-1 draft.\n## Non-Goals\nPayroll."
        ),
        validation_plan=(
            "# Validation Plan\n## 7-Day Plan\nCold outreach + 5 SME calls.\n"
            "## Success Signals\n5 SMEs willing to pay ₹999/month."
        ),
        killed="# Kill Log\nNo candidates killed.",
    )


def cli_mock_query(*, stage: str, model_name: str,
                   system: str, user: str, response_model: Any) -> LlmResult:
    """Return deterministic mock LLM responses for all pipeline stages."""
    usage = LlmUsage(stage=stage, provider="mock", model="mock",
                     input_tokens=5, output_tokens=5, total_tokens=10)
    cand = cli_candidate()
    rubric = IcRubricScores(
        why_now_strength=4, buyer_budget_clarity=4, speed_to_validation=4,
        speed_to_mvp=4, moat_path=4, unit_economics_potential=4,
        competition_intensity_or_wedge=4, execution_fit=4,
    )
    dispatch: dict[str, Any] = {
        "s1_collect": SignalList(signals=[cli_signal()]),
        "s2_filter": SignalList(signals=[cli_signal()]),
        "s3_synthesize": CandidateList(candidates=[cand]),
        "s4_feasibility": FeasibilityResult(active=[cand], killed=[]),
        "s5b_deep_synthesis": DeepSynthesisResult(
            refined_thesis="GST compliance is ripe for AI disruption.",
            why_now_stress_test="E-invoicing mandate creates urgency.",
            validated_claims=[
                ValidatedClaim(claim="63M+ MSMEs in India", supporting_source_urls=[], confidence="high"),
            ],
            flagged_weaknesses=[
                FlaggedWeakness(weakness="ClearTax entrenched", severity="major", mitigation="Target tier-2 cities."),
            ],
            confidence_score=72,
            synthesis_notes="Strong corroboration across sources.",
        ),
        "s6_narrate": cli_narrative(),
        "s7_ic_score": IcScoreResult(
            candidate_id="cand-001", rubric=rubric,
            max_score=40, ship_threshold=30, verdict="SHIP",
            verdict_reason="Strong opportunity.",
        ),
    }
    return LlmResult(value=dispatch[stage], usage=usage)

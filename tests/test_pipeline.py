"""Integration test: full pipeline run with mocked LLM responses."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from oda.config import LlmConfig, OdaConfig
from oda.llm import LlmClient, LlmResult, LlmUsage
from oda.output import write_run_outputs
from oda.pipeline import RunContext, run_pipeline
from oda.schemas.candidate import Candidate
from oda.schemas.meta import KilledCandidate
from oda.schemas.scoring import IcRubricScores, IcScoreResult
from oda.schemas.signal import SignalCard
from oda.stages.s1_collect import SignalList
from oda.stages.s3_synthesize import CandidateList
from oda.stages.s4_feasibility import FeasibilityResult
from oda.stages.s6_narrate import NarrativeArtifacts
from oda.stages.s7_ic_score import ic_score


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _signal() -> SignalCard:
    return SignalCard(
        id="sig-001", title="India GST gap", source_url="https://example.com",
        source_tier=2, source_type="news", geography="india",
        signal_class="market_pain", summary="SMEs struggle with GST compliance.",
        tags=["india", "gst", "sme"],
    )


def _candidate(slug: str = "gst-copilot-india") -> Candidate:
    return Candidate(
        id="cand-001", title="GST Co-pilot for Indian SMEs", slug=slug,
        opportunity_type="digital", geography="india",
        why_now="LLM maturity + GST e-invoicing mandate.",
        buyer="Indian SME owners (10–200 employees)",
        pain_point="Manual GST filing: 40h/month, ₹10k/month CA fees.",
        wedge="Start with reconciliation; upsell to filing automation.",
        signal_card_ids=["sig-001"],
        feasibility_notes="Validation in 5 days, $200 budget. MVP in 10 days.",
    )


def _rubric() -> IcRubricScores:
    return IcRubricScores(
        why_now_strength=4, buyer_budget_clarity=4, speed_to_validation=4,
        speed_to_mvp=4, moat_path=4, unit_economics_potential=4,
        competition_intensity_or_wedge=4, execution_fit=4,
    )


def _narrative() -> NarrativeArtifacts:
    return NarrativeArtifacts(
        exec_brief=(
            "# Executive Brief\n## The Opportunity\nGST Co-pilot.\n"
            "## Why Now\nLLMs ready.\n## Why India-First\n63M MSMEs.\n"
            "## Tailwinds & Headwinds\nGood tailwinds."
        ),
        evidence=(
            "# Evidence Pack\n## Evidence Links\n| # | Title | Tier | Type | SQS | Gist |\n"
            "|---|---|---|---|---|---|\n## Source Quality Notes\nOK."
        ),
        economics=(
            "# Economics\n## Revenue Model\nSaaS ₹999/mo.\n"
            "## Unit Economics\nLTV/CAC=12x.\n## Budget\n$300."
        ),
        competitors=(
            "# Competitors\n## Competitive Landscape\n"
            "| Competitor | Strengths | Weaknesses |\n|---|---|---|\n"
            "## Wedge\nGST reconciliation first."
        ),
        mvp_prd=(
            "# MVP PRD\n## Problem\nGST.\n## Solution\nAgent.\n"
            "## MVP Scope\nReconciliation.\n## Non-Goals\nPayroll."
        ),
        validation_plan=(
            "# Validation Plan\n## 7-Day Plan\nCold outreach.\n"
            "## Success Signals\n5 SMEs say yes."
        ),
        killed="# Kill Log\nCold-chain killed: physical run.",
    )


def _ic_result(rubric: IcRubricScores) -> IcScoreResult:
    return IcScoreResult(
        candidate_id="cand-001",
        rubric=rubric,
        max_score=40,
        ship_threshold=30,
        verdict="SHIP",
        verdict_reason="Strong opportunity across all dimensions.",
    )


def _make_usage(stage: str) -> LlmUsage:
    return LlmUsage(
        stage=stage, provider="mock", model="mock",
        input_tokens=5, output_tokens=5, total_tokens=10,
    )


# ---------------------------------------------------------------------------
# Mock LLM dispatcher
# ---------------------------------------------------------------------------

def _mock_query_fn(*, stage: str, model_name: str,
                   system: str, user: str, response_model: Any) -> LlmResult:
    usage = _make_usage(stage)
    cand = _candidate()
    rubric = _rubric()

    dispatch: dict[str, Any] = {
        "s1_collect": SignalList(signals=[_signal()]),
        "s2_filter": SignalList(signals=[_signal()]),
        "s3_synthesize": CandidateList(candidates=[cand]),
        "s4_feasibility": FeasibilityResult(active=[cand], killed=[]),
        "s6_narrate": _narrative(),
        "s7_ic_score": _ic_result(rubric),
    }
    if stage not in dispatch:
        raise ValueError(f"Unexpected stage in mock: {stage!r}")
    return LlmResult(value=dispatch[stage], usage=usage)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestFullPipelineWithMockedLlm:

    def _run(self, tmp_path: Path) -> tuple:
        cfg = OdaConfig(
            llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini",
                                                      "medium": "gpt-4o",
                                                      "best": "gpt-4o"}),
        )
        cfg.app.outputs_dir = str(tmp_path / "outputs")
        output_dir = tmp_path / "outputs" / "placeholder"
        output_dir.mkdir(parents=True, exist_ok=True)

        ctx = RunContext(
            run_type="digital",
            run_date="2026-02-27",
            config=cfg,
            output_dir=output_dir,
        )
        with patch.object(LlmClient, "query", side_effect=_mock_query_fn):
            result = run_pipeline(ctx)

        out_dir = write_run_outputs(result)
        return result, out_dir

    def test_meta_json_created(self, tmp_path):
        result, out_dir = self._run(tmp_path)
        meta_path = out_dir / "meta.json"
        assert meta_path.exists(), "meta.json must be created"
        meta = json.loads(meta_path.read_text())
        assert meta["run_id"] != ""

    def test_all_output_files_created(self, tmp_path):
        result, out_dir = self._run(tmp_path)
        for fname in ["exec_brief.md", "evidence.md", "economics.md",
                      "competitors.md", "mvp_prd.md", "validation_plan.md",
                      "killed.md", "meta.json"]:
            assert (out_dir / fname).exists(), f"Missing output: {fname}"

    def test_run_id_derived_from_candidate_slug(self, tmp_path):
        result, out_dir = self._run(tmp_path)
        assert "gst-copilot-india" in result.ctx.run_id

    def test_budget_stats_populated(self, tmp_path):
        result, out_dir = self._run(tmp_path)
        meta = json.loads((out_dir / "meta.json").read_text())
        budget = meta["budget_and_cost"]
        assert budget["llm_calls_by_stage"], "llm_calls_by_stage must be non-empty"
        assert budget["tokens_used_by_stage"], "tokens_used_by_stage must be non-empty"

    def test_no_skeleton_warning_with_real_provider(self, tmp_path):
        """With provider=openai (mocked), skeleton warning should be absent."""
        result, out_dir = self._run(tmp_path)
        meta = json.loads((out_dir / "meta.json").read_text())
        assert not any(
            "Skeleton run" in w for w in meta.get("warnings", [])
        ), "Skeleton warning must not appear when provider is not stub"

    def test_skeleton_warning_present_with_stub(self, tmp_path):
        """With provider=stub, skeleton warning should appear."""
        cfg = OdaConfig(
            llm=LlmConfig(provider="stub", models={"cheap": "stub",
                                                    "medium": "stub",
                                                    "best": "stub"}),
        )
        cfg.app.outputs_dir = str(tmp_path / "outputs")
        output_dir = tmp_path / "outputs" / "placeholder"
        output_dir.mkdir(parents=True, exist_ok=True)
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=output_dir)
        result = run_pipeline(ctx)
        out_dir = write_run_outputs(result)
        meta = json.loads((out_dir / "meta.json").read_text())
        assert any("Skeleton run" in w for w in meta.get("warnings", []))

    def test_llm_calls_recorded_per_stage(self, tmp_path):
        result, out_dir = self._run(tmp_path)
        meta = json.loads((out_dir / "meta.json").read_text())
        calls = meta["budget_and_cost"]["llm_calls_by_stage"]
        for stage in ["s1_collect", "s2_filter", "s3_synthesize",
                      "s4_feasibility", "s6_narrate", "s7_ic_score"]:
            assert stage in calls, f"Stage {stage} missing from llm_calls_by_stage"

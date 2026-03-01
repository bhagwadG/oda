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
from oda.schemas.deep_synthesis import DeepSynthesisResult, FlaggedWeakness, ValidatedClaim
from oda.schemas.scoring import IcRubricScores, IcScoreResult
from oda.schemas.signal import SignalCard
from oda.stages.s1_collect import SignalList
from oda.stages.s3_synthesize import CandidateList
from oda.stages.s4_feasibility import FeasibilityResult
from oda.stages.s5b_deep_synthesis import deep_synthesize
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
        "s5b_deep_synthesis": DeepSynthesisResult(
            refined_thesis="GST compliance is ripe for AI disruption.",
            why_now_stress_test="E-invoicing mandate creates urgency.",
            validated_claims=[
                ValidatedClaim(claim="63M+ MSMEs", supporting_source_urls=[], confidence="high"),
            ],
            flagged_weaknesses=[
                FlaggedWeakness(weakness="ClearTax entrenched", severity="major",
                                mitigation="Target tier-2 cities."),
            ],
            confidence_score=72,
            synthesis_notes="Strong corroboration.",
        ),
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

    def test_llm_calls_includes_s5b_when_sqs_passes(self, tmp_path):
        result, out_dir = self._run_with_sqs_gate(tmp_path)
        meta = json.loads((out_dir / "meta.json").read_text())
        calls = meta["budget_and_cost"]["llm_calls_by_stage"]
        assert "s5b_deep_synthesis" in calls
        assert calls["s5b_deep_synthesis"] == 1

    # --- Feature 09: Deep Synthesis pipeline tests ---

    def _run_with_sqs_gate(self, tmp_path: Path) -> tuple:
        """Run pipeline with evidence pack that has sqs_gate_passed=True."""
        from oda.schemas.evidence import EvidenceLink, EvidencePack
        cfg = OdaConfig(
            llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini",
                                                      "medium": "gpt-4o",
                                                      "best": "gpt-4o"}),
        )
        cfg.app.outputs_dir = str(tmp_path / "outputs")
        output_dir = tmp_path / "outputs" / "placeholder"
        output_dir.mkdir(parents=True, exist_ok=True)
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=output_dir)

        _MOCK_LINK_URL = "https://example.com/article1"

        def _mock_evidence(candidate, ctx):
            return EvidencePack(
                candidate_id=candidate.id,
                links=[EvidenceLink(
                    url=_MOCK_LINK_URL, title="Article 1", tier=2,
                    source_type="news", sqs=80, gist="Good.", why_it_matters="Relevant.",
                )],
                sqs_gate_passed=True,
            )

        def _mock_query_sqs(*, stage, model_name, system, user, response_model):
            """Mock that returns s5b result with a URL matching the pack."""
            if stage == "s5b_deep_synthesis":
                usage = _make_usage(stage)
                return LlmResult(value=DeepSynthesisResult(
                    refined_thesis="GST compliance is ripe for AI disruption.",
                    why_now_stress_test="E-invoicing mandate creates urgency.",
                    validated_claims=[
                        ValidatedClaim(claim="63M+ MSMEs", supporting_source_urls=[_MOCK_LINK_URL],
                                       confidence="high"),
                    ],
                    flagged_weaknesses=[
                        FlaggedWeakness(weakness="ClearTax entrenched", severity="major",
                                        mitigation="Target tier-2 cities."),
                    ],
                    confidence_score=72,
                    synthesis_notes="Strong corroboration.",
                ), usage=usage)
            return _mock_query_fn(stage=stage, model_name=model_name,
                                  system=system, user=user, response_model=response_model)

        with patch.object(LlmClient, "query", side_effect=_mock_query_sqs), \
             patch("oda.pipeline.build_evidence_digest", side_effect=_mock_evidence):
            result = run_pipeline(ctx)

        out_dir = write_run_outputs(result)
        return result, out_dir

    def test_deep_synthesis_result_populated(self, tmp_path):
        """Success path: deep_synthesis_result populated when enabled + sqs gate passes."""
        result, out_dir = self._run_with_sqs_gate(tmp_path)
        assert result.deep_synthesis_result is not None
        assert result.deep_synthesis_result.confidence_score == 72

    def test_deep_synthesis_meta_stats(self, tmp_path):
        """Meta contains deep synthesis stats on success."""
        result, out_dir = self._run_with_sqs_gate(tmp_path)
        meta = json.loads((out_dir / "meta.json").read_text())
        ds = meta["deep_synthesis"]
        assert ds["skipped"] is False
        assert ds["skip_reason"] == ""
        assert ds["confidence_score"] == 72
        assert ds["claims_validated"] == 1
        assert ds["weaknesses_flagged"] == 1

    def test_deep_synthesis_models_in_meta(self, tmp_path):
        """Models dict includes deep_synthesis."""
        result, out_dir = self._run(tmp_path)
        meta = json.loads((out_dir / "meta.json").read_text())
        assert "deep_synthesis" in meta["models"]

    def test_deep_synthesis_disabled_skip(self, tmp_path):
        """When deep_synthesis.enabled=False, result is None and meta shows disabled."""
        from oda.config import DeepSynthesisConfig
        cfg = OdaConfig(
            llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini",
                                                      "medium": "gpt-4o",
                                                      "best": "gpt-4o"}),
            deep_synthesis=DeepSynthesisConfig(enabled=False),
        )
        cfg.app.outputs_dir = str(tmp_path / "outputs")
        output_dir = tmp_path / "outputs" / "placeholder"
        output_dir.mkdir(parents=True, exist_ok=True)
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=output_dir)
        with patch.object(LlmClient, "query", side_effect=_mock_query_fn):
            result = run_pipeline(ctx)
        assert result.deep_synthesis_result is None
        out_dir = write_run_outputs(result)
        meta = json.loads((out_dir / "meta.json").read_text())
        ds = meta["deep_synthesis"]
        assert ds["skipped"] is True
        assert ds["skip_reason"] == "disabled"
        assert "disabled" in ds["skip_conditions"]

    def test_deep_synthesis_failure_recovery(self, tmp_path):
        """On s5b exception, pipeline continues and error is recorded."""
        cfg = OdaConfig(
            llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini",
                                                      "medium": "gpt-4o",
                                                      "best": "gpt-4o"}),
        )
        cfg.app.outputs_dir = str(tmp_path / "outputs")
        output_dir = tmp_path / "outputs" / "placeholder"
        output_dir.mkdir(parents=True, exist_ok=True)
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=output_dir)
        with patch.object(LlmClient, "query", side_effect=_mock_query_fn), \
             patch("oda.pipeline.deep_synthesize", side_effect=RuntimeError("s5b boom")):
            result = run_pipeline(ctx)
        assert result.deep_synthesis_result is None
        assert result.deep_synthesis_error == "s5b boom"
        assert any("deep_synthesis_failed" in e for e in result.errors)
        out_dir = write_run_outputs(result)
        meta = json.loads((out_dir / "meta.json").read_text())
        assert "deep_synthesis_failed" in meta["errors"][0]
        assert meta["deep_synthesis"]["skip_reason"] == "execution_error"

    def test_deep_synthesis_sqs_gate_failed(self, tmp_path):
        """When pack.sqs_gate_passed=False, s5b skipped with sqs_gate_failed."""
        cfg = OdaConfig(
            llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini",
                                                      "medium": "gpt-4o",
                                                      "best": "gpt-4o"}),
        )
        cfg.app.outputs_dir = str(tmp_path / "outputs")
        output_dir = tmp_path / "outputs" / "placeholder"
        output_dir.mkdir(parents=True, exist_ok=True)
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=output_dir)

        call_count = {"n": 0}
        def _mock_with_sqs_fail(*, stage, model_name, system, user, response_model):
            """Same as _mock_query_fn but the evidence pack has sqs_gate_passed=False."""
            call_count["n"] += 1
            return _mock_query_fn(stage=stage, model_name=model_name,
                                  system=system, user=user, response_model=response_model)

        from oda.schemas.evidence import EvidencePack
        original_build = None

        def _patched_build_evidence(candidate, ctx):
            return EvidencePack(candidate_id=candidate.id, links=[], sqs_gate_passed=False)

        with patch.object(LlmClient, "query", side_effect=_mock_with_sqs_fail), \
             patch("oda.pipeline.build_evidence_digest", side_effect=_patched_build_evidence):
            result = run_pipeline(ctx)

        assert result.deep_synthesis_result is None
        out_dir = write_run_outputs(result)
        meta = json.loads((out_dir / "meta.json").read_text())
        assert meta["deep_synthesis"]["skip_reason"] == "sqs_gate_failed"
        assert meta["deep_synthesis"]["skipped"] is True

    def test_halted_pipeline_deep_synthesis_stats(self, tmp_path):
        """Halted pipeline (no feasible candidates): s5b never called, meta shows no_evidence_pack."""
        cfg = OdaConfig(
            llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini",
                                                      "medium": "gpt-4o",
                                                      "best": "gpt-4o"}),
        )
        cfg.app.outputs_dir = str(tmp_path / "outputs")
        output_dir = tmp_path / "outputs" / "placeholder"
        output_dir.mkdir(parents=True, exist_ok=True)
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=output_dir)

        def _mock_halt(*, stage, model_name, system, user, response_model):
            usage = _make_usage(stage)
            cand = _candidate()
            dispatch: dict[str, Any] = {
                "s1_collect": SignalList(signals=[_signal()]),
                "s2_filter": SignalList(signals=[_signal()]),
                "s3_synthesize": CandidateList(candidates=[cand]),
                "s4_feasibility": FeasibilityResult(active=[], killed=[]),  # no feasible
            }
            if stage not in dispatch:
                raise ValueError(f"Unexpected stage in halt mock: {stage!r}")
            return LlmResult(value=dispatch[stage], usage=usage)

        with patch.object(LlmClient, "query", side_effect=_mock_halt):
            result = run_pipeline(ctx)

        assert result.deep_synthesis_result is None
        assert result.meta is not None
        ds = result.meta.deep_synthesis
        assert ds.skipped is True
        assert ds.skip_reason == "no_evidence_pack"
        assert "no_evidence_pack" in ds.skip_conditions

    def test_errors_forwarded_to_meta(self, tmp_path):
        """Verify result.errors are forwarded to meta.json errors field."""
        result, out_dir = self._run(tmp_path)
        meta = json.loads((out_dir / "meta.json").read_text())
        # On success path there should be no errors
        assert meta["errors"] == []

    def test_local_mode_skips_stage8_dedupe(self, tmp_path):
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
            local_mode=True,
        )
        with patch.object(LlmClient, "query", side_effect=_mock_query_fn), \
             patch("oda.pipeline.dedupe_and_commit") as mock_dedupe:
            result = run_pipeline(ctx)

        mock_dedupe.assert_not_called()
        assert result.dedupe_result is not None
        assert result.dedupe_result.status == "novel"

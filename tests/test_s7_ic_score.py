"""Tests for Stage 7: ic_score."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from oda.config import LlmConfig, OdaConfig
from oda.llm import LlmClient, LlmResult, LlmUsage, LlmValidationError
from oda.pipeline import RunContext
from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidencePack
from oda.schemas.scoring import IcRubricScores, IcScoreResult
from oda.stages.s6_narrate import NarrativeArtifacts
from oda.stages.s7_ic_score import ic_score


def _make_ctx(tmp_path: Path) -> RunContext:
    cfg = OdaConfig(llm=LlmConfig(provider="openai", models={"best": "gpt-4o"}))
    ctx = RunContext(run_type="digital", run_date="2026-02-27", config=cfg, output_dir=tmp_path)
    ctx.llm_client = LlmClient(cfg.llm)
    return ctx


def _candidate() -> Candidate:
    return Candidate(
        id="cand-001", title="GST Co-pilot", slug="gst-copilot",
        opportunity_type="digital", geography="india",
        why_now="LLMs matured.", buyer="SMEs", pain_point="Manual GST.", wedge="Reconciliation.",
    )


def _pack() -> EvidencePack:
    return EvidencePack(candidate_id="cand-001", links=[], sqs_gate_passed=True)


def _narrative() -> NarrativeArtifacts:
    return NarrativeArtifacts(exec_brief="# Executive Brief\n...", economics="# Economics\n...")


def _rubric(score: int = 4) -> IcRubricScores:
    return IcRubricScores(
        why_now_strength=score, buyer_budget_clarity=score,
        speed_to_validation=score, speed_to_mvp=score,
        moat_path=score, unit_economics_potential=score,
        competition_intensity_or_wedge=score, execution_fit=score,
    )


def _score_result(score: int = 4) -> IcScoreResult:
    rubric = _rubric(score)
    return IcScoreResult(
        candidate_id="cand-001",
        rubric=rubric,
        max_score=40,
        ship_threshold=30,
        verdict="SHIP" if rubric.total >= 30 else "HOLD",
        verdict_reason="Strong opportunity.",
    )


def _usage() -> LlmUsage:
    return LlmUsage(stage="s7_ic_score", provider="mock", model="mock",
                    input_tokens=10, output_tokens=10, total_tokens=20)


class TestIcScoreResultValidator:
    """total_score should always be auto-derived from rubric."""

    def test_total_score_auto_computed(self):
        rubric = _rubric(3)
        result = IcScoreResult(
            candidate_id="c1", rubric=rubric, max_score=40,
            ship_threshold=30, verdict="HOLD",
        )
        assert result.total_score == rubric.total

    def test_total_score_ignores_provided_value(self):
        """Even if LLM says total_score=99, validator overwrites it."""
        rubric = _rubric(3)
        result = IcScoreResult(
            candidate_id="c1", rubric=rubric, total_score=99,
            max_score=40, ship_threshold=30, verdict="HOLD",
        )
        assert result.total_score == rubric.total  # not 99

    def test_default_zero_allows_construction_without_total(self):
        rubric = _rubric(2)
        result = IcScoreResult(
            candidate_id="c1", rubric=rubric,
            max_score=40, ship_threshold=30, verdict="KILL",
        )
        assert result.total_score == rubric.total


class TestIcScore:
    def test_returns_ic_score_result(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(value=_score_result(4), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            result = ic_score(_narrative(), _pack(), _candidate(), ctx)
        assert isinstance(result, IcScoreResult)

    def test_verdict_derived_from_threshold(self, tmp_path):
        """Stage 7 overrides LLM verdict based on total_score vs threshold."""
        ctx = _make_ctx(tmp_path)
        # score_result has total=32 (4*8) → should force SHIP (threshold=30)
        mock_result = LlmResult(value=_score_result(4), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            result = ic_score(_narrative(), _pack(), _candidate(), ctx)
        assert result.verdict == "SHIP"

    def test_low_total_gives_kill_verdict(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        # score_result with score=1 → total=8 → KILL
        mock_result = LlmResult(value=_score_result(1), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            result = ic_score(_narrative(), _pack(), _candidate(), ctx)
        assert result.verdict == "KILL"

    def test_appends_usage(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(value=_score_result(4), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            ic_score(_narrative(), _pack(), _candidate(), ctx)
        assert ctx.llm_usage[0].stage == "s7_ic_score"

    def test_handles_llm_error(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        with patch.object(LlmClient, "query", side_effect=LlmValidationError("bad")):
            with pytest.raises(LlmValidationError):
                ic_score(_narrative(), _pack(), _candidate(), ctx)

    def test_raises_when_llm_client_none(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.llm_client = None
        with pytest.raises(RuntimeError, match="llm_client not initialised"):
            ic_score(_narrative(), _pack(), _candidate(), ctx)

    def test_stub_provider_returns_ic_score(self, tmp_path):
        cfg = OdaConfig(llm=LlmConfig(provider="stub", models={"best": "stub"}))
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = LlmClient(cfg.llm)
        result = ic_score(_narrative(), _pack(), _candidate(), ctx)
        assert isinstance(result, IcScoreResult)

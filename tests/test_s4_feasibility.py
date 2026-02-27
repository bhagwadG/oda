"""Tests for Stage 4: check_feasibility."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from oda.config import LlmConfig, OdaConfig
from oda.llm import LlmClient, LlmResult, LlmUsage, LlmValidationError
from oda.pipeline import RunContext
from oda.schemas.candidate import Candidate
from oda.schemas.meta import KilledCandidate
from oda.stages.s4_feasibility import FeasibilityResult, check_feasibility


def _make_ctx(tmp_path: Path) -> RunContext:
    cfg = OdaConfig(llm=LlmConfig(provider="openai", models={"medium": "gpt-4o"}))
    ctx = RunContext(run_type="digital", run_date="2026-02-27", config=cfg, output_dir=tmp_path)
    ctx.llm_client = LlmClient(cfg.llm)
    return ctx


def _candidate(slug: str = "test-opp", opp_type: str = "digital") -> Candidate:
    return Candidate(
        id=f"cand-{slug}", title=f"Opp {slug}", slug=slug,
        opportunity_type=opp_type, geography="india",
        why_now="Because.", buyer="SMEs", pain_point="Pain.", wedge="Wedge.",
    )


def _usage() -> LlmUsage:
    return LlmUsage(stage="s4_feasibility", provider="mock", model="mock",
                    input_tokens=5, output_tokens=5, total_tokens=10)


class TestCheckFeasibility:
    def test_returns_active_and_killed(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        active = [_candidate("good")]
        killed = [KilledCandidate(id="cand-bad", title="Bad", kill_reason="Fails.", kill_stage="feasibility")]
        mock_result = LlmResult(
            value=FeasibilityResult(active=active, killed=killed), usage=_usage()
        )
        with patch.object(LlmClient, "query", return_value=mock_result):
            a, k = check_feasibility([_candidate("good"), _candidate("bad")], ctx)
        assert len(a) == 1
        assert len(k) == 1

    def test_appends_usage(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(
            value=FeasibilityResult(active=[_candidate()], killed=[]), usage=_usage()
        )
        with patch.object(LlmClient, "query", return_value=mock_result):
            check_feasibility([_candidate()], ctx)
        assert ctx.llm_usage[0].stage == "s4_feasibility"

    def test_handles_llm_error(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        with patch.object(LlmClient, "query", side_effect=LlmValidationError("bad")):
            with pytest.raises(LlmValidationError):
                check_feasibility([_candidate()], ctx)

    def test_raises_when_llm_client_none(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.llm_client = None
        with pytest.raises(RuntimeError, match="llm_client not initialised"):
            check_feasibility([_candidate()], ctx)

    def test_stub_provider_returns_tuple(self, tmp_path):
        cfg = OdaConfig(llm=LlmConfig(provider="stub", models={"medium": "stub"}))
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = LlmClient(cfg.llm)
        active, killed = check_feasibility([_candidate()], ctx)
        assert isinstance(active, list)
        assert isinstance(killed, list)

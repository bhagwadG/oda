"""Tests for Stage 6: narrate_outputs."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from oda.config import LlmConfig, OdaConfig
from oda.llm import LlmClient, LlmResult, LlmUsage, LlmValidationError
from oda.pipeline import RunContext
from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidencePack
from oda.stages.s6_narrate import NarrativeArtifacts, narrate_outputs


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
    return NarrativeArtifacts(
        exec_brief="# Executive Brief\n## The Opportunity\nTest.\n## Why Now\nNow.\n"
                   "## Why India-First\nIndia.\n## Tailwinds & Headwinds\nGood/bad.",
        evidence="# Evidence Pack\n## Evidence Links\nNone.\n## Source Quality Notes\nOK.",
        economics="# Economics\n## Revenue Model\nSaaS.\n## Unit Economics\nGood.\n## Budget\n$500.",
        competitors="# Competitors\n## Competitive Landscape\nFew.\n## Wedge\nGST API.",
        mvp_prd="# MVP PRD\n## Problem\nGST.\n## Solution\nAgent.\n## MVP Scope\nBasic.\n## Non-Goals\nPayroll.",
        validation_plan="# Validation Plan\n## 7-Day Plan\nCalls.\n## Success Signals\nPay.",
        killed="# Kill Log\nNone.",
    )


def _usage() -> LlmUsage:
    return LlmUsage(stage="s6_narrate", provider="mock", model="mock",
                    input_tokens=20, output_tokens=60, total_tokens=80)


class TestNarrateArtifacts:
    def test_is_pydantic_basemodel(self):
        from pydantic import BaseModel
        assert issubclass(NarrativeArtifacts, BaseModel)

    def test_all_fields_default_to_empty_string(self):
        n = NarrativeArtifacts()
        for field_name in ["exec_brief", "evidence", "economics",
                           "competitors", "mvp_prd", "validation_plan", "killed"]:
            assert getattr(n, field_name) == ""

    def test_model_construct_works_with_no_args(self):
        n = NarrativeArtifacts.model_construct()
        assert n is not None


class TestNarrateOutputs:
    def test_returns_narrative_artifacts(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(value=_narrative(), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            result = narrate_outputs(_candidate(), _pack(), None, ctx)
        assert isinstance(result, NarrativeArtifacts)
        assert "# Executive Brief" in result.exec_brief

    def test_appends_usage(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(value=_narrative(), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            narrate_outputs(_candidate(), _pack(), None, ctx)
        assert ctx.llm_usage[0].stage == "s6_narrate"
        assert ctx.llm_usage[0].total_tokens == 80

    def test_handles_llm_error(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        with patch.object(LlmClient, "query", side_effect=LlmValidationError("bad")):
            with pytest.raises(LlmValidationError):
                narrate_outputs(_candidate(), _pack(), None, ctx)

    def test_raises_when_llm_client_none(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.llm_client = None
        with pytest.raises(RuntimeError, match="llm_client not initialised"):
            narrate_outputs(_candidate(), _pack(), None, ctx)

    def test_stub_provider_returns_narrative(self, tmp_path):
        cfg = OdaConfig(llm=LlmConfig(provider="stub", models={"best": "stub"}))
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = LlmClient(cfg.llm)
        result = narrate_outputs(_candidate(), _pack(), None, ctx)
        assert isinstance(result, NarrativeArtifacts)

    def test_deep_synthesis_payload_included(self, tmp_path):
        """When deep_synthesis is not None, user payload includes deep_synthesis key."""
        import json
        from oda.schemas.deep_synthesis import DeepSynthesisResult, ValidatedClaim, FlaggedWeakness

        ctx = _make_ctx(tmp_path)
        ds = DeepSynthesisResult(
            refined_thesis="Test thesis.",
            validated_claims=[ValidatedClaim(claim="Claim 1", confidence="high")],
            flagged_weaknesses=[FlaggedWeakness(weakness="Weak 1", severity="minor")],
            confidence_score=70,
        )
        captured = {}

        def _capture(*, stage, model_name, system, user, response_model):
            captured["user"] = user
            return LlmResult(value=_narrative(), usage=_usage())

        with patch.object(LlmClient, "query", side_effect=_capture):
            narrate_outputs(_candidate(), _pack(), ds, ctx)

        payload = json.loads(captured["user"])
        assert "deep_synthesis" in payload
        assert payload["deep_synthesis"]["refined_thesis"] == "Test thesis."

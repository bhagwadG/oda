"""Tests for Stage 5b: deep_synthesize and DeepSynthesisResult schema."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from oda.config import DeepSynthesisConfig, LlmConfig, OdaConfig
from oda.llm import LlmClient, LlmResult, LlmUsage
from oda.pipeline import RunContext
from oda.schemas.candidate import Candidate
from oda.schemas.deep_synthesis import (
    DeepSynthesisResult,
    FlaggedWeakness,
    ValidatedClaim,
)
from oda.schemas.evidence import EvidenceLink, EvidencePack
from oda.stages.s5b_deep_synthesis import (
    _build_evidence_quality_summary,
    _enforce_best_tier,
    _sanitize_claims,
    deep_synthesize,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_ctx(tmp_path: Path, *, enabled: bool = True,
              deep_synthesis_tier: str = "best") -> RunContext:
    cfg = OdaConfig(
        llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini",
                                                   "medium": "gpt-4o",
                                                   "best": "gpt-4o"}),
        deep_synthesis=DeepSynthesisConfig(enabled=enabled),
    )
    cfg.models.deep_synthesis = deep_synthesis_tier
    ctx = RunContext(run_type="digital", run_date="2026-02-27",
                     config=cfg, output_dir=tmp_path)
    ctx.llm_client = LlmClient(cfg.llm)
    return ctx


def _candidate() -> Candidate:
    return Candidate(
        id="cand-001", title="GST Co-pilot", slug="gst-copilot",
        opportunity_type="digital", geography="india",
        why_now="LLMs matured.", buyer="SMEs", pain_point="Manual GST.", wedge="Reconciliation.",
    )


def _pack(*, sqs_gate_passed: bool = True) -> EvidencePack:
    return EvidencePack(
        candidate_id="cand-001",
        links=[
            EvidenceLink(
                url="https://example.com/article1", title="Article 1",
                tier=2, source_type="news", sqs=80, gist="Good article.",
                why_it_matters="Relevant data.",
            ),
            EvidenceLink(
                url="https://other-domain.org/report", title="Report",
                tier=1, source_type="research", sqs=92, gist="Primary source.",
                why_it_matters="Core evidence.",
            ),
        ],
        sqs_gate_passed=sqs_gate_passed,
    )


def _ds_result(*, urls: list[str] | None = None) -> DeepSynthesisResult:
    if urls is None:
        urls = ["https://example.com/article1"]
    return DeepSynthesisResult(
        refined_thesis="GST is ripe for disruption.",
        why_now_stress_test="E-invoicing mandate.",
        validated_claims=[
            ValidatedClaim(claim="63M MSMEs", supporting_source_urls=urls, confidence="high"),
        ],
        flagged_weaknesses=[
            FlaggedWeakness(weakness="ClearTax entrenched", severity="major",
                            mitigation="Target tier-2."),
        ],
        confidence_score=75,
        synthesis_notes="Good corroboration.",
    )


def _usage() -> LlmUsage:
    return LlmUsage(stage="s5b_deep_synthesis", provider="mock", model="mock",
                    input_tokens=30, output_tokens=70, total_tokens=100)


# ---------------------------------------------------------------------------
# Schema tests
# ---------------------------------------------------------------------------

class TestDeepSynthesisResultSchema:
    def test_defaults_valid(self):
        result = DeepSynthesisResult()
        assert result.refined_thesis == ""
        assert result.confidence_score == 0
        assert result.validated_claims == []
        assert result.flagged_weaknesses == []

    def test_confidence_score_rejects_negative(self):
        with pytest.raises(Exception):  # ValidationError
            DeepSynthesisResult(confidence_score=-1)

    def test_confidence_score_rejects_above_100(self):
        with pytest.raises(Exception):
            DeepSynthesisResult(confidence_score=101)

    def test_confidence_score_accepts_bounds(self):
        assert DeepSynthesisResult(confidence_score=0).confidence_score == 0
        assert DeepSynthesisResult(confidence_score=100).confidence_score == 100


# ---------------------------------------------------------------------------
# Best-tier enforcement tests
# ---------------------------------------------------------------------------

class TestBestTierEnforcement:
    def test_matching_tier_passes(self, tmp_path):
        ctx = _make_ctx(tmp_path, deep_synthesis_tier="best")
        model = _enforce_best_tier(ctx)
        assert model == "gpt-4o"

    def test_mismatched_tier_raises(self, tmp_path):
        ctx = _make_ctx(tmp_path, deep_synthesis_tier="cheap")
        with pytest.raises(ValueError, match="must resolve to the 'best' model"):
            _enforce_best_tier(ctx)

    def test_missing_best_raises(self, tmp_path):
        cfg = OdaConfig(
            llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini"}),
        )
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = LlmClient(cfg.llm)
        with pytest.raises(ValueError, match="llm.models\\['best'\\] is missing"):
            _enforce_best_tier(ctx)

    def test_unresolvable_tier_raises(self, tmp_path):
        cfg = OdaConfig(
            llm=LlmConfig(provider="openai", models={"best": "gpt-4o"}),
        )
        cfg.models.deep_synthesis = "nonexistent"
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = LlmClient(cfg.llm)
        with pytest.raises(ValueError, match="does not resolve"):
            _enforce_best_tier(ctx)

    def test_alias_tier_works(self, tmp_path):
        """deep_synthesis: 'scoring' which also maps to best model."""
        cfg = OdaConfig(
            llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini",
                                                       "best": "gpt-4o",
                                                       "scoring": "gpt-4o"}),
        )
        cfg.models.deep_synthesis = "scoring"
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = LlmClient(cfg.llm)
        model = _enforce_best_tier(ctx)
        assert model == "gpt-4o"


# ---------------------------------------------------------------------------
# URL sanitization tests
# ---------------------------------------------------------------------------

class TestUrlSanitization:
    def test_removes_unknown_urls(self):
        pack_urls = {"https://example.com/article1"}
        result = _ds_result(urls=["https://example.com/article1", "https://unknown.com/page"])
        _sanitize_claims(result, pack_urls)
        assert result.validated_claims[0].supporting_source_urls == ["https://example.com/article1"]

    def test_dedupes_urls_preserving_order(self):
        pack_urls = {"https://example.com/article1", "https://other-domain.org/report"}
        result = _ds_result(urls=[
            "https://example.com/article1",
            "https://other-domain.org/report",
            "https://example.com/article1",  # duplicate
        ])
        _sanitize_claims(result, pack_urls)
        urls = result.validated_claims[0].supporting_source_urls
        assert urls == ["https://example.com/article1", "https://other-domain.org/report"]

    def test_drops_claims_with_zero_valid_urls(self):
        pack_urls = {"https://example.com/article1"}
        result = DeepSynthesisResult(
            validated_claims=[
                ValidatedClaim(claim="Good claim", supporting_source_urls=["https://example.com/article1"],
                               confidence="high"),
                ValidatedClaim(claim="Bad claim", supporting_source_urls=["https://bogus.com/nope"],
                               confidence="low"),
            ],
        )
        _sanitize_claims(result, pack_urls)
        assert len(result.validated_claims) == 1
        assert result.validated_claims[0].claim == "Good claim"

    def test_url_order_preserved(self):
        pack_urls = {"https://a.com/1", "https://b.com/2", "https://c.com/3"}
        result = _ds_result(urls=["https://c.com/3", "https://a.com/1", "https://b.com/2"])
        _sanitize_claims(result, pack_urls)
        assert result.validated_claims[0].supporting_source_urls == [
            "https://c.com/3", "https://a.com/1", "https://b.com/2"
        ]


# ---------------------------------------------------------------------------
# Evidence quality summary tests
# ---------------------------------------------------------------------------

class TestEvidenceQualitySummary:
    def test_sqs_bands(self):
        pack = _pack()
        summary = _build_evidence_quality_summary(pack)
        assert summary["total_links"] == 2
        assert summary["sqs_bands"]["90_100"] == 1
        assert summary["sqs_bands"]["70_89"] == 1
        assert summary["distinct_domains"] == 2


# ---------------------------------------------------------------------------
# Stage execution tests
# ---------------------------------------------------------------------------

class TestDeepSynthesize:
    def test_returns_result_with_stub(self, tmp_path):
        cfg = OdaConfig(llm=LlmConfig(provider="stub", models={"cheap": "stub",
                                                                  "medium": "stub",
                                                                  "best": "stub"}))
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = LlmClient(cfg.llm)
        result = deep_synthesize(_candidate(), _pack(), ctx)
        assert isinstance(result, DeepSynthesisResult)

    def test_usage_appended(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(value=_ds_result(), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            deep_synthesize(_candidate(), _pack(), ctx)
        assert len(ctx.llm_usage) == 1
        assert ctx.llm_usage[0].stage == "s5b_deep_synthesis"

    def test_disabled_returns_none(self, tmp_path):
        ctx = _make_ctx(tmp_path, enabled=False)
        result = deep_synthesize(_candidate(), _pack(), ctx)
        assert result is None
        assert len(ctx.llm_usage) == 0

    def test_sqs_gate_failed_returns_none(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        result = deep_synthesize(_candidate(), _pack(sqs_gate_passed=False), ctx)
        assert result is None
        assert len(ctx.llm_usage) == 0

    def test_prompt_payload_integrity(self, tmp_path):
        """Verify candidate + evidence URLs + deterministic summary are present in user."""
        ctx = _make_ctx(tmp_path)
        captured_user = {}

        def _capture_query(*, stage, model_name, system, user, response_model):
            captured_user["payload"] = user
            return LlmResult(value=_ds_result(), usage=_usage())

        with patch.object(LlmClient, "query", side_effect=_capture_query):
            deep_synthesize(_candidate(), _pack(), ctx)

        payload = json.loads(captured_user["payload"])
        assert "candidate" in payload
        assert "evidence_links" in payload
        assert "evidence_quality_summary" in payload
        assert payload["evidence_quality_summary"]["total_links"] == 2
        assert len(payload["evidence_links"]) == 2


# ---------------------------------------------------------------------------
# S6 deep synthesis payload injection tests
# ---------------------------------------------------------------------------

class TestS6DeepSynthesisPayload:
    def test_deep_synthesis_key_present_when_provided(self, tmp_path):
        """When deep_synthesis is not None, user payload contains 'deep_synthesis' key."""
        from oda.stages.s6_narrate import narrate_outputs, NarrativeArtifacts
        ctx = _make_ctx(tmp_path)
        ds = _ds_result()
        captured = {}

        def _capture(*, stage, model_name, system, user, response_model):
            captured["user"] = user
            captured["system"] = system
            return LlmResult(
                value=NarrativeArtifacts(exec_brief="# Executive Brief\n## The Opportunity\nTest.\n"
                                                     "## Why Now\nNow.\n## Why India-First\nIndia.\n"
                                                     "## Tailwinds & Headwinds\nOK."),
                usage=LlmUsage(stage="s6_narrate", provider="mock", model="mock",
                               input_tokens=10, output_tokens=20, total_tokens=30),
            )

        with patch.object(LlmClient, "query", side_effect=_capture):
            narrate_outputs(_candidate(), _pack(), ds, ctx)

        payload = json.loads(captured["user"])
        assert "deep_synthesis" in payload
        assert payload["deep_synthesis"]["refined_thesis"] == "GST is ripe for disruption."
        assert len(payload["deep_synthesis"]["validated_claims"]) == 1
        assert len(payload["deep_synthesis"]["flagged_weaknesses"]) == 1

    def test_deep_synthesis_key_absent_when_none(self, tmp_path):
        """When deep_synthesis is None, user payload does NOT contain 'deep_synthesis'."""
        from oda.stages.s6_narrate import narrate_outputs, NarrativeArtifacts
        ctx = _make_ctx(tmp_path)
        captured = {}

        def _capture(*, stage, model_name, system, user, response_model):
            captured["user"] = user
            return LlmResult(
                value=NarrativeArtifacts(),
                usage=LlmUsage(stage="s6_narrate", provider="mock", model="mock",
                               input_tokens=10, output_tokens=20, total_tokens=30),
            )

        with patch.object(LlmClient, "query", side_effect=_capture):
            narrate_outputs(_candidate(), _pack(), None, ctx)

        payload = json.loads(captured["user"])
        assert "deep_synthesis" not in payload

    def test_s6_system_prompt_contains_deep_synthesis_guidance(self, tmp_path):
        """System prompt includes Deep Synthesis Usage section."""
        from oda.stages.s6_narrate import narrate_outputs, NarrativeArtifacts
        ctx = _make_ctx(tmp_path)
        captured = {}

        def _capture(*, stage, model_name, system, user, response_model):
            captured["system"] = system
            return LlmResult(
                value=NarrativeArtifacts(),
                usage=LlmUsage(stage="s6_narrate", provider="mock", model="mock",
                               input_tokens=10, output_tokens=20, total_tokens=30),
            )

        with patch.object(LlmClient, "query", side_effect=_capture):
            narrate_outputs(_candidate(), _pack(), _ds_result(), ctx)

        assert "## Deep Synthesis Usage" in captured["system"]
        assert "refined_thesis" in captured["system"]
        assert "flagged_weaknesses" in captured["system"]

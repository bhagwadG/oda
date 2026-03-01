"""Tests for Stage 3: synthesize_candidates."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from oda.config import LlmConfig, OdaConfig
from oda.llm import LlmClient, LlmResult, LlmUsage, LlmValidationError
from oda.pipeline import RunContext
from oda.schemas.candidate import Candidate
from oda.schemas.signal import SignalCard
from oda.stages.s3_synthesize import CandidateList, synthesize_candidates


def _make_ctx(tmp_path: Path) -> RunContext:
    cfg = OdaConfig(llm=LlmConfig(provider="openai", models={"medium": "gpt-4o"}))
    ctx = RunContext(run_type="digital", run_date="2026-02-27", config=cfg, output_dir=tmp_path)
    ctx.llm_client = LlmClient(cfg.llm)
    return ctx


def _candidate() -> Candidate:
    return Candidate(
        id="cand-001", title="GST Co-pilot", slug="gst-copilot",
        opportunity_type="digital", geography="india",
        why_now="LLMs matured.", buyer="SMEs", pain_point="Manual GST.", wedge="Reconciliation.",
        signal_card_ids=["sig-001"],
    )


def _signal() -> SignalCard:
    return SignalCard(
        id="sig-001", title="Test", source_url="https://x.com",
        source_tier=1, source_type="news", geography="india",
        signal_class="market_pain", summary="A signal.",
    )


def _usage() -> LlmUsage:
    return LlmUsage(stage="s3_synthesize", provider="mock", model="mock",
                    input_tokens=5, output_tokens=5, total_tokens=10)


class TestSynthesizeCandidates:
    def test_returns_candidate_list(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(value=CandidateList(candidates=[_candidate()]), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            result = synthesize_candidates([_signal()], ctx)
        assert len(result) == 1
        assert result[0].slug == "gst-copilot"

    def test_respects_max_candidates(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.config.run.max_candidates = 1
        many = [_candidate() for _ in range(5)]
        mock_result = LlmResult(value=CandidateList(candidates=many), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            result = synthesize_candidates([_signal()], ctx)
        assert len(result) <= 1

    def test_appends_usage(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(value=CandidateList(candidates=[_candidate()]), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            synthesize_candidates([_signal()], ctx)
        assert all(u.stage == "s3_synthesize" for u in ctx.llm_usage)

    def test_handles_llm_error(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        with patch.object(LlmClient, "query", side_effect=LlmValidationError("bad")):
            with pytest.raises(LlmValidationError):
                synthesize_candidates([_signal()], ctx)

    def test_raises_when_llm_client_none(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.llm_client = None
        with pytest.raises(RuntimeError, match="llm_client not initialised"):
            synthesize_candidates([_signal()], ctx)

    def test_focus_areas_in_user_json(self, tmp_path):
        """The LLM user payload includes focus_areas and regional_callouts."""
        import json as _json
        from unittest.mock import patch as _patch

        ctx = _make_ctx(tmp_path)
        captured_users = []

        def _capture_query(self, *, stage, model_name, system, user, response_model):
            captured_users.append(_json.loads(user))
            return LlmResult(
                value=CandidateList(candidates=[_candidate()]), usage=_usage()
            )

        with _patch.object(LlmClient, "query", _capture_query):
            synthesize_candidates([_signal()], ctx)

        assert len(captured_users) >= 1
        for payload in captured_users:
            assert "focus_areas" in payload
            assert isinstance(payload["focus_areas"], list)
            assert len(payload["focus_areas"]) >= 10
            assert "regional_callouts" in payload
            assert "himachal_pradesh" in payload["regional_callouts"]
            assert "bangalore" in payload["regional_callouts"]

    def test_batches_and_consolidates_candidates(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.config.run.s3_batch_size = 2
        ctx.config.run.max_candidates = 3
        cards = [_signal(), _signal(), _signal(), _signal(), _signal()]

        call_count = {"n": 0}

        def _query(self, *, stage, model_name, system, user, response_model):
            call_count["n"] += 1
            i = call_count["n"]
            return LlmResult(
                value=CandidateList(candidates=[
                    Candidate(
                        id=f"cand-{i}",
                        title=f"Candidate {i}",
                        slug=f"candidate-{i}",
                        opportunity_type="digital",
                        geography="india",
                        why_now="x",
                        buyer="y",
                        pain_point="z",
                        wedge="w",
                        signal_card_ids=["sig-001"],
                    )
                ]),
                usage=_usage(),
            )

        with patch.object(LlmClient, "query", _query):
            result = synthesize_candidates(cards, ctx)

        assert call_count["n"] == 3
        assert len(result) == 3

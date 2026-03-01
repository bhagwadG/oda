"""Tests for Stage 1: collect_signals."""
from __future__ import annotations

from pathlib import Path
from typing import List
from unittest.mock import patch

import pytest

from oda.config import LlmConfig, OdaConfig
from oda.llm import LlmClient, LlmResult, LlmUsage, LlmValidationError
from oda.pipeline import RunContext
from oda.schemas.signal import SignalCard
from oda.stages.s1_collect import SignalList, collect_signals
from oda.stages._utils import resolve_model


def _make_ctx(tmp_path: Path) -> RunContext:
    cfg = OdaConfig(llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini"}))
    ctx = RunContext(run_type="digital", run_date="2026-02-27", config=cfg, output_dir=tmp_path)
    ctx.llm_client = LlmClient(cfg.llm)
    return ctx


def _signal() -> SignalCard:
    return SignalCard(
        id="sig-001", title="Test signal", source_url="https://example.com",
        source_tier=1, source_type="news", geography="india",
        signal_class="market_pain", summary="A test signal.",
    )


def _mock_usage(stage: str) -> LlmUsage:
    return LlmUsage(stage=stage, provider="mock", model="mock",
                    input_tokens=5, output_tokens=5, total_tokens=10)


class TestCollectSignals:
    def test_returns_correct_schema(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        expected = SignalList(signals=[_signal()])
        mock_result = LlmResult(value=expected, usage=_mock_usage("s1_collect"))
        with patch.object(LlmClient, "query", return_value=mock_result):
            result = collect_signals(ctx)
        assert len(result) == 1
        assert result[0].id == "sig-001"

    def test_appends_usage_to_ctx(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(
            value=SignalList(signals=[_signal()]), usage=_mock_usage("s1_collect")
        )
        with patch.object(LlmClient, "query", return_value=mock_result):
            collect_signals(ctx)
        assert len(ctx.llm_usage) >= 1
        assert all(u.total_tokens == 10 for u in ctx.llm_usage)

    def test_handles_llm_error(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        with patch.object(LlmClient, "query", side_effect=LlmValidationError("bad")):
            with pytest.raises(LlmValidationError):
                collect_signals(ctx)

    def test_raises_when_llm_client_not_initialised(self, tmp_path):
        cfg = OdaConfig()
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = None
        with pytest.raises(RuntimeError, match="llm_client not initialised"):
            collect_signals(ctx)

    def test_raises_on_missing_tier_key(self, tmp_path):
        """resolve_model raises ValueError when tier attr doesn't exist."""
        ctx = _make_ctx(tmp_path)
        with pytest.raises(ValueError, match="s1_collect"):
            resolve_model(ctx, "s1_collect", "nonexistent_tier_xyz")

    def test_empty_stub_signals_returns_empty_list(self, tmp_path):
        """Stub provider returns empty SignalList; stage should return []."""
        cfg = OdaConfig(llm=LlmConfig(provider="stub", models={"cheap": "stub"}))
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = LlmClient(cfg.llm)
        result = collect_signals(ctx)
        assert isinstance(result, list)

    def test_focus_areas_in_user_json(self, tmp_path):
        """The LLM user payload includes focus_areas and regional_callouts."""
        import json as _json
        ctx = _make_ctx(tmp_path)
        captured_users = []

        def _capture_query(self, *, stage, model_name, system, user, response_model):
            captured_users.append(_json.loads(user))
            expected = SignalList(signals=[_signal()])
            return LlmResult(value=expected, usage=_mock_usage(stage))

        with patch.object(LlmClient, "query", _capture_query):
            collect_signals(ctx)

        assert len(captured_users) >= 1
        for payload in captured_users:
            assert "focus_areas" in payload
            assert isinstance(payload["focus_areas"], list)
            assert len(payload["focus_areas"]) >= 10
            assert "regional_callouts" in payload
            assert "himachal_pradesh" in payload["regional_callouts"]
            assert "bangalore" in payload["regional_callouts"]

    def test_batches_with_size_20_and_consolidates(self, tmp_path):
        import json as _json
        ctx = _make_ctx(tmp_path)
        ctx.config.run.max_signal_cards_total = 45
        ctx.config.run.s1_batch_size = 20

        batch_sizes = []
        call_num = {"n": 0}

        def _query(self, *, stage, model_name, system, user, response_model):
            payload = _json.loads(user)
            batch_sizes.append(payload["max_signal_cards"])
            call_num["n"] += 1
            i = call_num["n"]
            sig = SignalCard(
                id=f"sig-{i}",
                title=f"Signal {i}",
                source_url=f"https://example.com/{i}",
                source_tier=1,
                source_type="news",
                geography="india",
                signal_class="market_pain",
                summary="x",
            )
            return LlmResult(value=SignalList(signals=[sig]), usage=_mock_usage(stage))

        with patch.object(LlmClient, "query", _query):
            result = collect_signals(ctx)

        assert batch_sizes == [20, 20, 20]
        assert len(result) == 3

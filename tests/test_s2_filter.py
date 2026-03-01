"""Tests for Stage 2: filter_signals."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from oda.config import LlmConfig, OdaConfig
from oda.llm import LlmClient, LlmResult, LlmUsage, LlmValidationError
from oda.pipeline import RunContext
from oda.schemas.signal import SignalCard
from oda.stages.s1_collect import SignalList
from oda.stages.s2_filter import filter_signals


def _make_ctx(tmp_path: Path) -> RunContext:
    cfg = OdaConfig(llm=LlmConfig(provider="openai", models={"cheap": "gpt-4o-mini"}))
    ctx = RunContext(run_type="digital", run_date="2026-02-27", config=cfg, output_dir=tmp_path)
    ctx.llm_client = LlmClient(cfg.llm)
    return ctx


def _signal() -> SignalCard:
    return SignalCard(
        id="sig-001", title="Test", source_url="https://x.com",
        source_tier=1, source_type="news", geography="india",
        signal_class="market_pain", summary="A signal.",
    )


def _usage() -> LlmUsage:
    return LlmUsage(stage="s2_filter", provider="mock", model="mock",
                    input_tokens=5, output_tokens=5, total_tokens=10)


class TestFilterSignals:
    def test_returns_correct_schema(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(value=SignalList(signals=[_signal()]), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            result = filter_signals([_signal()], ctx)
        assert len(result) == 1
        assert result[0].id == "sig-001"

    def test_appends_usage(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        mock_result = LlmResult(value=SignalList(signals=[_signal()]), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result):
            filter_signals([_signal()], ctx)
        assert all(u.stage == "s2_filter" for u in ctx.llm_usage)

    def test_handles_llm_error(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        with patch.object(LlmClient, "query", side_effect=LlmValidationError("bad")):
            with pytest.raises(LlmValidationError):
                filter_signals([_signal()], ctx)

    def test_raises_when_llm_client_none(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.llm_client = None
        with pytest.raises(RuntimeError, match="llm_client not initialised"):
            filter_signals([_signal()], ctx)

    def test_stub_provider_returns_list(self, tmp_path):
        cfg = OdaConfig(llm=LlmConfig(provider="stub", models={"cheap": "stub"}))
        ctx = RunContext(run_type="digital", run_date="2026-02-27",
                        config=cfg, output_dir=tmp_path)
        ctx.llm_client = LlmClient(cfg.llm)
        result = filter_signals([_signal()], ctx)
        assert isinstance(result, list)

    def test_batches_and_merges(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.config.run.s2_batch_size = 2
        cards = [
            SignalCard(
                id=f"sig-{i}",
                title=f"T{i}",
                source_url=f"https://x.com/{i}",
                source_tier=1 if i % 2 else 2,
                source_type="news",
                geography="india" if i % 2 else "global",
                signal_class="market_pain",
                summary="A signal.",
            )
            for i in range(5)
        ]
        mock_result = LlmResult(value=SignalList(signals=[_signal()]), usage=_usage())
        with patch.object(LlmClient, "query", return_value=mock_result) as mock_query:
            result = filter_signals(cards, ctx)
        assert mock_query.call_count == 3
        assert len(result) == 1

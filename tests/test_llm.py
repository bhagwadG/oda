"""Unit tests for src/oda/llm.py."""
from __future__ import annotations

import json
from typing import List
from unittest.mock import MagicMock, call, patch

import pytest
from pydantic import BaseModel, ValidationError

from oda.config import LlmConfig, LlmProviderConfig
from oda.llm import (
    LlmClient,
    LlmResult,
    LlmUsage,
    LlmValidationError,
    _default_for_annotation,
    _normalize_json_payload,
    _stub_instance,
)
from oda.schemas.scoring import IcRubricScores, IcScoreResult
from oda.stages.s1_collect import SignalList


# ---------------------------------------------------------------------------
# Minimal test models
# ---------------------------------------------------------------------------

class _Item(BaseModel):
    name: str
    count: int = 0


class _Wrapper(BaseModel):
    items: List[_Item]
    label: str = ""


# ---------------------------------------------------------------------------
# _stub_instance helpers
# ---------------------------------------------------------------------------

class TestStubInstance:
    def test_list_field_defaults_to_empty_list(self):
        obj = _stub_instance(_Wrapper)
        assert obj.items == []

    def test_str_field_defaults_to_empty_string(self):
        obj = _stub_instance(_Wrapper)
        assert obj.label == ""

    def test_nested_basemodel_field_constructed(self):
        class _Outer(BaseModel):
            inner: _Item

        obj = _stub_instance(_Outer)
        assert isinstance(obj.inner, _Item)

    def test_signal_list_stub_has_signals_list(self):
        obj = _stub_instance(SignalList)
        assert obj.signals == []

    def test_ic_score_result_stub(self):
        obj = _stub_instance(IcScoreResult)
        # Should produce an object — rubric is nested BaseModel
        assert isinstance(obj.rubric, IcRubricScores)
        assert isinstance(obj.candidate_id, str)


# ---------------------------------------------------------------------------
# Stub provider
# ---------------------------------------------------------------------------

class TestStubProvider:
    """Stub provider must return minimal valid instances and never touch the network."""

    def _make_client(self) -> LlmClient:
        return LlmClient(LlmConfig(provider="stub", models={"cheap": "stub"}))

    def test_stub_provider_returns_valid_object(self):
        client = self._make_client()
        result = client.query(
            stage="s1_collect",
            model_name="stub",
            system="sys",
            user="{}",
            response_model=SignalList,
        )
        assert isinstance(result.value, SignalList)
        assert result.value.signals == []

    def test_stub_returns_zero_tokens(self):
        client = self._make_client()
        result = client.query(
            stage="s1_collect",
            model_name="stub",
            system="sys",
            user="{}",
            response_model=SignalList,
        )
        assert result.usage.total_tokens == 0

    def test_stub_usage_stage_is_set(self):
        client = self._make_client()
        result = client.query(
            stage="test_stage",
            model_name="stub",
            system="sys",
            user="{}",
            response_model=SignalList,
        )
        assert result.usage.stage == "test_stage"
        assert result.usage.provider == "stub"

    def test_stub_does_not_call_provider_api(self):
        """The _no_live_llm autouse fixture patches _call_provider_api to raise.
        Stub provider must never trigger it."""
        client = self._make_client()
        # Should NOT raise even though _call_provider_api is patched to raise
        result = client.query(
            stage="s1_collect",
            model_name="stub",
            system="sys",
            user="{}",
            response_model=SignalList,
        )
        assert result is not None


# ---------------------------------------------------------------------------
# Real provider — mocked _call_provider_api
# ---------------------------------------------------------------------------

class TestRealProvider:
    """Tests for query() retry logic using a mocked _call_provider_api."""

    def _make_client(self, max_retries: int = 3) -> LlmClient:
        cfg = LlmConfig(
            provider="openai",
            models={"cheap": "gpt-4o-mini"},
            max_retries=max_retries,
        )
        return LlmClient(cfg)

    def _valid_json(self) -> str:
        return json.dumps({"items": [{"name": "hello", "count": 1}], "label": "ok"})

    def _invalid_json(self) -> str:
        return json.dumps({"not_items": "oops"})  # wrong schema

    def test_returns_valid_schema_on_good_json(self):
        client = self._make_client()
        with patch.object(
            client, "_call_provider_api", return_value=(self._valid_json(), 5, 5)
        ):
            result = client.query(
                stage="t1",
                model_name="gpt-4o-mini",
                system="sys",
                user="{}",
                response_model=_Wrapper,
            )
        assert isinstance(result.value, _Wrapper)
        assert result.value.label == "ok"

    def test_returns_usage_with_tokens(self):
        client = self._make_client()
        with patch.object(
            client, "_call_provider_api", return_value=(self._valid_json(), 10, 20)
        ):
            result = client.query(
                stage="t1",
                model_name="gpt-4o-mini",
                system="sys",
                user="{}",
                response_model=_Wrapper,
            )
        assert result.usage.input_tokens == 10
        assert result.usage.output_tokens == 20
        assert result.usage.total_tokens == 30

    def test_retries_on_validation_error(self):
        """API returns invalid JSON once then valid. Expect two _call_provider_api calls."""
        client = self._make_client(max_retries=3)
        mock_api = MagicMock(side_effect=[
            (self._invalid_json(), 5, 5),
            (self._valid_json(), 5, 5),
        ])
        with patch.object(client, "_call_provider_api", mock_api):
            result = client.query(
                stage="t1",
                model_name="gpt-4o-mini",
                system="sys",
                user="{}",
                response_model=_Wrapper,
            )
        assert mock_api.call_count == 2
        assert isinstance(result.value, _Wrapper)

    def test_raises_llm_validation_error_after_max_retries(self):
        """API always returns invalid JSON — LlmValidationError raised after max_retries."""
        client = self._make_client(max_retries=2)
        mock_api = MagicMock(return_value=(self._invalid_json(), 5, 5))
        with patch.object(client, "_call_provider_api", mock_api):
            with pytest.raises(LlmValidationError):
                client.query(
                    stage="t1",
                    model_name="gpt-4o-mini",
                    system="sys",
                    user="{}",
                    response_model=_Wrapper,
                )
        assert mock_api.call_count == 2

    def test_validation_error_message_sent_as_followup(self):
        """On retry, the validation error text is appended to messages."""
        client = self._make_client(max_retries=2)
        calls_made: list[list] = []

        def track_calls(model_name, messages):
            calls_made.append(list(messages))
            if len(calls_made) == 1:
                return (self._invalid_json(), 5, 5)
            return (self._valid_json(), 5, 5)

        with patch.object(client, "_call_provider_api", side_effect=track_calls):
            client.query(
                stage="t1",
                model_name="gpt-4o-mini",
                system="s",
                user="u",
                response_model=_Wrapper,
            )

        # Second call should have more messages (original + assistant error + user correction)
        assert len(calls_made[1]) > len(calls_made[0])
        # The correction message should mention validation
        last_user_msg = calls_made[1][-1]["content"]
        assert "validation" in last_user_msg.lower() or "Validation" in last_user_msg

    def test_accepts_markdown_fenced_json(self):
        client = self._make_client()
        fenced = "```json\n" + self._valid_json() + "\n```"
        with patch.object(client, "_call_provider_api", return_value=(fenced, 5, 5)):
            result = client.query(
                stage="t1",
                model_name="gpt-4o-mini",
                system="sys",
                user="{}",
                response_model=_Wrapper,
            )
        assert result.value.label == "ok"


class TestNormalizeJsonPayload:
    def test_strip_json_fences(self):
        raw = "```json\n{\"a\":1}\n```"
        assert _normalize_json_payload(raw) == "{\"a\":1}"

    def test_strip_prose_wrapper(self):
        raw = "Here is the JSON:\n{\"a\":1,\"b\":2}\nThanks."
        assert _normalize_json_payload(raw) == "{\"a\":1,\"b\":2}"


# ---------------------------------------------------------------------------
# LlmUsage model
# ---------------------------------------------------------------------------

class TestLlmUsage:
    def test_usage_total_tokens_non_negative(self):
        usage = LlmUsage(
            stage="s1_collect",
            provider="stub",
            model="stub",
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
        )
        assert usage.total_tokens >= 0

    def test_usage_serialisable(self):
        usage = LlmUsage(
            stage="s1_collect", provider="stub", model="stub",
            input_tokens=5, output_tokens=10, total_tokens=15,
        )
        d = usage.model_dump()
        assert d["total_tokens"] == 15

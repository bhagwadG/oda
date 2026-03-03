"""LLM client with stub + real provider support and structured Pydantic outputs."""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, Generic, List, Optional, Tuple, Type, TypeVar

from pydantic import BaseModel, ValidationError

from oda.config import LlmConfig, LlmProviderConfig

log = logging.getLogger(__name__)

T = TypeVar("T")


# ---------------------------------------------------------------------------
# Supporting types
# ---------------------------------------------------------------------------

class LlmUsage(BaseModel):
    stage: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


@dataclass
class LlmResult(Generic[T]):
    """Return envelope from LlmClient.query() — not a Pydantic model."""
    value: T
    usage: LlmUsage


class LlmValidationError(Exception):
    """Raised when all retries for schema-validated LLM output are exhausted."""


# ---------------------------------------------------------------------------
# Stub helpers
# ---------------------------------------------------------------------------

def _default_for_annotation(ann: Any) -> Any:
    """Return a minimal valid Python value for a type annotation."""
    from typing import Union, get_args, get_origin

    try:
        import typing
        literal_origin = typing.Literal
    except AttributeError:
        literal_origin = None

    if ann is None:
        return None

    origin = get_origin(ann)
    args = get_args(ann)

    if origin is list:
        return []
    if origin is dict:
        return {}
    if origin is tuple:
        return ()

    # Optional[X] = Union[X, None]
    if origin is Union:
        non_none = [a for a in args if a is not type(None)]
        return _default_for_annotation(non_none[0]) if non_none else None

    # Literal["a", "b", ...]
    if literal_origin is not None and origin is literal_origin:
        return args[0] if args else ""

    if ann is str:
        return ""
    if ann is int:
        return 0
    if ann is float:
        return 0.0
    if ann is bool:
        return False

    # Nested Pydantic BaseModel — recurse
    try:
        if isinstance(ann, type) and issubclass(ann, BaseModel):
            return _stub_instance(ann)
    except TypeError:
        pass

    return None


def _stub_instance(response_model: Type[T]) -> T:
    """Build a minimal valid stub instance for any Pydantic BaseModel without running validators."""
    kwargs: Dict[str, Any] = {}
    for name, field_info in response_model.model_fields.items():
        if not field_info.is_required():
            # Field has a default — use it
            if field_info.default_factory is not None:  # type: ignore[misc]
                kwargs[name] = field_info.default_factory()  # type: ignore[misc]
            else:
                kwargs[name] = field_info.default
        else:
            # No default — infer a zero-value from the annotation
            kwargs[name] = _default_for_annotation(field_info.annotation)
    return response_model.model_construct(**kwargs)  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Schema hint injected into system prompt for real providers
# ---------------------------------------------------------------------------

def _schema_hint(response_model: Type[Any]) -> str:
    schema = response_model.model_json_schema()
    return (
        "Respond with a single JSON object that strictly conforms to the following schema. "
        "Do not include any explanation or markdown fences — raw JSON only.\n\n"
        + json.dumps(schema, indent=2)
    )


def _normalize_json_payload(raw: str) -> str:
    """Normalize common LLM wrappers around JSON (markdown fences, prose)."""
    text = raw.strip()
    if not text:
        return text

    # Handle fenced payloads:
    # ```json
    # {...}
    # ```
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()

    # If model returned prose plus JSON, keep only the first JSON object/array.
    first_obj = text.find("{")
    first_arr = text.find("[")
    starts = [idx for idx in (first_obj, first_arr) if idx != -1]
    if starts:
        start = min(starts)
        end_obj = text.rfind("}")
        end_arr = text.rfind("]")
        end = max(end_obj, end_arr)
        if end > start:
            text = text[start : end + 1].strip()
    return text


# ---------------------------------------------------------------------------
# LlmClient
# ---------------------------------------------------------------------------

class LlmClient:
    """Provider-neutral LLM client.

    Supported providers: ``stub`` (default, no network), ``openai``, ``anthropic``.

    Usage::

        client = LlmClient(config.llm)
        result = client.query(
            stage="s1_collect",
            model_name="gpt-4o-mini",
            system="You are ...",
            user=json.dumps(payload),
            response_model=SignalList,
        )
        signals = result.value.signals
        ctx.llm_usage.append(result.usage)
    """

    def __init__(self, config: LlmConfig) -> None:
        self.config = config

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def query(
        self,
        *,
        stage: str,
        model_name: str,
        system: str,
        user: str,
        response_model: Type[T],
    ) -> LlmResult[T]:
        """Execute one LLM call with schema-validated structured output.

        Retry up to ``config.max_retries`` times on ``ValidationError``, feeding
        the error message back to the model on each retry.

        Raises:
            LlmValidationError: all retries exhausted.
            RuntimeError: unsupported provider.
        """
        if self.config.provider == "stub":
            return self._stub_query(stage=stage, model_name=model_name, response_model=response_model)

        # Build system prompt augmented with the JSON schema
        system_with_schema = system + "\n\n" + _schema_hint(response_model)
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": system_with_schema},
            {"role": "user", "content": user},
        ]

        total_in = total_out = 0
        last_error: Optional[Exception] = None

        for attempt in range(self.config.max_retries):
            try:
                raw, in_t, out_t = self._call_provider_api_with_backoff(model_name, messages)
            except Exception as exc:
                last_error = exc
                log.error("[llm] stage=%s attempt=%d API error (non-retryable): %s", stage, attempt + 1, exc)
                raise
            total_in += in_t
            total_out += out_t
            candidate_json = _normalize_json_payload(raw)
            try:
                value = response_model.model_validate_json(candidate_json)
                usage = LlmUsage(
                    stage=stage,
                    provider=self.config.provider,
                    model=model_name,
                    input_tokens=total_in,
                    output_tokens=total_out,
                    total_tokens=total_in + total_out,
                )
                log.debug(
                    "[llm] stage=%s attempt=%d/%d tokens=%d",
                    stage, attempt + 1, self.config.max_retries, total_in + total_out,
                )
                return LlmResult(value=value, usage=usage)
            except ValidationError as exc:
                last_error = exc
                log.warning("[llm] stage=%s attempt=%d validation error: %s", stage, attempt + 1, exc)
                messages.append({"role": "assistant", "content": raw})
                messages.append({
                    "role": "user",
                    "content": (
                        f"Your previous response failed schema validation:\n{exc}\n\n"
                        "Return only corrected JSON matching the schema."
                    ),
                })

        raise LlmValidationError(
            f"Stage {stage!r}: all {self.config.max_retries} retries exhausted. "
            f"Last error: {last_error}"
        )

    # ------------------------------------------------------------------
    # Stub provider
    # ------------------------------------------------------------------

    def _stub_query(
        self,
        *,
        stage: str,
        model_name: str,
        response_model: Type[T],
    ) -> LlmResult[T]:
        value = _stub_instance(response_model)
        usage = LlmUsage(
            stage=stage,
            provider="stub",
            model=model_name,
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
        )
        return LlmResult(value=value, usage=usage)

    # ------------------------------------------------------------------
    # Provider dispatch
    # ------------------------------------------------------------------

    def _call_provider_api_with_backoff(
        self, model_name: str, messages: List[Dict[str, str]]
    ) -> Tuple[str, int, int]:
        """Call _call_provider_api with exponential backoff for transient API errors.

        Retries up to 3 times on HTTP 500/529 and connection errors.
        Delays: 2s, 4s, 8s between attempts.
        Non-retryable errors (4xx except 429) propagate immediately.
        """
        _max_api_retries = 3
        _base_delay = 2.0
        last_exc: Optional[Exception] = None
        for api_attempt in range(_max_api_retries):
            try:
                return self._call_provider_api(model_name, messages)
            except Exception as exc:
                exc_type = type(exc).__name__
                # Determine if this is a retryable transient error
                retryable = False
                status_code: Optional[int] = None
                # Anthropic SDK errors
                if hasattr(exc, "status_code"):
                    status_code = exc.status_code
                    retryable = status_code in (500, 529)
                # Connection / timeout errors (no status_code attr)
                elif "Connection" in exc_type or "Timeout" in exc_type or "Network" in exc_type:
                    retryable = True

                last_exc = exc
                if not retryable or api_attempt >= _max_api_retries - 1:
                    raise

                delay = _base_delay * (2 ** api_attempt)
                log.warning(
                    "[llm] transient API error (status=%s type=%s), retry %d/%d in %.0fs",
                    status_code, exc_type, api_attempt + 1, _max_api_retries, delay,
                )
                time.sleep(delay)

        # Unreachable but satisfies type-checker
        raise last_exc  # type: ignore[misc]

    def _call_provider_api(
        self, model_name: str, messages: List[Dict[str, str]]
    ) -> Tuple[str, int, int]:
        """Make one raw API call.

        Returns:
            (json_text, input_tokens, output_tokens)

        This method is the primary seam mocked in unit tests.
        """
        if self.config.provider == "openai":
            return self._call_openai(model_name, messages)
        if self.config.provider == "anthropic":
            return self._call_anthropic(model_name, messages)
        raise ValueError(f"Unsupported provider: {self.config.provider!r}")

    def _call_openai(
        self, model_name: str, messages: List[Dict[str, str]]
    ) -> Tuple[str, int, int]:
        import os
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise ImportError(
                "openai package is required for provider='openai'. "
                "Install with: pip install openai"
            ) from exc

        cfg = self.config.openai or LlmProviderConfig()
        api_key = os.environ.get(cfg.api_key_env_var or "OPENAI_API_KEY", "")
        client_kwargs: Dict[str, Any] = {"api_key": api_key}
        if cfg.base_url:
            client_kwargs["base_url"] = cfg.base_url

        client = OpenAI(**client_kwargs)
        resp = client.chat.completions.create(
            model=model_name,
            messages=messages,  # type: ignore[arg-type]
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        text = (resp.choices[0].message.content or "{}") if resp.choices else "{}"
        usage = resp.usage
        in_t = usage.prompt_tokens if usage else 0
        out_t = usage.completion_tokens if usage else 0
        return text, in_t, out_t

    def _call_anthropic(
        self, model_name: str, messages: List[Dict[str, str]]
    ) -> Tuple[str, int, int]:
        import os
        try:
            import anthropic
        except ImportError as exc:
            raise ImportError(
                "anthropic package is required for provider='anthropic'. "
                "Install with: pip install anthropic"
            ) from exc

        cfg = self.config.anthropic or LlmProviderConfig()
        api_key = os.environ.get(cfg.api_key_env_var or "ANTHROPIC_API_KEY", "")

        client = anthropic.Anthropic(api_key=api_key)

        # Separate system message(s) from user/assistant turns
        sys_parts: List[str] = []
        turn_messages: List[Dict[str, str]] = []
        for msg in messages:
            if msg["role"] == "system":
                sys_parts.append(msg["content"])
            else:
                turn_messages.append(msg)

        resp = client.messages.create(
            model=model_name,
            max_tokens=8192,
            temperature=0.0,
            system="\n\n".join(sys_parts) if sys_parts else "",
            messages=turn_messages,  # type: ignore[arg-type]
        )
        text = resp.content[0].text if resp.content else "{}"
        return text, resp.usage.input_tokens, resp.usage.output_tokens

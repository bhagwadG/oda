"""Shared helpers for LLM-wired stage functions."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, List, Type, TypeVar

if TYPE_CHECKING:
    from oda.pipeline import RunContext  # pragma: no cover
    from oda.schemas.evidence import EvidencePack  # pragma: no cover

log = logging.getLogger(__name__)

T = TypeVar("T")

_PROMPTS_DIR = Path(__file__).parent.parent.parent.parent / "prompts"


def load_prompt(filename: str) -> str:
    """Load a prompt file from the prompts/ directory at the repo root."""
    path = _PROMPTS_DIR / filename
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    log.warning("Prompt file not found: %s — using empty string", path)
    return ""


def resolve_model(ctx: "RunContext", stage: str, tier_attr: str) -> str:
    """Resolve the provider model ID for a stage.

    1. Look up the tier key on ``ctx.config.models`` using ``tier_attr``.
    2. Look up the tier string in ``ctx.config.llm.models``.

    Raises:
        ValueError: if the tier attribute is missing on ModelsConfig or the
                    tier key is absent from LlmConfig.models.
    """
    models_cfg = ctx.config.models
    if not hasattr(models_cfg, tier_attr):
        available = list(type(models_cfg).model_fields.keys())
        raise ValueError(
            f"Stage {stage!r}: tier key {tier_attr!r} not found on ModelsConfig. "
            f"Available fields: {available}"
        )
    tier = getattr(models_cfg, tier_attr)

    llm_models = ctx.config.llm.models
    if tier not in llm_models:
        raise ValueError(
            f"Stage {stage!r}: tier {tier!r} not in llm.models. "
            f"Available keys: {list(llm_models.keys())}"
        )
    return llm_models[tier]


def serialize_evidence_links(pack: "EvidencePack", include_body: bool = False) -> List[dict]:
    """Serialize evidence links to a JSON-safe list of dicts for LLM payloads."""
    out: List[dict] = []
    for lnk in pack.links:
        d = {
            "title": lnk.title,
            "url": lnk.url,
            "tier": lnk.tier,
            "source_type": lnk.source_type,
            "sqs": lnk.sqs,
            "gist": lnk.gist,
            "published_date": lnk.published_date,
            "why_it_matters": lnk.why_it_matters,
        }
        if include_body and lnk.body_text:
            d["body_text"] = lnk.body_text
        out.append(d)
    return out


def get_client(ctx: "RunContext", stage: str) -> Any:
    """Return the shared LlmClient from ctx, raising RuntimeError if not set."""
    if ctx.llm_client is None:
        raise RuntimeError(
            f"Stage {stage!r}: llm_client not initialised — "
            "ensure run_pipeline() sets ctx.llm_client before Stage 1."
        )
    return ctx.llm_client

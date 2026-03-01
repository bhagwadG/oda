"""Stage 2: Filter signals via LLM."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, List

from pydantic import BaseModel

from oda.schemas.signal import SignalCard
from oda.stages._utils import get_client, load_prompt, resolve_model
from oda.stages.s1_collect import SignalList

if TYPE_CHECKING:
    from oda.pipeline import RunContext  # pragma: no cover

_STAGE = "s2_filter"
_TIER_ATTR = "filter"


def _chunk(cards: List[SignalCard], size: int) -> List[List[SignalCard]]:
    return [cards[i : i + size] for i in range(0, len(cards), size)]


def _dedupe_key(sig: SignalCard) -> tuple[str, str]:
    return (sig.source_url.strip().lower(), sig.title.strip().lower())


def filter_signals(cards: List[SignalCard], ctx: "RunContext") -> List[SignalCard]:
    """Stage 2: Filter signals against hard constraints via LLM."""
    if not cards:
        return []

    client = get_client(ctx, _STAGE)
    model_name = resolve_model(ctx, _STAGE, _TIER_ATTR)
    system = load_prompt("s2_filter_signals.md")

    batch_size = max(1, int(getattr(ctx.config.run, "s2_batch_size", 20)))
    chunks = _chunk(cards, batch_size)

    merged: list[SignalCard] = []
    seen: set[tuple[str, str]] = set()
    for idx, batch in enumerate(chunks):
        user = json.dumps({
            "run_type": ctx.run_type,
            "avoid_categories": ctx.config.avoid_categories,
            "signals": json.loads(SignalList(signals=batch).model_dump_json())["signals"],
            "batch_index": idx + 1,
            "batch_count": len(chunks),
        }, indent=2)

        result = client.query(
            stage=_STAGE,
            model_name=model_name,
            system=system,
            user=user,
            response_model=SignalList,
        )
        ctx.llm_usage.append(result.usage)
        for sig in result.value.signals or []:
            key = _dedupe_key(sig)
            if key in seen:
                continue
            seen.add(key)
            merged.append(sig)

    # Global deterministic reconciliation to preserve quality ordering
    merged.sort(key=lambda s: (0 if s.geography == "india" else 1, s.source_tier, s.id))
    return merged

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


def filter_signals(cards: List[SignalCard], ctx: "RunContext") -> List[SignalCard]:
    """Stage 2: Filter signals against hard constraints via LLM."""
    client = get_client(ctx, _STAGE)
    model_name = resolve_model(ctx, _STAGE, _TIER_ATTR)
    system = load_prompt("s2_filter_signals.md")
    user = json.dumps({
        "run_type": ctx.run_type,
        "avoid_categories": ctx.config.avoid_categories,
        "signals": json.loads(
            SignalList(signals=cards).model_dump_json()
        )["signals"],
    }, indent=2)

    result = client.query(
        stage=_STAGE,
        model_name=model_name,
        system=system,
        user=user,
        response_model=SignalList,
    )
    ctx.llm_usage.append(result.usage)
    return result.value.signals or []

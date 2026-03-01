"""Stage 1: Collect signals via LLM."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, List

from pydantic import BaseModel

from oda.schemas.signal import SignalCard
from oda.stages._utils import get_client, load_prompt, resolve_model

if TYPE_CHECKING:
    from oda.pipeline import RunContext  # pragma: no cover

_STAGE = "s1_collect"
_TIER_ATTR = "scout"


class SignalList(BaseModel):
    signals: List[SignalCard]


def collect_signals(ctx: "RunContext") -> List[SignalCard]:
    """Stage 1: Collect signals from sources.

    Asks the LLM (with the system prompt from prompts/s1_collect_signals.md) to
    return a list of SignalCard objects for the given run_type and run_date.
    """
    client = get_client(ctx, _STAGE)
    model_name = resolve_model(ctx, _STAGE, _TIER_ATTR)
    system = load_prompt("s1_collect_signals.md")
    focus_areas = ctx.focus_areas_override or ctx.config.focus_areas
    user = json.dumps({
        "run_type": ctx.run_type,
        "run_date": ctx.run_date,
        "avoid_categories": ctx.config.avoid_categories,
        "max_signal_cards": ctx.config.run.max_signal_cards_total,
        "focus_areas": focus_areas,
        "regional_callouts": ctx.config.regional_callouts,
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

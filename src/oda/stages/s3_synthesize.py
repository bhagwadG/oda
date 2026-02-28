"""Stage 3: Synthesize candidates via LLM."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, List

from pydantic import BaseModel

from oda.schemas.candidate import Candidate
from oda.schemas.signal import SignalCard
from oda.stages._utils import get_client, load_prompt, resolve_model
from oda.stages.s1_collect import SignalList

if TYPE_CHECKING:
    from oda.pipeline import RunContext  # pragma: no cover

_STAGE = "s3_synthesize"
_TIER_ATTR = "synthesis"


class CandidateList(BaseModel):
    candidates: List[Candidate]


def synthesize_candidates(cards: List[SignalCard], ctx: "RunContext") -> List[Candidate]:
    """Stage 3: Synthesize 2-3 opportunity candidates from filtered signals."""
    client = get_client(ctx, _STAGE)
    model_name = resolve_model(ctx, _STAGE, _TIER_ATTR)
    system = load_prompt("s3_synthesize_candidates.md")
    user = json.dumps({
        "run_type": ctx.run_type,
        "run_date": ctx.run_date,
        "max_candidates": ctx.config.run.max_candidates,
        "focus_areas": ctx.config.focus_areas,
        "regional_callouts": ctx.config.regional_callouts,
        "signals": json.loads(
            SignalList(signals=cards).model_dump_json()
        )["signals"],
    }, indent=2)

    result = client.query(
        stage=_STAGE,
        model_name=model_name,
        system=system,
        user=user,
        response_model=CandidateList,
    )
    ctx.llm_usage.append(result.usage)
    candidates = result.value.candidates or []
    return candidates[: ctx.config.run.max_candidates]

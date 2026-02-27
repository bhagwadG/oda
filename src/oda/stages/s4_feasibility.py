"""Stage 4: Feasibility check via LLM."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, List, Tuple

from pydantic import BaseModel

from oda.schemas.candidate import Candidate
from oda.schemas.meta import KilledCandidate
from oda.stages._utils import get_client, load_prompt, resolve_model
from oda.stages.s3_synthesize import CandidateList

if TYPE_CHECKING:
    from oda.pipeline import RunContext  # pragma: no cover

_STAGE = "s4_feasibility"
_TIER_ATTR = "synthesis"  # same reasoning tier as Stage 3


class FeasibilityResult(BaseModel):
    active: List[Candidate]
    killed: List[KilledCandidate]


def check_feasibility(
    candidates: List[Candidate], ctx: "RunContext"
) -> Tuple[List[Candidate], List[KilledCandidate]]:
    """Stage 4: Feasibility gate — validates budget, timeline, and run-type fit."""
    client = get_client(ctx, _STAGE)
    model_name = resolve_model(ctx, _STAGE, _TIER_ATTR)
    system = load_prompt("s4_feasibility_check.md")
    candidates_json = json.loads(
        CandidateList(candidates=candidates).model_dump_json()
    )["candidates"]
    user = json.dumps({
        "run_type": ctx.run_type,
        "run_date": ctx.run_date,
        "candidates": candidates_json,
        "ship_threshold": ctx.config.quality_gates.ic_scoring.ship_threshold,
    }, indent=2)

    result = client.query(
        stage=_STAGE,
        model_name=model_name,
        system=system,
        user=user,
        response_model=FeasibilityResult,
    )
    ctx.llm_usage.append(result.usage)
    active = result.value.active or []
    killed = result.value.killed or []
    return active, killed

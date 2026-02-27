"""Stage 7: IC scoring via LLM."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidencePack
from oda.schemas.scoring import IcScoreResult
from oda.stages._utils import get_client, load_prompt, resolve_model
from oda.stages.s6_narrate import NarrativeArtifacts

if TYPE_CHECKING:
    from oda.pipeline import RunContext  # pragma: no cover

_STAGE = "s7_ic_score"
_TIER_ATTR = "scoring"


def ic_score(
    narrative: NarrativeArtifacts,
    pack: EvidencePack,
    candidate: Candidate,
    ctx: "RunContext",  # noqa: F821
) -> IcScoreResult:
    """Stage 7: IC scoring rubric — LLM rates candidate on 8 dimensions (0–5 each)."""
    client = get_client(ctx, _STAGE)
    model_name = resolve_model(ctx, _STAGE, _TIER_ATTR)
    system = load_prompt("s7_ic_score.md")
    user = json.dumps({
        "candidate_id": candidate.id,
        "candidate_title": candidate.title,
        "exec_brief": narrative.exec_brief,
        "economics": narrative.economics,
        "evidence_link_count": len(pack.links),
        "sqs_gate_passed": pack.sqs_gate_passed,
        "ship_threshold": ctx.config.quality_gates.ic_scoring.ship_threshold,
        "max_score": ctx.config.quality_gates.ic_scoring.max_score,
    }, indent=2)

    result = client.query(
        stage=_STAGE,
        model_name=model_name,
        system=system,
        user=user,
        response_model=IcScoreResult,
    )
    ctx.llm_usage.append(result.usage)
    score = result.value

    # Derive verdict from threshold (overrides any LLM verdict since total is validated)
    ship_threshold = ctx.config.quality_gates.ic_scoring.ship_threshold
    if score.total_score >= ship_threshold:
        score.verdict = "SHIP"
    elif score.total_score >= ship_threshold - 8:
        score.verdict = "HOLD"
    else:
        score.verdict = "KILL"

    return score

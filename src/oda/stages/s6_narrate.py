"""Stage 6: Narrative output generation via LLM."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Optional

from pydantic import BaseModel

from oda.schemas.candidate import Candidate
from oda.schemas.deep_synthesis import DeepSynthesisResult
from oda.schemas.evidence import EvidencePack
from oda.stages._utils import get_client, load_prompt, resolve_model, serialize_evidence_links

if TYPE_CHECKING:
    from oda.pipeline import RunContext  # pragma: no cover

_STAGE = "s6_narrate"
_TIER_ATTR = "narration"


class NarrativeArtifacts(BaseModel):
    """Markdown content for each output file produced by a SHIP run."""
    exec_brief: str = ""
    evidence: str = ""
    economics: str = ""
    competitors: str = ""
    mvp_prd: str = ""
    validation_plan: str = ""
    killed: str = ""


def narrate_outputs(
    candidate: Candidate,
    pack: EvidencePack,
    deep_synthesis: Optional[DeepSynthesisResult],
    ctx: "RunContext",
) -> NarrativeArtifacts:
    """Stage 6: Generate narrative markdown artifacts via LLM."""
    client = get_client(ctx, _STAGE)
    model_name = resolve_model(ctx, _STAGE, _TIER_ATTR)
    system = load_prompt("s6_narrate_outputs.md")

    payload: dict = {
        "candidate": candidate.model_dump(),
        "evidence_links": serialize_evidence_links(pack, include_body=True),
        "sqs_gate_passed": pack.sqs_gate_passed,
    }

    if deep_synthesis is not None:
        payload["deep_synthesis"] = {
            "refined_thesis": deep_synthesis.refined_thesis,
            "validated_claims": [c.model_dump() for c in deep_synthesis.validated_claims],
            "flagged_weaknesses": [w.model_dump() for w in deep_synthesis.flagged_weaknesses],
        }

    user = json.dumps(payload, indent=2)

    result = client.query(
        stage=_STAGE,
        model_name=model_name,
        system=system,
        user=user,
        response_model=NarrativeArtifacts,
    )
    ctx.llm_usage.append(result.usage)
    return result.value


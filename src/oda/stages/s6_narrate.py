"""Stage 6: Narrative output generation via LLM."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from pydantic import BaseModel

from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidencePack
from oda.stages._utils import get_client, load_prompt, resolve_model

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
    candidate: Candidate, pack: EvidencePack, ctx: "RunContext"
) -> NarrativeArtifacts:
    """Stage 6: Generate narrative markdown artifacts via LLM."""
    client = get_client(ctx, _STAGE)
    model_name = resolve_model(ctx, _STAGE, _TIER_ATTR)
    system = load_prompt("s6_narrate_outputs.md")

    evidence_links = [
        {
            "title": lnk.title,
            "url": lnk.url,
            "tier": lnk.tier,
            "source_type": lnk.source_type,
            "sqs": lnk.sqs,
            "gist": lnk.gist,
        }
        for lnk in pack.links
    ]

    user = json.dumps({
        "candidate": json.loads(candidate.model_dump_json()),
        "evidence_links": evidence_links,
        "sqs_gate_passed": pack.sqs_gate_passed,
    }, indent=2)

    result = client.query(
        stage=_STAGE,
        model_name=model_name,
        system=system,
        user=user,
        response_model=NarrativeArtifacts,
    )
    ctx.llm_usage.append(result.usage)
    return result.value


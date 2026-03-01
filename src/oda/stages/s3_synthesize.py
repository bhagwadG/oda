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


def _chunk(cards: List[SignalCard], size: int) -> List[List[SignalCard]]:
    return [cards[i : i + size] for i in range(0, len(cards), size)]


def _candidate_key(c: Candidate) -> tuple[str, str]:
    return (c.slug.strip().lower(), c.title.strip().lower())


def synthesize_candidates(cards: List[SignalCard], ctx: "RunContext") -> List[Candidate]:
    """Stage 3: Synthesize 2-3 opportunity candidates from filtered signals."""
    if not cards:
        return []

    client = get_client(ctx, _STAGE)
    model_name = resolve_model(ctx, _STAGE, _TIER_ATTR)
    system = load_prompt("s3_synthesize_candidates.md")
    batch_size = max(1, int(getattr(ctx.config.run, "s3_batch_size", 20)))
    per_batch_max = max(1, int(getattr(ctx.config.run, "s3_candidates_per_batch", 2)))
    chunks = _chunk(cards, batch_size)
    focus_areas = ctx.focus_areas_override or ctx.config.focus_areas

    pooled: list[Candidate] = []
    seen: set[tuple[str, str]] = set()
    for idx, batch in enumerate(chunks):
        user = json.dumps({
            "run_type": ctx.run_type,
            "run_date": ctx.run_date,
            "max_candidates": per_batch_max,
            "focus_areas": focus_areas,
            "regional_callouts": ctx.config.regional_callouts,
            "signals": json.loads(SignalList(signals=batch).model_dump_json())["signals"],
            "batch_index": idx + 1,
            "batch_count": len(chunks),
        }, indent=2)

        result = client.query(
            stage=_STAGE,
            model_name=model_name,
            system=system,
            user=user,
            response_model=CandidateList,
        )
        ctx.llm_usage.append(result.usage)
        for c in result.value.candidates or []:
            key = _candidate_key(c)
            if key in seen:
                continue
            seen.add(key)
            pooled.append(c)

    # Global deterministic consolidation: India-first and better-evidenced candidates first.
    pooled.sort(key=lambda c: (0 if c.geography == "india" else 1, -len(c.signal_card_ids), c.slug))
    return pooled[: ctx.config.run.max_candidates]

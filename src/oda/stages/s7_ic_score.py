from __future__ import annotations

from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidencePack
from oda.schemas.scoring import IcRubricScores, IcScoreResult
from oda.stages.s6_narrate import NarrativeArtifacts


def ic_score(
    narrative: NarrativeArtifacts,
    pack: EvidencePack,
    candidate: Candidate,
    ctx: "RunContext",  # noqa: F821
) -> IcScoreResult:
    """Stage 7: IC scoring rubric. Skeleton returns all 3s → total 24 → HOLD."""
    rubric = IcRubricScores(
        why_now_strength=3,
        buyer_budget_clarity=3,
        speed_to_validation=3,
        speed_to_mvp=3,
        moat_path=3,
        unit_economics_potential=3,
        competition_intensity_or_wedge=3,
        execution_fit=3,
    )

    total = rubric.total
    ship_threshold = ctx.config.quality_gates.ic_scoring.ship_threshold

    if total >= ship_threshold:
        verdict = "SHIP"
    elif total >= ship_threshold - 8:
        verdict = "HOLD"
    else:
        verdict = "KILL"

    return IcScoreResult(
        candidate_id=candidate.id,
        rubric=rubric,
        total_score=total,
        max_score=40,
        ship_threshold=ship_threshold,
        verdict=verdict,
        verdict_reason=(
            f"Skeleton stub: all dimensions scored 3/5. Total {total}/40. "
            f"Threshold for SHIP is {ship_threshold}."
        ),
    )

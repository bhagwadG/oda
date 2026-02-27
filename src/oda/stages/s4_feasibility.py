from __future__ import annotations

from oda.schemas.candidate import Candidate
from oda.schemas.meta import KilledCandidate


def check_feasibility(
    candidates: list[Candidate], ctx: "RunContext"  # noqa: F821
) -> tuple[list[Candidate], list[KilledCandidate]]:
    """Stage 4: Feasibility gate. Skeleton passes first candidate, kills the rest."""
    if not candidates:
        return [], []

    # Skeleton: ship first candidate that matches run type; kill the rest
    shipped: list[Candidate] = []
    killed: list[KilledCandidate] = []

    for cand in candidates:
        if not shipped and cand.opportunity_type == ctx.run_type:
            cand.feasibility_notes = (
                "Skeleton feasibility pass: validation budget ≤$500, MVP in ≤14 days estimated."
            )
            shipped.append(cand)
        else:
            cand.status = "killed"
            cand.kill_reason = "Skeleton: only top candidate proceeds through feasibility."
            killed.append(
                KilledCandidate(
                    id=cand.id,
                    title=cand.title,
                    kill_reason=cand.kill_reason,
                    kill_stage="feasibility",
                )
            )

    # If no candidate matches run type, fall back to first
    if not shipped and candidates:
        cand = candidates[0]
        cand.feasibility_notes = "Skeleton feasibility pass (type mismatch fallback)."
        shipped.append(cand)

    return shipped, killed

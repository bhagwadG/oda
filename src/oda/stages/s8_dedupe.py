from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from oda.schemas.candidate import Candidate
from oda.schemas.scoring import IcScoreResult


@dataclass
class DedupeResult:
    candidate_id: str
    status: Literal["novel", "duplicate", "near_duplicate"]
    matched_ledger_id: str = ""
    similarity_score: float = 0.0


def dedupe_and_commit(
    candidate: Candidate,
    score_result: IcScoreResult,
    ctx: "RunContext",  # noqa: F821
) -> DedupeResult:
    """Stage 8: Dedupe against ledger. Skeleton always returns novel."""
    return DedupeResult(
        candidate_id=candidate.id,
        status="novel",
        matched_ledger_id="",
        similarity_score=0.0,
    )

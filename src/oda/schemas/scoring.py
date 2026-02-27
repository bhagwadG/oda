from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, model_validator


class IcRubricScores(BaseModel):
    why_now_strength: int = Field(ge=0, le=5)
    buyer_budget_clarity: int = Field(ge=0, le=5)
    speed_to_validation: int = Field(ge=0, le=5)
    speed_to_mvp: int = Field(ge=0, le=5)
    moat_path: int = Field(ge=0, le=5)
    unit_economics_potential: int = Field(ge=0, le=5)
    competition_intensity_or_wedge: int = Field(ge=0, le=5)
    execution_fit: int = Field(ge=0, le=5)

    @property
    def total(self) -> int:
        return (
            self.why_now_strength
            + self.buyer_budget_clarity
            + self.speed_to_validation
            + self.speed_to_mvp
            + self.moat_path
            + self.unit_economics_potential
            + self.competition_intensity_or_wedge
            + self.execution_fit
        )


class IcScoreResult(BaseModel):
    candidate_id: str
    rubric: IcRubricScores
    total_score: int = 0  # auto-computed by validator; default=0 so instructor omits it from required fields
    max_score: int = 40
    ship_threshold: int = 30
    verdict: Literal["SHIP", "HOLD", "KILL"]
    verdict_reason: str = ""
    auto_kill_triggered: bool = False
    auto_kill_reason: str = ""

    @model_validator(mode="after")
    def _compute_total(self) -> "IcScoreResult":
        self.total_score = self.rubric.total
        return self

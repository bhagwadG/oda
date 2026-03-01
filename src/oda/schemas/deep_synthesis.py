from __future__ import annotations

from typing import List, Literal
from pydantic import BaseModel, Field


class ValidatedClaim(BaseModel):
    claim: str = ""
    supporting_source_urls: List[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "medium"


class FlaggedWeakness(BaseModel):
    weakness: str = ""
    severity: Literal["critical", "major", "minor"] = "minor"
    mitigation: str = ""


class DeepSynthesisResult(BaseModel):
    refined_thesis: str = ""
    why_now_stress_test: str = ""
    validated_claims: List[ValidatedClaim] = Field(default_factory=list)
    flagged_weaknesses: List[FlaggedWeakness] = Field(default_factory=list)
    confidence_score: int = Field(default=0, ge=0, le=100)
    synthesis_notes: str = ""

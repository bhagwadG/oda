from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class Candidate(BaseModel):
    id: str
    title: str
    slug: str
    opportunity_type: Literal["digital", "physical"]
    geography: Literal["india", "us", "global"]
    why_now: str
    buyer: str
    pain_point: str
    wedge: str
    signal_card_ids: list[str] = Field(default_factory=list)
    feasibility_notes: str = ""
    kill_reason: str = ""  # non-empty if candidate was killed
    status: Literal["active", "killed"] = "active"

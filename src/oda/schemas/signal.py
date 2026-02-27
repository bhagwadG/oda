from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class SignalCard(BaseModel):
    id: str
    title: str
    source_url: str
    source_tier: Literal[1, 2, 3, 4, 5]
    source_type: str  # e.g. "blog", "rss", "github", "policy", "marketplace"
    geography: Literal["india", "us", "global"]
    signal_class: str  # e.g. "capability_shift", "market_pain", "policy_shift"
    summary: str
    raw_text: str = ""
    tags: list[str] = Field(default_factory=list)
    published_date: str = ""  # ISO date string, empty if unknown

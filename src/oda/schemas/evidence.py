from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class EvidenceLink(BaseModel):
    url: str
    title: str
    tier: Literal[1, 2, 3, 4, 5]
    source_type: str
    sqs: int = Field(ge=0, le=100)  # Source Quality Score
    gist: str
    why_it_matters: str
    published_date: str = ""
    from_cache: bool = False
    body_text: str = ""  # Up to 1500 chars of clean article body for LLM context


class EvidencePack(BaseModel):
    candidate_id: str
    links: list[EvidenceLink] = Field(default_factory=list)
    sqs_gate_passed: bool = False
    refs_followed_total: int = 0
    refs_skipped_total: int = 0
    max_depth_reached: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    fetch_count_by_domain: dict[str, int] = Field(default_factory=dict)
    mcp_calls_total: int = 0
    mcp_cache_hits: int = 0
    mcp_failures_by_connector: dict[str, int] = Field(default_factory=dict)

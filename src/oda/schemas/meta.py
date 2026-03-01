from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class PipelineResults(BaseModel):
    signals_collected: int = 0
    signals_after_filter: int = 0
    candidates_synthesized: int = 0
    candidates_after_feasibility: int = 0
    candidate_shipped_id: str = ""
    candidate_shipped_title: str = ""


class EvidenceDigestStats(BaseModel):
    links_total: int = 0
    links_sqs_gte_70: int = 0
    links_sqs_gte_85: int = 0
    links_sqs_lt_60: int = 0
    distinct_tiers: int = 0
    distinct_source_types: int = 0
    sqs_gate_passed: bool = False
    refs_followed_total: int = 0
    refs_skipped_total: int = 0
    max_depth_reached: int = 0


class CacheFetchStats(BaseModel):
    cache_hits: int = 0
    cache_misses: int = 0
    summarizations_this_run: int = 0
    http_fetches_total: int = 0
    fetch_count_by_domain: dict[str, int] = Field(default_factory=dict)
    mcp_calls_total: int = 0
    mcp_cache_hits: int = 0
    mcp_failures_by_connector: dict[str, int] = Field(default_factory=dict)


class BudgetStats(BaseModel):
    tokens_used_by_stage: dict[str, int] = Field(default_factory=dict)
    estimated_cost_usd: float = 0.0
    llm_calls_by_stage: dict[str, int] = Field(default_factory=dict)


class QualityGateResults(BaseModel):
    sqs_gate_passed: bool = False
    ic_score: int = 0
    ic_verdict: Literal["SHIP", "HOLD", "KILL"] = "HOLD"
    dedupe_result: Literal["novel", "duplicate", "near_duplicate"] = "novel"
    final_decision: Literal["SHIP", "HOLD", "KILL"] = "HOLD"


class PdfEmailStats(BaseModel):
    pdf_generated: bool = False
    pdf_path: str = ""
    email_sent: bool = False
    email_recipients: list[str] = Field(default_factory=list)
    email_error: str = ""


class DeepSynthesisStats(BaseModel):
    skipped: bool = True
    skip_reason: str = ""
    skip_conditions: list[str] = Field(default_factory=list)
    confidence_score: int = 0
    claims_validated: int = 0
    weaknesses_flagged: int = 0


class KilledCandidate(BaseModel):
    id: str
    title: str
    kill_reason: str
    kill_stage: str  # e.g. "feasibility", "ic_score", "dedupe"


class MetaJson(BaseModel):
    run_id: str
    run_date: str
    run_type: Literal["digital", "physical"]
    timezone: str
    models: dict[str, str] = Field(default_factory=dict)
    pipeline_results: PipelineResults = Field(default_factory=PipelineResults)
    evidence_digest: EvidenceDigestStats = Field(default_factory=EvidenceDigestStats)
    cache_and_fetch_stats: CacheFetchStats = Field(default_factory=CacheFetchStats)
    budget_and_cost: BudgetStats = Field(default_factory=BudgetStats)
    quality_gates: QualityGateResults = Field(default_factory=QualityGateResults)
    deep_synthesis: DeepSynthesisStats = Field(default_factory=DeepSynthesisStats)
    pdf_and_email: PdfEmailStats = Field(default_factory=PdfEmailStats)
    killed_candidates: list[KilledCandidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)

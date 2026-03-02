from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Literal, Optional

import yaml
from pydantic import BaseModel, Field


class SourceStoreConfig(BaseModel):
    type: str = "sqlite"
    path: str = "ledger/sources.sqlite"


class TopicsConfig(BaseModel):
    focus_areas: list[str] = Field(default_factory=lambda: [
        "agriculture", "clean energy", "fintech", "financial services",
        "pharma", "renewable energy", "manufacturing", "analytics & insights",
        "logistics", "MSMEs", "AI", "fishing", "semiconductors",
        "infrastructure", "space", "clean air/environment",
    ])
    regional_callouts: dict[str, list[str]] = Field(default_factory=lambda: {
        "himachal_pradesh": [
            "agriculture", "fishing", "cold-chain", "hydro/renewable", "tourism-tech",
        ],
        "bangalore": [
            "AI", "fintech", "deep-tech", "SaaS", "biotech", "semiconductors",
        ],
    })
    avoid_categories: list[str] = Field(default_factory=lambda: ["developer_productivity"])
    caution_categories: list[str] = Field(default_factory=lambda: ["heavy_government_clearance"])


class AppConfig(BaseModel):
    name: str = "oda"
    timezone: str = "Asia/Kolkata"
    outputs_dir: str = "outputs"
    ledger_path: str = "ledger/ledger.jsonl"
    state_dir: str = ".oda_state"
    source_store: SourceStoreConfig = Field(default_factory=SourceStoreConfig)
    # When True, write evidence_diagnostic.json to the output dir and log detailed
    # ranked-pool, domain-budget, and RSS filter stats at DEBUG level.
    evidence_diagnostics: bool = False


class RunConfig(BaseModel):
    max_candidates: int = 3
    max_signal_cards_total: int = 100
    s1_batch_size: int = 20
    s2_batch_size: int = 20
    s3_batch_size: int = 20
    s3_candidates_per_batch: int = 2


class CadenceConfig(BaseModel):
    scheduled_day: str = "friday"
    run_time_local: str = "09:02"
    pattern: list[str] = Field(default_factory=lambda: ["digital", "digital", "physical"])
    pattern_anchor_date: str = "2026-01-02"  # Friday anchor for week index math


class PdfAttachmentConfig(BaseModel):
    enabled: bool = True
    include_sections: list[str] = Field(default_factory=lambda: [
        "exec_brief",
        "evidence",
        "economics",
        "competitors",
        "mvp_prd",
        "validation_plan",
        "killed",
    ])
    filename_template: str = "ODA_{type}_{date}_{slug}.pdf"


class SesConfig(BaseModel):
    enabled: bool = True
    mode: str = "api"  # Feature 07 only implements "api" via SendRawEmail
    configuration_set: str = ""


class AwsConfig(BaseModel):
    region: str = "us-east-1"
    ses: SesConfig = Field(default_factory=SesConfig)


class EmailConfig(BaseModel):
    enabled: bool = True
    to: list[str] = Field(default_factory=list)
    from_: str = Field("", alias="from")
    subject_prefix: str = "ODA"
    include_exec_brief_inline: bool = True
    attach_artifacts: bool = False
    include_s3_links: bool = True
    pdf_attachment: PdfAttachmentConfig = Field(default_factory=PdfAttachmentConfig)

    model_config = {"populate_by_name": True}


class IcScoringGateConfig(BaseModel):
    ship_threshold: int = 30
    max_score: int = 40


class EvidencePackGateConfig(BaseModel):
    min_links: int = 8
    max_links: int = 12
    min_links_sqs_70: int = 6
    min_links_sqs_85: int = 2
    max_links_below_sqs_60: int = 2
    min_distinct_tiers: int = 2
    min_distinct_source_types: int = 2
    # Change 3: Maximum links from any single domain per evidence pack.
    max_links_per_domain: int = 3
    # Change 4: Minimum SQS required to include a link (adaptive fallback relaxes to 30).
    min_link_sqs: int = 40


class QualityGatesConfig(BaseModel):
    evidence_pack: EvidencePackGateConfig = Field(default_factory=EvidencePackGateConfig)
    ic_scoring: IcScoringGateConfig = Field(default_factory=IcScoringGateConfig)


class DeepSynthesisConfig(BaseModel):
    enabled: bool = True


class ModelsConfig(BaseModel):
    scout: str = "cheap"
    filter: str = "cheap"
    synthesis: str = "medium"
    evidence: str = "medium"
    narration: str = "best"
    scoring: str = "best"
    dedupe: str = "cheap"
    deep_synthesis: str = "best"
    token_budgets: dict[str, int] = Field(default_factory=dict)


class McpDiscoveryConfig(BaseModel):
    enabled: bool = False
    candidates_path: str = "ledger/mcp_candidates.json"
    max_candidates: int = 20


class McpConfig(BaseModel):
    enabled: bool = True
    prefer_mcp_over_http: bool = True
    allow_writes: bool = False
    allow_connectors_requiring_credentials: bool = False
    connectors: list[str] = Field(default_factory=list)
    cache_ttl_seconds: int = 21600
    allowlist_path: str = "config/mcp_allowlist.yaml"
    discovery: McpDiscoveryConfig = Field(default_factory=McpDiscoveryConfig)


class FetchingConfig(BaseModel):
    per_domain_concurrency: int = 1
    global_fetch_cap_per_run: int = 120  # increased from 80 (Change 5)
    jitter_seconds_min: int = 3
    jitter_seconds_max: int = 12
    timeout_seconds: int = 20
    max_retries: int = 2
    max_retries_403: int = 1
    backoff_base_seconds: int = 2
    domain_cooldown_seconds: int = 180
    domain_403_block_threshold: int = 2
    respect_robots_txt: bool = True
    allow_paywalled_sources: bool = False
    conditional_get: bool = True
    jina_reader_enabled: bool = True
    # Change 5: Maximum HTTP fetches to any single content domain per run.
    # Jina fallback for that domain is also blocked once this cap is reached.
    max_fetches_per_domain: int = 8


class CacheTtlsConfig(BaseModel):
    hn_front_or_trending: int = 86400
    github_trending: int = 86400
    producthunt: int = 172800
    job_boards: int = 259200
    research_and_blogs: int = 2592000
    policy_and_budget: int = 7776000
    marketplaces_and_listings: int = 604800
    robots_txt: int = 86400
    default: int = 86400


class CacheConfig(BaseModel):
    ttls: CacheTtlsConfig = Field(default_factory=CacheTtlsConfig)
    target_max_new_summarizations_ratio: float = 0.20


class SqsWeightsConfig(BaseModel):
    # Rebalanced in Spec 10 to make room for topic_relevance component.
    authority: int = 25       # was 30 (max per tier was 28)
    primariness: int = 15     # was 20
    recency_fit: int = 15     # unchanged
    specificity: int = 15     # unchanged
    topic_relevance: int = 20 # NEW — Jaccard-based signal (0 when candidate_tokens absent → neutral 10)


class SqsPenaltiesConfig(BaseModel):
    promotional_without_substance: int = 15
    repost_without_primary: int = 10
    prediction_without_mechanism: int = 10
    paywalled_unverifiable: int = 10


class SqsConfig(BaseModel):
    weights: SqsWeightsConfig = Field(default_factory=SqsWeightsConfig)
    penalties: SqsPenaltiesConfig = Field(default_factory=SqsPenaltiesConfig)


class ReferenceTraversalConfig(BaseModel):
    enabled: bool = True
    max_depth: int = 2
    max_follow_links_per_document: int = 3
    # Existing YAML field — parsed for backwards-compatibility and defence-in-depth.
    require_feasibility_pass: bool = True
    # Minimum RVS threshold to follow a reference (R2).
    min_rvs_to_follow: int = 55


class CorroborationConfig(BaseModel):
    enabled: bool = True
    min_keyword_overlap: float = 0.35
    corroboration_bonus_per_hit: int = 5
    max_bonus_per_link: int = 15


class LlmProviderConfig(BaseModel):
    """Provider-specific settings. API keys must be read from env vars at call time."""
    api_key_env_var: str = ""
    base_url: str = ""


class LlmConfig(BaseModel):
    provider: Literal["openai", "anthropic", "stub"] = "stub"
    openai: Optional[LlmProviderConfig] = None
    anthropic: Optional[LlmProviderConfig] = None
    # Tier → provider model ID.  Must use Field(default_factory=…) — not a bare {}
    # default — so OdaConfig() instantiates cleanly without a YAML file.
    models: Dict[str, str] = Field(default_factory=lambda: {
        "cheap": "stub",
        "medium": "stub",
        "best": "stub",
    })
    max_retries: int = 3


class OdaConfig(BaseModel):
    app: AppConfig = Field(default_factory=AppConfig)
    run: RunConfig = Field(default_factory=RunConfig)
    cadence: CadenceConfig = Field(default_factory=CadenceConfig)
    aws: AwsConfig = Field(default_factory=AwsConfig)
    email: EmailConfig = Field(default_factory=EmailConfig)
    quality_gates: QualityGatesConfig = Field(default_factory=QualityGatesConfig)
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    mcp: McpConfig = Field(default_factory=McpConfig)
    fetching: FetchingConfig = Field(default_factory=FetchingConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    source_quality_scoring: SqsConfig = Field(default_factory=SqsConfig)
    reference_traversal: ReferenceTraversalConfig = Field(default_factory=ReferenceTraversalConfig)
    corroboration: CorroborationConfig = Field(default_factory=CorroborationConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    deep_synthesis: DeepSynthesisConfig = Field(default_factory=DeepSynthesisConfig)
    topics: TopicsConfig = Field(default_factory=TopicsConfig)
    avoid_categories: list[str] = Field(default_factory=lambda: ["developer_productivity"])

    @property
    def focus_areas(self) -> list[str]:
        return self.topics.focus_areas

    @property
    def regional_callouts(self) -> dict[str, list[str]]:
        return self.topics.regional_callouts


def _flatten_config(raw: dict[str, Any]) -> dict[str, Any]:
    """Pull top-level topic avoid_categories into root for easy access."""
    result = dict(raw)
    topics = raw.get("topics", {})
    if "avoid_categories" in topics:
        result["avoid_categories"] = topics["avoid_categories"]
    if "caution_categories" in topics:
        result.setdefault("topics", {})
        result["topics"]["caution_categories"] = topics["caution_categories"]
    return result


def load_config(path: str | Path | None = None) -> OdaConfig:
    """Load ODA config from YAML file. Falls back to defaults if file not found."""
    if path is None:
        path = os.environ.get("ODA_CONFIG_PATH", "config/oda_config.yaml")

    config_path = Path(path)
    if not config_path.exists():
        return OdaConfig()

    with config_path.open() as f:
        raw = yaml.safe_load(f) or {}

    raw = _flatten_config(raw)
    return OdaConfig.model_validate(raw)

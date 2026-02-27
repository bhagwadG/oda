# CLAUDE.md — ODA Build Rules (Crisp)
You are Claude Code working inside the ODA repository. Follow these rules strictly.

---

## 0) Implementation Status

### Feature 01 — Repo Skeleton (DONE)
Full 8-stage pipeline skeleton runs end-to-end with stub data. No LLM calls, no HTTP fetching, no AWS, no PDF.

### Feature 02 — Candidate-Derived Slug + Stable Run ID (DONE)
Output folders and `run_id` now use a real slug derived from the shipped candidate. Collision-safe: reruns on the same day append `-2`, `-3`, etc.

### Feature 03 — Real Dedupe vs Ledger (DONE)
Stage 8 now performs real deduplication against prior `SHIP+novel` ledger entries. Exact slug match returns `duplicate`; fuzzy title match (difflib, thresholds 0.88/0.95) returns `near_duplicate`/`duplicate`. Non-novel results force `final_decision=KILL` in `meta.json`.

### Feature 04A — Evidence Digest: Safe Fetch + Source Cache + SQS Gate (DONE)
Stage 5 now performs real HTTP fetching with a SQLite canonical source store, TTL-based caching, deterministic SQS scoring, and evidence-pack gate enforcement.

Key additions:
- `src/oda/source_store.py` — `canonicalize_url()` + `SourceStore` (SQLite; upsert + TTL `is_fresh`)
- `src/oda/fetch.py` — `SafeFetcher` (jitter, exponential backoff on 429/403, robots.txt cap-counted, conditional GET, paywall detection); `extract_text_and_title()` + `extract_links()` via `html.parser`
- `src/oda/stages/s5_evidence.py` — replaced stub; seed URLs keyed by `run_type` + `geography`; Jaccard pre-fetch ranking; deterministic SQS scorer (authority+primariness+recency+specificity, corroboration=0 in 04A); `check_sqs_gate()`
- `src/oda/config.py` — extended `FetchingConfig` (backoff, cooldown, robots, paywall, conditional_get); added `CacheTtlsConfig`, `CacheConfig`, `SqsConfig`
- `tests/conftest.py` — autouse `_no_live_http` fixture patches `SafeFetcher.fetch → None` globally
- `tests/test_source_store.py` + `tests/test_fetch.py` + `tests/test_s5_evidence.py` — new test files

### Feature 04B — Reference Traversal + Corroboration + Better Ranking (DONE)
Stage 5 extended with depth-limited reference traversal, deterministic corroboration scoring, and improved composite ranking.

Key additions:
- `src/oda/stages/s5_evidence.py` — `compute_rvs()` (RVS scoring for depth-2 follow decisions); `extract_claim_signatures()` + `apply_corroboration_bonus()` (numeric claim corroboration across distinct domains); `_extract_and_persist_outlinks()` (R0: outlinks stored as JSON in SQLite); breadth-first two-pass traversal (depth-1 then depth-2); composite rank score (`jaccard + tier_prior`)
- `src/oda/source_store.py` — `outlinks_json` column + automatic `ALTER TABLE` migration on startup
- `src/oda/config.py` — added `ReferenceTraversalConfig` (enabled, max_depth, max_follow_links_per_document, require_feasibility_pass, min_rvs_to_follow) + `CorroborationConfig` (enabled, min_keyword_overlap, bonus_per_hit, max_bonus_per_link)
- `src/oda/schemas/candidate.py` — added `status: Literal["active","killed"] = "active"` and `kill_reason: str = ""`

### Feature 05 — Real LLM Calls + Model Routing (DONE)
Stages 1–4, 6–7 now call a real (provider-neutral) LLM client. Stub provider retained for offline/test use. Token usage tracked per-stage in `meta.json`.

Key additions:
- `src/oda/llm.py` — `LlmClient` (provider-neutral; supports `openai`, `anthropic`, `stub`); `LlmUsage`, `LlmResult` (Generic[T]), `LlmValidationError`; retry loop with validation-error feedback; `_stub_instance` for offline use
- `src/oda/stages/_utils.py` — `load_prompt(filename)`, `resolve_model(ctx, stage, tier_attr)`, `get_client(ctx, stage)` shared helpers
- `src/oda/config.py` — added `LlmProviderConfig`, `LlmConfig` (provider, openai, anthropic, models, max_retries); `OdaConfig.llm: LlmConfig`
- `config/oda_config.yaml` — added `llm:` block (provider: stub; model tier mapping)
- `src/oda/schemas/scoring.py` — `IcScoreResult.total_score: int = 0` default + `@model_validator` auto-computes from rubric
- `src/oda/stages/s1_collect.py`, `s2_filter.py`, `s3_synthesize.py`, `s4_feasibility.py`, `s6_narrate.py`, `s7_ic_score.py` — all rewritten with real LLM calls; `NarrativeArtifacts` migrated to Pydantic `BaseModel`
- `prompts/s1–s4, s6, s7.md` — real system instructions replacing TODO placeholders
- `src/oda/pipeline.py` — `RunContext.llm_client` + `llm_usage`; `_build_meta` populates `BudgetStats`; "Skeleton run" warning gated on `provider == "stub"`
- `tests/conftest.py` — autouse `_no_live_llm` fixture blocks `LlmClient._call_provider_api` globally
- `tests/helpers.py` — shared `cli_mock_query` / `cli_candidate` / etc. for CLI integration tests
- `tests/test_llm.py`, `test_s1_collect.py` – `test_s7_ic_score.py`, `test_pipeline.py` — new test files (62 new tests)

### Feature 06 — MCP-First Ingestion + Dynamic Discovery (DONE)
Stage 5 now runs MCP connectors (RSS, HackerNews, ProductHunt) before HTTP fetching to expand the seed URL set. Allowlist-enforced, read-only, no-credentials policy. Dynamic discovery writes `ledger/mcp_candidates.json` (suggest-only).

Key additions:
- `src/oda/mcp/__init__.py`, `types.py` — `McpItem`, `McpConnector` Protocol, `McpRegistry` dataclass
- `src/oda/mcp/allowlist.py` — `build_registry(path, mcp_config)`: loads YAML, enforces `read_only`, `requires_credentials`, `enabled`; returns `McpRegistry`
- `src/oda/mcp/registry.py` — `_make_connector(entry, url_opener=None)`: maps IDs to connector classes via lazy import
- `src/oda/mcp/discovery.py` — `run_discovery(config, max_requests)`: V1 static list of 5 curated MCP server candidates
- `src/oda/mcp/connectors/rss.py` — `RssConnector` (`connector_mode="evidence"`): fetches RSS/Atom from `allowed_domains`
- `src/oda/mcp/connectors/hackernews.py` — `HackerNewsConnector` (`connector_mode="seed"`): Algolia HN Search API
- `src/oda/mcp/connectors/producthunt.py` — `ProductHuntConnector` (`connector_mode="seed"`): PH RSS feed
- `src/oda/stages/s5_evidence.py` — MCP preamble (Steps 0–6): geo normalisation, registry load, per-connector cache check, seed URL expansion + safety filtering; MCP stats recorded on returned `EvidencePack`
- `src/oda/schemas/evidence.py` — added `mcp_calls_total`, `mcp_cache_hits`, `mcp_failures_by_connector` to `EvidencePack`
- `src/oda/config.py` — added `McpDiscoveryConfig`; extended `McpConfig` with `allowlist_path`, `cache_ttl_seconds`, `allow_connectors_requiring_credentials`, `discovery`
- `src/oda/pipeline.py` — extended `CacheFetchStats(...)` in `_build_meta()` with 3 MCP kwargs
- `src/oda/cli.py` — added `mcp` command group with `discover` subcommand
- `config/oda_config.yaml` — updated `mcp:` block with new fields; `discovery.enabled: false`
- `config/mcp_allowlist.yaml` — full rewrite: added `requires_credentials`, `connector_mode`, `api_domains`; hackernews/producthunt `allowed_domains: []`
- `tests/test_mcp_registry.py` + `tests/test_s5_mcp_integration.py` — 13 new tests

### Feature 07 — PDF Generation + SES Email Delivery (DONE)
On SHIP runs, `output.py` now generates a PDF of all markdown artifacts and sends it as an email attachment via AWS SES `SendRawEmail`. Soft failures (PDF crash, SES error) are logged in `meta.json` without aborting the run.

Key additions:
- `src/oda/pdf.py` — `build_run_pdf()`: reads `.md` files from `out_dir`, renders via fpdf2; `_strip_md()` strips markdown syntax; `_latin1_safe()` normalises Unicode to latin-1; `PdfBuildResult(pdf_path, pages, bytes_written)` returned
- `src/oda/emailer.py` — `send_run_email_with_pdf()`: builds multipart MIME, attaches PDF as base64 `application/pdf`, sends via `boto3.client("ses").send_raw_email()`; all exceptions caught internally; returns `EmailSendResult(sent, recipients, error)`
- `src/oda/config.py` — added `PdfAttachmentConfig` (enabled, include_sections, filename_template), `SesConfig` (enabled, mode, region), `AwsConfig` (ses); extended `EmailConfig.pdf_attachment`; added `OdaConfig.aws: AwsConfig`
- `src/oda/output.py` — SHIP-only PDF→email→meta flow: `build_run_pdf` called if `pdf_attachment.enabled`; `send_run_email_with_pdf` called if `email.enabled + ses.enabled + ses.mode=="api" + recipients`; `pdf_and_email` stats written to `meta.json`; soft failures append to `meta.errors`
- `config/oda_config.yaml` — added `killed` to `email.pdf_attachment.include_sections`
- `pyproject.toml` — added `fpdf2>=2.7` to dependencies; `[aws]` optional extra with `boto3>=1.26`
- `requirements.txt` — added `fpdf2>=2.7`; boto3 commented as optional
- `tests/test_pdf.py` — 12 tests: `build_run_pdf` file created / magic bytes / nonzero size / page count / filename expansion / missing section skipped / subset sections / no-fpdf2 ImportError; `_strip_md` unit tests
- `tests/test_emailer.py` — 10 tests: success path (sent=True, MIME structure, base64 PDF part, SES region, Source/Destinations); failure paths (ClientError, generic Exception, ImportError — all `sent=False`, never raise); uses `sys.modules` injection for optional boto3
- `tests/test_output_pdf_email.py` — 14 tests: SHIP run PDF+email flags; soft failure isolation; halted/HOLD/KILL skips; config gating (pdf disabled, email disabled, no recipients, SES disabled, SES mode != api)

**What exists (cumulative):**
- `pyproject.toml`, `requirements.txt`, `.env.example`, `.gitignore`
- `src/oda/` — `cli.py` (+ mcp group), `config.py`, `pipeline.py`, `output.py`, `ledger.py`, `slug.py`, `source_store.py`, `fetch.py`, `llm.py`, `pdf.py`, `emailer.py`
- `src/oda/mcp/` — `__init__.py`, `types.py`, `allowlist.py`, `registry.py`, `discovery.py`, `connectors/__init__.py`, `connectors/rss.py`, `connectors/hackernews.py`, `connectors/producthunt.py`
- `src/oda/schemas/` — `signal.py`, `candidate.py`, `evidence.py` (+ mcp counters), `scoring.py`, `meta.py`
- `src/oda/stages/` — `_utils.py`; `s1_collect` – `s7_ic_score` (all real LLM); `s5_evidence` (real, 04A+04B+06 MCP); `s8_dedupe` (real ledger-backed)
- `prompts/` — 8 real-instruction `.md` files
- `tests/` — **225 tests passing** (`test_cli`, `test_schemas`, `test_ledger`, `test_slug`, `test_dedupe`, `test_source_store`, `test_fetch`, `test_s5_evidence`, `test_llm`, `test_s1_collect` – `test_s7_ic_score`, `test_pipeline`, `test_mcp_registry`, `test_s5_mcp_integration`, `test_pdf`, `test_emailer`, `test_output_pdf_email`)
- `tests/conftest.py` — autouse HTTP block + LLM block
- `tests/helpers.py` — shared CLI mock helpers
- `infra/docker/Dockerfile`
- `config/oda_config.yaml`, `config/mcp_allowlist.yaml`

**What is NOT yet implemented:**
- AWS deployment (ECR/ECS/EventBridge/S3/SES)

### Environment
- Python: **3.9.6** (system `/usr/bin/python3`) — no newer Python available
- Install: `python3 -m pip install -e ".[dev]"`
- Test: `python3 -m pytest tests/ -v`
- Run: `python3 -m oda run --type digital`

---

## 0B) Post-Feature Update Protocol (Automatic)

After every feature is confirmed complete, Claude must automatically invoke the `feature-done` skill (`.claude/commands/feature-done.md`) — without waiting to be asked.

---

## 0A) Concrete Implementation Contracts

### Stage function signatures
```python
# All ctx arguments are RunContext (see pipeline.py)
s1: collect_signals(ctx) -> list[SignalCard]
s2: filter_signals(cards, ctx) -> list[SignalCard]
s3: synthesize_candidates(cards, ctx) -> list[Candidate]
s4: check_feasibility(candidates, ctx) -> tuple[list[Candidate], list[KilledCandidate]]
s5: build_evidence_digest(candidate, ctx) -> EvidencePack
s6: narrate_outputs(candidate, pack, ctx) -> NarrativeArtifacts
s7: ic_score(narrative, pack, candidate, ctx) -> IcScoreResult   # candidate is 3rd arg
s8: dedupe_and_commit(candidate, score_result, ctx) -> DedupeResult
```

### Key types
- `RunContext` — mutable dataclass in `pipeline.py`; fields: `run_type`, `run_date`, `config`, `output_dir`, `slug`
  - `slug` = base slug (no collision suffix); bootstrapped as `"pending"` in `cli.py`, overwritten after Stage 4
  - `output_dir` = final unique path (may include `-2` suffix); also overwritten after Stage 4
  - `run_id` property returns `output_dir.name` — always matches the folder basename exactly
  - `llm_client: Optional[LlmClient] = None` — set by `run_pipeline()` before Stage 1; stages use `get_client(ctx, stage)` from `_utils.py`
  - `llm_usage: list[LlmUsage]` — each stage appends its `result.usage`; aggregated by `_build_meta` into `BudgetStats`
- `NarrativeArtifacts` — **Pydantic BaseModel** in `s6_narrate.py` (converted from dataclass in Feature 05); all 7 fields default to `""`
- `DedupeResult` — dataclass in `s8_dedupe.py`; fields: `status`, `matched_ledger_id`, `similarity_score`
  - Dedupe compares against `SHIP+novel` ledger entries only (R2); corrupt lines skipped with warning
  - Slug exact match checked first; then `difflib.SequenceMatcher` fuzzy title match
  - Thresholds: `near_duplicate` ≥ 0.88, `duplicate` ≥ 0.95; `novel` → `similarity_score=0.0`
  - Non-novel → `final_decision=KILL` in `_build_meta` (pipeline.py); never HOLD
- `IcRubricScores.total` — computed property (sum of 8 dimensions); **no `max_score` attr on rubric** (only on `IcScoreResult`)

### Slug rules (`src/oda/slug.py`)
- `slugify(text)` — NFKD + ASCII-only + lowercase + non-alnum→`-` + trim + max 60 chars + fallback `"opportunity"`
- `unique_output_dir(base, run_date, run_type, slug)` — appends `-2`/`-3`/... until path is free
- Halted pipeline (no feasible candidates) uses slug `"halted"`
- `LedgerEntry.candidate_slug` = base slug; `LedgerEntry.run_id` = full folder name (may include suffix)

### Output folder
`outputs/YYYY-MM-DD_{type}_{slug}/` — slug derived from `Candidate.slug` (run through `slugify()`), falling back to `slugify(Candidate.title)`.

### Source store + fetching (Feature 04A)
- `SourceStore(path)` — auto-creates SQLite DB; `put(record)` upserts; `get(url)` returns dict or None; `is_fresh(url, ttl_seconds)` checks age
- `canonicalize_url(url)` — lowercase scheme+host, strip fragment, strip tracking params (`utm_*`, `ref`, `fbclid`, etc.), sort remaining params, remove default ports
- `SafeFetcher(config, store, url_opener=None, sleep_fn=None)` — injectable for tests; tracks `fetch_count`, `fetch_count_by_domain`
  - Cache hit (TTL fresh) → returns `FetchResult(from_cache=True)` without HTTP
  - Global cap reached → returns `None`
  - robots.txt fetch counts against the global cap; cached per domain
  - 429/403 → exponential backoff + domain cooldown; other errors → `None`
- `_ttl_for(url, config)` — looks up domain in `_DOMAIN_TTL_KEY`; falls back to `config.cache.ttls.default`
- `_domain_meta(url)` — returns `(tier, source_type)` from `_DOMAIN_META`; falls back to `(4, "blog")`
- `compute_sqs(url, title, text, published_date)` — deterministic; corroboration applied as post-pass bonus in 04B
- `check_sqs_gate(links, gate)` — enforces all 5 gate thresholds from `EvidencePackGateConfig`; evaluated after corroboration bonus
- `conftest.py` `_no_live_http` fixture: autouse, patches `SafeFetcher.fetch → None` for all tests; individual tests override with `patch.object`

### Reference traversal + corroboration (Feature 04B)
- `compute_rvs(url, anchor)` — deterministic RVS [0,100]; primary-source type bonus (+30/+12/+5), numbers in anchor (+15), report-like URL path (+10), opinion/repost (-15), social/share (-25); used to select which depth-2 refs to follow
- `extract_claim_signatures(text)` — regex extracts numeric tokens; builds `(number_str, keyword_frozenset)` from ±6-token window; min 2 keywords per signature
- `apply_corroboration_bonus(links)` — groups signatures by number string; awards `+corroboration_bonus_per_hit` per cross-domain Jaccard(keyword_set) match ≥ threshold; capped at `max_bonus_per_link` per link; adjusts `EvidenceLink.sqs` in-place
- `_extract_and_persist_outlinks(raw_html, base_url, store, canonical_url)` — extracts + filters outlinks on cache miss, stores as `outlinks_json` in SQLite (cap 200, http(s) only, filtered before cap)
- **Traversal ordering**: breadth-first — all depth-1 links fetched first, then a second pass for depth-2 refs using balanced round-robin across parent docs
- **`require_feasibility_pass`**: parsed from config; checks `candidate.status == "active"` and `candidate.kill_reason == ""`; guard is effectively a no-op in normal pipeline
- `Candidate.status: Literal["active","killed"] = "active"` and `Candidate.kill_reason: str = ""` — added in 04B with safe defaults; no existing code breaks

### LLM client + model routing (Feature 05)
- `LlmClient(config: LlmConfig)` — in `src/oda/llm.py`; `query(*, stage, model_name, system, user, response_model) -> LlmResult[T]`
  - `provider="stub"`: returns `_stub_instance(response_model)` + `LlmUsage(total_tokens=0)`; no network call
  - `provider="openai"/"anthropic"`: calls `_call_provider_api()` (the seam mocked in tests); retries up to `config.max_retries` on `ValidationError`; feeds error back to model on retry
  - Raises `LlmValidationError` after all retries exhausted
- `LlmUsage(BaseModel)` — fields: `stage`, `provider`, `model`, `input_tokens`, `output_tokens`, `total_tokens`
- `LlmResult(Generic[T])` — plain `@dataclass`; fields: `value: T`, `usage: LlmUsage`
- `LlmValidationError` — raised when max retries exhausted
- `_stub_instance(response_model)` — builds minimal valid instance via `model_construct()` with zero-value defaults; handles `list→[]`, `dict→{}`, `Literal→first_value`, nested `BaseModel` recursively
- `_schema_hint(response_model)` — appended to system prompt for real providers; injects `model_json_schema()` as raw JSON instruction
- Shared stage helpers (`src/oda/stages/_utils.py`):
  - `load_prompt(filename)` — reads from `prompts/` dir at repo root; warns + returns `""` if missing
  - `resolve_model(ctx, stage, tier_attr)` — looks up `ctx.config.models.<tier_attr>` then `ctx.config.llm.models[tier]`; raises `ValueError` with actionable message on missing key
  - `get_client(ctx, stage)` — returns `ctx.llm_client`; raises `RuntimeError` if `None`
- `LlmConfig` — fields: `provider: Literal["openai","anthropic","stub"] = "stub"`, `openai/anthropic: Optional[LlmProviderConfig]`, `models: dict[str,str] = Field(default_factory=dict)`, `max_retries: int = 3`
- `LlmProviderConfig` — fields: `api_key_env_var: str = ""`, `base_url: str = ""`; API key read from env at call time
- `OdaConfig.llm: LlmConfig = Field(default_factory=LlmConfig)`
- Stage→tier-key mapping: s1→`scout`, s2→`filter`, s3→`synthesis`, s4→`synthesis`, s6→`narration`, s7→`scoring`
- Stage name strings (stored in `LlmUsage.stage`): `s1_collect`, `s2_filter`, `s3_synthesize`, `s4_feasibility`, `s6_narrate`, `s7_ic_score`
- `IcScoreResult.total_score: int = 0` + `@model_validator(mode="after")` auto-computes from `rubric.total`; default `0` ensures instructor omits it from required fields
- `conftest.py` `_no_live_llm` fixture: autouse, patches `LlmClient._call_provider_api → RuntimeError`; stub provider unaffected (never calls `_call_provider_api`)

### MCP connectors + allowlist (Feature 06)
- `McpItem(BaseModel)` — fields: `url`, `title=""`, `summary=""`, `published_date=""`, `source=""`; internal transfer object, not surfaced in `meta.json`
- `McpConnector(Protocol)` — interface: `connector_id`, `connector_mode` (`"seed"|"evidence"`), `allowed_domains: list[str]`; `fetch_items(*, query, run_type, geography, max_items) -> list[McpItem]`
- `McpRegistry` — dataclass: `connectors: list[McpConnector]`, `max_items_per_connector: int = 30`, `max_requests_per_connector: int = 60`
- `build_registry(path: str, mcp_config: Any) -> McpRegistry` — loads `config/mcp_allowlist.yaml`; enforces `enabled`, `read_only` (raises `ValueError` if `not read_only and not allow_writes`), `requires_credentials` (raises if `True and not allow_connectors_requiring_credentials`); filters by `mcp_config.connectors` if non-empty (raises `ValueError` for unknown IDs)
- `_make_connector(entry: dict, url_opener=None) -> Any` — maps `entry["id"]` to `RssConnector | HackerNewsConnector | ProductHuntConnector`; raises `ValueError` for unknown IDs
- `run_discovery(config, max_requests=10) -> list[dict]` — V1 static; returns sorted-by-score candidates capped at `config.mcp.discovery.max_candidates`; no network calls
- **MCP preamble in Stage 5** (Steps 0–6 in `build_evidence_digest`):
  - Step 0: counters init + `geo` normalised unconditionally (so Step 4 works even when `mcp.enabled=false`)
  - Step 1: `query = " ".join(...)[:256]` from candidate fields
  - Step 2: `build_registry(ctx.config.mcp.allowlist_path, mcp_config=ctx.config.mcp)`
  - Step 3: per-connector: check `store.is_fresh(mcp_key, cache_ttl_seconds)` → cache hit increments `mcp_cache_hits`; miss calls `fetch_items()` and stores JSON in `SourceStore`; domain filter applied by `connector_mode`
  - Step 4: `seeds = _stable_dedupe(sorted(mcp_seed_urls) + geo_seeds)` if `prefer_mcp_over_http`, else reversed order
  - Step 6: `pack.mcp_calls_total`, `mcp_cache_hits`, `mcp_failures_by_connector` written before return
- **MCP cache key**: `mcp://{connector_id}/{sha256(query|run_type|geography)[:16]}` — stored in `SourceStore.text_content` as JSON list of `McpItem` dicts
- **Seed connector safety rule**: `connector_mode="evidence"` → filter by `allowed_domains`; `connector_mode="seed"` with `allowed_domains=[]` → only URLs whose hostname is in `_DOMAIN_META`
- **CLI**: `oda mcp discover [--config PATH] [--max-requests N]` — writes `ledger/mcp_candidates.json`; never modifies allowlist
- `McpConfig` new fields: `allowlist_path: str = "config/mcp_allowlist.yaml"`, `cache_ttl_seconds: int = 21600`, `allow_connectors_requiring_credentials: bool = False`, `discovery: McpDiscoveryConfig`
- `EvidencePack` new fields: `mcp_calls_total: int = 0`, `mcp_cache_hits: int = 0`, `mcp_failures_by_connector: dict[str, int]`
- Each connector class accepts `url_opener=None` (defaults to `urllib.request.urlopen`) for test injection

### Python 3.9 constraints
- **No backslashes inside f-string expressions** — extract to a variable first
- `from __future__ import annotations` required for `X | Y` union syntax in type hints
- Build backend must be `setuptools.build_meta` (NOT `setuptools.backends.legacy:build`)

---

## 1) Goal
Implement the Opportunity Discovery Agent (ODA) as defined in PRD.md. Prioritize correctness, testability, cost control, and safe web fetching.

---

## 2) Repo Conventions
- Python project, CLI-first.
- Source of truth for requirements: PRD.md
- Prompts live in `prompts/`
- JSON schemas / pydantic models live in `src/oda/schemas/`
- Output artifacts always written under `outputs/YYYY-MM-DD_<type>_<slug>/`
- Ledger stored as `ledger/ledger.jsonl` (append-only)

---

## 3) Hard Guardrails
- India-first; US secondary.
- Avoid developer productivity ideas.
- Avoid red-tape-heavy opportunities unless exceptionally asymmetric (must be explicitly justified).
- Never bypass paywalls.
- Do not aggressively crawl; comply with PRD safe fetching rules.

---

## 4) Agent Pipeline Contract (Read-Once Rule)
Only the **Evidence Digest / Source Digest** step may fetch and summarize web pages.
All other agents must consume structured digests from cache.

Pipeline (V1):
1) collect_signals → 2) filter_signals → 3) synthesize_candidates → 4) feasibility_check  
→ 5) evidence_digest (fetch/cache/SQS) → 6) narrate_outputs → 7) ic_score → 8) dedupe_and_commit

Each stage:
- accepts JSON input
- returns JSON output validated by schema
- writes minimal logs (no secrets)

---

## 5) Memory & Caching (Required)
Implement a canonical source store (SQLite recommended) or structured files that include:
- canonical_url normalization (strip UTM; normalize variants)
- content_hash (if fetched)
- summaries + key extractions
- last_seen and TTL logic

Must log per run:
- cache_hits, cache_misses
- summarizations_per_run
- fetch_count_per_domain

---

## 5A) Research & Reference Traversal Limits (Required)
Evidence Digest may follow references with strict limits:
- max_depth=2
- max_follow_links_per_doc=3
- global_fetch_cap still applies

Compute a simple Reference Value Score (RVS) and follow only top-K:
- + primary source (paper, gov doc, dataset, repo)
- + contains numbers (pricing, spend, procurement, benchmarks)
- - repost/opinion-only

Log:
- refs_followed_total, refs_skipped_total, max_depth_reached

Never run deep link traversal unless the candidate passes feasibility gates.

---

## 6) Safe Fetching Rules (Required)
- Per-domain concurrency = 1
- Global fetch cap per run configurable (default 30–60)
- Random jitter 3–12s between requests
- Exponential backoff on 429/403 + domain cooldown
- Prefer RSS / index pages; do not crawl deep
- Use conditional GET (ETag/Last-Modified) where possible
- Never bypass paywalls or attempt to evade access controls

---

## 6A) MCP-First Ingestion Policy (Required)
ODA must prefer **read-only MCP servers** for source ingestion when they are available and reliable.

Rules:
- MCP is used for **retrieval only** (feeds, items, metadata). No actions, no writes.
- MCP calls must happen inside the **Evidence Digest / Source Digest** step (read-once rule).
- All MCP results must be normalized into the same `source_digest` / `signal_card` schemas and stored in the canonical source store.
- If MCP retrieval fails or is unavailable for a source, fall back to HTTP fetching using Safe Fetching rules.

Selection policy:
- Prefer MCP servers that are:
  1) API-backed or RSS-backed (lower ban risk)
  2) widely used / reputable
  3) minimal permissions / no secrets required
- Avoid MCP servers that require broad credentials unless absolutely necessary.

Config:
- MCP connectors are enabled/disabled via config (e.g., `mcp.enabled=true`, `mcp.connectors=[rss, hn, producthunt]`).
- Evidence Digest chooses MCP vs HTTP per-source using:
  - `supports_mcp(source_type|domain)` → use MCP
  - else → HTTP fetch

Logging:
- `meta.json` must include:
  - mcp_calls_total, mcp_cache_hits, mcp_failures_by_connector
  - http_fetches_total

---

## 6B) Dynamic MCP Discovery (Allowlist Required)
Implement dynamic MCP discovery as "suggest-only":
- Discovery writes `mcp_candidates.json` (ranked) with metadata: repo/publisher, tools exposed, read/write flags, permissions needed.
- Runtime uses only `config/mcp_allowlist.yaml` (explicitly approved connectors).
- Default: read-only connectors; reject any connector with write tools unless `mcp.allow_writes=true` (should remain false in V1).
- Pin connector versions (commit hash/tag) when possible.

---

## 7) Model Routing Policy (Cost Control)
Use config-driven model routing by stage:
- scout/collection/filter: cheaper model
- evidence digest: medium model (only summarize when cache miss)
- narration + IC scoring: best model (only for top candidate)

Enforce caps:
- max candidates per run = 3
- evidence links shipped = 8–12
- kill log entries = 1–3 lines each

---

## 7A) Signal Class Routing
Route work by signal class to control cost:
- Tier scans + market/financial sanity: cheaper models (summaries + tagging)
- Evidence Digest: medium (summarize only on cache miss)
- Final synthesis + IC scoring: best model (only for top candidate)

---

## 8) Output Artifacts (Must Match PRD)
On SHIP, write:
- exec_brief.md, evidence.md, economics.md, competitors.md, mvp_prd.md, validation_plan.md, killed.md, meta.json

`meta.json` must include:
- selected models per stage
- decisions + scores
- cache stats
- fetch stats
- SQS gate results
- Each SHIP run must generate a single PDF from the markdown artifacts (or from a combined rendered template).
- The email must attach the PDF.
- In AWS SES API mode, use `SendRawEmail` for attachments.
- Log PDF generation and email send success/failure in meta.json.

---

## 9) AWS Target (V1 Default)
Implement deployment to:
- ECR (image)
- ECS Fargate (task)
- EventBridge Scheduler (cron)
- S3 outputs
- SES email sending

Keep AWS specifics in `infra/` and document in `infra/README.md`.
All secrets via environment variables / Secrets Manager (never commit secrets).

---

## 9A) AWS Secrets + External LLM Access
- Store LLM API keys and SES credentials in AWS Secrets Manager (or ECS task env via secured parameters).
- The container calls external LLM APIs over HTTPS (no model hosting required for V1).
- Do not embed keys in images or logs.

---

## 10) Testing Requirements
At minimum:
- schema validation tests for each stage output ✅ (Feature 01)
- template presence test (all required headings exist) ✅ (Feature 01)
- slug + collision tests ✅ (Feature 02 — `test_slug.py`, 11 tests)
- meta.json run_id matches folder ✅ (Feature 02)
- ledger slug integrity ✅ (Feature 02)
- dedupe unit tests ✅ (Feature 03 — `test_dedupe.py`: empty ledger, slug match, fuzzy match, HOLD/KILL ignored, corrupt lines, no match)
- dedupe wiring integration test ✅ (Feature 03 — CLI → pipeline → meta.json → ledger)
- SQS gate test (fails if thresholds not met) ✅ (Feature 04A — `test_s5_evidence.py`: `TestCheckSqsGate`)
- safe-fetch caps test (simulated) ✅ (Feature 04A — `test_fetch.py`)
- canonicalize URL + TTL cache tests ✅ (Feature 04A — `test_source_store.py`)
- Stage 5 offline + mocked-fetcher integration tests ✅ (Feature 04A — `test_s5_evidence.py`)
- RVS unit tests ✅ (Feature 04B — `test_s5_evidence.py`: `test_rvs_scores_primary_source_higher`)
- corroboration bonus tests ✅ (Feature 04B — cross-domain bonus awarded; same-domain no bonus)
- traversal depth + per-doc cap tests ✅ (Feature 04B — `test_reference_traversal_respects_depth_and_per_doc_cap`)
- outlinks persistence on cache hit ✅ (Feature 04B — R0 add-on assertion in traversal test)
- LlmClient stub provider tests ✅ (Feature 05 — `test_llm.py`: stub never calls `_call_provider_api`)
- LlmClient retry + validation-error feedback tests ✅ (Feature 05 — `test_llm.py`: real provider retry loop)
- per-stage LLM call tests ✅ (Feature 05 — `test_s1_collect.py` – `test_s7_ic_score.py`: usage appended, schema valid)
- pipeline budget stats populated ✅ (Feature 05 — `test_pipeline.py`: `test_budget_stats_populated`)
- no skeleton warning with real provider ✅ (Feature 05 — `test_pipeline.py`: `test_no_skeleton_warning_with_real_provider`)
- skeleton warning present with stub ✅ (Feature 05 — `test_pipeline.py`: `test_skeleton_warning_present_with_stub`)
- valid allowlist loads → correct connector count + limits ✅ (Feature 06 — `test_mcp_registry.py`: `test_valid_allowlist_loads`)
- disabled connector excluded from registry ✅ (Feature 06 — `test_mcp_registry.py`: `test_disabled_connector_excluded`)
- non-read-only connector raises ValueError ✅ (Feature 06 — `test_mcp_registry.py`: `test_non_read_only_connector_rejected`)
- missing `api_domains` key treated as [] ✅ (Feature 06 — `test_mcp_registry.py`: `test_missing_api_domains_treated_as_empty`)
- credentialed connector raises ValueError ✅ (Feature 06 — `test_mcp_registry.py`: `test_credentialed_connector_rejected`)
- `mcp.connectors` filter + unknown ID raises ✅ (Feature 06 — `test_mcp_registry.py`: `test_config_connector_filter`)
- evidence-mode connector adds filtered URLs to seed set ✅ (Feature 06 — `test_s5_mcp_integration.py`)
- seed-mode connector applies safety rule (empty allowed_domains → _DOMAIN_META only) ✅ (Feature 06 — `test_s5_mcp_integration.py`)
- evidence-mode domain enforcement (off-domain URLs discarded) ✅ (Feature 06 — `test_s5_mcp_integration.py`)
- MCP cache hit path (fetch_items not called; mcp_cache_hits==1) ✅ (Feature 06 — `test_s5_mcp_integration.py`)
- connector failure isolation (RuntimeError → mcp_failures incremented; Stage 5 completes) ✅ (Feature 06 — `test_s5_mcp_integration.py`)
- mcp.enabled=false fallback (mcp_calls_total==0; Stage 5 still produces links) ✅ (Feature 06 — `test_s5_mcp_integration.py`)
- discovery command writes JSON; does not modify allowlist ✅ (Feature 06 — `test_s5_mcp_integration.py`: `test_discovery_command`)
- `build_run_pdf` file created / magic bytes / nonzero size / page count ✅ (Feature 07 — `test_pdf.py`)
- filename template expansion ✅ (Feature 07 — `test_pdf.py`: `test_pdf_filename_template_expansion`)
- missing section file skipped gracefully ✅ (Feature 07 — `test_pdf.py`: `test_missing_section_file_skipped_gracefully`)
- no-fpdf2 raises ImportError ✅ (Feature 07 — `test_pdf.py`: `test_no_fpdf2_raises_import_error`)
- `_strip_md` unit tests ✅ (Feature 07 — `test_pdf.py`: `TestStripMd`)
- SES success path (sent=True, MIME structure, base64 PDF part, region, Source/Destinations) ✅ (Feature 07 — `test_emailer.py`)
- SES failure paths (ClientError, generic Exception, ImportError → all `sent=False`, never raise) ✅ (Feature 07 — `test_emailer.py`)
- SHIP run PDF+email flags set; meta.json written ✅ (Feature 07 — `test_output_pdf_email.py`)
- soft failure isolation (PDF crash / email fail → meta.errors; meta.json still written) ✅ (Feature 07 — `test_output_pdf_email.py`)
- halted/HOLD/KILL skips PDF+email ✅ (Feature 07 — `test_output_pdf_email.py`)
- config gating (pdf disabled, email disabled, no recipients, SES disabled, SES mode != api) ✅ (Feature 07 — `test_output_pdf_email.py`)

Command expectations:
- `python3 -m oda run --type digital`
- `python3 -m oda run --type physical`
- `python3 -m oda run --scheduled`
- `python3 -m pytest tests/ -v`

---

## 11) Local Dev + Container Parity (Required)
Must support:
- Native local runs:
  - `python -m oda run --type digital`
  - `python -m oda run --type physical`
  - `python -m oda run --scheduled`
- Docker runs (same command):
  - `docker build -f infra/docker/Dockerfile -t oda:local .`
  - `docker run --rm --env-file .env -v "$(pwd)/outputs:/app/outputs" -v "$(pwd)/ledger:/app/ledger" oda:local python -m oda run --type digital`

---

## 12) Style
- Keep functions small and composable.
- Prefer explicit types and pydantic models.
- Fail fast with actionable error messages.
- No “magic”; clarity over cleverness.
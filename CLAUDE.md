# CLAUDE.md — ODA Build Rules (Crisp)
You are Claude Code working inside the ODA repository. Follow these rules strictly.

---

## 0) Implementation Status

### Feature 01 — Repo Skeleton (DONE)
Full 8-stage pipeline skeleton runs end-to-end with stub data. No LLM calls, no HTTP fetching, no AWS, no PDF.

**What exists:**
- `pyproject.toml`, `requirements.txt`, `.env.example`, `.gitignore`
- `src/oda/` — full package: `cli.py`, `config.py`, `pipeline.py`, `output.py`, `ledger.py`
- `src/oda/schemas/` — `signal.py`, `candidate.py`, `evidence.py`, `scoring.py`, `meta.py`
- `src/oda/stages/` — `s1_collect` through `s8_dedupe` (all stub implementations)
- `prompts/` — 8 placeholder `.md` files (one per stage)
- `tests/` — 16 tests passing (`test_cli`, `test_schemas`, `test_ledger`)
- `infra/docker/Dockerfile` — multi-stage build
- `ledger/.gitkeep`, `outputs/.gitkeep`
- `config/oda_config.yaml`, `config/mcp_allowlist.yaml` (pre-existing)

**What is NOT yet implemented:**
- Real LLM calls (all stages return hardcoded stub data)
- Web fetching / canonical source store (SQLite)
- MCP connectors
- PDF generation
- AWS deployment (ECR/ECS/EventBridge/S3/SES)
- Dedupe against ledger (always returns `novel`)
- SQS gate enforcement (always passes)

### Environment
- Python: **3.9.6** (system `/usr/bin/python3`) — no newer Python available
- Install: `python3 -m pip install -e ".[dev]"`
- Test: `python3 -m pytest tests/ -v`
- Run: `python3 -m oda run --type digital`

---

## 0A) Concrete Implementation Contracts (Feature 01)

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
- `RunContext` — dataclass in `pipeline.py`; fields: `run_type`, `run_date`, `config`, `output_dir`, `slug`
- `NarrativeArtifacts` — dataclass in `s6_narrate.py`; fields match the 7 output .md files
- `DedupeResult` — dataclass in `s8_dedupe.py`; `status: Literal["novel","duplicate","near_duplicate"]`
- `IcRubricScores.total` — computed property (sum of 8 dimensions); **no `max_score` attr on rubric** (only on `IcScoreResult`)

### Output folder
`outputs/YYYY-MM-DD_{type}_stub/` — slug is hardcoded `"stub"` until Feature 02 derives it from opportunity title.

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
- dedupe logic test ✅ (Feature 01 — stub; real test needed when dedupe is implemented)
- template presence test (all required headings exist) ✅ (Feature 01)
- SQS gate test (fails if thresholds not met) — TODO
- safe-fetch caps test (simulated) — TODO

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
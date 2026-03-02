# CLAUDE.md — ODA Build Rules

## Status: Features 01–09 + Jina + Evidence Quality Upgrade + Spec 10 Evidence Pipeline DONE (335 tests passing)
01 Repo skeleton · 02 Slug/run-ID · 03 Dedupe vs ledger · 04A Evidence fetch/cache/SQS · 04B Ref traversal/corroboration · 05 Real LLM calls · 06 MCP connectors · 07 PDF+SES email · 09 Deep synthesis (s5b) · Jina AI Reader fallback · Evidence Quality (trafilatura + body_text + content dedup) · Spec 10 Evidence Pipeline (topic-relevance SQS · domain diversity · min SQS threshold · RSS ranked pool · per-domain fetch budget · seed topic filtering)

**Next:** Feature 08 — AWS deployment (ECR/ECS/EventBridge/S3)

## Environment
- Python **3.9.6** (`/usr/bin/python3`)
- Install: `python3 -m pip install -e ".[dev]"`
- Test: `python3 -m pytest tests/ -v`
- Run: `python3 -m oda run --type digital`
- Docker: `docker build -f infra/docker/Dockerfile -t oda:local .`

## Post-Feature Protocol
After every feature is confirmed complete, automatically invoke the `feature-done` skill — without waiting to be asked.

---

## Stage Signatures
```python
s1:  collect_signals(ctx) -> list[SignalCard]
s2:  filter_signals(cards, ctx) -> list[SignalCard]
s3:  synthesize_candidates(cards, ctx) -> list[Candidate]
s4:  check_feasibility(candidates, ctx) -> tuple[list[Candidate], list[KilledCandidate]]
s5:  build_evidence_digest(candidate, ctx) -> EvidencePack
s5b: deep_synthesize(candidate, pack, ctx) -> Optional[DeepSynthesisResult]
s6:  narrate_outputs(candidate, pack, deep_synthesis, ctx) -> NarrativeArtifacts
s7:  ic_score(narrative, pack, candidate, ctx) -> IcScoreResult
s8:  dedupe_and_commit(candidate, score_result, ctx) -> DedupeResult
```

## Key Types & Contracts
- `RunContext` — `run_type`, `run_date`, `config`, `output_dir`, `slug`, `llm_client`, `llm_usage`
  - `slug` bootstrapped as `"pending"`, overwritten after Stage 4; halted runs use `"halted"`
  - `run_id` = `output_dir.name` (folder basename)
- `NarrativeArtifacts` — Pydantic BaseModel (not dataclass); 7 fields default `""`
- `DedupeResult` — `status`, `matched_ledger_id`, `similarity_score`; compares vs `SHIP+novel` only; thresholds: near_duplicate ≥0.88, duplicate ≥0.95; non-novel → KILL
- `IcRubricScores.total` — computed property; no `max_score` attr on rubric (only on `IcScoreResult`)
- Output folder: `outputs/YYYY-MM-DD_{type}_{slug}/`

## LLM / Model Routing
- Stage→tier: s1→`scout`, s2→`filter`, s3/s4→`synthesis`, s5b→`deep_synthesis`, s6→`narration`, s7→`scoring`
- `provider="stub"` default (CI/offline); real providers: `openai`, `anthropic`
- Test seam: `LlmClient._call_provider_api` — patched to RuntimeError by `_no_live_llm` autouse fixture
- `IcScoreResult.total_score` — default 0, `@model_validator` auto-computes from `rubric.total`

## Deep Synthesis (s5b)
- Returns `None` when disabled or SQS gate failed; raises on execution errors (pipeline catches)
- Skip-reason precedence: `no_evidence_pack` > `disabled` > `execution_error` > `sqs_gate_failed`
- Best-tier enforcement: `models.deep_synthesis` must resolve to same model as `best` tier
- s6 payload includes `"deep_synthesis"` key only when non-None

## MCP Connectors
- Allowlist-enforced (`config/mcp_allowlist.yaml`); read-only, no credentials by default
- Cache key: `mcp://{connector_id}/{sha256(query|run_type|geography)[:16]}`
- Seed connector safety: `connector_mode="seed"` with empty `allowed_domains` → only `_DOMAIN_META` URLs
- `_no_live_http` autouse patches `SafeFetcher.fetch → None`; MCP tests must pass `url_opener` mock directly

## Source Store + Fetching
- `canonicalize_url()` — strip UTM/tracking params, normalize scheme+host, sort params
- `SafeFetcher` — jitter 3–12s, backoff on 429/403, global fetch cap, robots.txt cached per domain
  - Article extraction: `_extract_article_text()` uses `trafilatura` (graceful fallback to `_TextExtractor` if unavailable or output < 200 chars)
  - Jina fallback (`_fetch_via_jina`): triggered on robots-block, domain-block, or 403-exhaustion; NOT on 429 cooldown
  - Jina caches result under original canonical URL (not the `r.jina.ai/…` URL)
  - `FetchingConfig.jina_reader_enabled: bool = True` controls the fallback
- `check_sqs_gate()` — all 5 thresholds must pass after corroboration bonus applied
- Step 4.5 (s5_evidence): fetch-first via SafeFetcher (Jina fallback included); RSS summary only used when both fail

## Evidence Quality
- `EvidenceLink.body_text` — up to 1500 chars of clean article body; populated in `_build_evidence_link()` and Step 4.5
- `serialize_evidence_links(pack, include_body=False)` — expanded with `published_date`, `why_it_matters`; `include_body=True` adds `body_text`
- s5b and s6 both call `serialize_evidence_links(pack, include_body=True)` for richer LLM context
- Content-hash dedup: `sha256(text[:500])[:12]` at 3 sites (Step 4.5, Phase 2, Phase 3) prevents duplicate articles from wasting evidence slots
- `_penalties()` skips first 200 chars (`text[200:3000]`) to avoid nav/footer boilerplate triggering false SQS penalties

## Python 3.9 Constraints
- No backslashes inside f-string expressions — extract to variable first
- `from __future__ import annotations` for `X | Y` union syntax
- Build backend: `setuptools.build_meta` (NOT `setuptools.backends.legacy:build`)

---

## Guardrails
- India-first; US secondary. No developer productivity ideas.
- Never bypass paywalls. No aggressive crawling.
- Only Evidence Digest (s5) may fetch web pages (read-once rule).
- Max candidates per run = 3; evidence links shipped = 8–12.
- All secrets via env vars / Secrets Manager — never committed.

## Output Artifacts (SHIP)
`exec_brief.md`, `evidence.md`, `economics.md`, `competitors.md`, `mvp_prd.md`, `validation_plan.md`, `killed.md`, `meta.json` + PDF attachment via SES.

## Style
- Small, composable functions. Explicit types and Pydantic models.
- Fail fast with actionable errors. No magic; clarity over cleverness.
- Avoid over-engineering — minimum complexity for the current task.

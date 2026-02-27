# ODA — Opportunity Discovery Agent

> **An autonomous, evidence-backed venture opportunity discovery system for India and the US.**

ODA runs on a schedule, scans hundreds of sources across technology, policy, market, and operator signals, synthesises the most asymmetric opportunities it finds, scores them against a rigorous investment rubric, and delivers a structured brief — with evidence, economics, a competitor map, an MVP spec, and a 7-day validation plan — straight to your inbox as a PDF.

No generic brainstorming. No hallucinated market sizes. Every claim is traceable to a real source.

---

## Why ODA exists

High-signal venture opportunities are buried in noise. They appear at the intersection of a new technical primitive (a model release, an API price drop, a new infra standard), a structural market inefficiency, and a moment when incumbents are slow to respond. Spotting these windows consistently requires monitoring dozens of sources across multiple geographies — a task that is both too slow to do manually and too nuanced to do with a simple keyword feed.

ODA automates the discovery layer. It handles collection, filtering, synthesis, evidence gathering, quality gating, deduplication, and delivery — so the human at the end receives only high-confidence, novel, actionable opportunities.

---

## Markets

| Geography | Priority | Focus |
|-----------|----------|-------|
| **India** | Primary | Digitization gaps, policy tailwinds, infra investment, cross-border arbitrage, India Stack leverage |
| **US** | Secondary | AI-native workflows, frontier capability shifts, B2B SaaS gaps |

Hard guardrails: no developer productivity opportunities; no ideas requiring heavy government approval as a first-revenue prerequisite.

---

## What ODA produces

Each run ships a single opportunity brief inside `outputs/YYYY-MM-DD_{type}_{slug}/`:

| File | Contents |
|------|----------|
| `exec_brief.md` | One-page summary: what changed, why now, why this team, tailwinds/headwinds |
| `evidence.md` | 8–12 source links, each with tier, source type, SQS score, gist, and relevance |
| `economics.md` | Revenue model, unit economics, margin structure, willingness-to-pay signals |
| `competitors.md` | Incumbent map, wedge analysis, why the window is open now |
| `mvp_prd.md` | Minimal product spec — what to build in ≤14 days to test the thesis |
| `validation_plan.md` | 7-day validation checklist: who to call, what to build, what to measure |
| `killed.md` | Short kill log — candidates evaluated and rejected, with reasoning |
| `meta.json` | Full run audit trail: models used, cache stats, SQS gates, IC score, dedup result |

On SHIP runs, all sections are compiled into a single **PDF** and emailed to configured recipients via AWS SES.

---

## Pipeline

ODA runs 8 sequential stages, each with a strict typed interface:

```
Stage 1  collect_signals      Scan tiered sources → structured SignalCards
Stage 2  filter_signals       Drop low-quality, off-topic, and guardrail-violating signals
Stage 3  synthesize_candidates  LLM synthesis → 2–3 candidate opportunities
Stage 4  feasibility_check    Validate MVP scope, budget fit, and red-tape risk
Stage 5  build_evidence_digest  Fetch + cache sources; score with SQS; enforce evidence gate
Stage 6  narrate_outputs      Write exec brief, economics, MVP PRD, validation plan
Stage 7  ic_score             Score on 8-dimension rubric (0–40); SHIP / HOLD / KILL verdict
Stage 8  dedupe_and_commit    Exact + fuzzy dedup against ledger; commit novel opportunities
```

Only Stage 5 makes network calls. All other stages consume structured, cached digests.

---

## Quality gates

ODA enforces three layers of quality before shipping an opportunity:

**Source Quality Score (SQS)** — every evidence link is scored 0–100 across authority, primariness, recency, specificity, and corroboration. The evidence pack must contain:
- 8–12 links total
- ≥ 6 links with SQS ≥ 70
- ≥ 2 links with SQS ≥ 85 (primary sources)
- ≤ 2 links below SQS 60
- ≥ 2 distinct tiers and ≥ 2 distinct source types

**IC Scoring Rubric** — 8 dimensions, each 0–5, total 40. SHIP threshold: 30.
1. Why-now strength
2. Buyer + budget clarity
3. Speed to validation (≤ 7 days)
4. Speed to MVP (≤ 14 days digital / feasible physical pilot)
5. Moat path
6. Unit economics potential
7. Competition intensity / clear wedge
8. Execution fit

**Deduplication** — every shipped opportunity is compared against the full ledger using exact slug match and fuzzy title similarity (difflib, thresholds 0.88 / 0.95). Near-duplicates and duplicates are killed.

---

## Source ingestion

### Tiered source map
ODA monitors 40+ sources across five tiers:

| Tier | Type | Examples |
|------|------|---------|
| 1 | Frontier capability + tech shift | Anthropic, OpenAI, DeepMind, AWS, Stripe, GitHub Trending |
| 2 | Startup emergence + ecosystem | ProductHunt, YC, Wellfound, Indie Hackers |
| 3 | India structural + policy | Inc42, Entrackr, YourStory, MeitY, RBI, DPIIT, IndiaMART |
| 4 | Operator pain + builder friction | HN, Reddit, Dev.to, Stack Overflow |
| 5 | Supply chain + physical product | IBEF, TradeIndia, Alibaba, DGFT, NSE |

### MCP-first ingestion
ODA prefers read-only MCP connectors (RSS, HackerNews, ProductHunt) to expand its seed set before HTTP fetching. All connectors are allowlist-gated (`config/mcp_allowlist.yaml`), read-only, and require no credentials in V1.

### Safe fetching
- Per-domain concurrency: 1
- Global fetch cap per run: configurable (default 45)
- Jitter: 3–12s between requests
- Exponential backoff on 429/403 with domain cooldown
- Conditional GET (ETag / Last-Modified)
- Robots.txt respected; paywalls never bypassed
- Depth-limited reference traversal (max depth 2, max 3 links per document)

### Source cache
All fetched content is stored in a SQLite canonical source store with TTL-based freshness. Over time, ≤ 20% of referenced sources require a new fetch per run.

---

## LLM model routing

ODA routes each stage to the appropriate model tier to control cost:

| Stage | Tier | Task |
|-------|------|------|
| Signal collection + filtering | `cheap` | Tagging, ranking, deduplication |
| Candidate synthesis + feasibility | `medium` | Structured synthesis |
| Narration + IC scoring | `best` | Final brief writing + rubric scoring |

Providers: `openai`, `anthropic`, or `stub` (offline/CI default). Configured in `config/oda_config.yaml`. API keys via environment variables — never committed.

---

## Run schedule

```
Monday     09:02 ET   digital run
Wednesday  09:02 ET   digital run
Friday     09:02 ET   physical run
```

AWS EventBridge Scheduler triggers an ECS Fargate task. Outputs are written locally to the container and (in production) synced to S3. Results are emailed via SES with the PDF attached.

---

## Quickstart (local)

**Prerequisites:** Python 3.9+, an LLM API key (or use stub mode for offline testing).

```bash
# Install
python3 -m pip install -e ".[dev]"

# Configure (copy and edit)
cp .env.example .env
# Set OPENAI_API_KEY or ANTHROPIC_API_KEY in .env

# Run (stub mode — no API key needed)
python3 -m oda run --type digital
python3 -m oda run --type physical

# Run on schedule (exits 0 if today is not a scheduled day)
python3 -m oda run --scheduled

# Discover new MCP connectors (suggest-only; does not modify allowlist)
python3 -m oda mcp discover
```

---

## Docker

```bash
# Build
docker build -f infra/docker/Dockerfile -t oda:local .

# Run
docker run --rm \
  --env-file .env \
  -v "$(pwd)/outputs:/app/outputs" \
  -v "$(pwd)/ledger:/app/ledger" \
  oda:local python -m oda run --type digital
```

---

## Configuration

| File | Purpose |
|------|---------|
| `config/oda_config.yaml` | All runtime settings: models, thresholds, email recipients, MCP, fetching caps, cache TTLs |
| `config/mcp_allowlist.yaml` | Explicit allowlist of permitted MCP connectors |
| `.env` | Secrets: LLM API keys, AWS credentials (never committed) |

Key config sections in `oda_config.yaml`:
- `llm.provider` — `stub` (default) / `openai` / `anthropic`
- `email.to` — recipient list for PDF delivery
- `mcp.enabled` — enable/disable MCP-first ingestion
- `fetching.global_fetch_cap_per_run` — total HTTP fetches allowed per run
- `quality_gates.ic_scoring.ship_threshold` — minimum IC score to ship (default 30)

---

## Repo structure

```
src/oda/
  cli.py              Entry point — click CLI (run, mcp discover)
  pipeline.py         RunContext + 8-stage orchestrator
  config.py           Pydantic config models + load_config()
  output.py           Writes artifacts, generates PDF, sends email
  pdf.py              PDF builder (fpdf2)
  emailer.py          SES email sender (boto3)
  llm.py              Provider-neutral LLM client (openai / anthropic / stub)
  fetch.py            SafeFetcher — rate-limited, cached HTTP fetching
  source_store.py     SQLite canonical source store + URL canonicalisation
  ledger.py           Append-only opportunity ledger
  slug.py             Deterministic slug generation + collision-safe output dirs
  mcp/                MCP connector module (types, allowlist, connectors)
  stages/             One file per pipeline stage (s1–s8)
  schemas/            Pydantic models for all stage inputs/outputs

config/               Runtime YAML configs
prompts/              System prompts for each LLM stage
ledger/               ledger.jsonl + sources.sqlite (gitignored data)
outputs/              Generated run outputs (gitignored)
infra/docker/         Dockerfile
tests/                225 tests — all offline, no live network calls
```

---

## Tech stack

| Component | Choice | Reason |
|-----------|--------|--------|
| Language | Python 3.9+ | Broad compatibility; runs on system Python |
| CLI | Click | Composable commands; testable via test runner |
| Config | Pydantic v2 | Typed, validated, IDE-friendly |
| Source cache | SQLite | Zero-dependency, portable, persistent |
| PDF generation | fpdf2 | Pure Python, no system dependencies |
| LLM client | Provider-neutral | Switch between OpenAI / Anthropic without code changes |
| Email | AWS SES SendRawEmail | Supports multipart MIME with PDF attachment |
| Container | Docker + ECS Fargate | Serverless, no persistent infra to manage |
| Scheduler | AWS EventBridge | Cron-based, reliable, integrated with ECS |
| Tests | pytest | 225 tests, all offline |

---

## Output example

```
outputs/
  2024-03-04_digital_agri-iot-monitor/
    exec_brief.md
    evidence.md
    economics.md
    competitors.md
    mvp_prd.md
    validation_plan.md
    killed.md
    meta.json
    ODA_digital_2024-03-04_agri-iot-monitor.pdf
```

`meta.json` excerpt:
```json
{
  "run_id": "2024-03-04_digital_agri-iot-monitor",
  "quality_gates": {
    "ic_score": 34,
    "ic_verdict": "SHIP",
    "dedupe_result": "novel",
    "final_decision": "SHIP"
  },
  "cache_and_fetch_stats": {
    "cache_hits": 18,
    "cache_misses": 7,
    "http_fetches_total": 7,
    "mcp_calls_total": 3
  }
}
```

---

## Status

| Layer | Status |
|-------|--------|
| 8-stage pipeline (all stages with real LLM) | ✅ Complete |
| Source cache + safe fetching | ✅ Complete |
| SQS gate + IC rubric + deduplication | ✅ Complete |
| MCP-first ingestion (RSS / HN / ProductHunt) | ✅ Complete |
| PDF generation + SES email delivery | ✅ Complete |
| Local runs + Docker | ✅ Complete |
| AWS deployment (ECS / S3 / EventBridge) | 🔧 In progress |

<p align="center">
  <img src="assets/oda-logo.svg" alt="ODA logo" width="900" />
</p>

# ODA
## Opportunity Discovery Agent

ODA is your weekly opportunity radar.

Built for India, ODA scans high-signal market, policy, and technology shifts, turns noise into clear venture opportunities, and delivers investor-style briefs with evidence, economics, and an execution plan.

## The ODA Graphic

<p align="center">
  <img src="assets/oda-architecture.svg" alt="ODA architecture and methodology flow" width="1280" />
</p>

## Market Focus

ODA is India-first. Discovery and filtering are tuned for Indian opportunity surfaces such as:

- policy and regulatory shifts
- MSME and manufacturing gaps
- fintech and financial services
- agriculture, clean energy, logistics, and infrastructure
- AI and deep-tech opportunities relevant to Indian demand and execution realities

## Architecture

ODA has four practical layers:

1. Signal ingestion: MCP connectors + safe HTTP fetching + cached source store
2. Intelligence pipeline: 8 staged transforms from raw signals to scored opportunity
3. Evidence quality: trafilatura article extraction, content dedup, expanded LLM context (body_text)
4. Decision system: SQS evidence gate + IC score + duplicate/near-duplicate checks
5. Delivery system: markdown artifacts, `meta.json`, optional SHIP-only PDF + SES email

## Methodology: How Discovery Happens

ODA follows a strict method to reduce noise and improve decision quality:

1. Collect broad, cross-source signals.
2. Filter using hard topic and guardrail constraints.
3. Synthesize a small candidate set (max candidates configurable).
4. Kill low-feasibility ideas early.
5. Build an evidence digest and score sources with SQS.
6. Generate clear business artifacts (brief, economics, competitor view, MVP, validation plan).
7. Apply IC scoring to classify as `SHIP`, `HOLD`, or `KILL`.
8. De-duplicate against previously shipped opportunities before commit.

If no feasible candidate survives, ODA halts safely and still writes placeholder outputs for traceability.

## What You Get

Each run creates one opportunity folder in `outputs/` with:

- Executive brief
- Evidence digest (scored sources)
- Economics and competitive view
- MVP scope + 7-day validation plan
- Killed ideas log
- Run metadata (`meta.json`)

If a run is strong enough (`SHIP`), ODA also generates a PDF and can email it via AWS SES.

## Current Run Cadence

In scheduled mode (`oda run --scheduled`):

- Friday 9:02 AM (`America/New_York`)
- Weekly pattern repeats as: `digital`, `digital`, `physical`

Pattern math uses `cadence.pattern_anchor_date` and local date in `app.timezone`.

For AWS, set EventBridge Scheduler timezone explicitly to `America/New_York`.

## Local Stateless Mode

Use local mode for immediate runs without persistent state or AWS delivery:

```bash
python3 -m oda run --type digital --local
python3 -m oda run --type physical --local --focus-area agriculture --focus-area infrastructure
python3 -m oda run --list-focus-areas
python3 -m oda run --help
```

Local mode behavior:
- writes outputs/PDF in `outputs/...`
- skips ledger persistence
- skips dedupe history checks
- disables SES email/AWS delivery
- uses an ephemeral source cache DB for the run and cleans it up after completion

## Quickstart

```bash
# Install
python3 -m pip install -e ".[dev,llm,aws]"

# Configure
cp .env.example .env

# Run
python3 -m oda run --type digital
python3 -m oda run --scheduled
```

MCP discovery:

```bash
python3 -m oda mcp discover
```

## Configuration (Essential Files)

- `config/oda_config.yaml` - pipeline, cadence, models, quality gates, delivery
- `config/mcp_allowlist.yaml` - approved MCP connectors/domains
- `.env` - secrets and local overrides

## Tech Snapshot

- Python CLI (`click`)
- Typed config/schemas (`pydantic`)
- Local source cache (`sqlite`)
- Article extraction (`trafilatura` with `_TextExtractor` fallback)
- PDF generation (`weasyprint` + HTML/CSS templates)
- Email delivery (`AWS SES`)
- 298 tests collected (`python3 -m pytest --collect-only -q`)

## Repo Layout

```text
src/oda/      # pipeline, stages, schemas, connectors
config/       # runtime and MCP config
prompts/      # stage prompts
tests/        # offline test suite
infra/        # docker + aws setup docs
outputs/      # generated artifacts
ledger/       # ledger + source cache db
```

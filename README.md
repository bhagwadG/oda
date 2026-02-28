<p align="center">
  <img src="assets/oda-logo.svg" alt="ODA logo" width="760" />
</p>

# ODA
## Opportunity Discovery Agent

ODA is your weekly opportunity radar.

It scans high-signal market and tech shifts, turns noise into clear opportunities, and delivers investor-style briefs with evidence, economics, and an execution plan.

Built for founders, operators, and investors who want signal, not speculation.

## The ODA Graphic

```mermaid
flowchart LR
    A[Market + Tech Signals] --> B[ODA Intelligence Engine]
    B --> C[Evidence Pack]
    B --> D[Opportunity Brief]
    B --> E[IC Score + Verdict]
    E --> F[Novel Opportunity Ledger]
    D --> G[PDF + Email Delivery]
    C --> G
```

## What You Get

Each run creates one opportunity folder in `outputs/` with:

- Executive brief
- Evidence digest (scored sources)
- Economics and competitive view
- MVP scope + 7-day validation plan
- Killed ideas log
- Run metadata (`meta.json`)

If a run is strong enough (`SHIP`), ODA also generates a PDF and can email it via AWS SES.

## Why Teams Use ODA

- Find ideas earlier, before they become obvious
- Save research time across scattered sources
- Make faster go/no-go decisions with structured scoring
- Keep a memory of what was already shipped (dedupe ledger)

## How ODA Works (Simple)

ODA runs an 8-stage pipeline:

1. Collect signals
2. Filter noise
3. Synthesize candidates
4. Feasibility check
5. Build evidence pack
6. Write narrative outputs
7. IC score (`SHIP` / `HOLD` / `KILL`)
8. De-duplicate against prior shipped ideas

If no feasible candidate survives, ODA halts safely and still writes placeholder outputs for traceability.

## Current Run Cadence

In scheduled mode (`oda run --scheduled`):

- Monday: `digital`
- Thursday: alternates by ISO week
  - odd week -> `digital`
  - even week -> `physical`

Timezone is controlled in `config/oda_config.yaml` (`app.timezone`).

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
- PDF generation (`fpdf2`)
- Email delivery (`AWS SES`)
- 231 tests collected (`python3 -m pytest --collect-only -q`)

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

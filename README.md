<p align="center">
  <img src="assets/oda-logo.svg" alt="ODA logo" width="760" />
</p>

# ODA
## Opportunity Discovery Agent

ODA is your weekly opportunity radar.

Built for India, ODA scans high-signal market, policy, and technology shifts, turns noise into clear venture opportunities, and delivers investor-style briefs with evidence, economics, and an execution plan.

## The ODA Graphic

```mermaid
flowchart TD
    subgraph S[Signal Layer]
      S1[Tech Releases]
      S2[Startup + Ecosystem Feeds]
      S3[India Policy + Regulatory Updates]
      S4[Operator Pain + Forums]
      S5[Market + Supply Signals]
    end

    subgraph E[ODA Intelligence Engine]
      E1[Collect]
      E2[Filter]
      E3[Synthesize]
      E4[Feasibility Gate]
      E5[Evidence + SQS]
      E6[Narrative Build]
      E7[IC Scoring]
      E8[Dedup + Commit]
    end

    subgraph O[Decision Outputs]
      O1[SHIP]
      O2[HOLD]
      O3[KILL]
    end

    subgraph D[Delivery Layer]
      D1[Output Folder]
      D2[PDF Brief]
      D3[SES Email]
      D4[Opportunity Ledger]
    end

    S1 --> E1
    S2 --> E1
    S3 --> E1
    S4 --> E1
    S5 --> E1
    E1 --> E2 --> E3 --> E4 --> E5 --> E6 --> E7 --> E8
    E7 --> O1
    E7 --> O2
    E7 --> O3
    O1 --> D1 --> D2 --> D3
    E8 --> D4
```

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
3. Decision system: SQS evidence gate + IC score + duplicate/near-duplicate checks
4. Delivery system: markdown artifacts, `meta.json`, optional SHIP-only PDF + SES email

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

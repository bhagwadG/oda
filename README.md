# README.md — ODA (Opportunity Discovery Agent)

## What this is
ODA is a CLI-first, agentic pipeline that discovers high-signal venture opportunities (India-first; US secondary), produces structured one-page briefs with evidence and validation plans, and can run locally or as a container on AWS (ECS Fargate) on a schedule.

**Cadence:** Mon/Wed (digital), Fri (physical) at 9:02am ET.

---

## Repo layout (high level)
- `PRD.md` — product requirements (what to build)
- `CLAUDE.md` — build rules (how to build it here)
- `config/` — runtime configs (including recipient email)
- `prompts/` — agent prompts by stage
- `src/` — application code
- `ledger/` — ledger + source cache (sqlite)
- `outputs/` — generated outputs
- `infra/` — Docker + AWS deployment artifacts
- `tests/` — test suite

---

## Local Quickstart (no Docker)
### Prereqs
- Python 3.11+

### Install
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
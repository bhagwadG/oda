from __future__ import annotations

from dataclasses import dataclass

from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidencePack


@dataclass
class NarrativeArtifacts:
    exec_brief: str
    evidence: str
    economics: str
    competitors: str
    mvp_prd: str
    validation_plan: str
    killed: str


def narrate_outputs(
    candidate: Candidate, pack: EvidencePack, ctx: "RunContext"  # noqa: F821
) -> NarrativeArtifacts:
    """Stage 6: Generate narrative markdown artifacts. Skeleton returns stub text with required headings."""
    title = candidate.title

    exec_brief = f"""# Executive Brief

## The Opportunity
{title}

{candidate.pain_point}

## Why Now
{candidate.why_now}

## Why India-First
India has 63M+ MSMEs facing identical compliance burdens under a unified GST regime — a uniquely concentrated, addressable market.

## Tailwinds & Headwinds

**Tailwinds:**
- GOI mandate for e-invoicing creates forced adoption
- LLM cost/accuracy curve makes automation viable
- ₹2,400 Cr SME fintech investment signals market appetite

**Headwinds:**
- ClearTax and Zoho Books are entrenched in urban SMEs
- Low willingness-to-pay in Tier-3; freemium required
- GST API rate limits require careful engineering

_[TODO: replace with LLM-generated narration in Feature 02]_
"""

    newline = "\n"
    evidence_rows = newline.join(
        f"| {i+1} | [{lnk.title}]({lnk.url}) | {lnk.tier} | {lnk.source_type} | {lnk.sqs} | {lnk.gist} |"
        for i, lnk in enumerate(pack.links)
    )
    evidence = f"""# Evidence Pack

## Evidence Links

| # | Title | Tier | Type | SQS | Gist |
|---|-------|------|------|-----|------|
{evidence_rows}

## Source Quality Notes

SQS gate passed: {pack.sqs_gate_passed}

_[TODO: replace with LLM-generated analysis in Feature 02]_
"""

    economics = f"""# Economics

## Revenue Model
SaaS subscription: ₹999–₹2,999/month per SME (tiered by transaction volume).

## Unit Economics
- CAC: ₹3,000–₹8,000 (digital channels)
- LTV: ₹36,000–₹108,000 (3-year retention)
- LTV/CAC: 12–13x

## Budget
Validation budget: $100–$500 (landing page + 10 customer interviews)

_[TODO: replace with LLM-generated economics in Feature 02]_
"""

    competitors = f"""# Competitors

## Competitive Landscape

| Competitor | Strengths | Weaknesses |
|------------|-----------|------------|
| ClearTax | Brand, GST API access | Expensive, complex UI |
| Zoho Books | Ecosystem, integrations | Not SME-focused |
| TallyPrime | Desktop dominance | No cloud, legacy |

## Wedge
{candidate.wedge}

_[TODO: replace with LLM-generated competitive analysis in Feature 02]_
"""

    mvp_prd = f"""# MVP PRD

## Problem
{candidate.pain_point}

## Solution
An AI agent that ingests invoices (PDF/image/email), reconciles against GST portal data, and auto-generates GSTR-1/3B draft returns — reviewable and submittable in one click.

## MVP Scope
- Invoice ingestion (PDF upload)
- GSTR-1 draft generation
- Reconciliation diff view
- One-click submit via GST API

## Non-Goals
- Full accounting suite
- Payroll / HR features
- Non-GST tax types (income tax, TDS)

_[TODO: replace with LLM-generated PRD in Feature 02]_
"""

    validation_plan = f"""# Validation Plan

## 7-Day Plan
- Day 1–2: Landing page + waitlist form
- Day 3–4: 10 cold outreach messages to SME WhatsApp groups
- Day 5–6: 5 discovery calls with SME owners
- Day 7: Compile learnings; go/no-go decision

## Success Signals
- ≥5 SME owners say "I would pay for this today"
- ≥3 willing to join a paid pilot at ₹999/month
- Pain point confirmed in ≥4/5 interviews

_[TODO: replace with LLM-generated validation plan in Feature 02]_
"""

    killed = """# Kill Log

_No candidates killed in this run (skeleton mode)._
"""

    return NarrativeArtifacts(
        exec_brief=exec_brief,
        evidence=evidence,
        economics=economics,
        competitors=competitors,
        mvp_prd=mvp_prd,
        validation_plan=validation_plan,
        killed=killed,
    )

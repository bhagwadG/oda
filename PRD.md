# PRD.md — Opportunity Discovery Agent (ODA)
**Owner:** Arun  
**Status:** Draft v1 (Consolidated + AWS + Safe Fetching + MCP + Local Dev + PDF Email)  
**Product:** Agentic pipeline app (CLI-first) that discovers and outputs high-signal venture opportunities  
**Markets:** India (pan-India primary; Himachal Pradesh + Bangalore regional callouts)
**Cadence:** 1 run/week @ 9:02am America/New_York — Friday with repeating pattern (digital, digital, physical)
**Focus Areas:** agriculture, clean energy, fintech, financial services, pharma, renewable energy, manufacturing, analytics & insights, logistics, MSMEs, AI, fishing, semiconductors, infrastructure, space, clean air/environment
**Hard Constraints:** evidence-backed, non-cookie-cutter, deduped; avoid dev productivity; avoid red-tape unless exceptional

---

## 1) Product Charter
You are acting as my **Venture Discovery and Agent Systems Co-Architect**. This system is for real opportunity discovery, not generic idea generation.

ODA operates on two layers:

### Layer 1 — Opportunity Discovery (Strategic Layer)
Identify asymmetric opportunities by synthesizing:
- capability shifts (AI agents, infra, automation, data platforms)
- structural inefficiencies in industries / workflows
- India↔global cross-market arbitrage
- opportunities unlocked in the last 0–3 years

Each shipped opportunity must explicitly explain:
- what changed technically (why now)
- what workflow/industry is disrupted
- why incumbents won’t respond fast
- why it’s high leverage for a small team
- why it’s India-first (pan-India preferred; regional callouts for Himachal Pradesh + Bangalore)

### Layer 2 — Opportunity Discovery Agent (Engineering Layer)
Build ODA with spec-driven, testable components:
- multi-agent pipeline with strict interfaces
- memory/ledger + source cache
- evaluation gates (SQS, rubric, dedupe)
- scheduled execution on AWS + email delivery
- token/tool discipline (cheap scouts, strong synthesis)
- supports local runs and containerized runs (dev parity with AWS)

---

## 2) Goals / Non-goals
### Goals
1. Produce 1 scheduled opportunity/week, using a repeating weekly pattern: digital, digital, physical.
2. Every shipped output includes: exec brief, evidence pack (8–12 links), rough economics, competitors, MVP PRD, 7-day validation plan.
3. Enforce quality with gates: Source Quality Scoring (SQS), IC scoring rubric, dedupe against ledger.
4. Free-first ingestion; paid/gated sources are optional and never required.
5. Run safely (no aggressive crawling); prefer RSS/index pages, caching, throttling, conditional fetch.
6. Prefer high-quality read-only MCP connectors for ingestion when available.
7. Run locally for preview and debugging before AWS deployment.
8. Deliver results via email with a **PDF attachment** (required).
9. Support local stateless runs (`--local`) with immediate execution and per-run focus-area/type overrides.

### Non-goals
- Generic brainstorming
- Full business plan generation
- Heavy regulatory navigation engine
- Developer productivity opportunity generation

---

## 3) User Context / Constraints
- Digital validation budget: $100–$500
- Physical prototype/pilot budget: $1,000–$2,000
- Prefer open-source + minimal infra cost
- Minimize token burn; route work to cheaper models when possible
- Avoid long government approvals unless upside is exceptional

---

## 4) V1 Minimal Architecture (Must Provide Real Value)
V1 produces **1 shipped opportunity per run** (plus a short kill log), evidence-backed and deduped.

Pipeline stages:
1) Signal Collection (tiered sources → signal cards)
2) Filtering (constraints + quality heuristics)
3) Candidate Synthesis (2–3 candidates)
4) Feasibility Analysis (MVP/validation/budget/red-tape)
5) Evidence Digest (read-once: cache/fetch + SQS + 8–12 links)
6) Strategic Narration (exec brief + MVP PRD + validation plan)
7) IC Scoring (SHIP/HOLD/KILL)
8) Dedupe vs Ledger (must be novel)
9) Output Writer (files + meta)
10) Optional feedback ingestion (V1.5 required)

---

## 5) Signals & Sources
ODA ingests signals across:
- capability shifts (tech primitives)
- market pain and workflow friction
- macro/policy/infrastructure shifts
- competitive and commercial signals

### 5A) Sources to Ingest (Tiered Source Map)
**Ingestion principles**
- Each shipped opportunity must cite **≥2 tiers** and **≥2 source types**.
- Each source produces a structured `signal_card`.
- Per-run raw collection caps to prevent token/crawl waste.

#### Tier 1 — Frontier Capability, Authoritative Global Research (extremely high yield)
- https://www.anthropic.com/research
- https://openai.com/blog
- https://deepmind.google/discover/blog/
- https://engineering.atspotify.com/
- https://netflixtechblog.com/
- https://aws.amazon.com/blogs/aws/
- https://cloud.google.com/blog/products/ai-machine-learning/
- https://stripe.com/blog
- https://github.com/trending
- https://arxiv.org/
- https://scholar.google.com/
- https://hai.stanford.edu/
- https://www.reuters.com/
- https://www.fao.org/ (agriculture)
- https://www.irena.org/ (renewable energy)
- https://www.iea.org/ (energy)
- https://www.who.int/ (pharma/health)
- https://www.unido.org/ (manufacturing)
- https://www.bis.org/ (financial services)
- https://www.nasa.gov/ (space)
- https://www.esa.int/ (space)
- https://www.worldbank.org/ (infrastructure/development)

Signal types: new model capabilities, infra/tooling primitives, cost/scaling breakthroughs, authoritative global research.

#### Tier 2 — Business News, Market Intelligence, Consulting Research (very high yield)
**Startup ecosystem:**
- https://www.producthunt.com/
- https://www.ycombinator.com/companies
- https://www.ycombinator.com/blog
- https://www.indiehackers.com/
- https://wellfound.com/jobs
- https://github.com/topics/artificial-intelligence

**Business news & market intelligence (India + global):**
- https://economictimes.indiatimes.com/
- https://www.livemint.com/
- https://www.business-standard.com/
- https://www.moneycontrol.com/
- https://restofworld.org/
- https://techcrunch.com/

**Consulting / research:**
- https://www.mckinsey.com/featured-insights
- https://www2.deloitte.com/in
- https://www.pwc.in/
- https://www.bcg.com/publications
- https://www.technologyreview.com/

**Procurement & funding:**
- https://gem.gov.in/ (Government e-Marketplace)
- https://www.crunchbase.com/discover *(freemium / limited)*
- https://tracxn.com/
- https://patents.google.com/

**Sector-specific (global best-in-class):**
- https://agfundernews.com/ (agriculture)
- https://www.finextra.com/ (fintech)
- https://www.eetimes.com/ (semiconductors)
- https://www.semiconductors.org/ (semiconductors)
- https://spacenews.com/ (space)
- https://www.adb.org/ (infrastructure/development)
- https://www.eea.europa.eu/ (environment)
- https://unfccc.int/ (climate)
- https://about.bnef.com/ (clean energy)

Signal types: new categories, founder patterns, hiring trends, infra gaps, market momentum, funding signals.

#### Tier 3 — India-Specific Structural, Sector Bodies, and Policy Signals (extremely high yield for India)
**India startup / tech news:**
- https://entrackr.com/
- https://inc42.com/
- https://yourstory.com/
- https://finshots.in/
- https://www.ndtvprofit.com/
- https://the-ken.com/ *(paid; optional only)*

**India government / policy / regulators:**
- https://data.gov.in/
- https://www.meity.gov.in/
- https://www.indiabudget.gov.in/
- https://www.startupindia.gov.in/
- https://www.rbi.org.in/
- https://dpiit.gov.in/
- https://niti.gov.in/
- https://pib.gov.in/
- https://eprocure.gov.in/
- https://ipindia.gov.in/

**Agriculture:**
- https://icar.org.in/
- https://agmarknet.gov.in/
- https://icrisat.org/
- https://apeda.gov.in/
- https://nabard.org/
- https://agritech.tnau.ac.in/
- https://www.wur.nl/ (global)

**Clean energy / renewable / clean air:**
- https://mnre.gov.in/
- https://cea.nic.in/
- https://www.ireda.in/
- https://cpcb.nic.in/
- https://safar.iitm.ac.in/
- https://moef.gov.in/

**Fintech / financial services:**
- https://www.npci.org.in/
- https://www.sebi.gov.in/
- https://www.sidbi.in/

**Pharma:**
- https://cdsco.gov.in/
- https://pharmexcil.com/

**Manufacturing / MSMEs:**
- https://msme.gov.in/
- https://www.cii.in/
- https://www.ficci.in/

**Analytics / AI:**
- https://nasscom.in/

**Logistics:**
- https://sagarmala.gov.in/

**Fishing:**
- https://cmfri.org.in/
- https://mpeda.gov.in/
- https://dof.gov.in/

**Semiconductors:**
- https://iesa.org/
- https://www.tsmc.com/ (global)

**Infrastructure:**
- https://nhai.gov.in/
- https://smartcities.gov.in/

**Space:**
- https://isro.gov.in/
- https://in-space.gov.in/

Signal types: policy shifts, digitization gaps, infra investment, sector-specific demand signals, red-tape risk indicators.

#### Tier 4 — Discussion Forums, Operator Pain, Builder Friction (very high yield)
- https://news.ycombinator.com/ (Show HN, discussions)
- https://www.reddit.com/r/india/
- https://www.reddit.com/r/IndiaInvestments/
- https://www.reddit.com/r/Entrepreneur/
- https://www.reddit.com/r/startups/
- https://www.reddit.com/r/developersIndia/
- https://www.reddit.com/r/SaaS/
- https://stackoverflow.com/questions/tagged/llm
- https://dev.to/
- https://lobste.rs/
- https://www.indiehackers.com/products
- https://himachal.nic.in/ (regional — Himachal Pradesh)
- https://itbt.karnataka.gov.in/ (regional — Bangalore/Karnataka)

Guardrail: avoid drifting into developer productivity.

#### Tier 5 — Supply Chain, Manufacturing, Physical Product Signals (high yield)
- https://www.indiamart.com/
- https://www.tradeindia.com/
- https://www.alibaba.com/
- https://www.exportgenius.in/
- https://www.dgft.gov.in/
- https://www.ibef.org/industry
- https://www.makeinindia.com/
- https://www.statista.com/topics/india/ *(often paid; optional only)*
- https://www.nseindia.com/market-data
- https://www.bis.gov.in/

Signal types: import dependency gaps, supply-demand mismatches, standards constraints.

### 5B) Source Quality Scoring (SQS) — Mini-Spec
ODA scores each source and uses SQS to gate evidence quality.

SQS components (0–100):
- Authority (0–30)
- Primary-ness (0–20)
- Recency Fit (0–15; tier-dependent)
- Specificity/Actionability (0–15)
- Corroboration (0–20)

Hard gates:
- Evidence pack: 8–12 links total
- ≥6 links with SQS ≥ 70
- ≥2 links with SQS ≥ 85 (prefer primary sources)
- ≤2 links with SQS < 60
- Must include ≥2 tiers and ≥2 source types

Penalties:
- -15 promotional without substance
- -10 repost-without-primary
- -10 prediction-heavy without mechanism/data
- -10 paywalled/unverifiable (unless corroborated elsewhere)

Each evidence bullet must include: tier, source_type, SQS, gist, why_it_matters.

### 5C) Memory, Caching, and Token Waste Prevention — Mini-Spec
ODA must not repeatedly re-read the same sources.

Canonical Source Store (required):
- canonical_url (normalized), url_variants, publisher, title, published_date
- content_hash (if fetched), first_seen, last_seen
- tier, source_type, SQS
- summary_short (≤60 words), summary_long (≤200 words)
- key_extractions (capability shift, buyer signal, pricing signal, etc.)
- used_in_opportunities (ledger IDs)

Read-once rule (hard):
Only Evidence Digest may fetch + summarize. Others consume digests.

Refresh policy (TTLs):
- GitHub trending / HN front: 24h
- ProductHunt: 48h
- Job boards: 72h
- Research/blog posts: 30d
- Policy/budget: 30–90d
- Marketplaces/listings: 7d

Acceptance criteria:
- Over 4 weeks: ≤20% of referenced sources require new summarization.
- `meta.json` logs cache hits/misses and summarizations per run.

### 5D) Safe Fetching / Anti-Blacklist Requirements
Hard requirements:
- Per-domain concurrency = 1
- Global fetch cap per run (configurable; default 30–60 pages)
- Random jitter between requests (3–12s)
- Exponential backoff on 429/403; domain cooldown
- Prefer RSS / index pages / official APIs where available
- Respect robots.txt where feasible; never bypass paywalls
- Conditional GET using ETag/Last-Modified when supported

### 5E) MCP Preference Policy (Read-Only Ingestion)
ODA should **prefer high-quality, read-only MCP servers** (API/RSS-backed) for signal ingestion when available.

Requirements:
- MCP tools are used only for read-only retrieval.
- Use MCP before direct HTTP for supported categories/domains.
- MCP results must still flow through Evidence Digest (cache + structured digests).
- Direct HTTP is fallback and must follow safe-fetching rules.

### 5F) Research Signals (Papers + Lab Releases)
ODA must treat research papers and lab releases as Tier 1 capability-shift signals.

Requirements:
- Ingest from lab research pages and paper sources (e.g., arXiv where relevant).
- Extract: capability_delta, what_becomes_possible_now, constraints/bottlenecks, expected_time_to_productization.
- Papers alone do not qualify an opportunity: shipped ideas must include buyer/budget evidence from other tiers.

### 5G) Market Structure & Capital Signals (Tailwinds/Headwinds)
ODA must incorporate a lightweight market/financial sanity layer:
- sector tailwinds/headwinds (capex cycles, regulation direction, commodity costs, demand proxies)
- margin structure and willingness-to-pay indicators
- India-specific investment programs and infrastructure buildouts

Outputs:
- Include a short Tailwinds/Headwinds subsection in exec_brief.md or economics.md.

### 5H) Reference Traversal (Depth-Limited Deep Research)
ODA may follow 1st/2nd order references with strict limits:
- Max depth: 2
- Max followed links per document: 3
- Global caps and safe-fetch rules always apply

Follow only when Reference Value Score (RVS) is high:
- prefer primary sources (papers, official docs, datasets, repos, pricing/procurement pages)
- penalize reposts/opinion without mechanism

### 5I) Dynamic MCP Discovery (Curated + Safe)
ODA may discover additional MCP connectors dynamically, but must use a safe allowlist model:
- Discovery produces candidates; execution uses only approved allowlisted connectors.
- Only read-only connectors are permitted by default.
- No credentials-heavy connectors in V1 unless explicitly enabled.
- All MCP usage must still flow through Evidence Digest and the canonical cache.

---

## 6) Agent Team (V1) — Roles, Interfaces, Contracts
All agents output structured JSON validated by schema.

V1 Agents:
A) Signal Collection → signal_cards  
B) Filtering → selected themes/candidates  
C) Candidate Synthesis → 2–3 candidates (buyer/pain/wedge/why-now)  
D) Feasibility → MVP scope + validation outline + risks  
E) Evidence Digest → read-once fetch/cache + SQS + evidence pack  
F) Strategic Narration → writes markdown artifacts  
G) IC Scoring → rubric + SHIP/HOLD/KILL  
H) Dedupe & Ledger → novelty gate + commit to ledger

---

## 7) Scoring Rubric (IC)
Each 0–5, total 40. SHIP threshold = 30.

1) Why now strength  
2) Buyer + budget clarity  
3) Speed to validation (≤7 days)  
4) Speed to MVP (≤14d digital / feasible physical pilot)  
5) Moat path  
6) Unit economics potential  
7) Competition intensity (or clear wedge)  
8) Execution fit  

Auto-kill: unclear payer; long approvals for first revenue; pure wrapper; marketplace with no supply plan; dev productivity.

---

## 8) Output Requirements (Definition of Done)
Each shipped run writes to:
`/outputs/YYYY-MM-DD_<type>_<slug>/`

Required files:
- exec_brief.md
- evidence.md (8–12 links with tier/type/SQS)
- economics.md
- competitors.md
- mvp_prd.md
- validation_plan.md
- killed.md
- meta.json (models, budgets, cache stats, fetch stats, SQS gates, MCP stats)

**PDF Email Delivery (Required):**
- Each SHIP run must generate `opportunity_brief.pdf` (name configurable) that includes:
  - exec brief, evidence, economics, competitors, MVP PRD, validation plan
- The email must attach this PDF to all recipients in config.

---

## 9) Features & Acceptance Criteria (Selected)
- CLI orchestrator: `oda run --type`, `oda run --scheduled`
- Ledger append-only + dedupe gate
- SQS gates enforced
- Safe fetching + cache enforced
- MCP-first ingestion with allowlist
- Dynamic MCP discovery (suggest-only)
- Local preview runs + Docker runs
- AWS scheduled runs + email delivery (PDF attachment)

---

## 10) AWS Deployment Requirements (V1)
ODA must run from Git on AWS and deliver results via email with PDF attachment.

AWS components (V1 default):
- ECR (image)
- ECS Fargate (task)
- EventBridge Scheduler (cron Mon/Thu 9:02am IST)
- S3 outputs
- SES email (SendRawEmail for attachments)
- Secrets Manager for API keys (Phase 3 hardening; Phase 1 may use env vars)
- CloudWatch Logs

Acceptance:
- Git push triggers build/push
- schedule triggers task
- outputs written
- email arrives reliably with attached PDF

---

## 11) MVP Scope (2 weeks)
Must-have:
- CLI pipeline + schemas + templates
- cache + safe fetching
- ledger + dedupe + scoring
- MCP-first ingestion (allowlist)
- AWS scheduled run + PDF email
- local + docker preview workflow

Nice-to-have:
- feedback ingestion
- deep research
- outreach scripts
- UI/dashboard

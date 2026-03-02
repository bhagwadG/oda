# Other Quality Improvements (Non-Code)

These are strategic quality improvements that don't involve direct code changes.
They complement the technical changes in Spec 10 but require editorial, process,
or operational work.

---

## 1. Source Curation Strategy

### Problem
The RSS allowlist (`config/mcp_allowlist.yaml`) includes domains that produce high-volume, low-relevance content (e.g., `aws.amazon.com` publishes 10-20 service announcements per day). These flood the candidate pool with noise.

### Recommendations
- **Audit the RSS allowlist quarterly**: Remove domains with consistently low relevance to ODA's focus areas (India-first, non-dev-productivity). AWS, Stripe, Netflix tech blogs are Tier 1 for authority but rarely produce India-specific opportunity signals.
- **Add domain-specific sub-paths**: Instead of `aws.amazon.com` (entire blog), allow only `aws.amazon.com/blogs/startups/` or `aws.amazon.com/blogs/machine-learning/` to narrow the feed.
- **Create a "source scorecard"**: For each RSS domain, track: items received per run, items that pass relevance filter, items that enter evidence packs, items with SQS ≥70. Drop domains with <5% pass-through rate.
- **Add India-specific RSS sources**: Consider adding feeds from India-specific sources that are currently missing:
  - `trak.in` (Indian startup news)
  - `analyticsindiamag.com` (AI/analytics India)
  - `medianama.com` (digital economy India)
  - `factordaily.com` (Indian tech)
  - `the-ken.com` (Indian business, if RSS available)

---

## 2. Evidence Quality Labeling & Evaluation Methodology

### Problem
There's no ground truth for what constitutes "good evidence" for a given candidate. Quality improvements are hard to measure without labeled data.

### Recommendations
- **Build a golden dataset**: Take 10 completed runs. For each, have a human label every evidence link as: relevant/partially-relevant/irrelevant, high-quality/medium/low-quality, authoritative/not-authoritative.
- **Define relevance criteria**: Create a rubric for evidence relevance:
  - Does the link directly discuss the candidate's pain point, buyer, or market?
  - Does it provide quantitative data (market size, growth rates, adoption numbers)?
  - Does it come from a credible source for this topic?
  - Is it recent enough to be actionable?
- **Automated eval**: After each run, compute and log:
  - Topic coherence score (embedding similarity between candidate description and evidence body text)
  - Source authority distribution (% from tier 1-2 vs tier 4-5)
  - Recency distribution (% within 30/90/180 days)
  - Content diversity (unique key phrases across evidence pack)
- **A/B comparison**: When testing pipeline changes, run the same candidate through old and new pipelines; human-rate both evidence packs blind.

---

## 3. Editorial Guidelines for Prompt Engineering

### Problem
The LLM prompts (especially s1, s3, s6) shape output quality but haven't been systematically optimized for evidence diversity and depth.

### Recommendations
- **s1 (signal collection) prompt**: Add explicit instruction to prioritize signals that have publicly available evidence sources (news articles, reports, datasets). Signals based on insider knowledge or speculation are less useful because s5 can't find evidence for them.
- **s3 (synthesis) prompt**: Add instruction to prefer candidates where:
  - The pain point is documented in public sources (government reports, industry analysis)
  - The buyer segment is identifiable via public data (industry directories, government registries)
  - The market has quantitative data available (market size reports, growth statistics)
- **s6 (narration) prompt**: When `sqs_gate_passed=False`, add a prominent caveat to the exec brief: "Evidence quality for this candidate was below threshold — treat conclusions as directional, not validated."
- **Prompt versioning**: Track prompt changes in git with clear commit messages. Log prompt file hashes in meta.json for reproducibility.

---

## 4. Feedback Loops

### Problem
There's no mechanism to learn from past runs — which candidates led to shippable ideas, which evidence packs were useful, which sources consistently provided value.

### Recommendations
- **Run outcome tracking**: After each run, record in the ledger: `{run_id, candidate_title, verdict, sqs_gate_passed, ic_score, evidence_sources: [domains]}`. Over time, this creates a dataset of what works.
- **Source effectiveness tracking**: For each domain in `_DOMAIN_META`, track: how often it appears in evidence packs, how often those packs pass the SQS gate, and the mean SQS of its links. Use this to re-calibrate tier assignments.
- **Candidate topic tracking**: Track which focus areas produce SHIP verdicts vs HOLD/KILL. If "pharma" consistently fails evidence gathering (because pharma sources are paywalled or scarce), consider adding pharma-specific RSS feeds or adjusting expectations.
- **Weekly digest of pipeline health**: Automated report showing: runs this week, gate pass rate, top sources, top failing thresholds, candidates killed by evidence vs feasibility.

---

## 5. Manual Review Workflow

### Problem
Currently, the pipeline produces output and there's no structured review process to validate whether the output is actually useful.

### Recommendations
- **Post-run review checklist**:
  1. Open `evidence_diagnostic.json` — check domain diversity and SQS distribution
  2. Scan evidence links — are they topically relevant?
  3. Read exec brief — does it make a coherent, evidence-backed argument?
  4. Check IC score breakdown — which rubric dimensions scored low and why?
  5. Compare killed candidates — were any killed prematurely?
- **Quality tiers for output**:
  - **Gold**: SQS gate passed, IC score ≥35, deep synthesis ran, ≥5 distinct evidence domains
  - **Silver**: SQS gate passed, IC score 30-34, deep synthesis ran
  - **Bronze**: SQS gate soft-passed, IC score 25-34
  - **Reject**: SQS gate hard-failed, or IC score <25
- **Review cadence**: Review every Gold/Silver run within 24 hours. Sample-review Bronze runs weekly.

---

## 6. Source Access Improvements

### Problem
Many high-value India sources are hard to access: government sites often block robots, news sites have paywalls, some don't have RSS feeds.

### Recommendations
- **Government data**: For `.gov.in` domains that block robots.txt, check if they have:
  - Open data APIs (data.gov.in has an API)
  - Downloadable reports (PDF extraction pipeline)
  - RSS/Atom feeds (many PIB, ISRO, SEBI sites have these)
- **News paywalls**: For paywalled sources (Economic Times, LiveMint, Business Standard):
  - Check if RSS feed descriptions provide enough context (usually 200-500 chars)
  - Consider institutional subscriptions if ROI justifies
  - Prioritize free alternatives that cover similar topics
- **Missing feeds**: For important sources without RSS:
  - Check for Atom feeds, JSON feeds, or sitemap.xml
  - Consider building lightweight scrapers for specific, high-value pages (e.g., SEBI circulars page)
  - Use Jina AI Reader more aggressively for these domains

---

## 7. Candidate Diversity Strategy

### Problem
With `max_candidates: 3` and evidence for only 1, there's a single point of failure. But even with multi-candidate evidence (Spec 10 Change 7), all 3 candidates might be variations on the same theme.

### Recommendations
- **Diversity constraint in s3**: Add instruction to synthesize candidates from DIFFERENT focus areas. Currently, all 3 might be pharma variants.
- **Cross-run dedup**: Track shipped candidate topics in the ledger. In subsequent runs, deprioritize topics that were recently shipped.
- **Focus area rotation**: Instead of all focus areas every run, rotate through subsets. Digital run #1: AI + fintech + pharma. Run #2: agriculture + manufacturing + logistics. Ensures broader coverage over time.
- **Regional rotation**: Alternate between Bangalore-focused, Himachal-focused, and pan-India runs to surface geographically diverse opportunities.

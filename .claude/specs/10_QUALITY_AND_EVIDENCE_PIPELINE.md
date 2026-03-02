# Spec 10: Evidence Pipeline Quality Overhaul

## Status: DRAFT — awaiting approval

## Problem Statement

The evidence pipeline (Stage 5) consistently produces low-quality, irrelevant evidence packs that fail the SQS quality gate. This blocks deep synthesis (s5b), degrades narration (s6), and results in HOLD verdicts instead of shippable ideas. In observed runs, ALL 12 evidence links were irrelevant AWS blog announcements — zero relevance to the candidate topic (e.g., "Indian Pharma Compliance").

### Success Criteria

#### Stage 5 metrics (directly attributable to this spec)

Measured at **KPI evaluation (20+ runs)**, not during per-phase smoke checks:

1. **SQS gate pass rate**: From 0% → ≥75% of runs pass the gate
2. **Evidence relevance**: ≥80% of evidence links labeled "relevant" or "partially relevant" per the rubric below
3. **Domain diversity**: No single domain contributes >3 links to any evidence pack
4. **Distinct source types**: ≥3 per evidence pack (stretch target — gate minimum is 2; this KPI is stricter to drive diversity beyond the pass threshold)
5. **Deep synthesis activation**: s5b runs on ≥75% of runs (currently 0% — blocked by gate failure)
6. **Mean SQS**: ≥60 across evidence pack links (currently ~49)
7. **Fetch diversity**: Median distinct domains fetched per run ≥8 (outcome metric). Guardrail: no single domain consumes >8 fetches (enforced by `max_fetches_per_domain` cap — verifies limiter is active, not an outcome measure)

#### Human relevance labeling rubric

For each evidence link in a sampled run, label as:
- **Relevant** (2 pts): Article directly discusses the candidate's topic, pain point, buyer segment, or market. Example: a CDSCO regulatory update for a pharma-compliance candidate.
- **Partially relevant** (1 pt): Article is in the same sector or adjacent topic but doesn't directly address the candidate. Example: a general India pharma market report for a pharma-compliance candidate.
- **Irrelevant** (0 pts): Article has no topical connection. Example: an AWS EC2 announcement for a pharma candidate.

Score = sum of points / (2 × link count). Target: ≥0.80.

**Labeling protocol**: Single rater (pipeline operator) labels all links in a sampled run. Sample 1 in 3 runs during smoke checks, every run during KPI evaluation. If a link is ambiguous between two levels, default to the lower rating (conservative). Record labels in `{output_dir}/evidence_labels.json` for trend tracking. **Drift check**: After every 10 labeled runs, re-label 2 randomly selected earlier runs and compare scores. If any link's rating shifts by ≥1 level, review and reconcile the rubric interpretation before continuing. No multi-rater protocol needed at current scale; revisit if team grows beyond 1 operator.

#### Pipeline-level outcomes (tracked, but NOT used to judge this spec)

These depend on s1-s8 quality, scoring rubric, prompt engineering, and market conditions — not only evidence mechanics. Tracked for correlation, not causation:

- SHIP verdict rate
- IC score distribution
- End-to-end run time

---

## Observed Symptoms + Root Causes

### Symptom 1: "SQS gate NOT passed" on every run

**Log**: `[s5] SQS gate NOT passed (12 links)` — appears on every observed run.

**Evidence from run `9a86173236`**:
- All 12 evidence links are from `aws.amazon.com` (irrelevant AWS product announcements)
- SQS scores: 37, 56, 47, 47, 47, 56, 50, 37, 50, 62, 62, 47 — none ≥70
- 1 distinct tier (tier 1), 1 distinct source type ("blog")
- Gate requires: ≥6 links ≥70, ≥2 links ≥85, ≤2 links <60, ≥2 tiers, ≥2 source types
- Result: fails on ALL 5 non-count thresholds

### Symptom 2: Pipeline finishes too quickly, results feel low quality

- s5b completely skipped (deep synthesis requires `sqs_gate_passed=True`)
- s6 generates narrative from 12 irrelevant AWS blog posts → poor output
- s7 scores 28-29 → HOLD verdict → nothing shippable

### Symptom 3: `refs_followed=0 refs_skipped=0 max_depth=1`

- Depth-2 traversal never activates because Step 4.5 fills all 12 slots before it runs

### Symptom 4: `cap=80 reached; skipping <site>`

- AWS consumed 31/80 fetches (RSS items). Jina fallback consumed 12 more. Only 37 left for ranked evidence.

---

## Root Causes (with code citations)

### RC1: RSS relevance filter uses substring matching — effectively no filter
**File**: `src/oda/mcp/connectors/rss.py:176`
```python
if query_tokens and not any(tok in combined for tok in query_tokens):
    continue
```
- Python `in` on strings = **substring** match, not word-boundary match
- Query tokens include `"at"` (from "at mid-tier pharma"), `"for"`, `"and"`
- `"at"` is a substring of every `aws.amazon.com/...` URL
- Result: 100% of AWS RSS items pass the filter

### RC2: Step 4.5 monopolizes all evidence slots before ranked pipeline
> **Historical**: This describes pre-change behavior. Change 2 deletes Step 4.5 entirely. Line ranges refer to the codebase at time of analysis — update after implementation.

**File**: `src/oda/stages/s5_evidence.py:971-1031`
- Step 4.5 iterates `_rss_prebuilt` → fills `evidence_links` up to `gate.max_links` (12)
- Runs BEFORE Phase 1 (seed crawling), Phase 2 (ranked evidence), Phase 3 (depth-2 traversal)
- Once 12 slots filled, Phases 1-3 are bypassed or starved

### RC3: No domain diversity enforcement
**File**: `src/oda/stages/s5_evidence.py` — no per-domain cap anywhere
- Step 4.5, Phase 2, Phase 3 all lack domain-level limits
- Single domain can fill all 12 slots (observed: 12/12 from aws.amazon.com)

### RC4: No minimum quality threshold for evidence inclusion
**File**: `src/oda/stages/s5_evidence.py:1018` (Step 4.5), `:1105` (Phase 2)
- Items added to evidence pack without checking SQS score or candidate relevance
- SQS 37 items included (barely above baseline noise)

### RC5: Fetch cap exhaustion by low-value fetches
**File**: `src/oda/config.py:153` — `global_fetch_cap_per_run: int = 80`
- 31 fetches to aws.amazon.com (RSS items) + 12 to r.jina.ai = 43 wasted fetches
- Only 37 remaining for all other domains
- No per-domain fetch budget

### RC6: No recovery mechanism when SQS gate fails
**File**: `src/oda/stages/s5b_deep_synthesis.py:119`
```python
if not pack.sqs_gate_passed:
    return None
```
- Pipeline continues with degraded evidence. No retry, no fallback sources, no pack improvement attempt.

### RC7: Evidence gathered for only 1 candidate
**File**: `src/oda/pipeline.py:182`
```python
candidate = result.feasible_candidates[0]
```
- Only the first feasible candidate gets evidence. If its evidence is poor, the whole run fails.
- No fallback to candidates #2 or #3 whose topics might have better available evidence.

### RC8: SQS score has no topic-relevance signal
**File**: `src/oda/stages/s5_evidence.py:530-539` — `compute_sqs()`
- SQS is computed from: authority (domain tier) + primariness (source type) + recency + specificity − penalties
- **None of these components consider whether the article is about the candidate's topic**
- An AWS blog about EC2 Image Builder scores SQS 56 (tier-1 authority + blog primariness) for a pharma compliance candidate — the score doesn't know or care that EC2 is irrelevant to pharma
- A fishing industry report would score well (tier-3 policy, primariness 19) even in an infra candidate's evidence pack
- This means the SQS gate can pass with 12 "high-quality" but completely off-topic links

### RC9: Seed URLs are not filtered by candidate topic
**File**: `src/oda/stages/s5_evidence.py:35-139` — `_SEEDS` dict
- The seed list is keyed by `run_type` ("digital"/"physical") and `geography` ("india"/"global") only
- ALL seeds for a run_type+geo combination are fetched regardless of the candidate's focus area
- For a "digital" + "india" run, all 26 seed URLs are fetched: pharma sites, fishing sites, fintech sites, space sites, agriculture sites — even if the candidate is about infrastructure
- Each seed fetch consumes fetch budget (robots.txt + page fetch), and the outlinks from irrelevant seeds dilute the ranked pool
- Example: fetching `cmfri.org.in` (fishing research) and `isro.gov.in` (space) for a pharma candidate wastes 4+ fetch budget slots and adds irrelevant outlinks to the discovery pool

### RC10: Step 4.5 (RSS pre-population) has no topic relevance check
> **Historical**: This describes pre-change behavior. Change 2 deletes Step 4.5 and applies relevance filtering at pool ingestion. Line ranges refer to the codebase at time of analysis — update after implementation.
**File**: `src/oda/stages/s5_evidence.py:971-1031`
- Distinct from RC2 (which is about ordering/priority): even if RSS items were merged into the ranked pool, the RSS connector's relevance check (RC1) is so weak that irrelevant items would still enter the pool
- The deeper issue: there is no Jaccard or other candidate-relevance check applied to RSS items at any point before they consume evidence slots
- Phase 1/2 ranking applies Jaccard to seed-discovered links, but RSS items bypass this entirely

---

## Proposed Changes

### Change 1: Fix RSS relevance filter (RC1)

**What**: Replace substring matching with word-boundary matching and require meaningful overlap.

**Where**: `src/oda/mcp/connectors/rss.py:172-178`

**Design**:
```python
# Replace: any(tok in combined for tok in query_tokens)
# With word-tokenized matching:
#   1. Tokenize combined into word set (split on non-alnum, lowercase)
#   2. Filter query tokens: length >= 4 (drop "at", "for", "and", etc.)
#   3. Require >= 2 meaningful token matches (not just 1)
```

**Acceptance criteria**:
- No single-character or 2-3 character query tokens used for matching
- At least 2 distinct meaningful tokens must match
- AWS blog posts about infrastructure must NOT match a pharma-compliance query
- Legitimate matches (e.g., an RSS article about "pharma compliance India") still pass

**Quality impact**: Eliminates ~95% of irrelevant RSS items. Directly prevents the AWS flood.

**Risks**: May be too aggressive if candidate queries are very short. Mitigation: fall back to requiring 1 match if query has fewer than 5 meaningful tokens.

**Validation**: Unit test with real query/title pairs from observed runs.

---

### Change 2: Merge RSS items into ranked pool instead of pre-populating (RC2, RC10)

**What**: Eliminate Step 4.5 entirely. RSS items enter the same ranked pool as seed-discovered links, subject to the same relevance ranking and filtering. This also subsumes Change 13 (candidate-relevance filter for RSS) — there is no separate Step 4.5 to filter, because RSS items go through the unified ranking path.

**Architecture decision**: Option B — remove Step 4.5; apply relevance filtering at RSS-to-discovered-pool ingestion. Step 4.5 as a concept is deleted from the codebase.

**Where**: `src/oda/stages/s5_evidence.py:968-1031` (Step 4.5 — delete), and Phase 1 integration

**Design**:
- **Delete** the Step 4.5 loop (`for item, allowed_set in _rss_prebuilt:`) entirely
- After Phase 1 seed-page link discovery, inject RSS items into the `discovered` pool:
  ```python
  for item, allowed_set in _rss_prebuilt:
      canon = canonicalize_url(item.url)
      if canon in seen_canonical_urls or canon in discovered_canonicals:
          continue
      # Candidate-relevance filter (absorbs Change 13)
      rss_tokens = _tokenize(item.title + " " + (item.summary or "")[:500])
      relevance = jaccard(cand_tokens, rss_tokens)
      if relevance < 0.03:
          log.debug("[s5] rss skip low_relevance=%.3f title=%s", relevance, item.title[:50])
          continue
      discovered_canonicals.add(canon)
      tier, _ = _domain_meta(item.url)
      rank_score = relevance + _TIER_PRIOR.get(tier, 0.06)
      discovered.append((rank_score, item.url, item.title))
  ```
- The `discovered` pool is then sorted by rank_score (as before) — RSS items compete equally with seed-discovered links
- RSS summary is preserved in `_rss_prebuilt` for use as fallback text if fetch fails during Phase 2 — but only AFTER the item is ranked and selected for fetching
- Phase 2 fetching proceeds as before: iterate `discovered` by rank_score, fetch, build evidence links

**Acceptance criteria**:
- Step 4.5 code is deleted — no separate RSS pre-population path exists
- RSS items compete with seed-discovered links on relevance, not by insertion order
- RSS items with Jaccard < 0.03 to candidate are rejected before entering the pool (no fetch budget consumed)
- High-relevance RSS items rank alongside or above seed-discovered links
- Irrelevant RSS items are ranked low or filtered out
- RSS summary is still available as fallback text for items that pass ranking but fail fetch

**Quality impact**: The ranked pipeline actually runs. Evidence reflects relevance to the candidate, not RSS feed arrival order. Combined with Change 1 (connector-level filter fix), this creates a two-layer relevance filter: connector rejects obviously irrelevant items, then ranked pool rejects weakly relevant ones.

**Risks**: RSS items with vague titles may rank poorly even if their content is relevant. Mitigation: include summary text (up to 500 chars) in tokenization for Jaccard computation — RSS summaries are typically more descriptive than anchor text from seed pages.

**Validation**:
- Unit test: RSS item with relevant title+summary ranks in top 20% of discovered pool
- Unit test: RSS item with irrelevant title+summary (Jaccard < 0.03) is rejected before pool entry
- Integration test comparing evidence pack quality before/after on same candidate

---

### Change 3: Enforce domain diversity cap (RC3)

**What**: Limit evidence links to max N per domain across the entire evidence pack.

**Where**: `src/oda/stages/s5_evidence.py` — Phase 2 loop and Phase 3 loop

**Design**:
- New config: `quality_gates.evidence_pack.max_links_per_domain: int = 3`
- Maintain a `domain_link_counts: Dict[str, int]` counter during Phase 2 and Phase 3
- Before adding any evidence link, check `domain_link_counts[domain] < max_links_per_domain`
- If exceeded, skip to next candidate link

**Acceptance criteria**:
- No domain has >3 links in any evidence pack
- Evidence packs contain links from ≥4 distinct domains (for 12-link packs)
- The cap applies equally to RSS-origin and seed-origin links

**Quality impact**: Forces diversification. Even if AWS has great content, other domains get representation. Directly addresses the `min_distinct_tiers` and `min_distinct_source_types` gate requirements.

**Risks**: In niche topics, 3 links per domain may be too restrictive (e.g., only 1 domain covers the topic). Mitigation: config-driven, easy to adjust.

**Validation**: Unit test that feeds 20 links from same domain → only 3 accepted.

---

### Change 4: Add minimum SQS threshold for evidence inclusion (RC4)

**What**: Skip links with SQS below a configurable minimum when building the evidence pack.

**Where**: `src/oda/stages/s5_evidence.py` — Phase 2 evidence link addition

**Design**:
- New config: `quality_gates.evidence_pack.min_link_sqs: int = 40`
- After computing SQS for a link, reject it if below threshold
- Log rejected links for observability
- **Adaptive fallback**: if after Phase 2, `len(evidence_links) < gate.min_links` AND the threshold rejected ≥3 links, relax threshold to 30 and re-admit the best rejected links — but ONLY if re-admitting them would not violate `max_links_below_sqs_60`. Concretely: count current links with SQS < 60; only re-admit a rejected link if `current_below_60 + 1 <= gate.max_links_below_sqs_60`. This prevents the fallback from filling the pack with low-SQS links that cause a predictable gate failure.
- **Constraint conflict policy**: When the fallback exhausts all re-admittable links and the pack is still under `min_links`, accept the underfilled pack as-is. An underfilled-but-clean pack (e.g., 5 links, all SQS ≥40) is preferable to a full pack padded with irrelevant noise. The gate will likely fail on `min_links`, but Change 6 (retry) can attempt recovery via new fetches rather than lowering quality.

**Acceptance criteria**:
- No link with SQS < 40 enters the evidence pack (under normal conditions)
- Adaptive fallback kicks in only when pack is under-filled AND rejections were the cause
- Links with SQS 40-69 are included (they still contribute to diversity even if not premium)
- The gate's `max_links_below_sqs_60: 2` is now easier to satisfy

**Quality impact**: Filters out the worst noise (SQS 37 AWS items would be rejected). Raises the floor quality of every evidence pack.

**Risks**: Could reduce total link count below `min_links: 8` in niche topics. Mitigation: threshold is conservative (40), and adaptive fallback prevents under-fill.

**Validation**: Unit test verifying link rejection at threshold boundary.

---

### Change 5: Per-domain fetch budget (RC5)

**What**: Limit the number of HTTP fetches to any single domain per run.

**Where**: `src/oda/fetch.py` (SafeFetcher)

**Design**:
- New config: `fetching.max_fetches_per_domain: int = 8`
- In `SafeFetcher.fetch()`, check `fetch_count_by_domain[domain] < max_fetches_per_domain` BEFORE any fetch attempt (including before the Jina fallback path)
- If exceeded, log warning and return None — no Jina fallback either, since Jina fetches the same domain's content and would defeat the diversity goal
- The per-domain count tracks the *content* domain, not the fetch domain (i.e., a Jina fetch of `r.jina.ai/https://aws.amazon.com/...` counts against `aws.amazon.com`, not `r.jina.ai`)
- Increase `global_fetch_cap_per_run` from 80 → 120 to compensate for better distribution

**Acceptance criteria**:
- No domain consumes >8 of the global fetch budget (currently aws.amazon.com uses 31)
- Jina fallback is also blocked when domain budget is exhausted (no bypass)
- More domains get fetched overall
- Increased global cap allows deeper evidence gathering

**Quality impact**: Prevents a single noisy RSS feed from starving the entire pipeline. More diverse fetching → more diverse evidence.

**Risks**: Legitimate cases where many pages from one domain are needed (e.g., government policy site). Mitigation: 8 per domain is generous for evidence gathering.

**Validation**: Unit test simulating 20 fetches to same domain → only 8 succeed, including Jina attempts.

---

### Change 6: Evidence pack improvement retry on gate failure (RC6)

**What**: When SQS gate fails, attempt a second pass to improve the pack before finalizing.

**Where**: `src/oda/stages/s5_evidence.py` — Phase 5 (gate check)

**Design**:
- On first gate failure, diagnose which thresholds failed (log exactly which and by how much)
- If `links_sqs_gte_70 < required`: scan remaining `discovered` pool for high-tier links not yet fetched; fetch up to 5 more, replacing lowest-SQS links in the pack
- If `distinct_tiers < required` or `distinct_source_types < required`: specifically target links from underrepresented tiers/types in the remaining pool
- **Retry sources are new fetches only**: The retry scans unfetched links from the `discovered` pool. It does NOT re-admit links previously rejected by Change 4's min-SQS threshold — those were rejected for quality reasons and re-admitting them would oscillate with the adaptive fallback. The retry's value is finding new, higher-quality links that the initial pass didn't reach.
- Re-check gate after improvement pass
- If still fails: `sqs_gate_passed = False` — no soft-pass, no dual semantics. The gate is binary. If the retry can't fix it, the evidence genuinely isn't good enough.

**Acceptance criteria**:
- At least 1 retry attempt before declaring gate failure
- Retry targets the specific failing thresholds
- `sqs_gate_passed` remains a single boolean — no soft-pass field, no dual semantics
- Logging captures retry attempts, thresholds targeted, and outcomes
- Downstream consumers (`s5b_deep_synthesis.py:119`, `pipeline.py:287`) unchanged

**Quality impact**: Recovers runs that are close to passing. With Changes 1-5 and 11-13 fixing ingress quality, the retry should be needed rarely — it's a safety net, not a crutch.

**Risks**: Retry consumes additional fetch budget. Mitigation: limited to 5 additional fetches; only triggered on failure. This change should be implemented AFTER Phase 1/2 changes prove that evidence quality is fundamentally improved — if the retry fires on most runs, the ingress fixes aren't working.

**Validation**: Integration test with a pack that barely fails → retry passes. Test with hopelessly bad pack → retry fails, gate stays False.

---

### Change 7: Multi-candidate evidence gathering (RC7)

**⚠️ Product decision**: This changes which candidate gets shipped, not just evidence quality. It can bias toward "easier-to-source" ideas over "best opportunity." Requires explicit product approval before implementation. Deferred to Phase 3 — only considered after Phase 1/2 prove that evidence quality for the primary candidate is fundamentally improved.

**What**: Gather evidence for top-2 feasible candidates; ship the one with better evidence.

**Where**: `src/oda/pipeline.py:182-194`

**Design**:
- After Stage 4, gather evidence for `feasible_candidates[0]` AND `feasible_candidates[1]` (if exists)
- Compare evidence packs: prefer the one where `sqs_gate_passed=True`, or with higher mean SQS
- Continue pipeline (s5b→s6→s7→s8) with the winner
- Log the comparison result

**Acceptance criteria**:
- When candidate #1's evidence fails and candidate #2's passes, the pipeline ships #2
- When only 1 feasible candidate exists, behavior unchanged
- Evidence gathering for candidate #2 doesn't exceed the fetch budget (uses remaining budget)

**Quality impact**: Doubles the chance of producing a shippable idea per run. Currently, if candidate #1 has poor evidence, the entire run is wasted.

**Risks**: ~2x fetch budget consumption when both candidates need evidence. Mitigation: candidate #2 evidence is gathered with remaining budget, not a fresh budget. If budget is exhausted, skip #2.

**Validation**: Integration test with 2 feasible candidates where #1 fails evidence and #2 passes.

---

### Change 8: Increase default evidence link cap — DEFERRED

**⚠️ Deferred**: Do not implement until Phase 1/2 changes prove that evidence precision is fixed. The current problem is garbage-in (wrong articles), not too-few articles. Increasing volume before fixing precision wastes fetch/token budget and masks whether ingress fixes are working. Re-evaluate after 10 runs with Phase 1/2 changes.

**What (if re-activated)**: Increase `max_links` from 12 → 16 and adjust gate thresholds proportionally.

**Prerequisite data**: Phase 1/2 runs show (a) gate pass rate ≥60% AND (b) evidence diagnostic shows ranked pool has >16 relevant links available but being discarded at the max_links cap.

---

### Change 9: Published date extraction improvement — LOW PRIORITY

**What**: Improve date *detection* (not weighting) so links with actual publication dates get appropriate recency credit instead of defaulting to 5/15.

**Where**: `src/oda/stages/s5_evidence.py:758` (`_build_evidence_link`), `compute_sqs`

**Design**:
- Currently, `published_date` is extracted only from URL pattern `(\d{4}-\d{2}-\d{2})`. Many RSS items have dates in their `McpItem.published_date` field (from RSS feed), but this is lost for seed-discovered links.
- For fetched pages, also check:
  - HTML meta tags (`article:published_time`, `datePublished`, `date`)
  - Jina response's `Published Time:` header (already parsed but not passed through as `published_date` on the FetchResult)
- Store extracted date in `FetchResult.last_modified` (already used for Jina; extend to HTML meta)
- Use `last_modified` as fallback when URL date is absent in `_build_evidence_link`

**Acceptance criteria**:
- ≥70% of evidence links have a non-empty `published_date` (currently ~10%)
- Recency scoring accurately reflects actual article age
- No false dates from unrelated URL patterns

**Quality impact**: This is NOT about rewarding freshness over quality — the recency weights are unchanged. The problem is that ~90% of links get the default 5/15 recency score because the URL-pattern extractor misses dates that exist in the page metadata. A 2-week-old article and a 5-year-old article both score 5 today. This fix makes the existing recency scoring *accurate*, not more generous.

**Risks**: False date extraction from non-date HTML patterns. Mitigation: validate extracted dates (must be within last 2 years and not in the future). Low priority — implement only if Phase 1/2 diagnostic data shows date accuracy is a material gap.

**Validation**: Unit test with HTML containing meta date tags → correct extraction.

---

### Change 10: Observability and diagnostic logging

**What**: Add structured logging at critical decision points for post-run analysis.

**Where**: Throughout `s5_evidence.py`, `rss.py`, `pipeline.py`

**Design**:

First pass (always-on, INFO level):
- **Gate failure diagnosis**: When gate fails, log WHICH thresholds failed and by how much
- **Evidence pack summary**: After finalization, log link count, mean SQS, domain count, tier count
- **RSS filter stats**: Log total items received vs accepted (one line per connector)

Second pass (gated behind `DEBUG` level or config flag `evidence_diagnostics: true`):
- **Phase 2 ranked pool**: Log top-5 by rank_score with relevance + tier
- **Domain budget usage**: Log per-domain fetch counts
- Write `{output_dir}/evidence_diagnostic.json` with full ranked pool, gate results, filter stats

The diagnostic JSON is only written when `evidence_diagnostics: true` in config to avoid noisy/expensive telemetry in production.

**Acceptance criteria**:
- Every SQS gate failure is accompanied by a diagnostic log explaining exactly which thresholds failed
- First-pass logging adds ≤5 INFO lines per run (not noisy)
- Detailed diagnostics are opt-in via config or DEBUG level

**Quality impact**: Enables rapid diagnosis of future evidence quality issues without code archaeology.

**Validation**: Run pipeline → verify gate failure log includes threshold breakdown. Run with `evidence_diagnostics: true` → verify JSON file written.

---

### Change 11: Add topic-relevance component to SQS score (RC8)

**What**: SQS currently measures source quality (authority, recency, specificity) but has zero awareness of whether the content is about the candidate's topic. Add a relevance signal so that off-topic but "authoritative" links are penalized.

**Where**: `src/oda/stages/s5_evidence.py` — `compute_sqs()` and `_build_evidence_link()`

**Design**:
- Add a new scoring component: `_score_topic_relevance(candidate_tokens, text, title) -> int` (0–20 pts)
- Compute Jaccard similarity between candidate tokens and article text tokens (first 3000 chars)
- Score mapping (initial thresholds — calibrate during Phase 1 smoke check):
  - Jaccard ≥ 0.15 → 20 pts (strong topic match)
  - Jaccard ≥ 0.08 → 14 pts (moderate match)
  - Jaccard ≥ 0.04 → 8 pts (weak match)
  - Jaccard < 0.04 → 0 pts (off-topic — no credit)
- **Threshold calibration**: During Phase 1 smoke check (3 runs with `evidence_diagnostics: true`), log raw Jaccard values for every scored link alongside its human relevance label. Require a minimum of 30 labeled links (across all smoke-check runs) before making recalibration decisions — below this, sample variance is too high for stable threshold adjustment. If, with ≥30 labeled links, the thresholds above misclassify >20% (e.g., relevant articles scoring < 0.04, or irrelevant articles scoring ≥ 0.08), adjust cutoffs before Phase 2. Store calibration data in `evidence_diagnostic.json` under a `relevance_calibration` key. These thresholds are config-driven (`sqs_weights.topic_relevance_thresholds`), not hardcoded.
- This requires passing candidate tokens into `compute_sqs()`. Change signature to:
  `compute_sqs(url, title, text, published_date, candidate_tokens=None)`
  - When `candidate_tokens` is None, relevance component = 10 (neutral)
  - When provided, use the Jaccard-based score above

**Migration invariant**: All production calls to `compute_sqs` within Stage 5 (`_build_evidence_link`, RSS pool ingestion, corroboration) MUST pass `candidate_tokens`. The `None` path exists ONLY for:
  - Unit tests that test SQS sub-components in isolation (authority, recency, etc.)
  - Any future call site outside Stage 5 that doesn't have a candidate context

  To enforce this: `compute_sqs()` returns a tuple `(score, used_candidate_tokens: bool)` — True when `candidate_tokens` was provided, False otherwise. Store `used_candidate_tokens` on `EvidenceLink`. At the end of `build_evidence_digest()`, check all links in the final pack have `used_candidate_tokens=True`. See assertion policy below for enforcement behavior.

**Contract migration steps** (breaking changes from `compute_sqs` return type and `EvidenceLink` schema):
1. **`compute_sqs()` return type**: Changes from `int` → `tuple[int, bool]`. All call sites must destructure: `sqs, provenance = compute_sqs(...)`. Affected call sites: `_build_evidence_link()`, corroboration loop, any direct calls in tests.
2. **`EvidenceLink` schema** (`src/oda/schemas/evidence.py`): Add field `used_candidate_tokens: bool = False`. Default `False` ensures old serialized artifacts (existing `meta.json`, `evidence_diagnostic.json`) remain loadable — Pydantic fills the default on deserialization.
3. **Serialization paths**: `serialize_evidence_links()` in `_utils.py` — do NOT include `used_candidate_tokens` in serialized output (it's an internal provenance flag, not user-facing). `meta.json` `evidence_digest` section is unaffected (it stores aggregate stats, not per-link fields). `evidence.md` template doesn't reference per-link SQS internals.
4. **Test migration**: All direct `compute_sqs()` call sites in tests must be migrated — update return type destructuring (`int` → `tuple`) and update asserted SQS baselines per the score drift policy below. Checklist: every test file that calls `compute_sqs` directly is updated and passing.
5. **Backward compatibility**: No existing serialized artifacts break (Pydantic default handles it). No downstream consumers of `EvidenceLink.sqs` change type (still `int`). The only breaking change is the `compute_sqs()` call signature, which is internal to Stage 5.

**Assertion policy** (environment-aware):
- **Tests / CI**: Hard assertion (`assert all(link.used_candidate_tokens for link in pack.links)`). A violation means a code path bypassed the migration invariant — this is a bug that must be caught before merge.
- **Production**: Log `WARNING` with full context (`[s5] INVARIANT: {n} links scored without candidate_tokens — evidence quality degraded`), set `meta.json` flag `"invariant_violation": true`, and continue. A production crash over a provenance flag is disproportionate; the evidence pack is still usable, just potentially lower quality. **KPI hygiene**: Runs with `invariant_violation: true` are marked "degraded" and excluded from KPI pass-rate calculations — their evidence quality is not representative of the pipeline's intended behavior. This fail-open behavior should be revisited once the pipeline is stable (Phase 3+).
- Rebalance weights so total still sums to ~100:
  - Authority: 25 (was 28/22/20/12/15 by tier — reduce top slightly)
  - Primariness: 15 (was 20/19/19/18/14/13/12/9)
  - Recency: 15 (unchanged)
  - Specificity: 15 (unchanged)
  - **Topic relevance: 20 (NEW)**
  - Penalties: unchanged (deducted from total)

**Acceptance criteria**:
- An AWS EC2 blog post scores ~0 relevance for a pharma candidate → SQS drops from ~53 to ~33
- A pharma compliance article scores 15-20 relevance for a pharma candidate → SQS rises
- SQS scores are now meaningfully different between on-topic and off-topic links
- The `min_links_sqs_70` gate threshold now implicitly requires topical relevance
- Existing tests pass with `candidate_tokens=None` (controlled score drift — see note below)

**Score drift policy for `candidate_tokens=None`**: Rebalancing weights means the None-path (neutral relevance = 10) produces different absolute scores than the old weights. This is accepted — NOT score-preserving. Existing unit tests that assert specific SQS values must update their expected baselines to match rebalanced weights. The None-path is only for isolated unit tests; production always passes candidate_tokens (enforced by migration invariant above).

**Quality impact**: This is the most important structural fix. Currently, the SQS gate can theoretically pass with 12 off-topic but "authoritative" links. After this change, off-topic links are penalized 15-20 points, making it nearly impossible to pass the gate without topically relevant evidence. Directly ensures that if you're researching infra, only infra-relevant articles contribute to a passing SQS score.

**Risks**: Jaccard on short text (title+URL only) can be noisy. Mitigation: use article body text (first 3000 chars) which is available at scoring time; Jaccard on 3000 chars is much more reliable.

**Validation**:
- Unit test: compute_sqs for same URL with pharma candidate tokens vs infra candidate tokens → different scores
- Unit test: off-topic link (fishing article for infra candidate) gets relevance=0
- Unit test: on-topic link gets relevance=15-20
- Integration test: evidence pack with mixed on/off-topic links → only on-topic ones have SQS ≥70

---

### Change 12: Topic-aware seed selection (RC9)

**What**: Instead of fetching all 26 seeds for a run_type+geo, filter to seeds relevant to the candidate's focus area. This saves fetch budget and prevents irrelevant outlinks from diluting the ranked pool.

**Where**: `src/oda/stages/s5_evidence.py` — seed selection in Step 4, and new `_SEED_TOPICS` mapping

**Design**:
- Create a `_SEED_TOPICS: Dict[str, List[str]]` mapping from seed domain → list of topic tags:
  ```python
  _SEED_TOPICS = {
      "entrackr.com": ["general", "fintech", "AI"],
      "inc42.com": ["general", "fintech", "AI"],
      "cdsco.gov.in": ["pharma"],
      "cmfri.org.in": ["fishing"],
      "isro.gov.in": ["space"],
      "mnre.gov.in": ["clean_energy", "renewable_energy"],
      "icar.org.in": ["agriculture"],
      "sagarmala.gov.in": ["logistics", "infrastructure"],
      "www.npci.org.in": ["fintech", "financial_services"],
      # ... etc for all seeds
  }
  ```
- Tag `"general"` means the seed is always included (business news, general tech)
- After building the seed list (Step 4), filter to seeds where:
  - Seed has tag `"general"`, OR
  - Seed has any tag that matches the candidate's focus area(s) — derived from candidate fields
- Candidate focus area extraction: tokenize `candidate.title + candidate.pain_point`, match against `config.topics.focus_areas` list. If candidate mentions "pharma" → focus = "pharma". If no match → treat all seeds as relevant (fallback).
- Seeds not matching the topic are skipped entirely — no fetch, no robots.txt check

**Acceptance criteria**:
- For a pharma candidate: `cmfri.org.in` (fishing), `isro.gov.in` (space), `mnre.gov.in` (energy) are NOT fetched
- For a pharma candidate: `cdsco.gov.in` (pharma), `economictimes.indiatimes.com` (general), `www.rbi.org.in` (general) ARE fetched
- Fetch budget savings: ~30-50% fewer seed fetches for topic-specific candidates
- General candidates (no clear focus area) still get all seeds (no regression)

**Quality impact**: Fewer irrelevant seeds → fewer irrelevant outlinks in ranked pool → higher quality evidence → better SQS scores. Also frees up fetch budget for depth-2 traversal on relevant sources.

**Risks**: Might miss serendipitous cross-domain insights. Mitigation: always include "general" tagged seeds (business news, startup coverage); only exclude clearly off-topic sector-specific seeds.

**Tagging policy for ambiguous/multi-topic domains**:
- A domain covering multiple sectors (e.g., `economictimes.indiatimes.com`) gets tag `"general"` — always included.
- A domain with a primary sector and occasional cross-coverage (e.g., `rbi.org.in` covers fintech + some policy) gets its primary tag(s) only — do NOT add tags for incidental coverage.
- When in doubt, prefer over-inclusion (add `"general"`) over over-pruning. An unnecessary seed fetch costs ~2 budget slots; a missed relevant seed loses an entire discovery branch.
- Max 3 tags per domain. If more seem needed, it's a `"general"` source.
- **General tag audit**: When >40% of seeds are tagged `"general"`, the taxonomy is losing its filtering value. Review during KPI evaluation (20+ runs): for each `"general"` domain, check whether it actually contributed relevant evidence across multiple topic areas. If a domain only ever contributed to one topic (e.g., it's tagged general but only pharma articles passed relevance), narrow its tag.

**CI guard**: A test (`test_seed_topics_coverage`) that asserts every domain appearing in `_SEEDS` (across all run_type/geo combos) has a corresponding entry in `_SEED_TOPICS`. Test fails on CI when a new seed domain is added without topic tags — prevents silent tag drift.

**Validation**:
- Unit test: pharma candidate → seed list excludes fishing/space/agriculture domains
- Unit test: general candidate (no focus match) → all seeds included
- CI guard test: all _SEEDS domains are tagged in _SEED_TOPICS
- Integration test: topic-filtered run uses fewer fetches and produces more relevant evidence

---

### ~~Change 13~~ — ABSORBED into Change 2

Change 13 (candidate-relevance filter for RSS items) is now part of Change 2's unified architecture. Step 4.5 is deleted; the relevance filter (`jaccard < 0.03` rejection) is applied when RSS items are injected into the ranked pool in Change 2. See Change 2 design for details.

---

## Test Plan

### Unit Tests (new or modified)

1. **`test_rss_relevance_filter.py`** — new
   - Test that short tokens ("at", "for", "and") don't produce matches
   - Test that meaningful multi-token overlap produces matches
   - Test edge case: very short query (< 5 meaningful tokens)
   - Test that legitimate topic matches still pass

2. **`test_domain_diversity.py`** — new
   - Test that per-domain cap limits links to N per domain
   - Test that evidence pack with 20 links from 1 domain → only 3 accepted
   - Test config override for different cap values

3. **`test_min_sqs_threshold.py`** — new
   - Test that links below threshold are rejected
   - Test boundary: link at exactly threshold is included
   - Test that rejection is logged

4. **`test_per_domain_fetch_budget.py`** — new
   - Test SafeFetcher rejects fetches beyond per-domain limit
   - Test that other domains can still fetch when one is exhausted
   - Test interaction with global cap

5. **`test_gate_retry.py`** — new
   - Test that gate failure triggers retry pass
   - Test that retry targets correct failing thresholds
   - Test that gate remains binary (no soft-pass — `sqs_gate_passed` is True or False)
   - Test that retry doesn't exceed fetch budget

6. **`test_multi_candidate_evidence.py`** — new
   - Test that 2 candidates get evidence
   - Test that best evidence pack is selected
   - Test single-candidate fallback

7. **`test_evidence_ranking.py`** — modify existing
   - Add tests for RSS items competing in ranked pool
   - Test that high-relevance RSS items rank above low-relevance seed links
   - Test that low-relevance RSS items rank below high-relevance seed links

8. **`test_date_extraction.py`** — new
   - Test HTML meta tag date extraction
   - Test Jina date passthrough
   - Test URL date fallback
   - Test invalid/future date rejection

9. **`test_sqs_topic_relevance.py`** — new (Change 11)
   - Test `_score_topic_relevance()` with on-topic vs off-topic text
   - Test compute_sqs with `candidate_tokens=None` → neutral relevance score (unit-test-only path)
   - Test compute_sqs with pharma candidate + pharma article → relevance boost
   - Test compute_sqs with pharma candidate + AWS EC2 article → relevance=0, SQS drops ~20 pts
   - Test compute_sqs with infra candidate + fishing article → relevance=0
   - Test rebalanced weights still sum to ~100 for a "perfect" link
   - Test migration invariant: verify all `build_evidence_digest` output links were scored with candidate_tokens

10. **`test_seed_topic_filtering.py`** — new (Change 12)
    - Test `_SEED_TOPICS` mapping covers all domains in `_SEEDS` (**CI guard** — fails on missing tags)
    - Test candidate focus area extraction: "pharma" candidate → focus_areas=["pharma"]
    - Test seed filtering: pharma candidate → excludes fishing/space/agriculture seeds
    - Test seed filtering: no-focus candidate → all seeds included (fallback)
    - Test "general" tagged seeds are always included

11. **`test_rss_ranked_pool_integration.py`** — new (Change 2, absorbs Change 13)
    - Test RSS items are injected into discovered pool with correct rank_score
    - Test RSS item with Jaccard < 0.03 to candidate → rejected before pool entry
    - Test RSS item with Jaccard ≥ 0.03 → enters pool, competes with seed-discovered links
    - Test that rejected items don't consume fetch budget
    - Test that summary text improves Jaccard for vague-title items
    - Test that Step 4.5 code path no longer exists (no direct RSS-to-evidence shortcut)

### Integration Tests

12. **`test_evidence_quality_e2e.py`** — new
    - End-to-end test: given a candidate with known RSS + seed sources, verify:
      - Evidence pack has ≥2 tiers and ≥2 source types
      - No domain has >3 links
      - Mean SQS > 55
      - SQS gate passes
    - Verify topic-specific candidate gets topic-relevant evidence (not random noise)

13. **`test_pipeline_multi_candidate.py`** — modify existing (Phase 3 only)
    - Test pipeline with 2 feasible candidates where #1 fails evidence → #2 is shipped

### Regression Tests

14. Verify all 298 existing tests still pass after changes
15. Verify that evidence fetching still respects robots.txt, paywall detection, Jina fallback
16. Verify compute_sqs with `candidate_tokens=None` → neutral relevance (10 pts); update existing SQS test baselines to match rebalanced weights

---

## Instrumentation / Logging Changes

### Always-on (INFO level, ≤5 lines per run)

| Location | Log Level | Content |
|----------|-----------|---------|
| `rss.py` after filter | INFO | `[rss] {connector}: {n} items received, {m} passed filter` |
| `s5_evidence.py` final | INFO | `[s5] pack summary: {n} links, mean_sqs={m}, domains={d}, tiers={t}, types={t}` |
| `s5_evidence.py` gate fail | WARNING | `[s5] gate FAILED: sqs_70={n}/6 sqs_85={n}/2 below_60={n}/2 tiers={n}/2 types={n}/2` |
| `s5_evidence.py` seed select | INFO | `[s5] topic-aware seeds: {n}/{total} seeds selected for focus={focus_areas}` |

### Opt-in diagnostics (DEBUG level or `evidence_diagnostics: true` config flag)

| Location | Log Level | Content |
|----------|-----------|---------|
| `s5_evidence.py` Phase 2 | DEBUG | `[s5] ranked pool top-5: {[(score, domain, title[:40])]}` |
| `s5_evidence.py` RSS pool ingestion | DEBUG | `[s5] rss rejected: relevance={jaccard:.3f} title="{title[:50]}"` |
| `s5_evidence.py` SQS detail | DEBUG | `[s5] sqs={score} auth={a} prim={p} rec={r} spec={s} rel={rel} pen={pen} url={url[:60]}` |
| `s5_evidence.py` retry | DEBUG | `[s5] gate retry: fetching {n} links targeting {thresholds}` |

When `evidence_diagnostics: true`, also write `{output_dir}/evidence_diagnostic.json`:
- Gate threshold results (each threshold, actual vs required)
- Per-domain fetch counts
- RSS filter accept/reject counts by domain
- Top 20 ranked pool entries (not full dump)

---

## Rollout Plan

### Phase 1 — Local: Core topic-relevance fixes (immediate)
1. Implement Change 1 (RSS filter fix)
2. Implement Change 11 (SQS topic-relevance component)
3. Implement Change 3 (domain diversity cap)
4. Implement Change 2 (merge RSS into ranked pool — includes Change 13 relevance filter)
5. Implement Change 10 (observability — first-pass only)
6. **Smoke check** (go/no-go for Phase 2): Run 3 pipeline executions with `evidence_diagnostics: true`. Check:
   - Are evidence links topically relevant to the candidate? (human spot-check)
   - Is the ranked pipeline actually running? (evidence comes from multiple domains, not all RSS)
   - Are SQS scores higher than baseline? (mean SQS > 50)
   - At least 1 of 3 runs passes the SQS gate

### Phase 2 — Local: Budget + depth improvements
7. Implement Change 5 (per-domain fetch budget) + increase global cap to 120
8. Implement Change 12 (topic-aware seed selection)
9. Implement Change 4 (min SQS threshold with adaptive fallback)
10. **Smoke check** (go/no-go for Phase 3): Run 5 pipeline executions. Check:
    - At least 3 of 5 runs pass the SQS gate
    - Mean SQS > 55
    - Compliance: no domain consumes >8 fetches (validates limiter is active, not a quality gate)

### Phase 3 — Local: Recovery + product decisions (only after Phase 1+2 validated)
11. Implement Change 6 (gate retry) — only if Phase 2 shows near-miss gate failures
12. Implement Change 9 (date extraction) — only if diagnostic data shows date is a gap
13. Evaluate Change 7 (multi-candidate) — product decision, needs explicit approval
14. Evaluate Change 8 (increased caps) — only if diagnostic data shows volume is a bottleneck

### KPI evaluation (after all implemented phases)
Run 20+ pipeline executions. Measure all Stage 5 success criteria from the top of this spec. This is the real evaluation — the per-phase smoke checks only gate implementation progression.

### Phase 4 — AWS deployment (NOT in scope for this spec)
- All changes are local/app-code only; no AWS infra changes needed
- Config changes to `oda_config.yaml` deploy naturally with code
- New config fields have safe defaults (backward-compatible)

---

## Implementation Order (suggested)

### Phase 1 — implement together, validate as a batch
1. **Change 1** (RSS filter fix) — highest impact, lowest risk, standalone
2. **Change 11** (SQS topic-relevance) — structural fix to scoring, high impact
3. **Change 3** (domain diversity cap) — high impact, standalone
4. **Change 2** (merge RSS into ranked pool, includes Change 13 relevance filter) — high impact, depends on Change 1
5. **Change 10** (observability, first-pass) — implement alongside 1-4

### Phase 2 — implement together, validate as a batch
6. **Change 5** (per-domain fetch budget) — medium impact, standalone
7. **Change 12** (topic-aware seed selection) — medium impact, standalone
8. **Change 4** (min SQS threshold) — medium impact, standalone

### Phase 3 — data-driven, implement only if justified
9. **Change 6** (gate retry) — only if Phase 2 shows near-miss failures
10. **Change 9** (date extraction) — only if diagnostic data shows date is a material gap
11. **Change 7** (multi-candidate evidence) — product decision, needs explicit approval
12. **Change 8** (increased caps) — only if evidence volume proves to be the bottleneck

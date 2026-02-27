# .claude/specs/04B_REFERENCE_TRAVERSAL_AND_CORROBORATION.md — Feature 04B: Reference Traversal + Corroboration + Better Ranking

## Context
Feature 04A implemented Stage 5 as a deterministic, safe-fetching Evidence Digest:
- seed fetch → link extraction → pre-fetch ranking (Jaccard over anchor+URL path) → fetch top links → compute SQS (authority/primariness/recency/specificity - penalties)
- `EvidencePack` already includes traversal counters (`refs_followed_total`, `refs_skipped_total`, `max_depth_reached`) but 04A leaves them at 0.

This spec extends Stage 5 to:
1) follow a small number of high-value references from fetched evidence pages (depth-limited)
2) add a deterministic corroboration component into SQS
3) improve ranking by combining relevance + priors + RVS

All work remains **offline-testable**: no live HTTP in tests.

---

## Goal
Improve evidence quality and reduce “opinion-only” links by (a) selectively following primary sources and (b) rewarding cross-source confirmation.

---

## Non-goals
- No MCP ingestion (separate feature)
- No LLM summarization or semantic matching
- No deep crawling; traversal is strictly limited
- No changes to output UX/artifact set (still the same markdown files)

---

## Terminology
- **Seed page**: a curated discovery page (e.g., a homepage / trending page). Seed pages are fetched only to extract outbound links; they are not included as evidence links.
- **Evidence link**: a fetched candidate-relevant page that becomes an `EvidenceLink` in `EvidencePack.links`.
- **Reference link**: an outgoing link discovered from an evidence link’s HTML.
- **Depth**:
  - depth 0: seed page fetches
  - depth 1: evidence links (the first “real” evidence pages)
  - depth 2: reference links followed from evidence pages

---

## Requirements

### R0 — Persist extracted outlinks (cheaper long-term)
Stage 5 discovery and depth-2 traversal depend on outbound links from HTML. In 04A, `SafeFetcher.fetch(...)` returns `raw_html` only on cache misses; cache hits do not re-download HTML.

To avoid re-fetching (and to prevent discovery/traversal from collapsing after the first run), persist **extracted outlinks** in the canonical source store.

Implementation requirement:
- On cache miss (live fetch), extract outlinks via `extract_links(raw_html, base_url)`.
- Store a compact representation (e.g., JSON) in the source store record for the canonical URL, e.g. `outlinks_json` containing `[(url, anchor), ...]`.
- On cache hit, load `outlinks_json` and make it available to Stage 5 even when `raw_html==""`.

Constraints:
- Do **not** store full raw HTML in SQLite (too large, expensive over time).
- Cap stored outlinks per page (e.g., 200) to bound DB growth.
   - Implementation detail: avoid taking the “first 200 links in DOM order” blindly, since many pages have nav/header/footer boilerplate early.
   - Apply the cap **after** extraction plus basic filtering (scheme http(s), non-empty href, optional same-host deprioritization), so the stored set is less dominated by menus.
   - Future improvement (non-blocking): consider a “max N links per domain” pass before the final cap to reduce repeated social/share links.

Outcome:
- Seed discovery works on cache hits.
- Depth-2 traversal works on cache hits without extra HTTP.

### R1 — Reference traversal limits (hard caps)
Add depth-limited traversal, gated by config.

When `reference_traversal.enabled=true`, Stage 5 may follow references with:
- `max_depth = 2`
- `max_follow_links_per_document = 3` (per evidence document)
- Global fetch cap still applies (`config.fetching.global_fetch_cap_per_run`)

Stage 5 must set:
- `EvidencePack.refs_followed_total`: count of reference links actually fetched (depth 2)
- `EvidencePack.refs_skipped_total`: count of reference links **considered** but not fetched due to caps/filters/cooldown/robots/paywall
- `EvidencePack.max_depth_reached`: max depth of evidence links included in the pack (0/1/2)

**What counts as a “considered” reference link?**
- A link extracted from a depth-1 evidence page’s outbound link set (from `raw_html` on cache miss, or from persisted `outlinks_json` on cache hit; see R0).
- It must be `http(s)`.
- Its canonical URL must not equal the parent’s canonical URL (no self-link).
- Its canonical URL must not already be in the run’s `seen_canonical_urls`.

**When does `refs_skipped_total` increment?** For each *considered* link that is not fetched, increment by 1 for exactly one of:
- `below_min_rvs`: `rvs < min_rvs_to_follow`
- `per_doc_cap`: link would exceed `max_follow_links_per_document` for that parent
- `global_cap`: global fetch cap reached before attempting this link
- `safe_fetcher_skip`: fetch attempted but `SafeFetcher.fetch(...)` returned `None` (robots/paywall/cooldown/error)

**What does NOT increment `refs_skipped_total`?**
- Non-`http(s)` links (filtered before “considered”)
- Self-links and duplicates/already-seen links (filtered before “considered”)
- When traversal is disabled (`reference_traversal.enabled=false`) or blocked by `require_feasibility_pass` (we treat refs as “not considered” and leave skipped=0)

Notes:
- Traversal must be **best-effort**. If caps prevent reaching 8 links, return a partial pack with `sqs_gate_passed=false` (existing 04A behaviour).


### R2 — Reference Value Score (RVS)
Compute a deterministic **Reference Value Score** for each discovered outgoing link.

RVS is used only for *which references to follow* (depth 2), not for SQS directly.

#### RVS inputs
For each outgoing link `(url, anchor_text)` extracted from an evidence document:
- `url` (canonicalized)
- `anchor_text`
- `parent_url` (the evidence doc it was found in)

#### RVS scoring (deterministic)
Compute RVS in $[0, 100]$ using only URL + anchor text:

Positive signals:
- **Primary-source type bonus** (based on domain/type priors, same map as 04A `_DOMAIN_META`):
  - `policy`, `dataset`, `research`, `repo`: +30
  - `blog`, `news`: +12
  - `forum`, `marketplace`: +5
- **Numbers present** (anchor text contains a number token like `42%`, `50000`, `₹` etc.): +15
- **URL pattern looks like a report/paper/dataset** (path contains one of: `pdf`, `report`, `whitepaper`, `dataset`, `paper`, `arxiv`, `gov`, `tender`, `budget`, `notification`): +10

Negative signals:
- **Likely opinion/repost** (anchor contains phrases like `opinion`, `thoughts`, `my take`, `thread`, `discussion`, `repost`): -15
- **Social/share/utm-y links** (domain is a known social or URL path contains `share`, `intent`, `tweet`): -25

Clamp to $[0, 100]$.

#### Follow rule
For each fetched evidence document at depth 1:
- Extract outgoing links.
- Compute RVS for each.
- Filter out self-links (same canonical URL) and links already seen in this run.
- Follow at most `max_follow_links_per_document` links with highest RVS, **only if** `rvs >= min_rvs_to_follow`.


### R3 — Corroboration scoring (SQS component)
Add a deterministic corroboration bonus based on repeated *numeric claims* across distinct domains.

#### Claim signature extraction
For each fetched evidence page:
- Extract all numeric tokens using a regex like `\d[\d,\.]*%?`.
- For each numeric token, build a **claim signature**:
  - normalized number string (strip commas, keep `%`)
  - a small keyword set from a window around the number in `text_content` (e.g., 6 tokens before/after; normalize via the same tokenization used in 04A)
  - keep only signatures with at least 2 keywords

This is deterministic, no embeddings.

#### Corroboration bonus assignment
After Stage 5 has collected its current `EvidenceLink` list (depth 1 + depth 2):
- Group claim signatures by number string.
- For each group, find claim signatures that have Jaccard(keyword_set) ≥ `corroboration.min_keyword_overlap` across **different domains**.
- If at least 2 distinct domains corroborate the same number+keywords, award bonus points.

Bonus rules:
- Define a **corroboration hit** as: a single claim signature on a link (number + keyword set) that matches a claim signature on a different domain with Jaccard(keyword_set) ≥ `corroboration.min_keyword_overlap`.
- Bonus is **additive per hit**: `bonus = min(max_bonus_per_link, hits * corroboration_bonus_per_hit)`.
- A single claim signature contributes **at most 1 hit per link**, even if corroborated by 3+ distinct domains.
- Corroboration does **not** create new links; it only adjusts SQS.


### R4 — Better ranking (beyond simple Jaccard)
Replace/augment the 04A “discovered link” ranking with a deterministic composite score.

#### Depth-1 (from seeds)
Compute a `rank_score` for each discovered link:
- `relevance = jaccard(candidate_tokens, link_tokens(anchor+urlpath))` in $[0,1]$
- `tier_prior` based on domain tier: tier1=+0.20, tier2=+0.12, tier3=+0.10, tier4=+0.06, tier5=+0.04

Rationale: tier-5 marketplaces are often listings/SEO; tier-4 forums can contain direct buyer pain but lower authority. Both are low-quality vs tiers 1–3, but marketplaces should not outrank forums by default.

Then:
- `rank_score = relevance + tier_prior`

Sort by `rank_score desc`.

#### Depth-2 (references)
Depth-2 traversal uses RVS first (R2). When multiple depth-2 candidates share the same RVS, break ties by:
- relevance (same Jaccard method), then
- tier prior


### R5 — Config additions
Extend config models + YAML to control traversal + corroboration.

**Reconcile with existing YAML:** `config/oda_config.yaml` already has a top-level `reference_traversal:` block including `require_feasibility_pass`. 04B must model that field so it is not ignored.

Add to `src/oda/config.py`:

```python
class ReferenceTraversalConfig(BaseModel):
   enabled: bool = True
   max_depth: int = 2
   max_follow_links_per_document: int = 3
   # Existing YAML field; keep for backwards compatibility / safety.
   require_feasibility_pass: bool = True
   # New in 04B: threshold for following a reference.
   min_rvs_to_follow: int = 55

class CorroborationConfig(BaseModel):
   enabled: bool = True
   min_keyword_overlap: float = 0.35
   corroboration_bonus_per_hit: int = 5
   max_bonus_per_link: int = 15
```

And add to `OdaConfig` (top-level, matching YAML style):

```python
class OdaConfig(BaseModel):
   ...
   reference_traversal: ReferenceTraversalConfig = Field(default_factory=ReferenceTraversalConfig)
   corroboration: CorroborationConfig = Field(default_factory=CorroborationConfig)
```

Update `config/oda_config.yaml` (optional; defaults OK):
- keep existing `reference_traversal.require_feasibility_pass`
- add `reference_traversal.min_rvs_to_follow` when you want to tune behaviour
- add a new top-level `corroboration:` block when you want to tune corroboration thresholds


### R6 — Stage 5 integration points
Update `src/oda/stages/s5_evidence.py`:

0) **Depth-2 inclusion policy (explicit):** any reference (depth-2) page that is successfully fetched becomes an `EvidenceLink` and is appended to `EvidencePack.links`.
   - Seeds (depth 0) are never included as evidence.
   - Depth-2 links **count toward** `quality_gates.evidence_pack.max_links` and all gate thresholds.
   - Motivation: depth-2 is how we pull primary sources (policy/datasets/papers) into the final pack, not just for corroboration.

1) Introduce a small “run state” structure:
   - `seen_canonical_urls: set[str]`
   - `refs_followed_total`, `refs_skipped_total`, `max_depth_reached`

2) While fetching each depth-1 evidence page, retain its `raw_html` for link extraction in step 3.

   **Outlinks source:** outbound links for a fetched page must come from either:
   - `raw_html` (cache miss), OR
   - persisted `outlinks_json` from the source store (cache hit) (see R0).

   If neither is available, treat it as “no extracted refs” (no refs are *considered*, so `refs_skipped_total` does not change).

   Apply the same outlinks-source rule to **seed pages** during discovery:
   - On cache miss, extract links from `raw_html` and persist outlinks (R0).
   - On cache hit, load persisted outlinks and discover candidate links without re-fetching HTML.

**Traversal ordering (explicit): breadth-first.**
3) Fetch depth-1 evidence links first (from seeds) until either:
   - `len(pack.links) == gate.max_links`, OR
   - discovered depth-1 links are exhausted, OR
   - global fetch cap is reached.

4) If traversal is enabled and `max_depth >= 2`, do a second pass to follow depth-2 references:
   - For each depth-1 evidence link, obtain its outgoing links using the outlinks source rules in step 2, then compute RVS.
   - Apply the “considered” / “skipped” semantics in R1.
   - Select which links to follow using a **balanced** strategy:
     - For each parent doc, keep its refs sorted by RVS desc (then relevance/tier prior).
     - Iteratively pick at most 1 ref per parent per round (highest remaining), until `max_follow_links_per_document` per parent and `gate.max_links` overall.

   **Stop condition:** stop fetching immediately once `len(pack.links) == gate.max_links`.

5) Implement corroboration as a final pass:
   - compute claim signatures per fetched link
   - compute per-link corroboration bonus
   - adjust each link’s SQS (clamp to 0..100)

6) Re-check the evidence gate **after** corroboration and return the final pack.

7) `require_feasibility_pass` behaviour:
   - Model and parse `config.reference_traversal.require_feasibility_pass` from YAML (R5).
   - Implement as defense-in-depth:
     - If `require_feasibility_pass==true` and `candidate.status != "active"` or `candidate.kill_reason` is non-empty, skip depth-2 traversal.
     - In this “guard-blocked” case, treat refs as **not considered** (leave `refs_skipped_total` unchanged).
   - In the normal pipeline, Stage 5 should only be invoked on feasible candidates anyway, so this is typically a no-op.

   Decision: **Option A** — implement the guard using `Candidate.status` and `Candidate.kill_reason`.
   - In this repo, those fields already exist with safe defaults (see `src/oda/schemas/candidate.py`), so 04B does **not** require a schema change.


### R7 — Logging + meta
No schema change required.

Stage 5 logs (info-level):
- number of depth-1 links fetched
- `refs_followed_total`, `refs_skipped_total`, `max_depth_reached`
- gate pass/fail summary (already exists)

`meta.json` already captures these via `EvidencePack` → `EvidenceDigestStats`.

---

## Edge cases
- Seed fetch returns no HTML or no outbound links → return empty pack (gate fails).
- Reference candidates exceed cap → select top-K by RVS, count remaining as skipped.
- Global cap reached mid-traversal → stop immediately; return partial pack.
- Canonicalization collisions: treat canonical URL as unique key; do not fetch duplicates.
- If corroboration enabled but no numeric tokens are found → no bonus.
- Cache hit with no persisted outlinks → treat as “no extracted refs” (no refs considered; no skipped increment).

---

## Implementation sketch (deterministic)
- Add `compute_rvs(url, anchor, parent_url, meta_map) -> int`.
- Add `extract_claim_signatures(text) -> list[(number, keyword_set)]`.
- Add `apply_corroboration_bonus(links) -> links`.
- Wire traversal into the existing loop over discovered links.

SQLite note (migration):
- `outlinks_json` is a new column on the existing `sources` table.
- Ensure `SourceStore` performs a lightweight startup migration, e.g. `ALTER TABLE sources ADD COLUMN outlinks_json TEXT` guarded so it’s safe to run when the column already exists.

---

## Test plan (must be deterministic, no sockets)
Add/update tests in `tests/test_s5_evidence.py`:

1) `test_reference_traversal_respects_depth_and_per_doc_cap`
   - Mock `SafeFetcher.fetch` to return:
     - seed HTML with 2 evidence links
     - each evidence link HTML contains 5 outgoing refs
   - Configure traversal: max_follow_links_per_document=3
   - Assert:
     - number of depth-2 fetch attempts per evidence doc ≤ 3
     - `refs_followed_total` equals number of ref pages actually returned
     - `refs_skipped_total` increments for refs beyond cap
       - at least 1 known reference URL appears in `pack.links` (depth-2 links are included as `EvidenceLink`s)
       - `len(pack.links) <= quality_gates.evidence_pack.max_links`
       - `max_depth_reached == 2` when any reference (depth-2) link is included

      Add-on assertion for R0:
      - Make one depth-1 evidence page return `from_cache=True` with no `raw_html`, but with persisted outlinks available (test double).
      - Assert depth-2 traversal still considers/follows refs for that parent without performing extra HTTP.

2) `test_reference_traversal_disabled_keeps_counters_zero`
   - `reference_traversal.enabled=false`
   - Assert counters remain 0 and `max_depth_reached` is 1 if any depth-1 evidence links exist (else 0)

3) `test_rvs_scores_primary_source_higher` (unit test of `compute_rvs` directly)
   - Call `compute_rvs` with two URLs: one on a `policy`/`research` domain, one on a `forum` domain; same anchor text.
   - Assert the primary-source URL scores strictly higher.
   - Also assert a URL with a numeric anchor (`"42% reduction"`) scores higher than the same URL with a plain anchor (`"read more"`).

4) `test_corroboration_bonus_awarded_for_matching_numeric_claims`
   - Two different domains include the same numeric token (e.g., `42%`) with overlapping keywords
   - Assert final SQS is higher than baseline for those links and remains clamped ≤ 100.

5) `test_corroboration_no_bonus_for_same_domain_only`
   - Same numeric claim repeats but only within one domain
   - Assert no bonus.

Acceptance criteria:
- No test requires network.
- Traversal counters are correct.
- Corroboration affects SQS only when rules trigger.
- Gate evaluation uses the final SQS values.


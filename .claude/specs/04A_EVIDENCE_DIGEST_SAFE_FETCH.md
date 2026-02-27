# .claude/specs/04A_EVIDENCE_DIGEST_SAFE_FETCH.md — Feature 04A: Evidence Digest (Safe Fetch + Source Cache + SQS Gate)

## Goal
Implement a real Stage 5 (`build_evidence_digest`) that produces an evidence-backed `EvidencePack` by:
- safely fetching a small number of web documents (no aggressive crawling)
- caching results in a canonical source store (SQLite)
- scoring sources with SQS and enforcing the PRD evidence-pack gates

This 04A feature deliberately does **not** implement reference traversal or sophisticated relevance ranking beyond a pinned, simple heuristic.

This feature is the first step that introduces **real HTTP fetching** and **persistent caching**.

---

## Context / Current State
- Stage 5 is currently stubbed and returns 8 hardcoded links: `src/oda/stages/s5_evidence.py`.
- The config YAML already contains sections for fetching, cache TTLs, reference traversal, and SQS weights/penalties: `config/oda_config.yaml`.
- The pydantic config models in `src/oda/config.py` currently do **not** represent all of those sections; implementation must add the minimal config surface required by this spec.
- Schemas already support evidence + stats:
  - `EvidencePack` fields: links, gate boolean, cache hit/miss counts, domain counts, ref traversal counters.
  - `meta.json` already has `evidence_digest` and `cache_and_fetch_stats` sections.

---

## Non-goals
- No MCP ingestion (MCP-first policy is a later feature; Stage 5 will be HTTP-only in this feature).
- No LLM summarization (gists/why-it-matters can be simple heuristic strings for now).
- No PDF generation or email sending.
- No deep crawling, paywall bypassing, or authentication.
- No full “crawler framework” (keep it simple, safe, and testable).
- No reference traversal (depth-limited following) in 04A.
- No corroboration scoring beyond a fixed value in 04A.

---

## Requirements

### R1 — Canonical URL normalization
Implement `canonicalize_url(url: str) -> str` with stable normalization:
- Lowercase scheme + hostname
- Remove URL fragments (`#...`)
- Strip common tracking params (at minimum `utm_*`, `ref`, `ref_src`, `gclid`, `fbclid`)
- Sort remaining query params
- Remove default ports (80/443)

Output of canonicalization must be deterministic.

### R2 — Canonical Source Store (SQLite)
Implement a SQLite-backed source store at `config.app.source_store.path`.

Minimum record model (can be one table):
- `canonical_url` (PRIMARY KEY)
- `original_url` (last seen raw URL)
- `domain`
- `fetched_at` (unix seconds)
- `status_code`
- `etag` (nullable)
- `last_modified` (nullable)
- `content_hash` (nullable)
- `content_type` (nullable)
- `title` (nullable)
- `text_content` (nullable; extracted plain text)

Notes:
- Use stdlib `sqlite3` (no ORM required).
- Store creation/migrations should be automatic on first run.

### R3 — TTL-based cache behavior
- For a canonical URL, if the cached record is younger than its TTL, treat as a cache hit and do not refetch.
- TTL selection must be deterministic; initial mapping can be based on domain and/or source_type.
- TTL values must be configurable via the YAML config (`cache.ttls.*`).

### R4 — Safe HTTP fetching (PRD rules)
Implement a minimal safe fetcher with the following controls (from config):
- Per-domain concurrency = 1
- Global fetch cap per run (hard stop)
- Random jitter between requests (min/max seconds)
- Exponential backoff on 429/403 with domain cooldown
- Timeouts
- Optional robots.txt respect (do not fetch disallowed URLs when enabled)
- Conditional GET (If-None-Match / If-Modified-Since) when enabled

Robots policy (when `respect_robots_txt=true`):
- Fetching `/robots.txt` counts as an HTTP request and must count against the global fetch cap.
- Cache robots.txt per-domain with a short TTL (e.g. 24h) to avoid repeated fetches.

Constraints:
- Never attempt to bypass paywalls or access controls.
- If a source appears paywalled and `allow_paywalled_sources=false`, skip it.

### R5 — Seed sources (pinned for 04A)
Stage 5 must start from a deterministic, curated list of seed URLs.

04A seed URL policy:
- Seed URLs are a small hardcoded map in `s5_evidence.py` keyed by `run_type` and (optionally) `candidate.geography`.
- Keep the list small (e.g. 6–12 total) to reduce fetch risk.

Examples (illustrative, not exhaustive):
- Tier 1: Anthropic research, OpenAI blog, DeepMind blog, GitHub Trending, HN front page
- Tier 3 (India): Entrackr, Inc42, RBI press releases, MeitY

Note: moving seeds into config is a later refinement; 04A prioritizes correctness + safety.

### R6 — Candidate-conditioned relevance ranking (pinned algorithm for 04A)
Stage 5 must rank extracted links using a simple deterministic keyword-overlap score.

Important constraint (explicit):
- Ranking happens **before fetching target pages**.
- Therefore ranking signals are limited to what is available on the seed page:
  - anchor text
  - the target URL (including path segments)
  - (optional) surrounding snippet text on the seed page if readily available
  - not the target page body content

Algorithm:
- Build a candidate token set from: `title`, `pain_point`, `why_now`, `buyer`, `wedge`.
- Normalize tokens:
  - ASCII fold via NFKD encode/decode (same approach as Feature 02 slugify)
  - lowercase
  - split on non-alphanumerics
  - drop tokens shorter than 3 chars
  - drop a fixed stopword set (small English list, embedded in code)
- For each discovered URL, compute a document token set from anchor text + URL path segments.
- Score = Jaccard similarity: $|A \cap B| / |A \cup B|$.

Selection:
- Fetch discovered links in descending score order.
- Stop when either:
  - you have collected `config.quality_gates.evidence_pack.max_links` links, OR
  - the global fetch cap is reached.

Fetch-cap shortfall behavior:
- If the global fetch cap is reached before collecting `min_links`, return the partial pack.
- Set `sqs_gate_passed=False` and do not raise an error.

Definition of “evidence pack is full” in 04A:
- It means `links == max_links` (do not early-exit at `min_links`).

### R7 — SQS scoring and evidence-pack gates
Implement a deterministic SQS scorer (no LLM):
- Use the PRD weights and penalties (config-driven).
- Provide reasonable heuristics for each component:
  - Authority: tier/domain mapping
  - Primariness: policy/research/dataset/repo > news > forum
  - Recency fit: prefer recent docs for fast-moving topics
  - Specificity: + points if page contains numbers/pricing/benchmarks

  04A simplification:
  - Corroboration is set to 0 for all links (do not attempt cross-document claim matching in 04A).

Stage 5 must enforce the evidence-pack gates (from `config.quality_gates.evidence_pack`):
- total links between 8 and 12
- ≥6 links SQS ≥ 70
- ≥2 links SQS ≥ 85
- ≤2 links SQS < 60
- ≥2 distinct tiers and ≥2 distinct source types

Set `EvidencePack.sqs_gate_passed` accordingly.

### R8 — Populate `EvidenceLink` fields without LLM
For each shipped `EvidenceLink`:
- `url`: canonical URL
- `title`: from HTML `<title>` if available; else fallback to URL
- `gist`: short snippet derived from first N chars of extracted text OR a deterministic sentence based on matched keywords
- `why_it_matters`: deterministic template referencing candidate fields (e.g. "Supports pain point: …")
- `tier` and `source_type`: derived from domain rules (config or hardcoded mapping in v1)
- `from_cache`: true if TTL hit and no fetch performed

HTML → plaintext extraction (stdlib-only):
- Use `html.parser` (or `HTMLParser`) to strip tags and collect visible text.
- Unescape HTML entities via `html.unescape`.

### R9 — Stats and bookkeeping
Stage 5 must update:
- `EvidencePack.cache_hits`, `EvidencePack.cache_misses`
- `EvidencePack.fetch_count_by_domain`

Pipeline/meta must reflect:
- `meta.evidence_digest.*` based on the pack
- `meta.cache_and_fetch_stats.http_fetches_total` consistent with misses/fetches

---

## Acceptance criteria
- Stage 5 produces an `EvidencePack` with 8–12 links and correct `EvidenceLink` fields (no hardcoded stub URLs).
- Evidence gates are enforced and `sqs_gate_passed` reflects the gate result.
- Cache behavior works:
  - first run fetches (misses)
  - second run within TTL produces cache hits and fewer/no HTTP fetches
- Safe fetching constraints are enforced (caps, jitter/backoff, per-domain serialization).
- No tests require live internet access.

---

## Files changed (expected)
- `src/oda/stages/s5_evidence.py` — replace stub evidence pack with real implementation
- `src/oda/config.py` — add minimal config models/fields to access `fetching`, `cache.ttls`, `reference_traversal`, and SQS settings
- `src/oda/source_store.py` (new) — SQLite store + URL canonicalization
- `src/oda/fetch.py` (new) — safe fetcher (urllib-based)
- `tests/test_source_store.py` (new) — unit tests for canonicalization + TTL cache reads/writes
- `tests/test_fetch.py` (new) — unit tests for conditional get / backoff behavior using mocks
- `tests/test_s5_evidence.py` (new) — Stage 5 pack construction using mocked HTTP responses (no threads, no sockets)

---

## Test plan

### Unit tests (no network)
1) `test_canonicalize_url_strips_utm_and_fragment`
2) `test_source_store_round_trip_sqlite`
3) `test_ttl_cache_hit_vs_miss`
4) `test_unique_domain_fetch_counting`
5) `test_sqs_gate_passes_happy_path` — a constructed link set passes gates
6) `test_sqs_gate_fails_when_thresholds_not_met` — e.g. fewer than 6 links have SQS ≥ 70

### Mocked-fetch integration test (no external internet)
Use `unittest.mock` to patch the fetch layer (e.g. `urllib.request.urlopen` or an internal `fetch_url()` function) so URLs return deterministic HTML without binding ports.

Test scenario:
- Provide a seed HTML page with a stable set of outbound links.
- Provide 8–12 target pages with stable `<title>` and body text.
- Run `build_evidence_digest(candidate, ctx)` twice:
  - first call produces cache misses and `from_cache=False`
  - second call (within TTL) produces cache hits and `from_cache=True`

Assert:
- returned links count is within 8–12
- cache hit/miss counters behave as expected
- `fetch_count_by_domain` increments correctly
- `sqs_gate_passed` is correct for both a passing and failing mocked corpus

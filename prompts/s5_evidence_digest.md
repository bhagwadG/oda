# Stage: evidence_digest

## Purpose
Fetch, cache, and summarize evidence for the top candidate. Produce an EvidencePack
with 8–12 high-SQS links. This is the ONLY stage that may do web fetching.

## Inputs
- `Candidate` from s4_feasibility_check
- Canonical source store (SQLite cache)
- Config: fetching, cache TTLs, quality_gates.evidence_pack, reference_traversal

## Outputs
- `EvidencePack` — validated against schema including SQS gate results

## Fetch rules (hard)
- Per-domain concurrency = 1
- Global fetch cap = config.fetching.global_fetch_cap_per_run
- Jitter 3–12s between requests
- Exponential backoff on 429/403
- Prefer MCP connectors (config.mcp.connectors) over HTTP
- Never bypass paywalls

## SQS gates (hard)
- 8–12 links total
- ≥6 with SQS ≥ 70
- ≥2 with SQS ≥ 85 (primary sources)
- ≤2 with SQS < 60
- ≥2 tiers, ≥2 source types

## Reference traversal
- max_depth=2, max_follow_links_per_doc=3
- Only follow if Reference Value Score (RVS) is high
- Log refs_followed_total, refs_skipped_total, max_depth_reached

## TODO: implement prompt + fetcher
Replace this file with real fetch + summarization logic. Use MCP connectors first,
fall back to HTTP. Store results in canonical source store with TTL logic.

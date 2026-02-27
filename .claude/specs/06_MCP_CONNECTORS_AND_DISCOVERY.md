# Feature 06 — MCP-First Ingestion (Allowlist) + Dynamic Discovery (Suggest-Only)

**Owner**: @Claude
**Status**: SPEC-REVISED-7

## 1) Goal

Implement MCP-first *read-only* ingestion in the **Evidence Digest** step (Stage 5) using allowlisted connectors, with safe fallback to direct HTTP fetch.

Also implement **dynamic MCP discovery** as *suggest-only*: discovery can propose new connectors, but runtime must use only the explicitly allowlisted connectors in `config/mcp_allowlist.yaml`.

This feature operationalizes PRD §§5E + 5I and the repo contract in `CLAUDE.md` §6A/6B.

### How MCP fits into the pipeline

MCP connectors do **not** replace HTTP fetching — they expand the starting seed set. The pipeline always runs both layers:

```
Layer 1 — MCP seeds (new):   RSS feeds / HN stories / PH items  ──┐
                                                                    ├──► seed_urls set
Layer 2 — HTTP seeds (existing):  _SEEDS[run_type][geography]    ──┘
                                        │
                                        ▼
                              SafeFetcher (HTTP fetch, TTL cache,
                              traversal, SQS ranking) — unchanged
```

Sources with no MCP connector (e.g., `entrackr.com`, `inc42.com`) continue to be reached via `_SEEDS` HTTP fetching as before. MCP connectors add more starting points; they do not gate or replace any existing path.

### Non-goals
- No changes to Stage 1–4 and Stage 6–7 LLM prompting.
- No PDF generation or email delivery (Feature 07).
- No AWS deployment work (Feature 08).
- No write-enabled MCP tools in V1.

---

## 2) Product / Policy Requirements (Must Hold)

### 2A) Read-once rule
- All MCP calls must occur inside Stage 5 (Evidence Digest).
- No other stage may make network calls (MCP or HTTP).

### 2B) MCP preference policy
- If `mcp.enabled=true` and at least one connector is active, Stage 5 expands its seed set with MCP-returned URLs before running SafeFetcher.
- If `mcp.enabled=false`, Stage 5 runs unchanged — only `_SEEDS` HTTP fetching.
- If a connector fails or returns zero items, the pipeline continues without it; the `_SEEDS` fallback always runs regardless.

### 2C) Safety + permissions
- Default: read-only connectors only.
- Reject connector with `read_only: false` unless `mcp.allow_writes=true` (must remain `false` in V1).
- V1 supports **no-credentials** connectors only. If an allowlist entry sets `requires_credentials: true`, it must be rejected unless `mcp.allow_connectors_requiring_credentials=true` (must remain `false` in V1).
- Runtime may only use connectors listed in `config/mcp_allowlist.yaml`.

---

## 3) Technical Design

### 3A) New module: `src/oda/mcp/`

**New files**
- `src/oda/mcp/__init__.py`
- `src/oda/mcp/types.py` — `McpItem`, `McpConnector` Protocol, `McpRegistry` dataclass
- `src/oda/mcp/allowlist.py` — load + validate `config/mcp_allowlist.yaml`; return `McpRegistry`
- `src/oda/mcp/registry.py` — construct enabled connector objects from parsed allowlist
- `src/oda/mcp/discovery.py` — `run_discovery()` for `oda mcp discover`
- `src/oda/mcp/connectors/__init__.py`
- `src/oda/mcp/connectors/rss.py`
- `src/oda/mcp/connectors/hackernews.py`
- `src/oda/mcp/connectors/producthunt.py`

**Modified files**
- `src/oda/stages/s5_evidence.py` — integrate MCP seed expansion
- `src/oda/schemas/evidence.py` — add `mcp_calls_total`, `mcp_cache_hits`, `mcp_failures_by_connector` to `EvidencePack`
- `src/oda/pipeline.py` — extend `_build_meta()` to copy MCP counters from `pack` into `CacheFetchStats`
- `src/oda/config.py` — add `McpDiscoveryConfig`; extend `McpConfig` with `allowlist_path` + `discovery`
- `src/oda/cli.py` — add `mcp` command group with `discover` subcommand
- `config/oda_config.yaml` — add `allowlist_path` key to `mcp:` block
- `config/mcp_allowlist.yaml` — add `requires_credentials`, `api_domains`, `connector_mode`, plus required top-level `limits` block
- `tests/conftest.py` — note on connector HTTP isolation (see §7)
- `tests/test_mcp_registry.py` — new test file
- `tests/test_s5_mcp_integration.py` — new test file

### 3B) Connector interface

`src/oda/mcp/types.py`:

```python
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Protocol
from pydantic import BaseModel


class McpItem(BaseModel):
    url: str
    title: str = ""
    summary: str = ""
    published_date: str = ""
    source: str = ""  # connector_id


class McpConnector(Protocol):
    connector_id: str
    connector_mode: str  # "seed" | "evidence" — see §3C
    allowed_domains: list[str]  # empty for seed connectors

    def fetch_items(
        self,
        *,
        query: str,
        run_type: str,
        geography: str,
        max_items: int,
    ) -> list[McpItem]:
        ...


@dataclass
class McpRegistry:
    connectors: list[McpConnector] = field(default_factory=list)
    max_items_per_connector: int = 30  # from allowlist limits block
    max_requests_per_connector: int = 60  # from allowlist limits block
```

**`McpItem`** is an internal transfer object. It is not surfaced in `meta.json`.

MCP call stats are tracked as plain counters inside Stage 5 and merged into the existing `CacheFetchStats` fields (`mcp_calls_total`, `mcp_cache_hits`, `mcp_failures_by_connector`). These fields already exist in `src/oda/schemas/meta.py` — no schema change required.

**IMPORTANT (meta.json wiring requirement):** Stage 5 must persist these three counters onto the returned `EvidencePack`, so `pipeline._build_meta()` can copy them into `CacheFetchStats` deterministically.

Required `EvidencePack` additions (`src/oda/schemas/evidence.py`):
```python
class EvidencePack(BaseModel):
    # ...existing fields...
    mcp_calls_total: int = 0
    mcp_cache_hits: int = 0
    mcp_failures_by_connector: dict[str, int] = Field(default_factory=dict)
```

### 3C) Connector modes and domain filtering

Connectors differ in what their items represent:

| `connector_mode` | What `item.url` is | Domain filter applied? |
|---|---|---|
| `"evidence"` | A direct evidence page on a known domain (e.g., RSS feed item from `inc42.com`) | Yes — only URLs whose hostname is in `allowed_domains` are kept |
| `"seed"` | A pointer to an external page (e.g., HN story link to GitHub/TechCrunch) | Yes — restricted by the Seed connector safety rule (explicit `allowed_domains` if provided, else `_DOMAIN_META` hostnames only) |

**RSS** → `connector_mode: evidence`. Items come from feeds of known, pre-approved domains listed in `allowed_domains`. Only items whose hostname is in `allowed_domains` are added to `mcp_seed_urls`.

**HackerNews** → `connector_mode: seed`. The API returns story objects with outbound `url` fields pointing to many domains. These are seed pointers — the same role `https://news.ycombinator.com/` plays in the existing `_SEEDS` list. URLs are admitted according to the Seed connector safety rule (explicit `allowed_domains` if provided; otherwise restricted to `_DOMAIN_META` hostnames). `allowed_domains` may be `[]`.

**ProductHunt** → `connector_mode: seed`. Same reasoning as HN — the RSS/API returns product URLs across many domains. URLs are admitted according to the Seed connector safety rule (explicit `allowed_domains` if provided; otherwise restricted to `_DOMAIN_META` hostnames). `allowed_domains` may be `[]`.

**Seed connector safety rule (required):** Even for `connector_mode: "seed"`, Stage 5 must not allow arbitrary-domain expansion.

Rule:
- If a seed connector’s `allowed_domains` is non-empty, Stage 5 accepts only `item.url` hostnames in that set.
- If a seed connector’s `allowed_domains` is empty, Stage 5 accepts only URLs whose hostname is already present in Stage 5’s `_DOMAIN_META` (the curated domain→tier map).

This keeps seed connectors aligned with the repo’s tiered domain map and prevents wide, unpredictable crawling.

### 3D) Allowlist enforcement

`config/mcp_allowlist.yaml` is the source of truth.

Required connector entry schema:

(These fields live under the top-level `connectors:` list in `config/mcp_allowlist.yaml`.)

```yaml
- id: "hackernews"
  enabled: true
  read_only: true
  requires_credentials: false
  transport: "internal"     # internal | http
  endpoint: ""
  connector_mode: "seed"    # "seed" | "evidence"
  api_domains:              # domains this connector's own API may reach (not evidence)
    - "hn.algolia.com"
    - "hacker-news.firebaseio.com"
  allowed_domains: []       # empty for seed connectors; evidence connectors list domains here
  notes: "..."
```

Allowlist top-level limits block (required):

```yaml
limits:
    max_items_per_connector_per_run: 30
    max_requests_per_connector_per_run: 60
```

Enforcement rules:
- `enabled: false` → connector is not instantiated.
- `read_only: false` → rejected when `ctx.config.mcp.allow_writes=false`.
- `requires_credentials: true` → rejected when `ctx.config.mcp.allow_connectors_requiring_credentials=false`.
- `connector_mode: "evidence"` → Stage 5 filters items by `allowed_domains`.
- `connector_mode: "seed"` → Stage 5 applies the Seed connector safety rule in §3C (explicit `allowed_domains` if provided, else `_DOMAIN_META` hostnames only).
- `api_domains` → allowlist for the connector's own HTTP calls (RSS/API/index retrieval). These calls do **not** count against `fetching.global_fetch_cap_per_run` (that cap governs evidence HTTP fetches only).
    - If `api_domains` is non-empty: connector HTTP may only reach those domains.
    - If `api_domains` is empty and `connector_mode: "evidence"`: connector HTTP may reach `allowed_domains` (RSS feeds commonly live on the same domains as the evidence URLs).
    - If `api_domains` is empty and `connector_mode: "seed"`: connector must be HTTP-free (pure in-memory/static) in V1.

Note: connector API calls are limited by allowlist `limits.max_requests_per_connector_per_run` and should be lightweight; evidence fetching remains governed by `fetching.global_fetch_cap_per_run`.

### 3E) Stage 5 integration (MCP → evidence)

Modify `src/oda/stages/s5_evidence.py`. The MCP preamble runs before the existing Phase 1 (seed page fetching).

**Step 0 — Feature flag guard + counter initialisation**

`geo` is normalised unconditionally here so that Step 4 can use it regardless of whether MCP is enabled:

```python
mcp_calls_total = 0
mcp_cache_hits = 0
mcp_failures_by_connector: dict[str, int] = {}
mcp_seed_urls: set[str] = set()

# geo is resolved before the MCP guard so Step 4 can use it even when mcp.enabled=false.
geo = (candidate.geography or "global").strip().lower()
if geo not in {"india", "us", "global"}:
    geo = "global"

if not ctx.config.mcp.enabled:
    pass  # skip all MCP logic; mcp_seed_urls stays empty
else:
    # Steps 1–3 below
```

**Step 1 — Build candidate query string** (deterministic, ≤ 256 chars):
```python
query = " ".join(filter(None, [
    candidate.title,
    candidate.buyer,
    candidate.pain_point,
    candidate.wedge,
    candidate.geography,
]))[:256]
```

**Step 2 — Load registry**:
```python
from oda.mcp.allowlist import build_registry
registry = build_registry(
    ctx.config.mcp.allowlist_path,
    mcp_config=ctx.config.mcp,
)
# registry.connectors: list of enabled connector objects
# registry.max_items_per_connector: int from allowlist limits block
# registry.max_requests_per_connector: int from allowlist limits block
```

`build_registry(...)` must apply the selection policy:
- If `ctx.config.mcp.connectors` is empty: include all allowlist entries with `enabled: true`.
- If non-empty: include only those connector IDs (and raise `ValueError` if any requested ID is missing/disabled).

**Step 3 — Collect MCP seed URLs**:

Cache hit detection: Stage 5 checks `store.is_fresh(mcp_key, ttl_seconds)` before calling the connector. If fresh, the cached payload is used and `mcp_cache_hits` is incremented without calling `fetch_items()`.


```python
# Add to module-level imports in s5_evidence.py:
#   import hashlib, json, time

def _mcp_cache_key(connector_id: str, query: str, run_type: str, geography: str) -> str:
    h = hashlib.sha256(
        (query + "|" + run_type + "|" + geography).encode()
    ).hexdigest()[:16]
    return "mcp://" + connector_id + "/" + h

def _domain_of(url: str) -> str:
    return urllib.parse.urlparse(url).hostname or ""

for connector in registry.connectors:
    mcp_key = _mcp_cache_key(
        connector.connector_id, query, ctx.run_type, geo
    )
    ttl_seconds = int(ctx.config.mcp.cache_ttl_seconds)

    try:
        if store.is_fresh(mcp_key, ttl_seconds):
            mcp_cache_hits += 1
            cached = store.get(mcp_key) or {}
            raw = cached.get("text_content") or "[]"
            items = [McpItem(**d) for d in json.loads(raw)]
        else:
            mcp_calls_total += 1
            items = connector.fetch_items(
                query=query,
                run_type=ctx.run_type,
                geography=geo,
                max_items=registry.max_items_per_connector,
            )
            store.put({
                "canonical_url": mcp_key,
                "original_url": mcp_key,
                "domain": "mcp." + connector.connector_id,
                "fetched_at": time.time(),
                "text_content": json.dumps([item.model_dump() for item in items]),
                # status_code, etag, last_modified, content_hash, content_type, title
                # intentionally omitted — SQLite stores NULL for MCP cache entries
            })

        if connector.allowed_domains:
            allowed = set(connector.allowed_domains)
        elif connector.connector_mode == "seed":
            # Seed connectors with no explicit allowlist fall back to the curated domain map.
            allowed = set(_DOMAIN_META.keys())
        else:
            allowed = set()
        for item in items:
            canon = canonicalize_url(item.url)
            if _domain_of(canon) in allowed:
                mcp_seed_urls.add(canon)

    except Exception as exc:
        mcp_failures_by_connector[connector.connector_id] = (
            mcp_failures_by_connector.get(connector.connector_id, 0) + 1
        )
        log.warning("[mcp] connector=%s error=%s", connector.connector_id, exc)
```

**Step 4 — Combine seed URLs** (deterministic order + deduplication):
```python
type_seeds = _SEEDS.get(ctx.run_type, {})
geo_seeds: list[str] = type_seeds.get(geo) or type_seeds.get("global") or []

def _stable_dedupe(urls: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u in seen:
            continue
        seen.add(u)
        out.append(u)
    return out

# NOTE: prefer_mcp_over_http controls ordering only (not inclusion).
if ctx.config.mcp.prefer_mcp_over_http:
    seeds = _stable_dedupe(sorted(mcp_seed_urls) + geo_seeds)
else:
    seeds = _stable_dedupe(geo_seeds + sorted(mcp_seed_urls))
```

Replace the existing `seeds` construction at the top of `build_evidence_digest()` with this block.

**Step 5 — Continue existing Phase 1–5 logic** unchanged.

**Step 6 — Record MCP stats** onto the returned `EvidencePack` so `pipeline._build_meta()` can read them:

In `build_evidence_digest()`, before returning `pack`:
```python
pack.mcp_calls_total = mcp_calls_total
pack.mcp_cache_hits = mcp_cache_hits
pack.mcp_failures_by_connector = mcp_failures_by_connector
```

In `pipeline._build_meta()`, extend the existing `CacheFetchStats` constructor call (currently at line ~169) to include MCP counters using the same keyword-argument pattern as the surrounding code:
```python
cache_stats = CacheFetchStats(
    cache_hits=pack.cache_hits,
    cache_misses=pack.cache_misses,
    http_fetches_total=pack.cache_misses,
    fetch_count_by_domain=pack.fetch_count_by_domain,
    mcp_calls_total=pack.mcp_calls_total,        # ADD
    mcp_cache_hits=pack.mcp_cache_hits,           # ADD
    mcp_failures_by_connector=pack.mcp_failures_by_connector,  # ADD
)
```

### 3F) Caching for MCP

- Cache key: `mcp://{connector_id}/{sha256(query|run_type|geography)[:16]}`
- Storage: existing `SourceStore`; JSON-serialised list of `McpItem` dicts in `text_content` column.
- `canonicalize_url()` passes `mcp://` through unchanged (no tracking params; no http/https port logic applies).
- TTL: Stage 5 uses `ctx.config.mcp.cache_ttl_seconds` when calling `store.is_fresh(mcp_key, ttl_seconds)`.
- No new SQLite columns or migrations needed.

### 3G) Connector HTTP isolation (testability requirement)

Each connector class must accept an optional `url_opener` argument (default `urllib.request.urlopen`). This is the same pattern as `SafeFetcher`'s existing `url_opener` argument and allows tests to inject a mock without any network activity:

```python
class HackerNewsConnector:
    def __init__(self, entry: dict, url_opener=None):
        self._opener = url_opener or urllib.request.urlopen
        # ...
```

The existing `_no_live_http` autouse fixture does **not** block connector HTTP (it only patches `SafeFetcher.fetch`). Tests that exercise connectors must either:
- Pass a mock `url_opener` directly, or
- Add a `conftest.py` fixture that patches `urllib.request.urlopen` for the test scope.

### 3H) CLI wiring for `oda mcp discover`

In `src/oda/cli.py`, add beneath the existing `cli` group:

```python
@cli.group("mcp")
def mcp_group() -> None:
    """MCP connector management commands."""


@mcp_group.command("discover")
@click.option("--config", "config_path", default=None)
@click.option("--max-requests", default=10, show_default=True)
def discover_command(config_path: str | None, max_requests: int) -> None:
    """Discover MCP connector candidates (suggest-only; does not modify allowlist)."""
    import json
    from pathlib import Path
    config = load_config(config_path)
    from oda.mcp.discovery import run_discovery
    candidates = run_discovery(config, max_requests=max_requests)
    out_path = Path(config.mcp.discovery.candidates_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(candidates, indent=2), encoding="utf-8")
    click.echo(f"Discovery complete. {len(candidates)} candidates written to {out_path}")
```

---

## 4) Dynamic MCP Discovery (Suggest-Only)

### 4A) CLI command
Entry point defined in §3H:
```
python3 -m oda mcp discover [--config PATH] [--max-requests N]
```
- Writes candidates to `config.mcp.discovery.candidates_path` (default `ledger/mcp_candidates.json`).
- Does **not** modify `config/mcp_allowlist.yaml`.
- Non-zero exit on total failure; never raises inside the main pipeline.

### 4B) Discovery constraints
- Suggest-only and read-only.
- Max `--max-requests` (default 10) network requests; per-request timeout 10 s.
- No credentials required.

### 4C) Output schema (`ledger/mcp_candidates.json`)
JSON array of objects:
- `id`, `name`, `source` (e.g., `"github"`)
- `repo_url`, `version` (tag/commit or `""`)
- `tools` (list of strings, if discoverable)
- `read_only_guess` (bool), `permissions_needed` (string), `risk_notes` (string), `score` (int 0–100)

---

## 5) Config Changes

### 5A) `src/oda/config.py` — extend `McpConfig`

```python
class McpDiscoveryConfig(BaseModel):
    enabled: bool = False
    candidates_path: str = "ledger/mcp_candidates.json"
    max_candidates: int = 20


class McpConfig(BaseModel):
    enabled: bool = True
    prefer_mcp_over_http: bool = True
    allow_writes: bool = False
    allow_connectors_requiring_credentials: bool = False
    connectors: list[str] = Field(default_factory=list)  # empty means "all enabled allowlist connectors"
    cache_ttl_seconds: int = 21600  # NEW: 6h TTL for MCP connector cache
    allowlist_path: str = "config/mcp_allowlist.yaml"                    # NEW
    discovery: McpDiscoveryConfig = Field(default_factory=McpDiscoveryConfig)  # NEW
```

The existing `mcp.discovery.*` YAML keys are currently silently ignored (no Pydantic field). Adding `discovery: McpDiscoveryConfig` makes them load correctly with no breaking change.

### 5B) `config/oda_config.yaml` — add `allowlist_path`

Add one line to the existing `mcp:` block:

```yaml
mcp:
  enabled: true
  allowlist_path: config/mcp_allowlist.yaml   # ADD
  cache_ttl_seconds: 21600                    # ADD
  prefer_mcp_over_http: true
  allow_writes: false
  allow_connectors_requiring_credentials: false   # ADD
  connectors:
    - "rss"
    - "hackernews"
    - "producthunt"
  discovery:
    enabled: false
    candidates_path: "ledger/mcp_candidates.json"
    max_candidates: 20
```

### 5C) `config/mcp_allowlist.yaml` — add `api_domains` and `connector_mode`

```yaml
limits:
  max_items_per_connector_per_run: 30
  max_requests_per_connector_per_run: 60

connectors:
  - id: "rss"
    enabled: true
    read_only: true
    requires_credentials: false
    transport: "internal"
    endpoint: ""
    connector_mode: "evidence"   # ADD
    api_domains: []              # ADD — empty: connector HTTP may reach allowed_domains (§3D)
    allowed_domains:
      - "aws.amazon.com"
      - "stripe.com"
      # ... existing list unchanged ...
    notes: "Prefer RSS/Atom feeds; evidence URLs filtered to allowed_domains."

  - id: "hackernews"
    enabled: true
    read_only: true
    requires_credentials: false
    transport: "internal"
    endpoint: ""
    connector_mode: "seed"       # ADD
    api_domains:                 # ADD — connector's own API endpoints
      - "hn.algolia.com"
      - "hacker-news.firebaseio.com"
    allowed_domains: []          # CHANGE from [news.ycombinator.com] to [] — seed connector
    notes: "Use Algolia HN Search API or Firebase REST; no HTML scraping."

  - id: "producthunt"
    enabled: true
    read_only: true
    requires_credentials: false
    transport: "internal"
    endpoint: ""
    connector_mode: "seed"       # ADD
    api_domains:                 # ADD — RSS feed lives on producthunt.com
      - "producthunt.com"
      - "www.producthunt.com"
    allowed_domains: []          # CHANGE from [producthunt.com] to [] — seed connector
    notes: "Use RSS feed (producthunt.com/feed); no credentials required."
```

---

## 6) Acceptance Criteria

1. **MCP expands seed set**: With `mcp.enabled=true` and at least one connector returning items, the `seeds` list passed to Phase 1 of Stage 5 is a superset of `_SEEDS[run_type][geography]`.

2. **`mcp.enabled=false` fallback**: Stage 5 runs identically to pre-Feature-06 with zero MCP code executed and `mcp_calls_total == 0`.

3. **Evidence domain enforcement**: `connector_mode="evidence"` items with hostnames not in `allowed_domains` are discarded before entering `mcp_seed_urls`.

4. **Seed connector safety rule applied**: `connector_mode="seed"` items are filtered by `allowed_domains` if non-empty, otherwise only URLs whose hostname appears in `_DOMAIN_META` are kept. Items with unrecognised hostnames are silently dropped.

5. **Logging**: `meta.json.cache_and_fetch_stats` has accurate `mcp_calls_total`, `mcp_cache_hits`, `mcp_failures_by_connector`.

6. **Failure isolation**: A failing connector logs a warning, increments `mcp_failures_by_connector[id]`, and does not abort Stage 5.

7. **Safety**: No connector executes write tools (V1). No credentialed connector runs (V1).

8. **Discovery**: `oda mcp discover` writes `ledger/mcp_candidates.json`; never modifies `config/mcp_allowlist.yaml`.

---

## 7) Test Plan

All tests must be offline. Connector HTTP isolation is via injectable `url_opener` (see §3G).

### `tests/test_mcp_registry.py`

1. **Valid allowlist loads**: `build_registry(path, mcp_config=...)` returns `McpRegistry` with correct connector count, `max_items_per_connector`, and `max_requests_per_connector`.
2. **Disabled connector excluded**: Entry with `enabled: false` absent from `registry.connectors`.
3. **Non-read-only connector rejected**: Entry with `read_only: false` raises `ValueError` when `mcp.allow_writes=false`.
4. **Missing `api_domains` key**: `build_registry()` treats it as `[]` (backwards-compatible).
5. **Credentialed connector rejected**: Entry with `requires_credentials: true` raises `ValueError` when `mcp.allow_connectors_requiring_credentials=false`.
6. **Config connector filter**: If `mcp.connectors=["rss"]`, only `rss` is instantiated; unknown IDs raise `ValueError`.

### `tests/test_s5_mcp_integration.py`

7. **Evidence-mode connector adds filtered URLs**:
   - Mock `McpRegistry` with one `connector_mode="evidence"` connector returning two `McpItem`s whose hostnames are in `allowed_domains`.
   - Run `build_evidence_digest()` with `_no_live_http` active AND `SafeFetcher.fetch` additionally mocked to record which URLs it is called with.
   - Assert `pack.mcp_calls_total == 1`.
   - Assert both MCP URLs appear in the URLs passed to `SafeFetcher.fetch` (confirming they entered the seed set).

8. **Seed-mode connector applies safety rule**:
   - Mock `connector_mode="seed"` connector with `allowed_domains=[]` returning two items: one whose hostname is in `_DOMAIN_META`, one that is not.
   - Assert only the `_DOMAIN_META` hostname URL enters the seed set; the unknown hostname is dropped.

9. **Evidence-mode domain enforcement**:
   - Connector returns item whose hostname is NOT in `allowed_domains`.
   - Assert that URL is absent from seed set.

10. **Cache hit path**:
   - Pre-populate `SourceStore` with a fresh `mcp://hackernews/...` entry containing two items.
   - Assert `fetch_items()` is never called; `mcp_cache_hits == 1`, `mcp_calls_total == 0`.

11. **Connector failure isolation**:
    - Connector A returns 2 items; connector B raises `RuntimeError`.
    - Assert `mcp_calls_total == 2`, `mcp_failures_by_connector == {"connector_b": 1}`.
    - Assert `build_evidence_digest()` completes without raising.

12. **`mcp.enabled=false` fallback**:
    - Set `config.mcp.enabled = False`.
    - Assert `mcp_calls_total == 0`, `mcp_failures_by_connector == {}`.
    - Assert Stage 5 still produces evidence links (via mocked `_SEEDS` HTTP path).

13. **Discovery command**:
    - Mock `run_discovery()` to return two candidate dicts.
    - Invoke `discover_command` via Click test runner.
    - Assert `ledger/mcp_candidates.json` written with correct content.
    - Assert `config/mcp_allowlist.yaml` unchanged (byte-compare before and after).

---

## 8) Open Questions

- Should MCP connector results produce `SignalCard`s (Stage 1) in a later iteration, or remain Stage 5-only forever under the read-once rule?

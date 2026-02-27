# .claude/specs/03_DEDUPE_VS_LEDGER.md — Feature 03: Real Dedupe vs Ledger

## Goal
Implement real deduplication in Stage 8 so ODA can prevent shipping the same (or near-identical) opportunity across runs.

This feature must:
- compare the current shipped candidate against prior ledger entries
- classify as `novel`, `near_duplicate`, or `duplicate`
- propagate the result into `meta.json` quality gates so non-novel candidates cannot be SHIPped

This is still a **local-only** feature:
- No web fetching
- No MCP
- No LLM calls
- No AWS/PDF/email

---

## Context / Current State
- Stage 8 `dedupe_and_commit()` exists but always returns `novel`.
- A ledger file exists at `ledger/ledger.jsonl` and is appended by the CLI after each run.
- Each ledger entry contains `candidate_slug` (base slug), `candidate_title`, `ic_verdict`, `dedupe_status`, and `run_id`.

Relevant files:
- `src/oda/stages/s8_dedupe.py`
- `src/oda/ledger.py`
- `src/oda/cli.py`
- `src/oda/pipeline.py`

---

## Non-goals
- Do not implement semantic embedding/vector search.
- Do not add external dependencies unless strictly necessary.
- Do not change the pipeline stage signatures.
- Do not implement “feedback ingestion” or any new UX.

---

## Requirements

### R1 — Ledger parsing
- Dedupe must read prior entries from the configured ledger path (`config.app.ledger_path`).
- Ledger format is JSON Lines (one JSON object per line).
- Corrupt/unparseable lines must be skipped with a warning (do not crash the run).

### R2 — What set to dedupe against
Dedupe should compare against **previously shipped, novel** opportunities by default.

Definition of “shipped, novel” for ledger entries:
- `ic_verdict == "SHIP"` AND `dedupe_status == "novel"`

Rationale: prevents repeats of what was actually shipped while not over-penalizing exploratory HOLD/KILL runs.

(If there are no such entries yet, dedupe should return `novel`.)

### R3 — Matching algorithm (deterministic, no network)
Implement a simple deterministic scorer using only stdlib:

1) **Exact duplicate (strong match)**
- If `candidate_slug` (base slug for the current candidate) exactly equals any ledger entry’s `candidate_slug` (case-insensitive):
  - status = `duplicate`
  - similarity_score = 1.0
  - matched_ledger_id = that entry’s `run_id`

2) **Near-duplicate (fuzzy match)**
- Otherwise compute normalized title similarity between current candidate title and each ledger entry title.
- Normalization:
  - lowercase
  - ASCII fold via NFKD + encode/decode like Feature 02 `slugify`
  - collapse whitespace
- Similarity function: `difflib.SequenceMatcher(None, a, b).ratio()` in range [0,1].

Thresholds:
- `near_duplicate` if max_similarity >= 0.88
- `duplicate` if max_similarity >= 0.95

If near/dup via title similarity:
- matched_ledger_id = best-match entry’s `run_id`
- similarity_score = best-match similarity

3) Otherwise:
- status = `novel`
- similarity_score = 0.0

### R4 — Stage 8 output contract
- Keep the Stage 8 function signature unchanged.
- `DedupeResult` must be populated accurately:
  - `status`: `novel | duplicate | near_duplicate`
  - `matched_ledger_id`: ledger `run_id` that was matched (empty for novel)
  - `similarity_score`: float

### R5 — Pipeline decision enforcement
- If `dedupe.status != "novel"`, final decision must not be SHIP.
- The final decision override must be explicit: set `final_decision = "KILL"` when `dedupe.status` is `duplicate` or `near_duplicate`.
  - Rationale: `HOLD` would cause repeated reruns of near-identical ideas.

### R6 — Ledger “commit” behavior (no structural changes)
- Do not move ledger writing into Stage 8 in this feature.
- CLI can continue appending the current run entry as it does today.
- The ledger entry for the current run must include the dedupe status produced by Stage 8.

Clarification:
- `LedgerEntry` already includes `dedupe_status` and the CLI already writes it from `meta.quality_gates.dedupe_result`.
- We are not adding `matched_ledger_id` to `LedgerEntry` in this feature.

---

## Acceptance criteria
- If an identical `candidate_slug` exists in ledger (from a prior SHIP+novel entry), Stage 8 returns `duplicate` and sets `matched_ledger_id`.
- If no slug matches but a prior shipped title is highly similar, Stage 8 returns `near_duplicate` or `duplicate` depending on threshold.
- If no match exists, Stage 8 returns `novel`.
- `meta.json` shows dedupe status and final decision is not SHIP when status is not novel.
- Test suite passes.

---

## Files changed (expected)
- `src/oda/stages/s8_dedupe.py` — implement ledger-backed dedupe logic
- `src/oda/cli.py` — no new ledger fields; ensure existing `dedupe_status` continues to reflect Stage 8 output via meta
- `tests/test_dedupe.py` (new) — unit tests for dedupe behavior using a tmp ledger file

No changes expected to:
- schemas (unless you choose to include `matched_ledger_id` in meta later; not required here)
- stages 1–7

---

## Test plan

### Unit tests (preferred)
Add `tests/test_dedupe.py` that writes a temporary JSONL ledger and calls `dedupe_and_commit()` directly.

Test cases:
1) `test_dedupe_novel_when_ledger_empty`
- ledger file missing or empty → status `novel`

2) `test_dedupe_duplicate_by_slug`
- ledger contains SHIP+novel entry with `candidate_slug="gst-copilot-india"`
- current candidate base slug `gst-copilot-india` → status `duplicate`, score 1.0

3) `test_dedupe_near_duplicate_by_title`
- ledger contains SHIP+novel entry with title similar to candidate
- verify status `near_duplicate` and `matched_ledger_id` set

4) `test_dedupe_skips_non_shipped_entries`
- ledger contains HOLD/KILL entries with same slug/title
- verify these do not cause duplicate classification

5) `test_dedupe_skips_corrupt_lines`
- ledger contains one bad JSON line and one valid line
- verify no crash; valid line still considered

### Required integration test (wiring)
Add/keep an integration test that runs the CLI end-to-end and asserts ledger wiring is correct.

Minimum required scenario:
- Run CLI once to produce a normal run (this also confirms the CLI/pipeline/meta path works).
- Before the second CLI run, inject a synthetic prior ledger entry that qualifies for dedupe comparison:
  - `ic_verdict == "SHIP"` and `dedupe_status == "novel"`
  - `candidate_slug` must match the deterministic stub candidate base slug
- Run CLI a second time with the same type.
- Assert the second run’s `meta.json` has `quality_gates.dedupe_result != "novel"`.
- Assert the last ledger line has `dedupe_status != "novel"`.

Note:
- This seeding step is necessary because the current skeleton IC scoring returns `HOLD` by default, and R2 says dedupe only compares against prior `SHIP` + `novel` entries.

Rationale: unit tests cover matching correctness, but this integration test verifies the CLI → pipeline → meta → ledger wiring.

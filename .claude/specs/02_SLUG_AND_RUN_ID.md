# .claude/specs/02_SLUG_AND_RUN_ID.md — Feature 02: Candidate-Derived Slug + Stable Run ID

## Goal
Replace the hardcoded `stub` slug with a deterministic, candidate-derived slug so that:
- output folders use the shipped candidate's slug
- `MetaJson.run_id` reflects the real slug
- ledger entries store the real slug

This is a **purely local** feature: no LLM calls, no web fetching, no MCP, no PDF/email.

## Context / Current State
- `RunContext.slug` defaults to `"stub"` in the pipeline.
- CLI also hardcodes `slug = "stub"` and writes outputs to `outputs/YYYY-MM-DD_<type>_stub/`.
- Tests currently assert `*_{run_type}_stub` output folder patterns.

## Non-goals
- Do not implement dedupe, evidence fetching, canonical source store, MCP, PDF, email.
- Do not change stage interfaces or candidate schemas beyond what's needed for slugging.
- Do not introduce new UX flags or multi-candidate selection logic.

---

## Requirements

### R1 — Deterministic slug computation
- The run slug must be deterministic given the shipped candidate.
- Prefer using `Candidate.slug` when present and non-empty.
- Fall back to slugifying `Candidate.title` if `Candidate.slug` is missing/empty.
- `slugify()` lives in `src/oda/slug.py` (standalone, no imports from the rest of oda).

Notes:
- Even when `Candidate.slug` is present, it must still be passed through `slugify()` (to enforce normalization + max length).
- Define two related values:
  - `base_slug`: derived from the candidate (no collision suffix)
  - `run_slug`: the final slug used in the output directory (may include `-2`, `-3`, etc.)

Slugify rules (simple + stable):
- lowercase
- ASCII only via: `unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")`
- replace any run of non-alphanumeric chars with a single `-`
- trim leading/trailing `-`
- max length: 60 chars
- if result is empty after all transforms, use `"opportunity"`

### R2 — Output directory name must use the derived slug
- Output folder must be: `outputs/YYYY-MM-DD_<type>_<slug>/`
- If that directory already exists, append `-2`, `-3`, etc. until a free path is found.
  - e.g. `outputs/2026-02-26_digital_gst-copilot-india-2/`
  - The suffix counter starts at 2 (the un-suffixed path is considered attempt 1).
- This must apply to both `--type` and `--scheduled` runs.

### R3 — Meta run_id must match the final directory name
- `MetaJson.run_id` must be exactly the folder basename: `YYYY-MM-DD_<type>_<slug>` (including any `-2` suffix if a collision occurred).
- `MetaJson.pipeline_results.candidate_shipped_title` and `_id` must continue to be set.

### R4 — Ledger entry stores the derived slug (without suffix)
- `LedgerEntry.candidate_slug` stores the base slug (e.g. `gst-copilot-india`), not the suffixed run_id.
- `LedgerEntry.run_id` stores the full run_id including any suffix (matches meta.json).

### R5 — Halted pipeline uses slug `"halted"`
- If the pipeline halts before Stage 4 selects a candidate (no feasible candidates):
  - use slug `"halted"` (replaces the old `"stub"` fallback)
  - folder becomes `outputs/YYYY-MM-DD_<type>_halted/` (collision suffix applies here too)
  - CLI still exits 0 and writes placeholder markdown files + meta.json

### R6 — Where slug derivation happens
- Slug is computed inside `pipeline.py` immediately after Stage 4 returns a feasible candidate.
- `ctx.slug` and `ctx.output_dir` are updated in-place on `RunContext` at that point.
- `RunContext` must remain a plain mutable dataclass (not frozen).
- `cli.py` sets a placeholder `slug = "pending"` and corresponding `output_dir` only to bootstrap the context; the pipeline overwrites them once the candidate is known.
- No directory is created or written to before `write_run_outputs()` — so no temp dir or rename is needed.

---

## Acceptance criteria
- `python3 -m oda run --type digital` creates:
  - `outputs/YYYY-MM-DD_digital_<candidate-slug>/` (not `_stub`)
  - `meta.json` where `run_id == folder basename`
- `python3 -m oda run --type physical` creates:
  - `outputs/YYYY-MM-DD_physical_<candidate-slug>/`
- Running the same type twice in one day produces two separate directories (e.g. `_gst-copilot-india/` and `_gst-copilot-india-2/`).
- A new ledger line is appended where `candidate_slug` equals the base slug.
- All existing tests pass after updating expected naming.

---

## Files changed
- `src/oda/slug.py` — new; contains:
  - `slugify(text: str) -> str`
  - `unique_output_dir(base: Path, run_date: str, run_type: str, slug: str, *, exists_fn: Callable[[Path], bool] = Path.exists) -> Path`
    - `exists_fn` enables pure unit testing of collision suffix logic (default uses the real filesystem)
- `src/oda/pipeline.py` — compute + assign slug after Stage 4; update `ctx.slug` and `ctx.output_dir`
- `src/oda/cli.py` — set placeholder slug/output_dir; pipeline overwrites slug/output_dir after Stage 4; update ledger entry to use `ctx.run_id` for `run_id` and base slug for `candidate_slug`
- `tests/test_slug.py` — new; unit tests for `slugify()`
- `tests/test_cli.py` — update folder assertions; add meta.json run_id check; add ledger slug check

No changes expected to: `output.py`, `ledger.py`, schemas, stages.

---

## Test plan

### tests/test_slug.py (new)
- `test_slugify_basic` — `"Hello World"` → `"hello-world"`
- `test_slugify_non_ascii` — `"Café au lait"` → `"cafe-au-lait"`
- `test_slugify_long_title` — 80-char title truncated to ≤60 chars
- `test_slugify_empty` → `"opportunity"`
- `test_slugify_special_chars` — `"AI/ML & Automation (India)"` → `"ai-ml-automation-india"`
- `test_slugify_already_clean` — `"gst-copilot"` → `"gst-copilot"` (idempotent)

Additional unit tests for collision handling (no filesystem required):
- `test_unique_output_dir_no_collision` — returns the base path on first attempt.
- `test_unique_output_dir_with_collision` — when base exists, returns `-2`; when `-2` exists, returns `-3`.
  - Implement by passing a fake `exists_fn` backed by an in-memory set of “existing” paths.

### tests/test_cli.py (updates)
1. `test_run_digital` / `test_run_physical` — still exit 0 (no change needed beyond naming)
2. `test_output_folder_not_stub` — assert latest digital folder does NOT end with `_stub`
3. `test_meta_run_id_matches_folder` — load `meta.json`, assert `meta["run_id"] == folder.name`
4. `test_ledger_slug_matches_folder` — read last JSONL line, assert `candidate_slug` appears in folder name
5. (Optional integration test) `test_collision_creates_suffix` — call run twice with same type; assert second folder ends with `-2`.
  - This is explicitly an integration test because it relies on real directory creation.
  - If it proves flaky/slow, prefer the unit tests in `test_slug.py` for suffix logic.

Notes:
- Use `date.today().isoformat()` instead of hardcoded dates.
- Use `sorted(outputs_root.glob(...))[-1]` to get latest run dir, not a hardcoded name.
- Avoid relying on older pre-Feature-02 `_stub` directories being absent.

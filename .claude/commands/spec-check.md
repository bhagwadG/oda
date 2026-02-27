# /spec-check — Review a feature spec against the existing codebase

Perform a structured review of a spec file and report issues before implementation begins.

Usage: `/spec-check <spec-file-path>`
Example: `/spec-check .claude/specs/05_MCP_CONNECTORS.md`

## Checklist (work through every item)

### 1. Schema / model conflicts
- Read every Pydantic model the spec references or modifies.
- Check that field names, types, and defaults match what the spec says.
- Flag any field the spec assumes exists but doesn't (e.g. `Candidate.status` style issues).
- Check for Literal type constraints that may reject values the spec expects to use.

### 2. Config model alignment
- Read `src/oda/config.py` and `config/oda_config.yaml`.
- For every config key the spec references, verify: (a) it exists in the Pydantic model, (b) it exists in the YAML, (c) the types match.
- Flag keys that exist in YAML but are missing from the model (will be silently ignored).
- Flag new keys the spec wants to add and confirm they don't conflict with existing ones.

### 3. Stage interface contracts
- Check that any new or modified stage function signature matches the contract in `CLAUDE.md` Section 0A.
- Check that return types match what downstream stages / `pipeline.py` / `output.py` expect.

### 4. Python 3.9 compatibility
- Flag any syntax that requires Python 3.10+: match statements, `X | Y` unions without `from __future__ import annotations`, backslashes inside f-string expressions, `str | None` without future import.
- Flag any stdlib module that was added in 3.10+ (e.g. `tomllib`).

### 5. SQLite / SourceStore changes
- If the spec touches `SourceStore`, check that any new columns include a startup migration (`ALTER TABLE ... ADD COLUMN ... IF NOT EXISTS` or equivalent guard).
- Check that new columns don't conflict with existing ones in `_CREATE_TABLE`.

### 6. Test plan completeness
- Does every requirement (R0, R1, …) have at least one corresponding test case?
- Are all tests marked as no-network (mocked fetch)?
- Is the conftest `_no_live_http` autouse fixture sufficient, or does the spec need additional patching?
- Flag any test that would require live sockets or external services.

### 7. Edge cases
- Is there an explicit behaviour defined for: empty results, global fetch cap hit mid-run, cache hit with no stored data, disabled feature flags?
- Are counter semantics (what increments, what doesn't) fully specified?

### 8. Files-changed completeness
- List the files the spec says will change.
- Cross-check against the checklist above — are there files that will clearly need to change but aren't listed?

## Output format
Report findings grouped by checklist section. For each issue:
- **Severity**: `blocking` (must fix before implementing) or `minor` (can fix during implementation).
- **Description**: what the problem is and where in the spec it appears.
- **Suggested fix**: one-line recommendation.

End with a one-line overall verdict: `Ready to implement`, `Ready with minor fixes`, or `Needs spec revision`.

# spec-check

Structured spec review against the existing codebase. Use this skill proactively — do not wait to be asked.

TRIGGER when ANY of these are true:
- User asks to review a spec ("review this spec", "check this spec", "what do you think of this spec")
- User signals a spec was updated ("I revised the spec", "I made changes", "review again")
- User shares or references a path under `.claude/specs/`
- User asks "is this spec ready?" or "can we implement this?"
- After reading a spec file together and user asks for thoughts or feedback

DO NOT TRIGGER when:
- Discussing implementation details (not the spec itself)
- Feature is already confirmed complete and implementation is underway
- User is asking about code behavior, not the spec document
- No spec file has been referenced in the conversation

## Steps

Infer the spec file from context (most recently referenced `.claude/specs/*.md`). Then work through every checklist item:

### 1. Schema / model conflicts
- Read every Pydantic model the spec references or modifies.
- Check that field names, types, and defaults match what the spec says.
- Flag any field the spec assumes exists but doesn't.
- Check for Literal type constraints that may reject values the spec expects to use.

### 2. Config model alignment
- Read `src/oda/config.py` and `config/oda_config.yaml`.
- For every config key the spec references, verify: (a) it exists in the Pydantic model, (b) it exists in the YAML, (c) types match.
- Flag keys missing from the model (silently ignored at runtime).
- Flag new keys the spec adds and confirm no conflicts with existing ones.

### 3. Stage interface contracts
- Check any new or modified stage function signature matches CLAUDE.md Section 0A.
- Check return types match what downstream stages / `pipeline.py` / `output.py` expect.

### 4. Python 3.9 compatibility
- Flag syntax requiring Python 3.10+: match statements, `X | Y` unions without `from __future__ import annotations`, backslashes inside f-string expressions.
- Flag any stdlib module added in 3.10+ (e.g. `tomllib`).

### 5. SQLite / SourceStore changes
- If the spec touches `SourceStore`, confirm new columns include a startup migration guard (`ALTER TABLE ... ADD COLUMN` with existence check).
- Check new columns don't conflict with existing ones in `_CREATE_TABLE`.

### 6. Test plan completeness
- Does every requirement (R0, R1, …) have at least one corresponding test case?
- Are all tests no-network (mocked fetch)?
- Is the `_no_live_http` autouse fixture sufficient, or does the spec need additional patching?
- Flag any test that would require live sockets or external services.

### 7. Edge cases
- Is there explicit behaviour defined for: empty results, global fetch cap hit mid-run, cache hit with no stored data, disabled feature flags?
- Are counter semantics (what increments, what doesn't) fully specified?

### 8. Files-changed completeness
- List files the spec says will change.
- Cross-check — are there files that will clearly need to change but aren't listed?

## Output format
Group findings by checklist section. For each issue:
- **Severity**: `blocking` (must fix before implementing) or `minor` (can fix during implementation).
- **Description**: what the problem is and where in the spec it appears.
- **Suggested fix**: one-line recommendation.

End with a one-line overall verdict: `Ready to implement`, `Ready with minor fixes`, or `Needs spec revision`.

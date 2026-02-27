# feature-done

Post-feature documentation and memory update protocol. Use this skill proactively — do not wait to be asked.

TRIGGER when ANY of these are true:
- A feature implementation has just been confirmed complete (all tests pass)
- User confirms completion with short affirmatives after a feature ("yep", "looks good", "that's done", "ship it", "correct")
- You just finished implementing a feature spec end-to-end and tests pass
- User says "feature done", "mark as done", "update the docs"

DO NOT TRIGGER when:
- Feature is only partially implemented
- Tests are still failing
- Only reviewing, reading, or discussing code (no implementation changes made)
- Working on a spec (not implementation)

## Steps

Execute all 6 steps without waiting to be asked:

1. Run `python3 -m pytest tests/ -q` and record the real passing count.
2. Read all new/modified source files to verify what actually changed.
3. Update **CLAUDE.md Section 0**: add `### Feature NN — <Name> (DONE)` entry; update cumulative file list and test count; remove newly-completed items from "What is NOT yet implemented".
4. Update **CLAUDE.md Section 0A**: add implementer-reference contracts for the feature's new public API (function signatures, key types, config fields, thresholds).
5. Update **CLAUDE.md Section 10**: mark TODO tests ✅; add new test entries for tests introduced in this feature.
6. Update **MEMORY.md** (`/Users/arunshyam/.claude/projects/-Users-arunshyam-arun-projects-oda/memory/MEMORY.md`): update status, add key design decisions, remove stale entries.

## Rules
- Test count must come from a real `pytest` run — never estimate or copy from a previous run.
- Do not summarize files you haven't read in this session.
- Keep bullets concise.
- After completing all steps, confirm with: "Post-feature updates done. NN tests passing."

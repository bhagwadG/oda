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

Execute all 4 steps without waiting to be asked:

1. Run `python3 -m pytest tests/ -q` and record the real passing count.
2. Read all new/modified source files to verify what actually changed.
3. Update **CLAUDE.md**:
   - Status line: add feature number + name to the done list; update test count; update "Next:" line.
   - If the feature introduces new public stage signatures, key type contracts, or Python-3.9 gotchas not already captured, add them concisely to the relevant section.
   - Do NOT add per-feature changelogs, file lists, or test checklists — keep CLAUDE.md short.
4. Update **MEMORY.md** (`/Users/arunshyam/.claude/projects/-Users-arunshyam-arun-projects-oda/memory/MEMORY.md`): update status, add key design decisions, remove stale entries.

## Rules
- Test count must come from a real `pytest` run — never estimate or copy from a previous run.
- Do not summarize files you haven't read in this session.
- CLAUDE.md must stay lean — no verbose history, no file lists, no test checklists.
- After completing all steps, confirm with: "Post-feature updates done. NN tests passing."

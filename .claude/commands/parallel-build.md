# parallel-build

Execute a feature spec using the maximum safe degree of parallelism.
Determines whether the spec can be split across independent worktree agents,
announces the verdict, then either launches agents in parallel or falls through
to sequential implementation — no user input required after invocation.

TRIGGER: explicit invocation only.
  `/parallel-build spec 06`
  `/parallel-build .claude/specs/06_MCP_CONNECTORS_AND_DISCOVERY.md`
  `/parallel-build spec 04B`

DO NOT auto-trigger. Do not trigger on general implementation requests
("implement this", "build it") unless a spec number or path is explicitly given.

---

## Step 1 — Resolve the spec

Parse the argument:
- If a number is given (e.g. `06`), find the matching file under `.claude/specs/` by
  prefix (e.g. `06_*.md`). Raise an error if zero or multiple matches.
- If a path is given, read it directly.

Read the full spec. Confirm it has passed spec-check (status line contains
`SPEC-REVISED` or `READY`). If the spec status is a low revision number and
shows no spec-check history, warn but continue.

---

## Step 2 — Classify every file

Parse the spec's new-files and modified-files lists (typically in a section like §3A).
Assign each file one of four types:

| Type | Definition |
|------|------------|
| **N — new standalone** | New file whose imports come only from stdlib, pydantic, or other Type-N files in the same new module. Zero imports from existing repo files outside the new module. |
| **M — modify existing** | A file that already exists in the repo and is being changed. |
| **I — integration** | A file (new or modified) that imports from BOTH the new Type-N module AND existing repo code. Cannot go to any worktree agent — always stays with the main agent. |
| **T — test** | Any file under `tests/`. Always stays with the main agent. |

---

## Step 3 — Score parallelizability

Form candidate agent groups. Each group is a set of files that:
- Contains only Type-N or only Type-M files
- Has zero overlap with every other group
- Has no import dependency on any other candidate group's files

Count valid non-overlapping groups as **P** (potential agent count).

| P | Verdict |
|---|---------|
| 0 or 1 | **Not parallelizable** — sequential only |
| 2 | **Parallelizable — 2 agents** (minimum threshold met) |
| 3 | **Parallelizable — 3 agents** (preferred when genuinely independent) |
| 4+ | **Parallelizable — N agents** (use all if each group has ≥ 3 files; collapse smaller groups) |

Higher agent count is better than lower **only when each agent has genuine,
self-contained work** (≥ 3 files or ≥ 1 complex new class). A group with a single
trivial file is not worth an agent — merge it into the nearest compatible group.

---

## Step 4 — Announce verdict (required before any implementation)

Output a decision block in this exact format:

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Parallelizability: YES — N agents
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Agent A (worktree):  [list files]
Agent B (worktree):  [list files]
[Agent C …]
Main   (sequential): [Type-I + Type-T files, run after agents merge]

Interface contract:
  Agent A must expose: [exact types / functions / classes]
  Agent B must expose: [exact types / functions / classes]

Proceeding in N seconds…
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

Or if not parallelizable:

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Parallelizability: NO — sequential only
Reason: [one sentence explaining why — e.g. "all modified files import from
each other" or "only 3 files total, overhead exceeds benefit"]
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Proceeding sequentially…
```

Do not wait for user confirmation after announcing — proceed immediately.

---

## Step 5A — Parallel path: launch all agents in one message

Send a single message containing one Task tool call per agent (worktree isolation).

**Each agent prompt must include:**
1. The full text of every relevant spec section
2. Exact file list: "Create/modify only these files: [list]. Do not touch any other file."
3. The interface contract the agent must expose (what main will import from it)
4. Python 3.9 constraints:
   - `from __future__ import annotations` required in every file
   - No `match` statements
   - No backslashes inside f-string expressions (extract to a variable first)
   - No stdlib modules introduced in 3.10+ (e.g. `tomllib`)
5. "Do not write any test files — tests are handled by the main agent after merge."
6. "Do not modify any file outside your list, including `__init__.py` files not in your list."
7. `isolation: "worktree"` — each agent works in its own isolated branch

**Wait for all worktree agents to return before proceeding to Step 6.**

---

## Step 5B — Sequential path

Implement all files from the spec directly in the main session, in dependency order:
Type-N files first, then Type-M files, then Type-I files, then Type-T files.
Skip to Step 7 when done.

---

## Step 6 — Integration (parallel path only, after all agents return)

1. **Read every file produced by every agent.** Do not skip this. Agents can silently
   use wrong import paths, wrong type names, or omit required methods.

2. **Verify the interface contract.** Confirm each agent exposed exactly what Step 4
   declared. Fix any gaps now — do not proceed if the contract is broken.

3. **Implement all Type-I files** (integration glue). These import from the new module
   AND from existing code; they require both sides to be visible.

4. **Implement CLI changes** if any (typically Type-I — imports both sides).

5. **Write all test files.** Tests belong here because they require full integration
   context: both the new module and the existing pipeline wired together.

---

## Step 7 — Verify, clean up, and close

1. Run `python3 -m pytest tests/ -v`. Fix all failures before continuing.
2. Run `python3 -m oda run --type digital` as a smoke test. Confirm exit 0.
3. **Remove worktrees** (parallel path only): for each worktree branch used by an agent,
   run `git worktree remove --force <path>` followed by `git branch -D <branch>`.
   All agent output was already copied into the main session during Step 6, so the
   worktrees are now redundant. If `git worktree remove` fails (path already gone),
   run `git worktree prune` to clean stale entries.
4. Trigger `feature-done`.

---

## Rules

- Zero file overlap between any two worktree agents. Overlap = guaranteed merge conflict.
- Interface contract must be fully stated before launching. If the spec leaves it
  ambiguous, clarify from the spec's type definitions and stage contracts before launching.
- Tests always stay with the main agent. Never delegate test files to a worktree agent.
- If an agent produces broken output, fix it manually in the main session rather than
  relaunching. Relaunching adds latency and may produce the same error.
- If P = 1 for a spec that seemed large, state why (e.g. a single file acts as a hub
  that everything imports from) and proceed sequentially without apology.

ARGUMENTS: spec number (e.g. `06`) or spec path (e.g. `.claude/specs/06_MCP_CONNECTORS_AND_DISCOVERY.md`) — required.

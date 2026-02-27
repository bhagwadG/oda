# .claude/BASE_SPEC.md — Global Spec Rules (Read First)

## Purpose
Baseline rules for all spec-driven development in this repo.

## Mandatory workflow for every feature
### Step 0 — Read context
Read:
1) PRD.md
2) CLAUDE.md
3) .claude/BASE_SPEC.md
4) the specific feature spec in .claude/specs/

### Step 1 — Interview (deep, not surface-level)
Before writing code, conduct a thorough interview to resolve missing decisions and constraints.

**If an AskUserQuestionTool exists, use it.** Otherwise ask in chat.

Interview topics (as relevant):
- success criteria and UX expectations
- tech stack preferences (Python libs, storage)
- local vs container parity expectations
- config/env/secrets approach
- output formatting + PDF/email requirements (when relevant)
- cost controls (caps/TTLs/model routing)
- AWS constraints (when relevant)

### Step 2 — PLAN MODE REQUIRED
Always produce a **Plan** section before implementation:
- scope (what will change)
- steps (ordered)
- acceptance criteria mapped to PRD/spec
- tests to add
- risks + rollback

Do not implement until the user either:
- explicitly says “go ahead”, OR
- the user prompt explicitly requests implementation without confirmation.

### Step 3 — Execute
Implement only what’s in plan.

### Step 4 — Verify
Run tests (or add them), and do a sample run if applicable.

## Spec style requirements
Each feature spec must include: Goal, Non-goals, Acceptance criteria, Test plan.
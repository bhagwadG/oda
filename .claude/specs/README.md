# .claude/README.md — How to Use Specs in This Repo

## How specs work here
- Baseline rules: `.claude/specs/BASE_SPEC.md`
- Feature specs: `.claude/specs/*.md`

For every feature:
1) Read PRD.md and CLAUDE.md
2) Read `.claude/specs/BASE_SPEC.md`
3) Read the feature spec
4) Interview the user deeply (AskUserQuestionTool if available)
5) Present a plan
6) Implement
7) Add/Run tests

## Why
This prevents shallow implementation and forces explicit decisions.
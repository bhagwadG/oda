# .claude/specs/01_REPO_SKELETON.md — Feature 01: Repo Skeleton + Minimal CLI

## Goal
Create a minimal working skeleton of ODA that supports:
- running locally via a CLI entrypoint
- creating a correctly-named output folder per run
- writing placeholder artifacts + a valid meta.json
- a minimal test suite that validates the skeleton run

## Non-goals
- No real web fetching or crawling
- No MCP integration yet
- No LLM calls yet
- No AWS deployment yet
- No PDF generation yet (PDF can be a placeholder file name in meta/output)

## Acceptance criteria
- `python -m oda run --type digital` completes successfully and writes all required output files.
- The output folder format matches PRD expectations.
- Tests pass.

## Test plan
- Add tests that run the pipeline (or CLI) and assert:
  - required files exist
  - meta.json is schema-valid
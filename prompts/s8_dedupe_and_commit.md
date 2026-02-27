# Stage: dedupe_and_commit

## Purpose
Check the candidate against the existing ledger for novelty.
If novel, commit to ledger. If duplicate or near-duplicate, kill.

## Inputs
- `Candidate` (top candidate)
- `IcScoreResult`
- Ledger file: config.app.ledger_path (ledger.jsonl)
- Run context

## Outputs
- `DedupeResult` — status: novel | duplicate | near_duplicate

## Dedupe logic
- Exact match: same title or same slug → duplicate
- Near-duplicate: semantic similarity > 0.85 (cosine on embeddings or keyword overlap)
- Novel: no match found

## Commit
- If novel and verdict != KILL: append LedgerEntry to ledger.jsonl

## TODO: implement logic
Replace this file with real dedupe logic using ledger lookup + similarity scoring.
For V1 skeleton, always returns novel (no ledger lookup).

# Stage: feasibility_check

## Purpose
Evaluate each candidate for MVP/validation feasibility, budget fit, and red-tape risk.
Kill candidates that fail. Return ranked list of candidates that pass.

## Inputs
- `list[Candidate]` from s3_synthesize_candidates
- Config: validation_budget ($100–$500 digital, $1k–$2k physical), avoid_categories

## Outputs
- `(list[Candidate], list[KilledCandidate])` — passed and killed

## Feasibility criteria
- Can it be validated in ≤7 days?
- Can an MVP be built in ≤14 days (digital) or piloted (physical)?
- Does it require long government approvals for first revenue? (auto-kill if yes)
- Is the buyer clear and budget quantified?
- Is it a "pure wrapper" with no defensibility? (auto-kill)
- Marketplace with no supply plan? (auto-kill)

## TODO: implement prompt
Replace this file with a real prompt template that evaluates each Candidate
against the feasibility criteria and returns pass/kill decisions with reasons.

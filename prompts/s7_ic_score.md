# Stage: ic_score

## Purpose
Score the shipped candidate on the IC rubric (8 dimensions, 0–5 each, max 40).
SHIP if total ≥ 30. HOLD if 22–29. KILL if < 22.

## Inputs
- `NarrativeArtifacts` from s6_narrate_outputs
- `EvidencePack` from s5_evidence_digest
- `Candidate`
- Run context: config.quality_gates.ic_scoring

## Outputs
- `IcScoreResult` — rubric scores, total, verdict, verdict_reason

## Rubric dimensions (0–5 each)
1. why_now_strength — is the timing argument compelling and specific?
2. buyer_budget_clarity — is the buyer identified with budget evidence?
3. speed_to_validation — can this be validated in ≤7 days?
4. speed_to_mvp — can MVP be built in ≤14d digital / piloted physically?
5. moat_path — is there a defensible advantage path?
6. unit_economics_potential — are the unit economics attractive?
7. competition_intensity_or_wedge — is competition manageable or wedge clear?
8. execution_fit — does this fit a small team with limited budget?

## Auto-kill triggers
- unclear payer
- long approvals required for first revenue
- pure LLM wrapper with no differentiation
- marketplace with no supply plan
- developer productivity

## TODO: implement prompt
Replace this file with a real LLM prompt that scores each dimension
and returns a structured IcScoreResult with verdict justification.

# Stage: synthesize_candidates

## Purpose
Synthesize 2–3 high-potential opportunity candidates from filtered signal cards.
Each candidate must be grounded in the signals and pass the hard guardrails.

## Inputs
- `list[SignalCard]` from s2_filter_signals
- Run context: run_type (digital/physical), config.run.max_candidates

## Outputs
- `list[Candidate]` — 2–3 candidates, each with:
  - title, slug, opportunity_type, geography
  - why_now, buyer, pain_point, wedge
  - signal_card_ids (which signals support this candidate)

## Guardrails
- Each candidate must cite ≥2 signal_card_ids from different tiers
- opportunity_type must match run_type
- No dev productivity ideas
- India-first framing required unless US-only is strongly justified

## TODO: implement prompt
Replace this file with a real prompt template that instructs the best LLM to
synthesize 2–3 Candidate objects grounded in the provided signal cards.

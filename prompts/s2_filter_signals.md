# Stage: filter_signals

## Purpose
Filter raw signal cards against hard constraints and quality heuristics.
Remove signals that violate guardrails; score and rank the rest.

## Inputs
- `list[SignalCard]` from s1_collect_signals
- Config: avoid_categories, geography_weights, quality_gates

## Outputs
- `list[SignalCard]` — filtered and ranked

## Filter rules
- Drop if signal_class implies developer_productivity
- Drop if geography = "us" and no India angle exists
- Prefer cards with source_tier ≤ 2 or geography = "india"
- Remove duplicate signals (same URL or near-identical summary)

## TODO: implement prompt
Replace this file with a real prompt template that instructs the LLM to apply
the filter rules above and return a ranked, deduplicated list of signal cards.

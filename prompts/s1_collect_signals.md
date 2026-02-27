# Stage: collect_signals

## Purpose
Collect raw signals from tiered sources (Tier 1–5) and normalize them into `SignalCard` objects.
Each card must include: title, source_url, tier, source_type, geography, signal_class, summary.

## Inputs
- Run context: run_type, run_date, config (cadence, source tiers, fetch caps)
- Source list from config (tiered source map in PRD §5A)

## Outputs
- `list[SignalCard]` — validated against SignalCard schema

## Guardrails
- Max signal cards per run: config.run.max_signal_cards_total
- Skip sources in avoid_categories
- India-first weighting: geography_weights.india = 1.0, us = 0.6

## TODO: implement prompt
Replace this file with a real prompt template that instructs the LLM (or MCP connector)
to collect and structure signals from the configured sources into SignalCard format.

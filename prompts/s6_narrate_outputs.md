# Stage: narrate_outputs

## Purpose
Write all narrative markdown artifacts from the candidate + evidence pack.
Use the best available LLM. Only run for the top candidate.

## Inputs
- `Candidate` (feasibility-passed)
- `EvidencePack` (with 8–12 evidence links)
- Run context

## Outputs
- `NarrativeArtifacts` with text for each required markdown file:
  - exec_brief.md
  - evidence.md
  - economics.md
  - competitors.md
  - mvp_prd.md
  - validation_plan.md
  - killed.md

## Required headings (template presence test)
- exec_brief.md: # Executive Brief, ## The Opportunity, ## Why Now, ## Why India-First, ## Tailwinds & Headwinds
- evidence.md: # Evidence Pack, ## Evidence Links, ## Source Quality Notes
- economics.md: # Economics, ## Revenue Model, ## Unit Economics, ## Budget
- competitors.md: # Competitors, ## Competitive Landscape, ## Wedge
- mvp_prd.md: # MVP PRD, ## Problem, ## Solution, ## MVP Scope, ## Non-Goals
- validation_plan.md: # Validation Plan, ## 7-Day Plan, ## Success Signals
- killed.md: # Kill Log

## Style rules
- India-first framing in exec brief
- Evidence bullets include tier, source_type, SQS, gist, why_it_matters
- Kill log: 1–3 lines per killed candidate

## TODO: implement prompt
Replace this file with real LLM prompt templates for each output section.

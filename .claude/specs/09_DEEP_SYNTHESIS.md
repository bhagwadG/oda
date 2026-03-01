# Feature 09 — Deep Synthesis Stage (s5b)

**Owner**: @Claude  
**Status**: SPEC-DRAFT-10

---

## 1) Goal

Add a new pipeline stage **s5b** between Stage 5 (evidence digest) and Stage 6 (narration).

s5b uses the **best-tier model** to reason holistically over the evidence pack before narration:
- sharpen the thesis
- pressure-test timing assumptions
- surface investor-grade objections with mitigations
- extract cross-corroborated claims

### Pipeline position

```text
s5  build_evidence_digest(candidate, ctx)                    -> EvidencePack
s5b deep_synthesize(candidate, pack, ctx)                    -> Optional[DeepSynthesisResult]   # NEW
s6  narrate_outputs(candidate, pack, deep_synthesis, ctx)    -> NarrativeArtifacts
s7  ic_score(narrative, pack, candidate, ctx)                -> IcScoreResult
```

---

## 2) Non-goals

- No additional HTTP fetching.
- No change to Stage 5 evidence collection logic.
- No change to Stage 7 rubric logic.
- No PDF/email behavior changes.
- No AWS deployment changes.

---

## 3) Policy Requirements

### R0 — Config-gated
Controlled by `deep_synthesis.enabled` in `oda_config.yaml`.
- `true` (default): stage executes.
- `false`: stage is skipped and `None` is passed to s6.

### R1 — Best-tier enforcement
s5b uses `models.deep_synthesis` tier key and this tier **must resolve to the same provider model ID as the `best` tier**.

Implementation guard:
```python
deep_tier = ctx.config.models.deep_synthesis
resolved = ctx.config.llm.models.get(deep_tier)
best_model = ctx.config.llm.models.get("best")

if best_model in (None, ""):
    raise ValueError("s5b_deep_synthesis: llm.models['best'] is missing or empty.")

if resolved in (None, ""):
    raise ValueError(
        f"s5b_deep_synthesis: models.deep_synthesis tier {deep_tier!r} "
        "does not resolve in llm.models."
    )

if resolved != best_model:
    raise ValueError(
        f"s5b_deep_synthesis: models.deep_synthesis must resolve to the 'best' "
        f"model ({best_model!r}), but resolves to {resolved!r}. "
        f"Set  models.deep_synthesis: best  in oda_config.yaml."
    )
```
This correctly handles tier aliases (e.g. `"sonnet"`, `"opus"`) without hardcoding the literal string `"best"`.

### R2 — LLM usage tracked
On successful s5b execution, append one `LlmUsage` with `stage="s5b_deep_synthesis"`.

### R3 — Graceful degradation at pipeline level
`deep_synthesize()` should not swallow exceptions.

`run_pipeline()` wraps s5b in try/except:
- on failure: log error, set `result.deep_synthesis_result = None`, set `result.deep_synthesis_error = str(exc)`, append `deep_synthesis_failed: ...` to `result.errors`
- continue pipeline and call s6 with `None`

### R4 — Backward-compatible s6 signature
Change s6 signature to:

```python
def narrate_outputs(candidate, pack, deep_synthesis, ctx) -> NarrativeArtifacts
```

Where `deep_synthesis: Optional[DeepSynthesisResult]`.

When `deep_synthesis is None`, behavior must match pre-Feature-09 narration path.

### R5 — Cost-control gate
To avoid unnecessary premium calls, s5b executes only when all are true:
- `deep_synthesis.enabled`
- evidence pack exists
- `pack.sqs_gate_passed == True`

Gate checks run **before invoking s5b**. If any gate fails, s5b is not called.

Skip reasons (stored in `DeepSynthesisStats.skip_reason`):
- `deep_synthesis.enabled=False` → `"disabled"`
- pipeline halted at s4 (no feasible candidates, no evidence pack) → `"no_evidence_pack"`
- `pack.sqs_gate_passed=False` → `"sqs_gate_failed"`
- s5b execution raised exception → `"execution_error"`

If any condition fails, mark as skipped and pass `None` to s6.

Skip-reason precedence (deterministic):
1. `no_evidence_pack`
2. `disabled`
3. `execution_error`
4. `sqs_gate_failed`
5. `""` (executed successfully)

To avoid losing context when multiple conditions are true, meta also records `skip_conditions` (list[str]) containing all matched skip predicates.
`skip_conditions` must be de-duplicated and emitted in the same deterministic precedence order as `skip_reason`.
Example ordering: `["no_evidence_pack", "disabled"]` (never `["disabled", "no_evidence_pack"]`).

> Mutual exclusivity note: `execution_error` and `sqs_gate_failed` are structurally mutually exclusive — gate checks run before s5b is invoked, so a gate failure always pre-empts execution. Multi-valued `skip_conditions` is only possible for combinations involving `no_evidence_pack` (e.g. `no_evidence_pack` + `disabled`). Implementers should not write tests for the `execution_error` + `sqs_gate_failed` combination.

---

## 4) Technical Design

### 4A) New schema — `src/oda/schemas/deep_synthesis.py`

```python
from __future__ import annotations

from typing import List, Literal
from pydantic import BaseModel, Field


class ValidatedClaim(BaseModel):
    claim: str = ""
    supporting_source_urls: List[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "medium"


class FlaggedWeakness(BaseModel):
    weakness: str = ""
    severity: Literal["critical", "major", "minor"] = "minor"
    mitigation: str = ""


class DeepSynthesisResult(BaseModel):
    refined_thesis: str = ""
    why_now_stress_test: str = ""
    validated_claims: List[ValidatedClaim] = Field(default_factory=list)
    flagged_weaknesses: List[FlaggedWeakness] = Field(default_factory=list)
    confidence_score: int = Field(default=0, ge=0, le=100)
    synthesis_notes: str = ""
```

Validation rule in stage code:
- each `supporting_source_urls` entry must be present in current evidence URL set; unknown URLs are dropped.
- sanitization semantics: canonicalize URLs, dedupe while preserving order.
- claim retention rule: if a claim has zero valid URLs after sanitization, drop that claim from `validated_claims`.

### 4B) New stage — `src/oda/stages/s5b_deep_synthesis.py`

Core behavior:
- return `None` immediately if disabled/skip conditions fail (skip path)
- **raise** on execution errors — never swallow; pipeline-level try/except handles recovery
- enforce best-tier policy
- build structured user payload and call LLM
- sanitize `validated_claims[*].supporting_source_urls` to in-pack URLs
- append usage to `ctx.llm_usage`

Return contract: `Optional[DeepSynthesisResult]`. `None` means skipped; exceptions mean failure.

Stage constants:

```python
_STAGE = "s5b_deep_synthesis"
_TIER_ATTR = "deep_synthesis"
```

### 4C) Prompt — `prompts/s5b_deep_synthesis.md`

Prompt tasks:
1. Identify corroborated claims across independent sources.
2. Stress-test why-now assumptions.
3. Flag top objections (2–3) + mitigations.
4. Provide refined thesis (<= 3 sentences).
5. Provide confidence score based on evidence quality and corroboration.

Hard constraints:
- do not invent data
- only cite provided URLs
- keep concise field limits

### 4D) Deterministic pre-pass (new)

Before LLM call, compute and pass additional structured context:
- evidence quality summary: link counts by SQS bands
- domain diversity count (distinct registered domains in pack)

This anchors LLM reasoning in deterministic substrate and reduces hallucinations.

Compatibility note:
- Both inputs are derived directly from existing `EvidencePack` fields (`links[*].sqs`, `links[*].url`) — no new schema fields are required.
- A separate numeric-signature pre-pass is **out of scope for Feature 09** because `EvidenceLink` carries no raw page text; adding that field belongs in a dedicated follow-on (see Section 10).

### 4E) Update s6 — `src/oda/stages/s6_narrate.py`

Change signature to `narrate_outputs(candidate, pack, deep_synthesis, ctx)`.

When `deep_synthesis is not None`, include a `"deep_synthesis"` key in the `user` JSON payload containing:
- `refined_thesis`
- `validated_claims` (list of `{claim, supporting_source_urls, confidence}`)
- `flagged_weaknesses` (list of `{weakness, severity, mitigation}`)

When `deep_synthesis is None`, omit the key entirely — the `user` payload is identical to the pre-Feature-09 shape.

Also update `prompts/s6_narrate_outputs.md` with explicit guidance:
- if `"deep_synthesis"` is present, prioritize `refined_thesis` in `## Why Now`
- reflect `flagged_weaknesses` in `## Tailwinds & Headwinds`
- allow `validated_claims` to strengthen evidence-backed statements
- do not invent data beyond supplied evidence/deep-synthesis payload

Do not force usage: s6 should treat deep synthesis as advisory context.

### 4F) Pipeline changes — `src/oda/pipeline.py`

Add to `PipelineResult`:

```python
deep_synthesis_result: Optional[DeepSynthesisResult] = None
errors: list[str] = field(default_factory=list)  # NEW — does not exist yet on PipelineResult
deep_synthesis_error: Optional[str] = None       # NEW — structured error signal, avoids parsing errors[]
```

Note: `MetaJson` already has an `errors: list[str]` field. The `_build_meta()` function currently passes `errors=[]` hardcoded. After this change it must pass `errors=result.errors` so pipeline-level errors (including s5b failures) reach `meta.json`.

Insert s5b between s5 and s6 with try/except fallback to `None`:

```python
try:
    result.deep_synthesis_result = deep_synthesize(candidate, result.evidence_pack, ctx)
    result.deep_synthesis_error = None
except Exception as exc:
    log.error("[s5b] deep_synthesize failed: %s", exc)
    result.deep_synthesis_result = None
    result.deep_synthesis_error = str(exc)
    result.errors.append(f"deep_synthesis_failed: {exc}")
```

In `_build_meta()`:
- pass `errors=result.errors` (not hardcoded `[]`)
- include deep synthesis stats
- include `"deep_synthesis"` in the models dictionary
- when `halted=True` or `pack is None`, set:
  - `deep_synthesis.skipped=True`
  - `deep_synthesis.skip_reason="no_evidence_pack"`
  - `deep_synthesis.skip_conditions=["no_evidence_pack"]` (plus `"disabled"` when applicable)
- `"execution_error"` is detected from `result.deep_synthesis_error is not None` (not by parsing `result.errors`)
- include `deep_synthesis.skip_conditions: list[str]` with all matched conditions, while `skip_reason` remains the primary reason by precedence

### 4G) Config changes — `src/oda/config.py`

Add:

```python
class DeepSynthesisConfig(BaseModel):
    enabled: bool = True
```

Update `ModelsConfig`:

```python
deep_synthesis: str = "best"
```

Update `OdaConfig`:

```python
deep_synthesis: DeepSynthesisConfig = Field(default_factory=DeepSynthesisConfig)
```

Backward-compatibility note:
- Existing YAML files without a `deep_synthesis` section remain valid and default to `enabled=True` via `default_factory`.

### 4H) YAML changes — `config/oda_config.yaml`

```yaml
deep_synthesis:
  enabled: true

models:
  deep_synthesis: "best"
```

> Note: `token_budgets.deep_synthesis` is intentionally omitted. The current `LlmClient` has no `max_tokens` parameter path; adding a dead YAML key is misleading. Wire it up in a dedicated follow-on when token-budget enforcement is implemented.

### 4I) Meta schema changes — `src/oda/schemas/meta.py`

Add:

```python
class DeepSynthesisStats(BaseModel):
    skipped: bool = True
    skip_reason: str = ""  # "disabled" | "no_evidence_pack" | "sqs_gate_failed" | "execution_error" | ""
    skip_conditions: list[str] = Field(default_factory=list)  # all matched conditions
    confidence_score: int = 0
    claims_validated: int = 0
    weaknesses_flagged: int = 0
```

`enabled` is intentionally omitted — it is redundant when `skipped` and `skip_reason` are present.

Ownership note:
- `deep_synthesize()` returns only `Optional[DeepSynthesisResult]` and never returns `DeepSynthesisStats`.
- `DeepSynthesisStats` is computed in pipeline/meta assembly (`_build_meta()`), using:
  - skip conditions (disabled / no pack / sqs gate failed)
  - execution failure signal (`result.deep_synthesis_error`)
  - successful result counters (confidence, claims, weaknesses)

add `deep_synthesis: DeepSynthesisStats` to `MetaJson`.

---

## 5) CLAUDE.md Contract Update

Update stage contract to:

```text
s5b: deep_synthesize(candidate, pack, ctx) -> Optional[DeepSynthesisResult]
s6:  narrate_outputs(candidate, pack, deep_synthesis, ctx) -> NarrativeArtifacts
```

---

## 6) Test Plan

### 6A) New tests — `tests/test_deep_synthesis.py`

1. Schema defaults and bounds:
- `DeepSynthesisResult()` valid
- `confidence_score` rejects <0 or >100

2. Stage runs with stub:
- returns `DeepSynthesisResult`
- usage appended with stage `s5b_deep_synthesis`

3. Stage disabled:
- returns `None`
- no usage appended

4. Best-tier enforcement:
- configure `models.deep_synthesis` to resolve to a different model than the `best` tier and assert `ValueError`
- configure `models.deep_synthesis` to resolve to the same model as `best` and assert no error

5. URL sanitization:
- returned claim URLs not in pack are removed
- canonicalized duplicates collapse to one URL
- URL order is preserved after sanitization
- claims with zero valid URLs are removed from `validated_claims`

6. Prompt payload integrity:
- verify candidate + evidence URLs + deterministic summary are present in `user`

### 6B) Pipeline tests — extend `tests/test_pipeline.py`

7. Success path:
- `result.deep_synthesis_result` populated when enabled + sqs gate passes

8. Skip path:
- when `deep_synthesis.enabled=False`, result is `None`, meta `skipped=True`, `skip_reason="disabled"`

9. Cost-control skip path:
- when `pack.sqs_gate_passed=False`, result is `None`, meta `skipped=True`, `skip_reason="sqs_gate_failed"`

10. Failure recovery path:
- patch `deep_synthesize` to raise, pipeline continues, `result.errors` contains `deep_synthesis_failed:`

11. Meta/budget wiring:
- deep synthesis stats present in meta
- `ctx.llm_usage` contains an entry with `stage="s5b_deep_synthesis"` on the run path (the current budget tracking is `LlmUsage`-based, not a `llm_calls_by_stage` counter)
- `meta.budget_and_cost.llm_calls_by_stage["s5b_deep_synthesis"] == 1` on successful execution path
- `models` includes `deep_synthesis`
- on s5b exception, meta sets `skip_reason="execution_error"`
- meta includes `skip_conditions` containing all matched conditions

12. Halted pipeline — no evidence pack:
- pipeline halts at s4 (no feasible candidates); assert s5b is never called, `_build_meta(halted=True)` still populates deep synthesis stats, and meta `skip_reason="no_evidence_pack"`

13. S6 payload injection:
- when `deep_synthesis is not None`, the mock `query` `user` arg contains the key `"deep_synthesis"` with `refined_thesis` + `validated_claims` + `flagged_weaknesses`
- when `deep_synthesis is None`, the `user` arg does NOT contain `"deep_synthesis"` key

14. S6 behavioral usage (payload-level effect):
- with non-None deep synthesis, assert `user` payload includes `deep_synthesis.refined_thesis`

15. S6 behavioral usage (instruction-level effect):
- assert stage-6 system prompt includes a stable section marker (recommended: `## Deep Synthesis Usage`) and core guidance phrases for thesis/headwinds usage
- integration test asserts stage-6 `query()` call received both:
  - `system` prompt containing deep-synthesis guidance markers
  - `user` payload containing `"deep_synthesis"` block when provided
- optional (non-blocking) assertion: mocked narrative response may preserve refined-thesis language in `exec_brief`

> Note: Tests 14 and 15 together cover both payload-level and instruction-level verification. Prompt content assertions (Test 15) are valid and intentional — they provide a lightweight contract against accidental prompt regressions.

### 6C) Signature updates

Update all direct `narrate_outputs(candidate, pack, ctx)` calls in tests to `narrate_outputs(candidate, pack, None, ctx)`.

`test_s6_narrate.py` must additionally test the non-None path: stub a minimal `DeepSynthesisResult` and assert the `user` payload contains the `"deep_synthesis"` key.

---

## 7) Acceptance Criteria

1. `python3 -m oda run --type digital` completes and `meta.json` contains `deep_synthesis` stats.
2. When deep synthesis executes successfully, s6 prompt receives refined thesis/claims/weaknesses.
3. With `deep_synthesis.enabled=false`, no s5b LLM call is made and s6 gets `None`.
4. On s5b exceptions, pipeline continues and error is persisted to `MetaJson.errors`.
5. Test suite passes with no live HTTP/LLM calls.
6. `meta.deep_synthesis` reports deterministic `skip_reason` and ordered `skip_conditions` for disabled / halted / sqs-failed / execution-error scenarios.

---

## 8) Files to Change

### New
- `src/oda/schemas/deep_synthesis.py`
- `src/oda/stages/s5b_deep_synthesis.py`
- `prompts/s5b_deep_synthesis.md`
- `tests/test_deep_synthesis.py`

### Modified
- `src/oda/config.py`
- `src/oda/schemas/meta.py`
- `src/oda/pipeline.py`
- `src/oda/stages/s6_narrate.py`
- `prompts/s6_narrate_outputs.md`
- `config/oda_config.yaml`
- `CLAUDE.md`
- `tests/test_pipeline.py`
- `tests/test_s6_narrate.py`
- `src/oda/schemas/__init__.py`

---

## 9) Revised Cost Estimate

This is **not SHIP-only by default**; s5b runs whenever enabled and preconditions pass.

Upper-bound estimate with current cadence (2 scheduled runs/week) and best-tier usage:
- calls/month: ~8 to 10
- expected added cost: low single-digit USD/month, depending on provider pricing and token sizes

If additionally run manually or if cadence expands, cost scales linearly with executed s5b calls.

---

## 10) Future Enhancements (Post-09)

1. Two-pass synthesis (analyst then skeptic) with merge.
2. Confidence calibration blend (deterministic score + model score).
3. Minimum-confidence gate for narrative influence.
4. Deep synthesis latency metrics in meta for performance tracking.

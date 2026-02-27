# Feature 05 — Real LLM Calls + Model Routing

**Owner**: @Claude
**Status**: SPEC-DRAFT

## 1. Goal

Replace all stubbed pipeline stage outputs (except Stage 5 Evidence and Stage 8 Dedupe) with real, schema-validated LLM calls. Implement config-driven model routing to control cost and quality. Enforce the "read-once" rule: only Stage 5 may perform web fetches; all other stages consume structured data.

### Non-Goals
- No new web fetching outside of Stage 5.
- No PDF generation or email sending (Feature 08).
- No new MCP connectors (Feature 06).

---

## 2. Technical Requirements

### 2A. LLM Client (`src/oda/llm.py`)

- Create a new file for a reusable `LlmClient`.
- **Dependencies**: Add an LLM provider SDK and (optionally) `instructor` to `requirements.txt` (or a dev/extra install), ensuring Python 3.9 compatibility.
- **Interface**:
    - `__init__(self, config: LlmConfig)`
    - `query(self, *, stage: str, model_name: str, system: str, user: str, response_model: Type[T]) -> LlmResult[T]`
- **Functionality**:
    - It must accept a Pydantic schema (`response_model`) and return a validated `T`.
    - **Structured Output**: Prefer `instructor` (or provider-native JSON/schema modes) so the response is parsed and validated into `response_model`.
    - **Retry Logic**: Default `max_retries=3` on validation errors. Retries must incorporate the validation error message to guide the model.
    - **Error Handling**: Raise `LlmValidationError` if retries are exhausted.
    - **Usage Accounting (required)**: Return `LlmUsage` in `LlmResult.usage`. The caller (stage function) must append this usage record to `ctx.llm_usage` (see §2E). Do not rely on parsing logs.
    - **Provider Abstraction**: Support multiple providers via `LlmConfig.provider`. Start with a single provider implementation if needed, but keep interfaces provider-neutral.
    - **Determinism**: Default to `temperature=0.0`.

**Supporting types** (define in `src/oda/llm.py`):
```python
T = TypeVar("T")

class LlmUsage(BaseModel):
    stage: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    total_tokens: int

# Plain dataclass — not used as response_model, just a return envelope.
@dataclass
class LlmResult(Generic[T]):
    value: T
    usage: LlmUsage
```

**Stub provider**:
- When `config.llm.provider == "stub"`, `query()` must return a minimal valid instance of `response_model` and `LlmUsage(total_tokens=0, ...)`.
- Use `model_construct()` with explicit empty-collection kwargs to avoid `None` on list fields (e.g., `SignalList.model_construct(signals=[])`, `CandidateList.model_construct(candidates=[])`). Do not call `model_construct()` with no arguments — unset list fields default to `None` and will crash iteration.
- The stub must never make any network calls.
- This is the default provider in `oda_config.yaml` so CI passes without API keys.

### 2B. Config Updates (`src/oda/config.py` + `config/oda_config.yaml`)

- **`LlmProviderConfig`**: A new Pydantic model to hold provider-specific details (e.g., `api_key_env_var: str`, `base_url: str = ""`). API keys must be read from environment variables at call time — never stored directly on the model.
- **`LlmConfig`**: A new model containing:
    - `provider: Literal["openai", "anthropic", "stub"] = "stub"`
    - `openai: Optional[LlmProviderConfig] = None`
    - `anthropic: Optional[LlmProviderConfig] = None`
    - `models: dict[str, str] = Field(default_factory=dict)` — mapping from logical tiers to provider model IDs (e.g., `{"cheap": "gpt-4o-mini", "medium": "gpt-4o", "best": "gpt-4o"}`). Must use `Field(default_factory=dict)` — not a bare `{}` default — so `OdaConfig()` instantiates cleanly without a YAML file.

- **Model routing (do not duplicate)**:
    - Reuse the existing `OdaConfig.models: ModelsConfig` as the stage→tier router (e.g., `scout → cheap`).
    - Feature 05 adds `OdaConfig.llm: LlmConfig = Field(default_factory=LlmConfig)` to `OdaConfig` — consistent with all other sub-config fields. No second routing object.
- **`oda_config.yaml`**: Add an `llm` section. Default `provider: stub`. The `models` map must include dummy entries for all tiers even under stub (stages run model resolution unconditionally before calling `query()`):
  ```yaml
  llm:
    provider: stub
    models:
      cheap: stub
      medium: stub
      best: stub
  ```

### 2C. Stage Implementations (`src/oda/stages/*.py`)

Stages s1, s2, s3, s4, s6, s7 will be updated. Each follows this pattern:

1. **Wrapper Models**: Define a Pydantic `BaseModel` wrapper as the `response_model` so the LLM has a clear root object.
2. **Prompt Loading**: Read the corresponding `prompts/sN_*.md` file as the **System Prompt**.
3. **Dynamic Input**: Serialize input data with `model_dump_json(indent=2)` and pass as the **User Message**.
4. **Model Resolution**: `tier = getattr(ctx.config.models, <stage_tier_key>)` → `model_name = ctx.config.llm.models[tier]`.
5. **Execution**:
    - Use the shared client: `client = ctx.llm_client` (must be initialised by the pipeline; see §2E).
    - Fail fast if missing: `if client is None: raise RuntimeError("llm_client not initialised — ensure run_pipeline() sets ctx.llm_client before Stage 1")`.
    - Call: `result = client.query(stage=..., model_name=..., system=..., user=..., response_model=...)`.
6. **Usage Append**: `ctx.llm_usage.append(result.usage)` (required for `meta.json` budget tracking).
7. **Unpacking**: Extract list/tuple from the wrapper and return.

**Stage → tier-key mapping (required)**

Use these tier keys from `ctx.config.models` consistently across the repo:
- Stage 1 `collect_signals` uses `models.scout`
- Stage 2 `filter_signals` uses `models.filter`
- Stage 3 `synthesize_candidates` uses `models.synthesis`
- Stage 4 `check_feasibility` uses `models.synthesis` (same “reasoning quality” tier as Stage 3)
- Stage 6 `narrate_outputs` uses `models.narration`
- Stage 7 `ic_score` uses `models.scoring`

**Stage naming (required)**

The `stage` string passed into `query(stage=...)` and stored in `LlmUsage.stage` must be one of:
- `s1_collect`
- `s2_filter`
- `s3_synthesize`
- `s4_feasibility`
- `s6_narrate`
- `s7_ic_score`

**Fail-fast behavior (required)**:
- If the stage tier key is missing on `ctx.config.models` (e.g. a typo like `ctx.config.models.scouting`), raise `ValueError` with an actionable message: stage name, missing attribute, and the available fields.
- If `tier` is not present in `ctx.config.llm.models`, raise `KeyError` (or `ValueError`) with: stage name, tier, and available `llm.models` keys.

**Specific wrappers**:
- `s1_collect` → `class SignalList(BaseModel): signals: list[SignalCard]`
- `s2_filter` → `class SignalList(BaseModel): signals: list[SignalCard]`
- `s3_synthesize` → `class CandidateList(BaseModel): candidates: list[Candidate]`
- `s4_feasibility` → `class FeasibilityResult(BaseModel): active: list[Candidate]; killed: list[KilledCandidate]`
  - Note: `KilledCandidate` is imported from `oda.schemas.meta`.
- `s6_narrate` → `NarrativeArtifacts` (converted to Pydantic `BaseModel` in §2F; use directly, no separate wrapper)
- `s7_ic_score` → `IcScoreResult` — already a Pydantic `BaseModel`. Use directly.
  - Note: `IcScoreResult.total_score` must be auto-computed from rubric (see §2G). Do not ask the LLM to set `total_score`.

### 2D. Prompts (`prompts/*.md`)

- Update all placeholder prompts for s1–s4, s6, s7.
- **Role**: Clearly label these as **System Instructions**.
- **Content**: Describe the *semantics* of each output field (instructor handles JSON syntax).

### 2E. `RunContext` LLM Client + Usage Accumulator (`src/oda/pipeline.py`)

Add two fields to `RunContext`:

```python
from typing import Optional

@dataclass
class RunContext:
    ...
    # Initialized by the pipeline before Stage 1. Keep Optional to avoid import cycles.
    llm_client: "Optional[LlmClient]" = None
    llm_usage: list[LlmUsage] = field(default_factory=list)  # appended by stage functions
```

- Pipeline creates one shared instance before Stage 1: `ctx.llm_client = LlmClient(ctx.config.llm)`.
- Stages must guard against `None` with a `RuntimeError`: `if ctx.llm_client is None: raise RuntimeError("llm_client not initialised — ensure run_pipeline() sets ctx.llm_client before Stage 1")`.
- No stage instantiates its own `LlmClient`.
- This avoids repeated instantiation and gives tests a single patch target: `patch.object(ctx.llm_client, 'query', ...)` or `patch.object(LlmClient, 'query', ...)`.

`_build_meta` aggregates `ctx.llm_usage` to populate `BudgetStats`:
- `llm_calls_by_stage`: count of `LlmUsage` records per stage name.
- `tokens_used_by_stage`: sum of `total_tokens` per stage name.

**"Skeleton run" warning**: The existing warning `"Skeleton run: no real LLM calls..."` must be gated on `ctx.config.llm.provider == "stub"`. Remove the warning when provider is `openai` or `anthropic`.

### 2F. `NarrativeArtifacts` → Pydantic BaseModel (`src/oda/stages/s6_narrate.py`)

`NarrativeArtifacts` is currently a plain `@dataclass`. `instructor` requires a Pydantic `BaseModel` as `response_model`. Convert it:

```python
class NarrativeArtifacts(BaseModel):
    exec_brief: str = ""
    evidence: str = ""
    economics: str = ""
    competitors: str = ""
    mvp_prd: str = ""
    validation_plan: str = ""
    killed: str = ""
```

- All fields default to `""` so the stub provider and test mocks can use `model_construct()`.
- `pipeline.py` imports `NarrativeArtifacts` from `s6_narrate` — no import-path change needed.
- The `@dataclass` import in `s6_narrate.py` can be removed once converted.

Use `NarrativeArtifacts` directly as the `response_model` for s6 (no separate wrapper needed).

### 2G. `IcScoreResult` Auto-Computed Total (`src/oda/schemas/scoring.py`)

Add a `@model_validator(mode="after")` so `total_score` is always derived from the rubric, never set by the LLM independently:

```python
from pydantic import model_validator

class IcScoreResult(BaseModel):
    ...
    total_score: int = 0  # default required; validator overwrites; instructor won't mark it required in schema
    ...
    @model_validator(mode="after")
    def _compute_total(self) -> "IcScoreResult":
        self.total_score = self.rubric.total
        return self
```

- `total_score` **must have a default of `0`**. Without it, Pydantic requires the field at construction time and the validator never runs if the LLM omits it. With `= 0`, instructor also omits it from the required-fields list in the JSON schema — the LLM may or may not provide it, but the validator is always authoritative.
- Do not describe `total_score` in the prompt; it is a computed output, not an LLM input.
- This prevents rubric scores and total diverging.

---

## 3. Acceptance Criteria & Tests

### 3A. Unit Tests (`tests/test_llm.py`)

- **`test_llm_client_returns_valid_schema`**: Mock the underlying provider API call. Provide valid JSON. Assert the client returns the correct Pydantic object.
- **`test_llm_client_retries_on_validation_error`**: Mock the API to return invalid JSON once, then valid JSON. Assert the underlying API was called twice and the final result is correct.
- **`test_llm_client_raises_after_max_retries`**: Mock the API to always return invalid JSON. Assert `LlmValidationError` is raised after `max_retries` attempts.
- **`test_llm_client_returns_usage`**: Assert `LlmResult.usage.total_tokens` is populated and non-negative.
- **`test_llm_client_stub_provider_returns_valid_object`**: Instantiate `LlmClient` with `provider=stub`. Call `query()` with a real `response_model`. Assert a valid instance is returned and `usage.total_tokens == 0`. Assert no outbound network calls are made.

### 3B. Integration Tests (`tests/test_s1_collect.py`, etc.)

- Create a test file for each updated stage.
- **Offline Only**: Stage tests should mock `LlmClient.query` directly (this is the stable seam and keeps tests provider-agnostic). The existing `_no_live_http` fixture patches `SafeFetcher.fetch` only and is insufficient for preventing accidental LLM SDK calls.
- Add a new autouse fixture `_no_live_llm` to `tests/conftest.py` that blocks outbound network calls for LLM providers. Prefer blocking sockets at the Python `socket` layer (provider-agnostic), optionally supplemented with provider-specific transport patches. This fixture should not interfere with the `stub` provider (which must never touch the network).
- **`test_stage_returns_correct_schema`**: Mock `LlmClient.query` to return `LlmResult(value=<correct_wrapper_instance>, usage=LlmUsage(..., total_tokens=10))`. Run the stage function and assert output matches the mocked data and satisfies the stage's return type.
- **`test_stage_handles_llm_error`**: Mock `LlmClient.query` to raise `LlmValidationError`. Assert the stage propagates the exception.
- **`test_stage_raises_on_missing_tier_key`**: Pass a config where the stage's tier key is absent from `ctx.config.models`. Assert `ValueError` is raised with an actionable message containing the stage name and available fields.
- **`test_stage_raises_when_llm_client_not_initialised`**: Call the stage with `ctx.llm_client = None`. Assert `RuntimeError` is raised.
- **`test_no_http_calls_from_non_s5_stages`**: Assert stages 1–4 and 6–7 make zero `SafeFetcher.fetch` calls (existing `_no_live_http` fixture covers this).

### 3C. CLI / Pipeline Test (`tests/test_pipeline.py`)

- **`test_full_pipeline_run_with_mocked_llm`**:
    - Mock `LlmClient.query` with a `side_effect` that dispatches on the `stage` kwarg and returns the correct `LlmResult` for each stage:
      ```python
      LlmResult(value=<correct_wrapper_instance>, usage=LlmUsage(stage=stage, provider="mock", model="mock", input_tokens=5, output_tokens=5, total_tokens=10))
      ```
    - Run the full `oda run` command.
    - Assert `meta.json` and all 7 output artifacts are created with content derived from the mocked LLM responses.
    - Assert `run_id` is based on the candidate slug from the mocked Stage 3 response.
    - Assert `meta.json.budget_and_cost.llm_calls_by_stage` and `tokens_used_by_stage` are non-empty.
    - Assert the "Skeleton run" warning is absent in `meta.json.warnings`.

---

## 4. Files Changed

- `src/oda/llm.py` — new: `LlmClient`, `LlmUsage`, `LlmResult`, `LlmValidationError`
- `src/oda/config.py` — add `LlmProviderConfig`, `LlmConfig`; add `OdaConfig.llm: LlmConfig`
- `config/oda_config.yaml` — add `llm` section with `provider: stub`
- `src/oda/schemas/scoring.py` — add `@model_validator` to auto-compute `IcScoreResult.total_score`
- `src/oda/stages/s6_narrate.py` — convert `NarrativeArtifacts` from `@dataclass` to Pydantic `BaseModel`
- `src/oda/stages/s1_collect.py`, `s2_filter.py`, `s3_synthesize.py`, `s4_feasibility.py`, `s6_narrate.py`, `s7_ic_score.py` — replace stubs with `LlmClient.query` calls
- `src/oda/pipeline.py` — add `RunContext.llm_client` and `RunContext.llm_usage`; initialise `ctx.llm_client = LlmClient(ctx.config.llm)` before Stage 1; update `_build_meta` to populate `BudgetStats`; gate "Skeleton run" warning on `provider == "stub"`
- `prompts/s1_collect_signals.md`, `s2_filter_signals.md`, `s3_synthesize_candidates.md`, `s4_feasibility_check.md`, `s6_narrate_outputs.md`, `s7_ic_score.md` — replace placeholders with real system prompts
- `tests/conftest.py` — add `_no_live_llm` autouse fixture
- `tests/test_llm.py` — new
- `tests/test_s1_collect.py`, `test_s2_filter.py`, `test_s3_synthesize.py`, `test_s4_feasibility.py`, `test_s6_narrate.py`, `test_s7_ic_score.py` — new
- `tests/test_pipeline.py` — new (or extend existing)

---

## 5. Implementation Plan

1. **Schema fixes**: Add `@model_validator` to `IcScoreResult`; convert `NarrativeArtifacts` to Pydantic `BaseModel`.
2. **Config**: Add `LlmProviderConfig`, `LlmConfig` to `config.py`; add `llm` section to `oda_config.yaml`.
3. **RunContext accumulator**: Add `llm_client` and `llm_usage` fields to `RunContext`; update `run_pipeline` to initialise `ctx.llm_client` before Stage 1; update `_build_meta`.
4. **LLM Client**: Implement `LlmClient` with stub provider, retry logic, and usage tracking in `llm.py`.
5. **Tests (LLM + conftest)**: Write `test_llm.py`; add `_no_live_llm` fixture to `conftest.py`.
6. **Stages (one by one)**: Update s1 → write `test_s1_collect.py`; repeat for s2, s3, s4, s6, s7.
7. **Prompts**: Update all 6 `.md` files in `prompts/`.
8. **Pipeline test**: Implement `test_full_pipeline_run_with_mocked_llm`.
9. **Final review**: Run full test suite; ensure all 114+ tests pass.

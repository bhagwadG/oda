# Feature 07 — PDF Generation + Email Delivery (SES Raw Email)

**Owner**: @Claude
**Status**: SPEC-DRAFT-3

## 1) Goal

After a run completes and markdown artifacts are written, generate a **single PDF** from the run’s markdown outputs and send an email with the PDF **attached**.

This operationalizes PRD.md §2 Goal #8 (“Deliver results via email with a PDF attachment (required)”) and CLAUDE.md §8 (“Each SHIP run must generate a single PDF… The email must attach the PDF. In AWS SES API mode, use SendRawEmail for attachments.”).

### Where this happens in the system
- Pipeline stages remain **1–8** unchanged.
- This feature extends the existing “Output Writer” behavior in `src/oda/output.py`:
  1) write `.md` artifacts
  2) build PDF
  3) send email (optional, config-gated)
  4) write `meta.json` with accurate `pdf_and_email` status

## 2) Non-goals

- No AWS deployment/ECS/EventBridge/S3 wiring (Feature 08).
- No HTML/CSS “pretty” rendering requirements; PDF can be minimal but must be readable.
- No inbound reply processing.
- No PDF generation or email sending for halted runs or failed runs.
- No PDF/email for non-SHIP runs by default (HOLD/KILL). (This satisfies “don’t email killed-only runs”.)

## 3) Product / Policy Requirements (Must Hold)

### 3A) Required artifacts and attachment
- For a successful **SHIP** run, PDF must include the same sections already written as markdown:
  - `exec_brief`, `evidence`, `economics`, `competitors`, `mvp_prd`, `validation_plan`, and `killed`.
- The outgoing email must attach the generated PDF.

Definitions:
- "Eligible run" = `result.meta` exists AND `result.meta.quality_gates.final_decision == "SHIP"`.  
  (`final_decision` lives on `MetaJson.quality_gates: QualityGateResults`, not `pipeline_results`)
- “Halted run” = pipeline halted after Stage 4 (no feasible candidates). In this case, outputs are placeholders and **no PDF/email** must be attempted.
- “Failed run” = pipeline did not complete successfully (exception in stages or missing `result.narrative`/`result.meta`). In this case, **no PDF/email** must be attempted.

Note on `killed.md`:
- `killed.md` is the “Kill Log” section produced in the narrative outputs. It summarizes candidates rejected at feasibility (Stage 4) and why; it can be empty.

### 3B) Deterministic logging
- `meta.json` must reflect the actual outcome:
  - `meta.pdf_and_email.pdf_generated`
  - `meta.pdf_and_email.pdf_path`
  - `meta.pdf_and_email.email_sent`
  - `meta.pdf_and_email.email_recipients`
  - `meta.pdf_and_email.email_error`

Additionally:
- On PDF/email failures (soft failures), the failure must be visible in both:
  - application logs (`logging` at ERROR level)
  - `meta.json` (populate `meta.pdf_and_email.email_error` and append an entry to `meta.errors`)

### 3C) Safety
- Never log secrets (AWS keys, email bodies containing secrets).
- Tests must not perform any real network calls.

## 4) Technical Design

### 4A) New module: PDF

**New file**
- `src/oda/pdf.py`

**Core function**
```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class PdfBuildResult:
    pdf_path: Path
    pages: int
    bytes_written: int


def build_run_pdf(*, out_dir: Path, run_id: str, run_date: str, run_type: str, slug: str,
                  include_sections: list[str], filename_template: str) -> PdfBuildResult:
    """Build a single PDF for the run, reading markdown files from out_dir."""
```

**Implementation approach (minimal + portable)**
- Use a pure-Python PDF library (e.g., `fpdf2`) and render the markdown as readable text.
- The PDF does not need to support perfect Markdown rendering; it must preserve section headings and include the content.
- The function concatenates sections in a fixed order and writes a single PDF file in the run output directory.

**Dependency**
- Add `fpdf2` to runtime dependencies.

### 4B) New module: Email (SES)

**New file**
- `src/oda/emailer.py`

**Core function**
```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class EmailSendResult:
    sent: bool
    recipients: list[str]
    error: str


def send_run_email_with_pdf(*, subject: str, body_text: str, sender: str, recipients: list[str],
                            pdf_path: Path, aws_region: str) -> EmailSendResult:
    """Send a multipart email via AWS SES SendRawEmail with a PDF attachment."""
```

**SES delivery**
- Use AWS SES **SendRawEmail** with a multipart MIME message.
- Use `boto3` SES client (`boto3.client("ses", region_name=aws_region)`).
- Attachment must be base64 encoded and have `Content-Type: application/pdf`.

**Exception handling contract**
- `send_run_email_with_pdf` must **catch all exceptions internally** (boto3 `ClientError`, `ImportError` when boto3 is unavailable, any other `Exception`) and return `EmailSendResult(sent=False, recipients=recipients, error=str(e))`.
- It must **never propagate** an exception to the caller; `output.py` relies on `send_res.sent` and `send_res.error` exclusively.

**Dependencies**
- Add `boto3` as an optional dependency group (recommended: `.[aws]`).

### 4C) Output writer integration

**Modify** `src/oda/output.py`:
- After writing `.md` artifacts and before writing `meta.json`:
  1) Generate the PDF if enabled
  2) Send the email if enabled
  3) Mutate `result.meta.pdf_and_email` accordingly

Template ownership rule:
- `build_run_pdf(...)` is the **single owner** of `filename_template` expansion and returns the final `pdf_path`.
- `output.py` must not separately compute `pdf_path` from the template.

Pseudo-flow:
```python
# write markdowns...

config = ctx.config

halted = result.narrative is None
eligible = (
    (not halted)
    and (result.meta is not None)
    and (result.meta.quality_gates.final_decision == "SHIP")
)

if result.meta:
    # 1) PDF
    if eligible and config.email.pdf_attachment.enabled:
        try:
            pdf_res = build_run_pdf(
                out_dir=ctx.output_dir,
                run_id=ctx.run_id,
                run_date=ctx.run_date,
                run_type=ctx.run_type,
                slug=ctx.slug,
                include_sections=config.email.pdf_attachment.include_sections,
                filename_template=config.email.pdf_attachment.filename_template,
            )
            result.meta.pdf_and_email.pdf_generated = True
            result.meta.pdf_and_email.pdf_path = str(pdf_res.pdf_path)
            log.info(f"Generated PDF → {pdf_res.pdf_path}")
        except Exception as exc:
            log.error(f"PDF generation failed: {exc}")
            result.meta.pdf_and_email.pdf_path = ""
            result.meta.errors.append(f"pdf_generation_failed: {exc}")

    # 2) Email
    if (
        eligible
        and config.email.enabled
        and config.email.to
        and config.email.from_
        and config.aws.ses.enabled
        and config.aws.ses.mode == "api"
        and result.meta.pdf_and_email.pdf_generated
    ):
        send_res = send_run_email_with_pdf(
            subject=f"{config.email.subject_prefix} [{ctx.run_type}] {ctx.run_id}",
            body_text=result.narrative.exec_brief if result.narrative else "",
            sender=config.email.from_,
            recipients=config.email.to,
            pdf_path=Path(result.meta.pdf_and_email.pdf_path),
            aws_region=config.aws.region,  # requires AwsConfig on OdaConfig (see below)
        )
        result.meta.pdf_and_email.email_sent = send_res.sent
        result.meta.pdf_and_email.email_recipients = send_res.recipients
        result.meta.pdf_and_email.email_error = send_res.error
        if send_res.sent:
            log.info(f"Email sent → recipients={send_res.recipients}")
        else:
            log.error(f"Email send failed: {send_res.error}")
            result.meta.errors.append(f"email_send_failed: {send_res.error}")

    # 3) Write meta.json last
    write meta.json
```

Logging requirements (so cloud runs surface failures):
- On success:
  - `log.info("Generated PDF → ...")`
  - `log.info("Email sent → recipients=...")`
- On failure (soft):
  - `log.error("PDF generation failed: ...")`
  - `log.error("Email send failed: ...")`
  - Ensure `meta.pdf_and_email.email_error` (or PDF error) is non-empty and append a string to `meta.errors`.

### 4D) Config changes

#### `src/oda/config.py`
Extend configuration parsing to match existing `config/oda_config.yaml` keys (already present but currently ignored by the schema).

1) Extend `EmailConfig` to include `pdf_attachment`.
2) Add a minimal `AwsConfig` (and `SesConfig`) to support SES API mode configuration.

```python
class PdfAttachmentConfig(BaseModel):
    enabled: bool = True
    include_sections: list[str] = Field(default_factory=lambda: [
        "exec_brief",
        "evidence",
        "economics",
        "competitors",
        "mvp_prd",
        "validation_plan",
        "killed",
    ])
    filename_template: str = "ODA_{type}_{date}_{slug}.pdf"


class SesConfig(BaseModel):
    enabled: bool = True
    mode: str = "api"  # for Feature 07 we only implement "api" via SendRawEmail
    configuration_set: str = ""


class AwsConfig(BaseModel):
    region: str = "us-east-1"
    ses: SesConfig = Field(default_factory=SesConfig)


class EmailConfig(BaseModel):
    enabled: bool = True
    to: list[str] = Field(default_factory=list)
    from_: str = Field("", alias="from")
    subject_prefix: str = "ODA"
    include_exec_brief_inline: bool = True
    attach_artifacts: bool = False
    include_s3_links: bool = True

    pdf_attachment: PdfAttachmentConfig = Field(default_factory=PdfAttachmentConfig)

    model_config = {"populate_by_name": True}
```

3) **Add `aws: AwsConfig` to `OdaConfig`** — this is required so `ctx.config.aws.region` resolves at runtime:
```python
class OdaConfig(BaseModel):
    # ... existing fields ...
    aws: AwsConfig = Field(default_factory=AwsConfig)  # ADD THIS
    email: EmailConfig = Field(default_factory=EmailConfig)
    # ... rest unchanged ...
```

Notes:
- Default behavior remains safe if `email.to` is empty: skip sending.
- If SES is disabled (`aws.ses.enabled=false`) or `boto3` is unavailable at runtime and email is enabled, set `email_error` with an actionable message.

#### `config/oda_config.yaml`
Add `killed` to the `include_sections` list (currently missing from the yaml but present in `PdfAttachmentConfig` defaults):
```yaml
  pdf_attachment:
    enabled: true
    include_sections:
      - "exec_brief"
      - "evidence"
      - "economics"
      - "competitors"
      - "mvp_prd"
      - "validation_plan"
      - "killed"         # ADD THIS
    filename_template: "ODA_{type}_{date}_{slug}.pdf"
```

Ensure the existing `aws:` and `email.pdf_attachment` blocks are actually parsed by Pydantic after this change.

### 4E) Schema changes

`src/oda/schemas/meta.py` already contains `PdfEmailStats` and fields needed.
No schema changes required.

## 5) Acceptance Criteria

1. **PDF created for shipped runs**: After `oda run --type digital`, the run output directory contains a single PDF file named by `filename_template`.
2. **PDF contains all included sections**: The PDF includes headings for each `include_sections` entry.
3. **Email attaches PDF**: When SES is enabled and configured, an email is sent with the PDF attached.
4. **meta.json correctness**: `meta.pdf_and_email.*` fields reflect the real outcome (success/failure + error text).
5. **Offline tests**: Test suite performs no network calls; SES client is mocked.
6. **No PDF/email on halted/failed/non-SHIP**: Halted runs, failed runs, and non-SHIP runs never attempt PDF/email; `meta.pdf_and_email.*` remains false/empty and logs include a clear skip reason at INFO.

## 6) Test Plan

### 6A) Unit tests
- `tests/test_pdf.py`
  - Build a PDF from fixture markdown files and assert:
    - file exists
    - starts with `%PDF` magic bytes
    - non-zero size

- `tests/test_emailer.py`
  - Patch `boto3.client(...).send_raw_email` and assert:
    - raw MIME bytes contain a PDF attachment part
    - base64 is present
    - recipients propagated

### 6B) Integration-ish test
- `tests/test_output_pdf_email.py`
  - Create a minimal `PipelineResult` with:
    - `ctx.output_dir` pointing at a temp dir
    - a stub `narrative` with markdown strings
    - a `meta` instance
  - Patch PDF builder and email sender and assert:
    - `meta.pdf_and_email` fields updated
    - `meta.json` written after updates

## 7) Files to Change

**New**
- `src/oda/pdf.py`
- `src/oda/emailer.py`
- `tests/test_pdf.py`
- `tests/test_emailer.py`
- `tests/test_output_pdf_email.py`

**Modified**
- `src/oda/config.py` — add `PdfAttachmentConfig`, `SesConfig`, `AwsConfig`; extend `EmailConfig`; add `aws: AwsConfig` to `OdaConfig`
- `src/oda/output.py` — add PDF + email invocation block (before `meta.json` write)
- `config/oda_config.yaml` — add `killed` to `email.pdf_attachment.include_sections`
- `requirements.txt` and/or `pyproject.toml` (add `fpdf2`; add optional `boto3` extra)

## 8) Open Questions

~~Should the PDF include `killed.md` by default?~~ **Resolved: yes.** `killed` is included in both `PdfAttachmentConfig.include_sections` defaults and `oda_config.yaml`.

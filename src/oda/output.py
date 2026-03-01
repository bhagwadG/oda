from __future__ import annotations

import logging
from pathlib import Path

from oda.emailer import send_run_email_with_pdf
from oda.pdf import build_run_pdf
from oda.pipeline import PipelineResult

log = logging.getLogger(__name__)

REQUIRED_FILES = [
    "exec_brief.md",
    "evidence.md",
    "economics.md",
    "competitors.md",
    "mvp_prd.md",
    "validation_plan.md",
    "killed.md",
    "meta.json",
]


def write_run_outputs(result: PipelineResult) -> Path:
    """Write all output artifacts for the run. Returns the output directory path."""
    ctx = result.ctx
    out_dir = ctx.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    narrative = result.narrative

    if narrative:
        _write(out_dir / "exec_brief.md", narrative.exec_brief)
        _write(out_dir / "evidence.md", narrative.evidence)
        _write(out_dir / "economics.md", narrative.economics)
        _write(out_dir / "competitors.md", narrative.competitors)
        _write(out_dir / "mvp_prd.md", narrative.mvp_prd)
        _write(out_dir / "validation_plan.md", narrative.validation_plan)
        _write(out_dir / "killed.md", narrative.killed)
    else:
        # Halted pipeline — write placeholder files
        for fname in REQUIRED_FILES:
            if fname == "meta.json":
                continue
            heading = fname.replace(".md", "").replace("_", " ").title()
            _write(out_dir / fname, f"# {heading}\n\n_Pipeline halted: no feasible candidates._\n")

    if result.meta:
        config = ctx.config
        halted = result.narrative is None
        decision = result.meta.quality_gates.final_decision
        eligible_for_pdf = (not halted) and (
            (decision == "SHIP")
            or (ctx.local_mode and decision == "HOLD")
        )
        eligible_for_email = (
            (not halted)
            and (decision == "SHIP")
        )

        # 1) PDF — for SHIP runs and all successful local runs
        if eligible_for_pdf and config.email.pdf_attachment.enabled:
            try:
                pdf_res = build_run_pdf(
                    out_dir=out_dir,
                    run_id=ctx.run_id,
                    run_date=ctx.run_date,
                    run_type=ctx.run_type,
                    slug=ctx.slug,
                    include_sections=config.email.pdf_attachment.include_sections,
                    filename_template=config.email.pdf_attachment.filename_template,
                )
                result.meta.pdf_and_email.pdf_generated = True
                result.meta.pdf_and_email.pdf_path = str(pdf_res.pdf_path)
                log.info("Generated PDF \u2192 %s", pdf_res.pdf_path)
            except Exception as exc:
                log.error("PDF generation failed: %s", exc)
                result.meta.pdf_and_email.pdf_path = ""
                result.meta.errors.append(f"pdf_generation_failed: {exc}")

        # 2) Email — only if PDF succeeded and SES is configured
        if (
            eligible_for_email
            and config.email.enabled
            and config.email.to
            and config.email.from_
            and config.aws.ses.enabled
            and config.aws.ses.mode == "api"
            and result.meta.pdf_and_email.pdf_generated
        ):
            send_res = send_run_email_with_pdf(
                subject=(
                    f"{config.email.subject_prefix} [{ctx.run_type}] {ctx.run_id}"
                ),
                body_text=(result.narrative.exec_brief if result.narrative else ""),
                sender=config.email.from_,
                recipients=config.email.to,
                pdf_path=Path(result.meta.pdf_and_email.pdf_path),
                aws_region=config.aws.region,
            )
            result.meta.pdf_and_email.email_sent = send_res.sent
            result.meta.pdf_and_email.email_recipients = send_res.recipients
            result.meta.pdf_and_email.email_error = send_res.error
            if send_res.sent:
                log.info("Email sent \u2192 recipients=%s", send_res.recipients)
            else:
                log.error("Email send failed: %s", send_res.error)
                result.meta.errors.append(f"email_send_failed: {send_res.error}")

        # 3) Write meta.json last so it reflects PDF/email outcome
        meta_path = out_dir / "meta.json"
        meta_path.write_text(
            result.meta.model_dump_json(indent=2),
            encoding="utf-8",
        )
        log.info("Wrote meta.json \u2192 %s", meta_path)

    log.info(f"Run outputs written to: {out_dir}")
    return out_dir


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    log.debug(f"Wrote {path.name}")

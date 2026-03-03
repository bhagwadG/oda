"""Integration tests for output.py PDF + email invocation block (Feature 07)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest

from oda.config import OdaConfig, load_config
from oda.emailer import EmailSendResult
from oda.output import write_run_outputs
from oda.pdf import PdfBuildResult
from oda.pipeline import PipelineResult, RunContext
from oda.schemas.meta import MetaJson, QualityGateResults
from oda.stages.s6_narrate import NarrativeArtifacts


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

def _make_ctx(tmp_path: Path, config: Optional[OdaConfig] = None) -> RunContext:
    cfg = config or OdaConfig()
    return RunContext(
        run_type="digital",
        run_date="2026-02-27",
        config=cfg,
        output_dir=tmp_path / "outputs" / "2026-02-27_digital_test",
        slug="test",
    )


def _make_narrative() -> NarrativeArtifacts:
    return NarrativeArtifacts(
        exec_brief="# Exec Brief\n\nSummary.",
        evidence="# Evidence\n\nLinks.",
        economics="# Economics\n\nNumbers.",
        competitors="# Competitors\n\nFoo.",
        mvp_prd="# MVP PRD\n\nPRD.",
        validation_plan="# Validation Plan\n\nPlan.",
        killed="# Kill Log\n\n_None._",
    )


def _make_meta(decision: str = "SHIP") -> MetaJson:
    meta = MetaJson(
        run_id="2026-02-27_digital_test",
        run_date="2026-02-27",
        run_type="digital",
        timezone="America/New_York",
    )
    meta.quality_gates = QualityGateResults(
        ic_verdict=decision,  # type: ignore[arg-type]
        final_decision=decision,  # type: ignore[arg-type]
    )
    return meta


def _ship_config(tmp_path: Path) -> OdaConfig:
    """Config with PDF enabled, SES enabled api mode, and a recipient list."""
    cfg = OdaConfig()
    cfg.email.enabled = True
    cfg.email.to = ["recipient@example.com"]
    cfg.email.from_ = "sender@example.com"
    cfg.email.pdf_attachment.enabled = True
    cfg.aws.ses.enabled = True
    cfg.aws.ses.mode = "api"
    return cfg


def _fake_pdf_result(out_dir: Path) -> PdfBuildResult:
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = out_dir / "ODA_digital_2026-02-27_test.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\nfake\n%%EOF\n")
    return PdfBuildResult(pdf_path=pdf_path, pages=3, bytes_written=pdf_path.stat().st_size)


# ---------------------------------------------------------------------------
# SHIP run — PDF + email both succeed
# ---------------------------------------------------------------------------

class TestShipRunPdfAndEmail:
    def test_pdf_generated_flag_set(self, tmp_path):
        ctx = _make_ctx(tmp_path, _ship_config(tmp_path))
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf) as mock_pdf, \
             patch("oda.output.send_run_email_with_pdf",
                   return_value=EmailSendResult(sent=True, recipients=["recipient@example.com"])):
            write_run_outputs(result)

        assert result.meta.pdf_and_email.pdf_generated is True
        assert result.meta.pdf_and_email.pdf_path == str(fake_pdf.pdf_path)
        mock_pdf.assert_called_once()

    def test_email_sent_flag_set(self, tmp_path):
        ctx = _make_ctx(tmp_path, _ship_config(tmp_path))
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf), \
             patch("oda.output.send_run_email_with_pdf",
                   return_value=EmailSendResult(sent=True, recipients=["recipient@example.com"])) as mock_email:
            write_run_outputs(result)

        assert result.meta.pdf_and_email.email_sent is True
        assert result.meta.pdf_and_email.email_recipients == ["recipient@example.com"]
        assert result.meta.pdf_and_email.email_error == ""
        mock_email.assert_called_once()

    def test_meta_json_written_after_pdf_email(self, tmp_path):
        ctx = _make_ctx(tmp_path, _ship_config(tmp_path))
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf), \
             patch("oda.output.send_run_email_with_pdf",
                   return_value=EmailSendResult(sent=True, recipients=["r@example.com"])):
            write_run_outputs(result)

        import json
        meta_path = ctx.output_dir / "meta.json"
        assert meta_path.exists()
        data = json.loads(meta_path.read_text())
        assert data["pdf_and_email"]["pdf_generated"] is True
        assert data["pdf_and_email"]["email_sent"] is True


# ---------------------------------------------------------------------------
# SHIP run — soft failures
# ---------------------------------------------------------------------------

class TestShipRunSoftFailures:
    def test_pdf_failure_records_in_meta_errors(self, tmp_path):
        ctx = _make_ctx(tmp_path, _ship_config(tmp_path))
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))

        with patch("oda.output.build_run_pdf", side_effect=RuntimeError("fpdf crash")), \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        assert result.meta.pdf_and_email.pdf_generated is False
        assert any("pdf_generation_failed" in e for e in result.meta.errors)
        # Email must NOT be attempted if PDF failed
        mock_email.assert_not_called()

    def test_email_failure_records_in_meta_errors(self, tmp_path):
        ctx = _make_ctx(tmp_path, _ship_config(tmp_path))
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf), \
             patch("oda.output.send_run_email_with_pdf",
                   return_value=EmailSendResult(sent=False, recipients=[], error="SES rejected")):
            write_run_outputs(result)

        assert result.meta.pdf_and_email.email_sent is False
        assert result.meta.pdf_and_email.email_error == "SES rejected"
        assert any("email_send_failed" in e for e in result.meta.errors)

    def test_meta_json_written_even_after_pdf_failure(self, tmp_path):
        ctx = _make_ctx(tmp_path, _ship_config(tmp_path))
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))

        with patch("oda.output.build_run_pdf", side_effect=RuntimeError("crash")), \
             patch("oda.output.send_run_email_with_pdf"):
            write_run_outputs(result)

        assert (ctx.output_dir / "meta.json").exists()


# ---------------------------------------------------------------------------
# Halted run — no PDF/email attempt
# ---------------------------------------------------------------------------

class TestHaltedRun:
    def test_halted_run_skips_pdf_and_email(self, tmp_path):
        ctx = _make_ctx(tmp_path, _ship_config(tmp_path))
        meta = _make_meta("HOLD")
        result = PipelineResult(ctx=ctx, narrative=None, meta=meta)  # halted = narrative is None

        with patch("oda.output.build_run_pdf") as mock_pdf, \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        mock_pdf.assert_not_called()
        mock_email.assert_not_called()
        assert result.meta.pdf_and_email.pdf_generated is False
        assert result.meta.pdf_and_email.email_sent is False


# ---------------------------------------------------------------------------
# Non-SHIP run (HOLD / KILL) — PDF generated, email skipped
# ---------------------------------------------------------------------------

class TestNonShipRun:
    @pytest.mark.parametrize("decision", ["HOLD", "KILL"])
    def test_non_ship_run_generates_pdf_skips_email(self, tmp_path, decision):
        ctx = _make_ctx(tmp_path, _ship_config(tmp_path))
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta(decision))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf) as mock_pdf, \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        mock_pdf.assert_called_once()
        mock_email.assert_not_called()
        assert result.meta.pdf_and_email.pdf_generated is True
        assert result.meta.pdf_and_email.email_sent is False

    def test_local_hold_generates_pdf_but_skips_email(self, tmp_path):
        cfg = _ship_config(tmp_path)
        ctx = _make_ctx(tmp_path, cfg)
        ctx.local_mode = True
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("HOLD"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf) as mock_pdf, \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        mock_pdf.assert_called_once()
        mock_email.assert_not_called()
        assert result.meta.pdf_and_email.pdf_generated is True

    def test_local_kill_generates_pdf_skips_email(self, tmp_path):
        cfg = _ship_config(tmp_path)
        ctx = _make_ctx(tmp_path, cfg)
        ctx.local_mode = True
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("KILL"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf) as mock_pdf, \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        mock_pdf.assert_called_once()
        mock_email.assert_not_called()
        assert result.meta.pdf_and_email.pdf_generated is True


# ---------------------------------------------------------------------------
# Config-gating
# ---------------------------------------------------------------------------

class TestConfigGating:
    def test_pdf_disabled_by_config(self, tmp_path):
        cfg = _ship_config(tmp_path)
        cfg.email.pdf_attachment.enabled = False
        ctx = _make_ctx(tmp_path, cfg)
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))

        with patch("oda.output.build_run_pdf") as mock_pdf, \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        mock_pdf.assert_not_called()
        mock_email.assert_not_called()

    def test_email_disabled_by_config(self, tmp_path):
        cfg = _ship_config(tmp_path)
        cfg.email.enabled = False
        ctx = _make_ctx(tmp_path, cfg)
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf), \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        mock_email.assert_not_called()
        assert result.meta.pdf_and_email.email_sent is False

    def test_no_recipients_skips_email(self, tmp_path):
        cfg = _ship_config(tmp_path)
        cfg.email.to = []
        ctx = _make_ctx(tmp_path, cfg)
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf), \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        mock_email.assert_not_called()

    def test_ses_disabled_skips_email(self, tmp_path):
        cfg = _ship_config(tmp_path)
        cfg.aws.ses.enabled = False
        ctx = _make_ctx(tmp_path, cfg)
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf), \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        mock_email.assert_not_called()

    def test_ses_mode_not_api_skips_email(self, tmp_path):
        cfg = _ship_config(tmp_path)
        cfg.aws.ses.mode = "smtp"
        ctx = _make_ctx(tmp_path, cfg)
        result = PipelineResult(ctx=ctx, narrative=_make_narrative(), meta=_make_meta("SHIP"))
        fake_pdf = _fake_pdf_result(ctx.output_dir)

        with patch("oda.output.build_run_pdf", return_value=fake_pdf), \
             patch("oda.output.send_run_email_with_pdf") as mock_email:
            write_run_outputs(result)

        mock_email.assert_not_called()

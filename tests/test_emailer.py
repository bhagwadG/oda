"""Tests for src/oda/emailer.py — SES email delivery with PDF attachment.

boto3 / botocore are optional dependencies.  Inject fakes into sys.modules at
module load time so that unittest.mock.patch can resolve "boto3.client" without
the real packages being installed.
"""
from __future__ import annotations

import email
import sys
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

# ---------------------------------------------------------------------------
# Ensure boto3 + botocore are patchable even when not installed
# ---------------------------------------------------------------------------
if "boto3" not in sys.modules:
    sys.modules["boto3"] = MagicMock()  # type: ignore[assignment]

if "botocore" not in sys.modules:
    import types as _types

    _botocore = _types.ModuleType("botocore")
    _botocore_exceptions = _types.ModuleType("botocore.exceptions")  # type: ignore[attr-defined]

    class _ClientError(Exception):  # type: ignore[no-redef]
        """Minimal stand-in for botocore.exceptions.ClientError."""
        def __init__(self, error_response: dict, operation_name: str) -> None:
            super().__init__(
                f"{operation_name}: {error_response.get('Error', {}).get('Message', '')}"
            )
            self.response = error_response
            self.operation_name = operation_name

    _botocore_exceptions.ClientError = _ClientError  # type: ignore[attr-defined]
    _botocore.exceptions = _botocore_exceptions  # type: ignore[attr-defined]
    sys.modules["botocore"] = _botocore
    sys.modules["botocore.exceptions"] = _botocore_exceptions

from oda.emailer import EmailSendResult, send_run_email_with_pdf  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_pdf(tmp_path: Path) -> Path:
    """Create a minimal fake PDF file with correct magic bytes."""
    p = tmp_path / "ODA_digital_2026-02-27_test.pdf"
    p.write_bytes(b"%PDF-1.4\nfake pdf content for testing\n%%EOF\n")
    return p


# ---------------------------------------------------------------------------
# Success path
# ---------------------------------------------------------------------------

class TestSendRunEmailWithPdfSuccess:
    def test_returns_sent_true(self, tmp_path):
        pdf = _make_pdf(tmp_path)
        mock_ses = MagicMock()
        with patch("boto3.client", return_value=mock_ses):
            res = send_run_email_with_pdf(
                subject="ODA [digital] 2026-02-27_digital_test",
                body_text="Exec brief content.",
                sender="sender@example.com",
                recipients=["alice@example.com"],
                pdf_path=pdf,
                aws_region="us-east-1",
            )
        assert res.sent is True
        assert res.error == ""

    def test_recipients_propagated(self, tmp_path):
        pdf = _make_pdf(tmp_path)
        mock_ses = MagicMock()
        with patch("boto3.client", return_value=mock_ses):
            res = send_run_email_with_pdf(
                subject="Subject",
                body_text="Body",
                sender="sender@example.com",
                recipients=["a@example.com", "b@example.com"],
                pdf_path=pdf,
                aws_region="us-east-1",
            )
        assert res.recipients == ["a@example.com", "b@example.com"]

    def test_ses_client_region_passed(self, tmp_path):
        pdf = _make_pdf(tmp_path)
        mock_ses = MagicMock()
        with patch("boto3.client", return_value=mock_ses) as mock_client:
            send_run_email_with_pdf(
                subject="Subject",
                body_text="Body",
                sender="sender@example.com",
                recipients=["a@example.com"],
                pdf_path=pdf,
                aws_region="ap-south-1",
            )
        mock_client.assert_called_with("ses", region_name="ap-south-1")

    def test_send_raw_email_called_once(self, tmp_path):
        pdf = _make_pdf(tmp_path)
        mock_ses = MagicMock()
        with patch("boto3.client", return_value=mock_ses):
            send_run_email_with_pdf(
                subject="Subject",
                body_text="Body",
                sender="sender@example.com",
                recipients=["a@example.com"],
                pdf_path=pdf,
                aws_region="us-east-1",
            )
        mock_ses.send_raw_email.assert_called_once()

    def test_raw_message_contains_pdf_attachment(self, tmp_path):
        """The raw MIME message must include a base64-encoded application/pdf part."""
        pdf = _make_pdf(tmp_path)
        captured: list[dict] = []

        def fake_send_raw_email(**kwargs):
            captured.append(kwargs)

        mock_ses = MagicMock()
        mock_ses.send_raw_email.side_effect = fake_send_raw_email

        with patch("boto3.client", return_value=mock_ses):
            send_run_email_with_pdf(
                subject="Subject",
                body_text="Body",
                sender="sender@example.com",
                recipients=["a@example.com"],
                pdf_path=pdf,
                aws_region="us-east-1",
            )

        assert captured, "send_raw_email was not called"
        raw_data = captured[0]["RawMessage"]["Data"]
        msg = email.message_from_string(raw_data)

        # Find the PDF attachment part
        pdf_parts = [
            p for p in msg.walk()
            if p.get_content_type() == "application/pdf"
        ]
        assert pdf_parts, "No application/pdf part found in MIME message"

        # The part must be base64-encoded
        encoding = pdf_parts[0].get("Content-Transfer-Encoding", "")
        assert encoding.lower() == "base64", (
            f"Expected base64 encoding, got {encoding!r}"
        )

    def test_raw_message_source_and_destinations(self, tmp_path):
        pdf = _make_pdf(tmp_path)
        captured: list[dict] = []

        def fake_send(**kwargs):
            captured.append(kwargs)

        mock_ses = MagicMock()
        mock_ses.send_raw_email.side_effect = fake_send

        with patch("boto3.client", return_value=mock_ses):
            send_run_email_with_pdf(
                subject="Subject",
                body_text="Body",
                sender="sender@example.com",
                recipients=["a@example.com", "b@example.com"],
                pdf_path=pdf,
                aws_region="us-east-1",
            )

        args = captured[0]
        assert args["Source"] == "sender@example.com"
        assert set(args["Destinations"]) == {"a@example.com", "b@example.com"}


# ---------------------------------------------------------------------------
# Failure / edge cases (all must NOT propagate — return sent=False)
# ---------------------------------------------------------------------------

class TestSendRunEmailWithPdfFailures:
    def test_boto3_client_error_returns_sent_false(self, tmp_path):
        from botocore.exceptions import ClientError  # noqa: PLC0415 (injected above)

        pdf = _make_pdf(tmp_path)
        mock_ses = MagicMock()
        mock_ses.send_raw_email.side_effect = ClientError(
            {"Error": {"Code": "MessageRejected", "Message": "Email address not verified"}},
            "SendRawEmail",
        )
        with patch("boto3.client", return_value=mock_ses):
            res = send_run_email_with_pdf(
                subject="Subject",
                body_text="Body",
                sender="sender@example.com",
                recipients=["a@example.com"],
                pdf_path=pdf,
                aws_region="us-east-1",
            )
        assert res.sent is False
        assert "MessageRejected" in res.error or "not verified" in res.error

    def test_generic_exception_returns_sent_false(self, tmp_path):
        pdf = _make_pdf(tmp_path)
        mock_ses = MagicMock()
        mock_ses.send_raw_email.side_effect = RuntimeError("network timeout")
        with patch("boto3.client", return_value=mock_ses):
            res = send_run_email_with_pdf(
                subject="Subject",
                body_text="Body",
                sender="sender@example.com",
                recipients=["a@example.com"],
                pdf_path=pdf,
                aws_region="us-east-1",
            )
        assert res.sent is False
        assert "network timeout" in res.error

    def test_boto3_import_error_returns_sent_false(self, tmp_path, monkeypatch):
        """When boto3 is absent the function must return sent=False, never raise."""
        import builtins
        real_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "boto3":
                raise ImportError("no module named boto3")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", mock_import)
        pdf = _make_pdf(tmp_path)
        res = send_run_email_with_pdf(
            subject="Subject",
            body_text="Body",
            sender="sender@example.com",
            recipients=["a@example.com"],
            pdf_path=pdf,
            aws_region="us-east-1",
        )
        assert res.sent is False
        assert "boto3" in res.error.lower()

    def test_never_raises(self, tmp_path):
        """Even with a completely broken boto3 mock, must not propagate."""
        pdf = _make_pdf(tmp_path)
        mock_ses = MagicMock()
        mock_ses.send_raw_email.side_effect = Exception("catastrophic failure")
        with patch("boto3.client", return_value=mock_ses):
            res = send_run_email_with_pdf(
                subject="Subject",
                body_text="Body",
                sender="sender@example.com",
                recipients=["a@example.com"],
                pdf_path=pdf,
                aws_region="us-east-1",
            )
        assert isinstance(res, EmailSendResult)
        assert res.sent is False

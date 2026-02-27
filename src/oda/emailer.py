from __future__ import annotations

import logging
from dataclasses import dataclass, field
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class EmailSendResult:
    sent: bool
    recipients: list[str] = field(default_factory=list)
    error: str = ""


def send_run_email_with_pdf(
    *,
    subject: str,
    body_text: str,
    sender: str,
    recipients: list[str],
    pdf_path: Path,
    aws_region: str,
) -> EmailSendResult:
    """Send a multipart email via AWS SES SendRawEmail with a PDF attachment.

    All exceptions are caught internally — never propagates.  The caller must
    check ``result.sent`` and ``result.error``.
    """
    try:
        import boto3  # type: ignore[import]
    except ImportError as exc:
        msg = (
            "boto3 is required for SES email delivery. "
            "Install it with: pip install boto3  (or pip install 'oda[aws]')"
        )
        log.error(msg)
        return EmailSendResult(sent=False, recipients=list(recipients), error=msg)

    try:
        # Build multipart MIME message
        msg = MIMEMultipart()
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = ", ".join(recipients)

        # Plain-text body
        body_part = MIMEText(body_text, "plain", "utf-8")
        msg.attach(body_part)

        # PDF attachment (MIMEApplication encodes as base64 automatically)
        pdf_bytes = pdf_path.read_bytes()
        pdf_part = MIMEApplication(pdf_bytes, "pdf")
        pdf_part.add_header(
            "Content-Disposition",
            "attachment",
            filename=pdf_path.name,
        )
        msg.attach(pdf_part)

        raw_message = msg.as_string()

        ses = boto3.client("ses", region_name=aws_region)
        ses.send_raw_email(
            Source=sender,
            Destinations=list(recipients),
            RawMessage={"Data": raw_message},
        )

        log.info("SES send_raw_email succeeded → recipients=%s", recipients)
        return EmailSendResult(sent=True, recipients=list(recipients), error="")

    except Exception as exc:  # boto3 ClientError, IO, anything else
        err = str(exc)
        log.error("SES send_raw_email failed: %s", err)
        return EmailSendResult(sent=False, recipients=list(recipients), error=err)

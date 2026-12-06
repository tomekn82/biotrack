import logging
import smtplib
from email.message import EmailMessage

import markdown

logger = logging.getLogger(__name__)


class EmailService:
    """Service responsible for sending reports via SMTP email."""

    def __init__(
        self,
        smtp_host: str | None,
        smtp_port: int,
        smtp_user: str | None,
        smtp_password: str | None,
        email_to: str | None,
    ) -> None:
        self._smtp_host = smtp_host
        self._smtp_port = smtp_port
        self._smtp_user = smtp_user
        self._smtp_password = smtp_password
        self._email_to = email_to

    @property
    def is_configured(self) -> bool:
        """Check whether all required SMTP parameters are configured."""
        return all(
            [
                self._smtp_host,
                self._smtp_user,
                self._smtp_password,
                self._email_to,
            ]
        )

    def _build_html_body(self, report_markdown: str) -> str:
        """Convert a Markdown report into clean, responsive HTML."""
        converted_html = markdown.markdown(
            report_markdown,
            extensions=["extra", "sane_lists"],
        )
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
        Roboto, Helvetica, Arial, sans-serif;
    line-height: 1.6;
    color: #1f2937;
    max-width: 760px;
    margin: 0 auto;
    padding: 20px;
  }}
  h1 {{
    color: #0f172a;
    border-bottom: 2px solid #2563eb;
    padding-bottom: 8px;
    font-size: 22px;
  }}
  h2 {{
    color: #1e40af;
    margin-top: 24px;
    font-size: 18px;
  }}
  ul, ol {{
    padding-left: 20px;
  }}
  li {{
    margin-bottom: 6px;
  }}
  strong {{
    color: #111827;
  }}
  code {{
    background-color: #f3f4f6;
    padding: 2px 5px;
    border-radius: 4px;
    font-size: 90%;
  }}
  table {{
    border-collapse: collapse;
    width: 100%;
    margin: 16px 0;
    font-size: 14px;
  }}
  th, td {{
    border: 1px solid #d1d5db;
    padding: 8px 12px;
    text-align: left;
  }}
  th {{
    background-color: #f1f5f9;
    color: #0f172a;
    font-weight: 600;
  }}
  tr:nth-child(even) {{
    background-color: #f8fafc;
  }}
</style>
</head>
<body>
{converted_html}
</body>
</html>"""

    def send_report(self, subject: str, report_markdown: str) -> None:
        """Send a report with the given subject to the configured recipient."""
        if not self.is_configured:
            logger.info(
                "Email delivery skipped (incomplete SMTP configuration in .env)."
            )
            return

        assert self._smtp_host is not None
        assert self._smtp_user is not None
        assert self._smtp_password is not None
        assert self._email_to is not None

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"BioTrack AI <{self._smtp_user}>"
        msg["To"] = self._email_to

        msg.set_content(report_markdown)
        msg.add_alternative(self._build_html_body(report_markdown), subtype="html")

        logger.info(
            "Sending email report '%s' to %s via %s:%d...",
            subject,
            self._email_to,
            self._smtp_host,
            self._smtp_port,
        )

        if self._smtp_port == 465:
            with smtplib.SMTP_SSL(
                self._smtp_host, self._smtp_port, timeout=20
            ) as server:
                server.login(self._smtp_user, self._smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(
                self._smtp_host, self._smtp_port, timeout=20
            ) as server:
                server.starttls()
                server.login(self._smtp_user, self._smtp_password)
                server.send_message(msg)

        logger.info("Email report sent successfully.")

    def send_daily_report(self, report_date: str, report_markdown: str) -> None:
        """Send the daily report to the configured recipient."""
        self.send_report(
            subject=f"BioTrack AI — Daily Report ({report_date})",
            report_markdown=report_markdown,
        )

    def send_weekly_report(
        self, period_start: str, period_end: str, report_markdown: str
    ) -> None:
        """Send the weekly summary to the configured recipient."""
        self.send_report(
            subject=(
                f"BioTrack AI — Weekly Summary ({period_start} – {period_end})"
            ),
            report_markdown=report_markdown,
        )
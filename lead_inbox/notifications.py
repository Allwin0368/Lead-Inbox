"""Server-side email notifications using the Resend API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
import html
import json
import smtplib
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .leads import LeadRecord


@dataclass(frozen=True)
class NotificationResult:
    """Outcome of attempting to send a new-lead email alert."""

    ok: bool
    message_id: str | None = None
    error: str | None = None
    sent_at: str | None = None


class ResendEmailNotifier:
    """Send new lead alerts server-side via Resend's REST API."""

    API_URL = "https://api.resend.com/emails"

    def __init__(
        self,
        api_key: str,
        email_from: str,
        email_to: str,
        timeout_seconds: float = 10.0,
        mail_username: str = "",
        mail_app_password: str = "",
        smtp_host: str = "smtp.gmail.com",
        smtp_port: int = 587,
    ) -> None:
        self.api_key = api_key.strip()
        self.email_from = email_from.strip() or mail_username.strip()
        self.email_to = email_to.strip()
        self.timeout_seconds = timeout_seconds
        self.mail_username = mail_username.strip()
        self.mail_app_password = mail_app_password.strip()
        self.smtp_host = smtp_host.strip() or "smtp.gmail.com"
        self.smtp_port = int(smtp_port)

    def _has_smtp(self) -> bool:
        return bool(self.mail_username and self.mail_app_password)

    def is_configured(self) -> bool:
        has_resend = bool(self.api_key and self.email_from and self.email_to)
        return bool(self.email_to and (has_resend or self._has_smtp()))

    def _build_email_bodies(
        self, lead: LeadRecord, inbox_url: str
    ) -> tuple[str, str, str]:
        subject = f"New Lead: {lead.name} ({lead.company})"
        ai_summary = (
            f"{lead.ai_category} — {lead.ai_explanation}"
            if lead.ai_status == "scored" and lead.ai_category
            else f"{lead.ai_status.capitalize()}"
        )

        text_body = "\n".join(
            [
                "A new business lead has been submitted to Lead Inbox.",
                "",
                f"Reference: {lead.reference}",
                f"Submitted At: {lead.created_at}",
                f"Follow-up Status: {lead.status}",
                f"AI Score: {ai_summary}",
                f"Name: {lead.name}",
                f"Company: {lead.company}",
                f"Phone Number: {lead.phone}",
                f"Email Address: {lead.email}",
                f"Industry: {lead.industry}",
                f"Monthly Revenue: {lead.monthly_revenue}",
                "",
                "What are you looking to achieve?",
                lead.goals,
                "",
                f"Open Lead Inbox: {inbox_url}",
            ]
        )

        esc = html.escape
        goals_html = esc(lead.goals).replace("\n", "<br />")
        html_body = f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #0f172a; line-height: 1.5; max-width: 600px; margin: 0 auto; padding: 24px;">
          <h2 style="margin: 0 0 8px; color: #0f2942; font-size: 20px;">New Lead Received</h2>
          <p style="margin: 0 0 20px; color: #475569; font-size: 14px;">
            Reference <strong>{esc(lead.reference)}</strong> · Follow-up: <strong>{esc(lead.status)}</strong> · Submitted: <strong>{esc(lead.created_at)}</strong>
          </p>
          <table style="width: 100%; border-collapse: collapse; margin-bottom: 20px; font-size: 14px;">
            <tr><td style="padding: 8px 0; color: #64748b; width: 150px;">Name</td><td style="padding: 8px 0; font-weight: 600;">{esc(lead.name)}</td></tr>
            <tr><td style="padding: 8px 0; color: #64748b;">Company</td><td style="padding: 8px 0;">{esc(lead.company)}</td></tr>
            <tr><td style="padding: 8px 0; color: #64748b;">Phone Number</td><td style="padding: 8px 0;">{esc(lead.phone)}</td></tr>
            <tr><td style="padding: 8px 0; color: #64748b;">Email Address</td><td style="padding: 8px 0;"><a href="mailto:{esc(lead.email)}" style="color: #0f2942;">{esc(lead.email)}</a></td></tr>
            <tr><td style="padding: 8px 0; color: #64748b;">Industry</td><td style="padding: 8px 0;">{esc(lead.industry)}</td></tr>
            <tr><td style="padding: 8px 0; color: #64748b;">Monthly Revenue</td><td style="padding: 8px 0;">{esc(lead.monthly_revenue)}</td></tr>
            <tr><td style="padding: 8px 0; color: #64748b;">AI Score</td><td style="padding: 8px 0;">{esc(ai_summary)}</td></tr>
          </table>
          <div style="background: #f8fafc; border: 1px solid #dbe2ea; border-radius: 8px; padding: 14px; margin-bottom: 22px;">
            <div style="font-size: 12px; font-weight: 600; color: #475569; text-transform: uppercase; letter-spacing: 0.04em; margin-bottom: 6px;">
              What are you looking to achieve?
            </div>
            <div style="font-size: 14px; color: #0f172a;">{goals_html}</div>
          </div>
          <a href="{esc(inbox_url)}" style="display: inline-block; background: #0f2942; color: #ffffff; text-decoration: none; font-weight: 600; font-size: 14px; padding: 12px 20px; border-radius: 8px;">
            Review Lead in Inbox
          </a>
        </div>
        """.strip()

        return subject, text_body, html_body

    def send_new_lead_notification(
        self, lead: LeadRecord, inbox_url: str
    ) -> NotificationResult:
        """Send full lead details to the sales team and a thank-you reply to the client."""
        if not self.is_configured():
            return NotificationResult(
                ok=False,
                error=(
                    "Email notification is not configured "
                    "(set MAIL_USERNAME/MAIL_APP_PASSWORD or RESEND_API_KEY)."
                ),
            )

        use_smtp = self._has_smtp() and not self.api_key
        sender = self._send_via_smtp if use_smtp else self._send_via_resend

        subject, text_body, html_body = self._build_email_bodies(lead, inbox_url)
        team_recipients = [
            addr.strip() for addr in self.email_to.split(",") if addr.strip()
        ]
        team_result = sender(
            recipients=team_recipients,
            reply_to=lead.email,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )
        if not team_result.ok:
            return team_result

        prospect_email = lead.email.strip()
        if prospect_email:
            reply_subject, reply_text, reply_html = self._build_prospect_reply_bodies(lead)
            reply_result = sender(
                recipients=[prospect_email],
                reply_to=team_recipients[0] if team_recipients else self.email_from,
                subject=reply_subject,
                text_body=reply_text,
                html_body=reply_html,
            )
            if not reply_result.ok:
                return NotificationResult(
                    ok=False,
                    message_id=team_result.message_id,
                    sent_at=team_result.sent_at,
                    error=f"Team alert sent, but client thank-you email failed: {reply_result.error}",
                )

        return team_result

    def _build_prospect_reply_bodies(self, lead: LeadRecord) -> tuple[str, str, str]:
        subject = f"Thank you for submitting your query, {lead.name}"
        text_body = "\n".join(
            [
                f"Hi {lead.name},",
                "",
                "Thank you for submitting your query. Our sales team will connect with you soon.",
                "",
                f"Reference: {lead.reference}",
            ]
        )
        esc = html.escape
        html_body = f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #0f172a; line-height: 1.5; max-width: 560px; margin: 0 auto; padding: 24px;">
          <h2 style="margin: 0 0 12px; color: #0f2942; font-size: 20px;">Thank you for submitting your query</h2>
          <p style="margin: 0 0 12px; font-size: 15px;">Hi {esc(lead.name)},</p>
          <p style="margin: 0 0 16px; font-size: 15px; color: #334155;">
            Thank you for submitting your query. Our sales team will connect with you soon.
          </p>
          <p style="margin: 0; font-size: 13px; color: #64748b;">
            Reference: <strong>{esc(lead.reference)}</strong>
          </p>
        </div>
        """.strip()
        return subject, text_body, html_body

    def _send_via_resend(
        self,
        *,
        recipients: list[str],
        reply_to: str,
        subject: str,
        text_body: str,
        html_body: str,
    ) -> NotificationResult:
        payload = {
            "from": self.email_from,
            "to": recipients,
            "reply_to": reply_to,
            "subject": subject,
            "text": text_body,
            "html": html_body,
        }
        req = Request(
            url=self.API_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "LeadInbox/1.0",
            },
            method="POST",
        )

        try:
            with urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw.strip() else {}
            message_id = parsed.get("id") if isinstance(parsed, dict) else None
            return NotificationResult(
                ok=True,
                message_id=str(message_id) if message_id else None,
                sent_at=datetime.now(timezone.utc).isoformat(),
            )
        except HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                detail = ""
            return NotificationResult(
                ok=False,
                error=f"Resend API returned HTTP {exc.code}: {detail or exc.reason}",
            )
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return NotificationResult(
                ok=False,
                error=f"Resend request failed: {exc}",
            )

    def _send_via_smtp(
        self,
        *,
        recipients: list[str],
        reply_to: str,
        subject: str,
        text_body: str,
        html_body: str,
    ) -> NotificationResult:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.email_from or self.mail_username
        msg["To"] = ", ".join(recipients)
        if reply_to:
            msg["Reply-To"] = reply_to
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")

        try:
            with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=self.timeout_seconds) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(self.mail_username, self.mail_app_password)
                server.send_message(msg)
            return NotificationResult(
                ok=True,
                message_id="smtp-sent",
                sent_at=datetime.now(timezone.utc).isoformat(),
            )
        except Exception as exc:
            return NotificationResult(
                ok=False,
                error=f"SMTP delivery failed: {exc}",
            )

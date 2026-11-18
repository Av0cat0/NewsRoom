from __future__ import annotations
import logging
import os
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

log = logging.getLogger("newsroom.notify")


class EmailNotifier:
    def __init__(self, cfg: dict, dry_run: bool = False):
        self.cfg = cfg
        self.dry_run = dry_run

    def _msg(self, subject: str, text: str, body_html: str) -> EmailMessage:
        msg = EmailMessage()
        msg["Subject"] = subject
        # Gmail only sends as the authenticated account; the display name is what we can control.
        msg["From"] = formataddr((os.environ.get("MAIL_FROM_NAME", "NewsRoom"),
                                  os.environ.get("SMTP_USER", "newsroom@localhost")))
        msg["To"] = os.environ.get("MAIL_TO", os.environ.get("SMTP_USER", ""))
        msg.set_content(text)
        msg.add_alternative(
            f'<div dir="auto" style="font-family:Segoe UI,Arial,sans-serif;font-size:14px">{body_html}</div>', subtype="html")
        return msg

    def _send(self, msg: EmailMessage) -> None:
        if self.dry_run:
            log.info("[dry-run] would email: %s", msg["Subject"])
            print(f"\n--- EMAIL (dry-run) ---\nSubject: {msg['Subject']}\n{msg.get_body(('plain',)).get_content()}")
            return
        with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=30) as s:
            s.starttls()
            s.login(os.environ["SMTP_USER"], os.environ["SMTP_APP_PASSWORD"])
            s.send_message(msg)

    def send_update(self, subject: str, text: str, body_html: str) -> None:
        self._send(self._msg(subject, text, body_html))

    def send_test(self) -> None:
        self._send(self._msg("NewsRoom test email", "NewsRoom email delivery works.", "<p>NewsRoom email delivery works.</p>"))

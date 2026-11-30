"""Email notifier: the digest as an HTML email with the PDFs attached, over SMTP (SPEC §3: smtplib, Gmail app
password). Recipient: profile.yaml `digest.to`. Server and login come from the environment / .env, read at send
time so commands that never send don't need them:

    SMTP_HOST, SMTP_PORT (587 = STARTTLS, 465 = implicit TLS), SMTP_USER, SMTP_PASSWORD, SMTP_FROM (default SMTP_USER)
"""
from __future__ import annotations

import mimetypes
import os
import smtplib
import ssl
from email.message import EmailMessage

from jobhunt.core.registry import register

from .base import Attachment, NotifierDeps, NotifierError

PLACEHOLDER_DOMAIN = "@example.com"          # the shipped profile.yaml's `to`
TIMEOUT_S = 60


@register("notifier", "email")
class EmailNotifier:
    name = "email"

    def __init__(self, deps: NotifierDeps):
        self.to = deps.config.profile.digest.to

    def send(self, subject: str, html: str, attachments: list[Attachment]) -> str:
        if self.to.strip().lower().endswith(PLACEHOLDER_DOMAIN):
            raise NotifierError(f"profile.yaml digest.to is the placeholder {self.to!r}; set your own address")
        env = _smtp_settings()
        msg = build_message(subject, html, attachments, to=self.to, sender=env["SMTP_FROM"])
        port = int(env["SMTP_PORT"])
        context = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(env["SMTP_HOST"], port, timeout=TIMEOUT_S, context=context) as smtp:
                smtp.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(env["SMTP_HOST"], port, timeout=TIMEOUT_S) as smtp:
                smtp.starttls(context=context)
                smtp.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
                smtp.send_message(msg)
        return f"emailed {self.to} ({len(attachments)} attachment(s))"


def _smtp_settings() -> dict[str, str]:
    env = {key: os.environ.get(key, "").strip() for key in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD")}
    missing = [key for key, value in env.items() if not value]
    if missing:
        raise NotifierError(f"email: set {', '.join(missing)} in .env (see .env.example)")
    env["SMTP_PORT"] = os.environ.get("SMTP_PORT", "").strip() or "587"
    env["SMTP_FROM"] = os.environ.get("SMTP_FROM", "").strip() or env["SMTP_USER"]
    return env


def build_message(subject: str, html: str, attachments: list[Attachment], *, to: str, sender: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, sender, to
    msg.set_content(f"{subject}\n\nThis digest is HTML; open it in a mail client that shows HTML.")
    msg.add_alternative(html, subtype="html")
    for a in attachments:
        kind = mimetypes.guess_type(a.filename)[0] or "application/octet-stream"
        maintype, subtype = kind.split("/", 1)
        msg.add_attachment(a.path.read_bytes(), maintype=maintype, subtype=subtype, filename=a.filename)
    return msg

"""Notifiers: the email notifier (SMTP settings from the environment, HTML body + PDF attachments), the file
notifier (data/outputs/digest_<date>.html), and the dry-run rule that only the file notifier is built."""
import dataclasses
from typing import ClassVar

import pytest

from jobhunt.config import load_all
from jobhunt.notify import email as email_mod
from jobhunt.notify.base import Attachment, NotifierDeps, NotifierError, build_notifiers
from jobhunt.notify.email import EmailNotifier
from jobhunt.notify.file import FileNotifier


@pytest.fixture(scope="module")
def cfg(root):
    loaded = load_all(root / "config")
    digest = loaded.profile.digest.model_copy(update={"to": "me@mail.test"})
    return dataclasses.replace(loaded, profile=loaded.profile.model_copy(update={"digest": digest}))


@pytest.fixture
def deps(cfg, tmp_path, clock):
    return NotifierDeps(config=cfg, outputs=tmp_path / "outputs", clock=clock)


class FakeSMTP:
    sessions: ClassVar[list["FakeSMTP"]] = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.calls, self.messages = host, port, [], []
        FakeSMTP.sessions.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append("quit")

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, msg):
        self.messages.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sessions = []
    monkeypatch.setattr(email_mod.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(email_mod.smtplib, "SMTP_SSL", FakeSMTP)
    for key, value in {"SMTP_HOST": "smtp.mail.test", "SMTP_PORT": "587", "SMTP_USER": "bot@mail.test",
                       "SMTP_PASSWORD": "app-password"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("SMTP_FROM", raising=False)
    return FakeSMTP


def pdf(tmp_path, name="resume.pdf"):
    path = tmp_path / name
    path.write_bytes(b"%PDF-1.4 fake resume")
    return path


def test_dry_run_builds_only_the_file_notifier(deps):
    assert [type(n) for n in build_notifiers(["email"], deps, dry_run=False)] == [EmailNotifier]
    assert [type(n) for n in build_notifiers(["email"], deps, dry_run=True)] == [FileNotifier]
    assert [type(n) for n in build_notifiers([], deps, dry_run=True)] == [FileNotifier]


def test_email_sends_html_and_pdf_attachments_over_starttls(deps, smtp, tmp_path):
    where = EmailNotifier(deps).send("Digest", "<p>Hello</p>", [Attachment("01_acme.pdf", pdf(tmp_path))])
    [session] = smtp.sessions
    assert (session.host, session.port) == ("smtp.mail.test", 587)
    assert session.calls == ["starttls", ("login", "bot@mail.test", "app-password"), "quit"]
    [msg] = session.messages
    assert (msg["To"], msg["From"], msg["Subject"]) == ("me@mail.test", "bot@mail.test", "Digest")
    assert "<p>Hello</p>" in msg.get_body(("html",)).get_content()
    [att] = list(msg.iter_attachments())
    assert att.get_filename() == "01_acme.pdf" and att.get_content_type() == "application/pdf"
    assert att.get_content() == b"%PDF-1.4 fake resume"
    assert "me@mail.test" in where and "1 attachment" in where


def test_email_port_465_uses_implicit_tls(deps, smtp, monkeypatch):
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_FROM", "Job digest <bot@mail.test>")
    calls = []
    monkeypatch.setattr(email_mod.smtplib, "SMTP", lambda *a, **k: calls.append("plain"))
    EmailNotifier(deps).send("Digest", "<p>x</p>", [])
    [session] = smtp.sessions
    assert calls == [] and "starttls" not in session.calls and session.port == 465
    assert session.messages[0]["From"] == "Job digest <bot@mail.test>"


def test_email_fails_loudly_without_credentials_or_a_real_recipient(deps, smtp, monkeypatch, cfg):
    monkeypatch.delenv("SMTP_PASSWORD")
    with pytest.raises(NotifierError, match="SMTP_PASSWORD"):
        EmailNotifier(deps).send("Digest", "<p>x</p>", [])
    monkeypatch.setenv("SMTP_PASSWORD", "app-password")
    placeholder = dataclasses.replace(cfg, profile=cfg.profile.model_copy(update={
        "digest": cfg.profile.digest.model_copy(update={"to": "me@example.com"})}))
    with pytest.raises(NotifierError, match="digest.to"):
        EmailNotifier(dataclasses.replace(deps, config=placeholder)).send("Digest", "<p>x</p>", [])
    assert smtp.sessions == []


def test_building_the_email_notifier_needs_no_smtp_settings(deps, monkeypatch):
    for key in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    EmailNotifier(deps)                                  # `jobhunt scrape` etc. build it but never send


def test_file_notifier_writes_the_dated_digest(deps, tmp_path):
    where = FileNotifier(deps).send("Digest", "<p>Hello</p>", [Attachment("01_acme.pdf", pdf(tmp_path))])
    path = tmp_path / "outputs" / "digest_2026-11-30.html"
    assert path.read_text(encoding="utf-8") == "<p>Hello</p>"
    assert str(path) in where and "01_acme.pdf" in where

"""Digest stage and the full run: today's summary (counts, $ spent, budget stops), the top-N cards (drafted
first, with coverage, gaps, reasons, cover note + DM), tailored PDFs attached, sent through every configured
notifier. End to end: `jobhunt run --dry-run` from stored postings to digest_<date>.html; a notifier added to
config alone receives the digest; `jobhunt status`."""
import dataclasses
import json
import shutil
from typing import ClassVar

import pytest
import yaml
from typer.testing import CliRunner

from jobhunt.cli import app
from jobhunt.config import load_all
from jobhunt.core.registry import register
from jobhunt.core.stage import RunContext
from jobhunt.llm.client import Budget, BudgetExceeded, FakeClient
from jobhunt.runtime import SystemClock
from jobhunt.stages.digest import DigestStage, collect
from jobhunt.storage.db import Database, sqlite_url
from jobhunt.storage.models import Job, Score
from jobhunt.storage.repos import DraftRepo, JobRepo, LedgerRepo, ScoreRepo


@register("notifier", "test_capture")
class CaptureNotifier:
    """A notifier that exists only in this test module: config alone must be enough to make it receive."""
    name = "test_capture"
    sent: ClassVar[list] = []

    def __init__(self, deps):
        self.deps = deps

    def send(self, subject, html, attachments):
        CaptureNotifier.sent.append((subject, html, list(attachments)))


class Boom:
    name = "boom"

    def send(self, subject, html, attachments):
        raise ConnectionError("smtp down")


@pytest.fixture(autouse=True)
def _reset(monkeypatch, tmp_path):
    CaptureNotifier.sent.clear()
    monkeypatch.setenv("JOBHUNT_DB_URL", sqlite_url(tmp_path / "data" / "jobhunt.db"))


@pytest.fixture(scope="module")
def cfg(root):
    return load_all(root / "config")


def add_job(db, clock, job_id, *, title=None, company="Acme", status="NEW", llm_score=None, decision="APPLY",
            mix=None, musts=("PyTorch",), nices=(), missing=(), reasons=("fits",)):
    with db.session() as s:
        jobs, scores = JobRepo(s, clock), ScoreRepo(s, clock)
        job = Job(id=job_id, source="test", company=company, title=title or f"Role {job_id}",
                  url=f"https://jobs.example/{job_id}", description="...", scraped_at=clock.now())
        jobs.add_if_new(job)
        scores.add(Score(job_id=job_id, embed_sim=0.7))
        if llm_score is not None:
            scores.add(Score(job_id=job_id, embed_sim=0.7, llm_score=llm_score, decision=decision,
                             archetype_mix=mix or {"general": 1.0}, bank_coverage=1.0 - 0.5 * bool(missing),
                             jd_keywords=[{"term": t, "importance": "must"} for t in musts]
                             + [{"term": t, "importance": "nice"} for t in nices],
                             missing_must_haves=list(missing), remote_eligible_from_india="yes", reasons=list(reasons)))
        for step in {"SCORED": ["SCORED"], "SHORTLISTED": ["SHORTLISTED"], "DRAFTED": ["SHORTLISTED", "DRAFTED"],
                     "FILTERED_OUT": ["FILTERED_OUT"]}.get(status, []):
            jobs.set_status(jobs.get(job_id), step)


def add_draft(db, clock, job_id, pdf_path, cover="Dear team, my causal work fits.", dm="Hi! Could you refer me?"):
    with db.session() as s:
        drafts = DraftRepo(s, clock)
        drafts.save_resume(job_id, resume_pdf_path=str(pdf_path) if pdf_path else None,
                           must_coverage_ratio="2/3 in experience bullets", gaps=["Kubernetes"])
        drafts.save_notes(job_id, cover_note=cover, referral_dm=dm)


@pytest.fixture
def seeded(db, clock, tmp_path):
    """A day's state: one drafted job (PDF on disk), one shortlisted, one WATCH, one filtered out, one scored yesterday."""
    clock.advance(days=-1)
    add_job(db, clock, "old", status="SCORED", llm_score=99)
    clock.advance(days=1)
    pdf = tmp_path / "out" / "resume.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(b"%PDF-1.4 fake")
    add_job(db, clock, "drafted", title="Applied Scientist <script>x</script>", company="Acme & Co",
            status="DRAFTED", llm_score=72, mix={"dl": 0.6, "causal": 0.4},
            musts=("PyTorch", "causal inference", "Kubernetes"), nices=("AWS",), missing=("Kubernetes",),
            reasons=("Strong causal match", "PyTorch in use", "Remote from India"))
    add_draft(db, clock, "drafted", pdf)
    add_job(db, clock, "short", status="SHORTLISTED", llm_score=88)
    add_job(db, clock, "watch", status="SCORED", llm_score=50, decision="WATCH")
    add_job(db, clock, "filtered", status="FILTERED_OUT")
    with db.session() as s:
        LedgerRepo(s, clock).record(purpose="score", model="m", prompt_hash="h", cost_usd=0.0123)
        LedgerRepo(s, clock).record(purpose="draft", model="m", prompt_hash="h2", cost_usd=0.02)
    return pdf


@pytest.fixture
def digest(cfg, db, clock, tmp_path):
    """digest(notifiers, cap_usd=0.5) -> (StageResult, FakeClient)."""
    def _run(notifiers, cap_usd=0.5):
        with db.session() as s:
            ledger = LedgerRepo(s, clock)
            llm = FakeClient(cfg.models, ledger, Budget(ledger, cap_usd, clock))
            if cap_usd < 0.05:
                with pytest.raises(BudgetExceeded):
                    llm.budget.require(0.05, "draft call to sonnet")
            ctx = RunContext(run_id="r1", config=cfg, services={"db": db, "clock": clock, "llm": llm,
                                                                "notifier": notifiers, "outputs": tmp_path / "outputs"})
            return DigestStage().run(ctx), llm
    return _run


# --- what goes in ---------------------------------------------------------------------------------------------

def test_collect_summarises_today(cfg, db, clock, seeded):
    with db.session() as s:
        data = collect(s, cfg, clock, budget_stops=[])
    sm = data.summary
    assert sm.day.isoformat() == "2026-11-30"
    assert (sm.scraped, sm.filtered_out, sm.scored, sm.shortlisted, sm.drafted) == (4, 1, 3, 2, 1)
    assert sm.ranked == 4                                              # "old" was ranked yesterday
    assert sm.spent_usd == pytest.approx(0.0323) and sm.cap_usd == cfg.profile.budget.daily_usd_cap
    assert [c.job.id for c in data.cards] == ["drafted", "short", "watch"]   # drafted first, then by score; not "old"
    card = data.cards[0]
    assert card.mix == [("dl", 0.6), ("causal", 0.4)] and card.coverage == "2/3 in experience bullets"
    assert card.gaps == ["Kubernetes"] and card.missing == ["Kubernetes"] and card.attachment.path == seeded
    assert data.cards[1].coverage == "1/1 in the bank" and data.cards[1].gaps is None
    assert [a.path for a in data.attachments] == [seeded]
    assert data.attachments[0].filename == "01_acme-and-co_applied-scientist-script-x-script.pdf"


def test_top_n_caps_the_cards_but_never_drops_a_drafted_job(cfg, db, clock, seeded):
    small = dataclasses.replace(cfg, profile=cfg.profile.model_copy(update={
        "digest": cfg.profile.digest.model_copy(update={"top_n": 1})}))
    with db.session() as s:
        assert [c.job.id for c in collect(s, small, clock, budget_stops=[]).cards] == ["drafted"]


# --- the stage ------------------------------------------------------------------------------------------------

def test_digest_is_sent_through_every_notifier_with_the_pdfs(digest, seeded):
    result, _ = digest([CaptureNotifier(None)])
    assert result.ok and result.processed == 3
    [(subject, html, attachments)] = CaptureNotifier.sent
    assert "2026-11-30" in subject and "1 drafted" in subject
    assert [a.path for a in attachments] == [seeded]
    assert "&lt;script&gt;" in html and "<script>" not in html                 # posting text is escaped
    for expected in ["Acme &amp; Co", "72", "APPLY", "dl 60%", "causal 40%", "2/3 in experience bullets",
                     "Kubernetes", "Strong causal match", "Dear team, my causal work fits.", "Could you refer me?",
                     "https://jobs.example/drafted", "$0.03", "jobhunt status drafted APPLIED"]:
        assert expected in html, expected
    assert html.index("Applied Scientist") < html.index("Role short") < html.index("Role watch")
    assert "Role old" not in html


def test_a_failing_notifier_does_not_stop_the_others(digest, seeded):
    result, _ = digest([Boom(), CaptureNotifier(None)])
    assert len(result.errors) == 1 and "boom" in result.errors[0] and "smtp down" in result.errors[0]
    assert len(CaptureNotifier.sent) == 1


def test_budget_stops_this_run_are_in_the_digest(digest, seeded):
    digest([CaptureNotifier(None)], cap_usd=0.04)
    html = CaptureNotifier.sent[0][1]
    assert "draft call to sonnet" in html and "daily cap" in html


def test_no_notifiers_is_a_note_not_an_error(digest, seeded):
    result, _ = digest([])
    assert result.ok and any("no notifiers" in n for n in result.notes)


def test_a_missing_pdf_is_noted_and_not_attached(digest, db, clock, tmp_path):
    add_job(db, clock, "a", status="DRAFTED", llm_score=80)
    add_draft(db, clock, "a", tmp_path / "gone.pdf")
    result, _ = digest([CaptureNotifier(None)])
    assert CaptureNotifier.sent[0][2] == [] and any("gone.pdf" in n for n in result.notes)


# --- CLI: full dry run, a notifier added by config alone, status ------------------------------------------------

def copy_config(root, tmp_path, **profile_changes):
    cfg_dir = tmp_path / "config"
    shutil.copytree(root / "config", cfg_dir)
    data = yaml.safe_load((cfg_dir / "profile.yaml").read_text(encoding="utf-8"))
    for dotted, value in profile_changes.items():
        section, key = dotted.split("__")
        data[section][key] = value
    (cfg_dir / "profile.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return cfg_dir


def invoke(cfg_dir, tmp_path, *args):
    return CliRunner().invoke(app, ["--config-dir", str(cfg_dir), "--data-dir", str(tmp_path / "data"), *args])


def seed_postings(tmp_path, clock):
    db = Database(sqlite_url(tmp_path / "data" / "jobhunt.db"))
    db.create_all()
    with db.session() as s:
        jobs = JobRepo(s, clock)
        for i, title in enumerate(["Machine Learning Engineer, Deep Learning", "Applied Scientist, Causal ML"]):
            jobs.add_if_new(Job(id=f"job{i}", source="test", company=f"Company {i}", title=title, location="Remote",
                                is_remote=True, url=f"https://jobs.example/{i}", scraped_at=clock.now(),
                                description="We build PyTorch deep learning models in Python on AWS. "
                                            "Remote, open to candidates in India."))
    db.engine.dispose()


def test_dry_run_end_to_end_writes_the_digest_html(root, tmp_path, clock):
    cfg_dir = copy_config(root, tmp_path, pipeline__stages=["filter", "rank", "score", "tailor", "draft", "digest"],
                          digest__notifiers=["email", "test_capture"])
    seed_postings(tmp_path, clock)
    r = invoke(cfg_dir, tmp_path, "run", "--dry-run")
    assert r.exit_code == 0, r.output
    for stage in ["filter", "rank", "score", "tailor", "draft", "digest"]:
        assert stage in r.output
    assert "processed" in r.output and "LLM spend today" in r.output and "Manifest:" in r.output

    [page] = (tmp_path / "data" / "outputs").glob("digest_*.html")
    html = page.read_text(encoding="utf-8")
    for expected in ["Machine Learning Engineer, Deep Learning", "Applied Scientist, Causal ML", "fake: canned dry-run",
                     "dl 60%", "in experience bullets", "$0.0"]:
        assert expected in html, expected
    assert CaptureNotifier.sent == []                                          # dry run: nothing leaves the machine
    for job_id in ("job0", "job1"):
        assert (tmp_path / "data" / "outputs" / job_id / "resume.pdf").exists()
    [manifest] = (tmp_path / "data" / "runs").glob("*/manifest.json")
    stages = json.loads(manifest.read_text(encoding="utf-8"))["stages"]
    assert [s["stage"] for s in stages] == ["filter", "rank", "score", "tailor", "draft", "digest"]
    assert all(s["ok"] for s in stages)
    assert stages[4]["processed"] == 2 and stages[5]["processed"] == 2


def test_a_notifier_added_in_config_receives_the_digest(root, tmp_path):
    clock = SystemClock()                                                      # the CLI's "today" is the real one
    cfg_dir = copy_config(root, tmp_path, digest__notifiers=["test_capture"])
    real = Database(sqlite_url(tmp_path / "data" / "jobhunt.db"))
    real.create_all()
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    add_job(real, clock, "abc123", status="DRAFTED", llm_score=81, title="Data Scientist")
    add_draft(real, clock, "abc123", pdf)
    real.engine.dispose()
    r = invoke(cfg_dir, tmp_path, "digest")
    assert r.exit_code == 0, r.output
    [(_, html, attachments)] = CaptureNotifier.sent
    assert "Data Scientist" in html and [a.path for a in attachments] == [pdf]


def test_cli_status_moves_a_job_and_records_the_note(root, tmp_path, clock):
    real = Database(sqlite_url(tmp_path / "data" / "jobhunt.db"))
    real.create_all()
    add_job(real, clock, "abc123", status="DRAFTED", llm_score=81)
    real.engine.dispose()
    r = invoke(root / "config", tmp_path, "status", "abc", "applied", "--note", "via referral")
    assert r.exit_code == 0, r.output
    assert "DRAFTED -> APPLIED" in r.output
    shown = invoke(root / "config", tmp_path, "show", "abc123")
    assert "DRAFTED -> APPLIED  via referral" in shown.output
    assert invoke(root / "config", tmp_path, "status", "abc", "APPLIED").exit_code == 0     # no-op is fine
    assert invoke(root / "config", tmp_path, "status", "abc", "HIRED").exit_code != 0      # not a status
    assert invoke(root / "config", tmp_path, "status", "zzz", "APPLIED").exit_code == 1

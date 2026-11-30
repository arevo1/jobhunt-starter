"""Tailor stage: SHORTLISTED jobs without a draft go through the existing resume engine (no LLM), outputs land
in <outputs>/<job_id>/, the Draft row carries paths + report fields, one bad job never stops the rest, and
`jobhunt tailor JOB_ID | --all-shortlisted`. Scores come from the reference JD fixtures, not an LLM."""
import json
import shutil

import pytest
from pypdf import PdfReader
from sqlalchemy import create_engine, inspect, text
from typer.testing import CliRunner

from jobhunt.cli import app
from jobhunt.config import load_all
from jobhunt.core.contracts import ScoreResult
from jobhunt.core.stage import RunContext
from jobhunt.resume.fit import FitError
from jobhunt.resume.validate import ResumeValidationError
from jobhunt.stages import tailor as tailor_stage
from jobhunt.stages.tailor import TailorStage, score_result
from jobhunt.storage.db import Database, sqlite_url
from jobhunt.storage.models import Job, Score
from jobhunt.storage.repos import DraftRepo, JobRepo, ScoreRepo

from .conftest import request_from


@pytest.fixture(scope="module")
def cfg(root):
    return load_all(root / "config")


def fake_score(fixture: str, **kw) -> ScoreResult:
    """A valid ScoreResult whose keywords and mix come from a reference JD fixture."""
    req = request_from(fixture)
    return ScoreResult(llm_score=kw.get("llm_score", 82), decision="APPLY", archetype_mix=req.archetype_mix,
                       jd_keywords=req.jd_keywords, remote_eligible_from_india="yes",
                       reasons=["fixture"], missing_must_haves=[])


def add_job(db, clock, job_id, fixture, status="SHORTLISTED", scored=True):
    title = request_from(fixture).job_title
    with db.session() as s:
        jobs, scores = JobRepo(s, clock), ScoreRepo(s, clock)
        jobs.add_if_new(Job(id=job_id, source="test", company="Acme", title=title, url=f"https://x/{job_id}",
                            description="...", scraped_at=clock.now(), status=status))
        scores.add(Score(job_id=job_id, embed_sim=0.7))
        if scored:
            r = fake_score(fixture)
            scores.add(Score(job_id=job_id, embed_sim=0.7, llm_score=r.llm_score, decision=r.decision,
                             archetype_mix=dict(r.archetype_mix), bank_coverage=1.0,
                             jd_keywords=[k.model_dump() for k in r.jd_keywords],
                             remote_eligible_from_india=r.remote_eligible_from_india, reasons=r.reasons))


@pytest.fixture
def tailor(cfg, db, clock, root, tmp_path):
    """tailor(job_ids=None) -> StageResult, outputs under tmp_path/outputs."""
    def _run(job_ids=None):
        ctx = RunContext(run_id="t", config=cfg, services={"db": db, "clock": clock, "root": root,
                                                           "outputs": tmp_path / "outputs"})
        return TailorStage(job_ids=job_ids).run(ctx)
    return _run


def draft(db, clock, job_id):
    with db.session() as s:
        return DraftRepo(s, clock).for_job(job_id)


def status(db, clock, job_id):
    with db.session() as s:
        return JobRepo(s, clock).get(job_id).status


# --- score row -> ScoreResult ----------------------------------------------------------------------------

def test_score_result_round_trips_a_score_row():
    r = fake_score("hybrid_causal_dl")
    row = Score(job_id="j", llm_score=r.llm_score, decision=r.decision, archetype_mix=dict(r.archetype_mix),
                jd_keywords=[k.model_dump() for k in r.jd_keywords], missing_must_haves=[],
                remote_eligible_from_india="yes", reasons=r.reasons)
    assert score_result(row) == r
    assert score_result(row).to_tailor_request("T").jd_keywords == request_from("hybrid_causal_dl").jd_keywords


# --- the stage ----------------------------------------------------------------------------------------------

def test_two_different_jobs_get_different_traceable_resumes(tailor, db, clock, cfg, tmp_path):
    add_job(db, clock, "dljob", "dl_remote_mle")
    add_job(db, clock, "mmmjob", "causal_marketing_science")
    add_job(db, clock, "scoredonly", "dl_remote_mle", status="SCORED")      # not shortlisted: untouched
    result = tailor()
    assert (result.processed, result.errors) == (2, [])

    bank = cfg.bank.bullets()
    bank_ids = set(bank)
    texts = {}
    for job_id in ("dljob", "mmmjob"):
        d = draft(db, clock, job_id)
        out = tmp_path / "outputs" / job_id
        assert d.resume_pdf_path == str(out / "resume.pdf") and d.resume_typ_path == str(out / "resume.typ")
        assert d.resume_md_path == str(out / "resume.md") and d.report_path == str(out / "report.json")
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        assert d.variant_map == report["variant_map"] and d.gaps == report["gaps"]
        assert d.must_coverage_ratio == report["must_coverage_ratio"]
        assert 1 <= len(PdfReader(d.resume_pdf_path).pages) <= 2 and report["pages"] <= 2
        selected = {b for projects in report["selected"].values() for ids in projects.values() for b in ids}
        assert selected and selected <= bank_ids and set(d.variant_map) <= bank_ids   # every bullet is from the bank
        for bullet_id, variant in d.variant_map.items():                         # ... in one of its own framings
            assert variant == "default" or variant in bank[bullet_id].variants
        assert status(db, clock, job_id) == "SHORTLISTED"                        # DRAFTED comes with the cover note
        texts[job_id] = (out / "resume.md").read_text(encoding="utf-8")
    assert texts["dljob"] != texts["mmmjob"]
    assert draft(db, clock, "dljob").variant_map != draft(db, clock, "mmmjob").variant_map
    assert draft(db, clock, "scoredonly") is None

    again = tailor()
    assert (again.processed, again.skipped, again.errors) == (0, 0, [])       # has a draft: not in the queue


def test_one_bad_job_is_an_error_and_the_rest_are_tailored(tailor, db, clock, monkeypatch):
    add_job(db, clock, "a_fit", "causal_marketing_science")
    add_job(db, clock, "b_ok", "dl_remote_mle")
    add_job(db, clock, "c_invalid", "hybrid_causal_dl")
    add_job(db, clock, "d_unscored", "dl_remote_mle", scored=False)
    real = tailor_stage.engine.tailor

    def flaky(**kw):
        if kw["out_dir"].name == "a_fit":
            raise FitError("cannot fit in 2 page(s)")
        if kw["out_dir"].name == "c_invalid":
            raise ResumeValidationError("bullet x differs from the bank")
        return real(**kw)
    monkeypatch.setattr(tailor_stage.engine, "tailor", flaky)

    result = tailor()
    assert result.processed == 1
    assert len(result.errors) == 3
    assert any("a_fit" in e and "FitError" in e for e in result.errors)
    assert any("c_invalid" in e and "ResumeValidationError" in e for e in result.errors)
    assert any("d_unscored" in e and "no LLM score" in e for e in result.errors)
    assert draft(db, clock, "b_ok") is not None
    for bad in ("a_fit", "c_invalid", "d_unscored"):
        assert draft(db, clock, bad) is None and status(db, clock, bad) == "SHORTLISTED"   # retried next run


def test_explicit_job_ids_retailor_in_place_and_accept_any_scored_job(tailor, db, clock):
    add_job(db, clock, "s1", "dl_remote_mle", status="SCORED")
    add_job(db, clock, "s2", "causal_marketing_science")
    first = tailor(job_ids=["s1"])
    assert first.processed == 1 and draft(db, clock, "s2") is None
    d1 = draft(db, clock, "s1")
    again = tailor(job_ids=["s1"])
    assert again.processed == 1
    d2 = draft(db, clock, "s1")
    assert d2.id == d1.id and d2.variant_map == d1.variant_map                # updated, not duplicated
    missing = tailor(job_ids=["nope"])
    assert missing.processed == 0 and "nope" in missing.errors[0]


def test_retailoring_keeps_an_existing_cover_note(tailor, db, clock):
    add_job(db, clock, "s1", "dl_remote_mle")
    tailor()
    with db.session() as s:
        repo = DraftRepo(s, clock)
        d = repo.for_job("s1")
        d.cover_note = "Hello"
        repo.add(d)
    tailor(job_ids=["s1"])
    assert draft(db, clock, "s1").cover_note == "Hello"


# --- storage: an older database gains the new Draft columns -------------------------------------------------

def test_create_all_adds_new_nullable_columns_to_an_old_draft_table(tmp_path):
    url = sqlite_url(tmp_path / "old.db")
    old = create_engine(url)
    with old.begin() as c:
        c.execute(text("CREATE TABLE draft (id INTEGER PRIMARY KEY, job_id VARCHAR NOT NULL, "
                       "resume_pdf_path VARCHAR, resume_typ_path VARCHAR, resume_md_path VARCHAR, "
                       "variant_map JSON NOT NULL, cover_note VARCHAR, referral_dm VARCHAR, "
                       "approved BOOLEAN NOT NULL, created_at DATETIME NOT NULL)"))
    old.dispose()
    db = Database(url)
    db.create_all()
    cols = {c["name"] for c in inspect(db.engine).get_columns("draft")}
    assert {"report_path", "must_coverage_ratio", "gaps"} <= cols
    db.create_all()                                                               # idempotent
    db.engine.dispose()


# --- CLI ----------------------------------------------------------------------------------------------------

def test_cli_tailor_job_id_and_all_shortlisted(root, tmp_path, clock):
    cfg_dir, data = tmp_path / "config", tmp_path / "data"
    shutil.copytree(root / "config", cfg_dir)
    db = Database(sqlite_url(data / "jobhunt.db"))
    db.create_all()
    add_job(db, clock, "abc123", "dl_remote_mle", status="SCORED")
    add_job(db, clock, "def456", "causal_marketing_science")
    db.engine.dispose()

    def invoke(*args):
        return CliRunner().invoke(app, ["--config-dir", str(cfg_dir), "--data-dir", str(data), "tailor", *args])
    one = invoke("abc")                                                           # a unique prefix is enough
    assert one.exit_code == 0, one.output
    assert (data / "outputs" / "abc123" / "resume.pdf").exists()
    assert not (data / "outputs" / "def456").exists()
    assert "abc123" in one.output and "report.json" in one.output

    every = invoke("--all-shortlisted")
    assert every.exit_code == 0, every.output
    assert (data / "outputs" / "def456" / "resume.pdf").exists()

    assert invoke().exit_code != 0                                                # neither: usage error
    assert invoke("abc", "--all-shortlisted").exit_code != 0                      # both: usage error
    assert invoke("zzz").exit_code == 1                                           # no such job

"""Storage: SPEC §5 tables, repositories, and the status-change audit trail."""
from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect

from jobhunt.storage.models import Draft, Job, JobStatus, Score
from jobhunt.storage.repos import DraftRepo, JobRepo, LedgerRepo, ScoreRepo


def make_job(job_id="j1", **kw) -> Job:
    fields = {"source": "test", "company": "Acme", "title": "Data Scientist", "url": "https://x/1",
              "description": "Build models.", "scraped_at": datetime(2026, 11, 30, 2, 0, tzinfo=UTC)}
    return Job(id=job_id, **{**fields, **kw})


def test_every_spec_table_exists(db):
    assert set(inspect(db.engine).get_table_names()) == {
        "job", "score", "draft", "llmcall", "promptcache", "statusevent"}


def test_set_status_writes_status_event(db, clock):
    with db.session() as s:
        jobs = JobRepo(s, clock)
        jobs.add_if_new(make_job())
        job = jobs.get("j1")
        event = jobs.set_status(job, JobStatus.SCORED, "llm 82")
        assert job.status == "SCORED"
        assert (event.from_status, event.to_status, event.note) == ("NEW", "SCORED", "llm 82")
        clock.advance(hours=1)
        jobs.set_status(job, "SHORTLISTED")
    with db.session() as s:
        history = JobRepo(s, clock).history("j1")
        assert [(e.from_status, e.to_status) for e in history] == [("NEW", "SCORED"), ("SCORED", "SHORTLISTED")]
        assert history[0].ts == datetime(2026, 11, 30, 2, 0, tzinfo=UTC)     # 07:30 IST, stored as UTC
        assert JobRepo(s, clock).get("j1").status == "SHORTLISTED"


def test_set_status_rejects_unknown_and_skips_no_ops(db, clock):
    with db.session() as s:
        jobs = JobRepo(s, clock)
        jobs.add_if_new(make_job())
        job = jobs.get("j1")
        with pytest.raises(ValueError, match="SHORTLISTD"):
            jobs.set_status(job, "SHORTLISTD")
        assert jobs.set_status(job, "NEW") is None
        assert jobs.history("j1") == []


def test_add_if_new_never_overwrites_a_seen_job(db, clock):
    with db.session() as s:
        jobs = JobRepo(s, clock)
        assert jobs.add_if_new(make_job())
        jobs.set_status(jobs.get("j1"), "APPLIED")
        assert not jobs.add_if_new(make_job(title="Renamed"))
        assert jobs.get("j1").status == "APPLIED" and jobs.get("j1").title == "Data Scientist"
        jobs.add_if_new(make_job("j2"))
        assert [j.id for j in jobs.by_status("NEW")] == ["j2"]
        assert jobs.count_by_status() == {"APPLIED": 1, "NEW": 1}


def test_upsert_inserts_or_fills_only_empty_fields_and_keeps_status(db, clock):
    with db.session() as s:
        jobs = JobRepo(s, clock)
        assert jobs.upsert(make_job(description="", salary_min=None)) == "new"
        jobs.set_status(jobs.get("j1"), "SCORED")
        assert jobs.upsert(make_job(description="", title="Renamed")) == "duplicate"
        sighting = make_job(source="other", title="Renamed", description="Full JD.", salary_min=5.0,
                            salary_currency="INR", posted_at=datetime(2026, 11, 29, tzinfo=UTC), status="NEW")
        assert jobs.upsert(sighting) == "enriched"
        assert jobs.upsert(sighting) == "duplicate"
    with db.session() as s:
        job = JobRepo(s, clock).get("j1")
        assert (job.description, job.salary_min, job.salary_currency) == ("Full JD.", 5.0, "INR")
        assert job.posted_at.replace(tzinfo=UTC) == datetime(2026, 11, 29, tzinfo=UTC)
        assert (job.source, job.title, job.status) == ("test", "Data Scientist", "SCORED")


def test_score_and_draft_json_columns_round_trip(db, clock):
    with db.session() as s:
        JobRepo(s, clock).add_if_new(make_job())
        ScoreRepo(s, clock).add(Score(job_id="j1", llm_score=81, decision="APPLY",
                                      archetype_mix={"dl": 0.6, "causal": 0.4},
                                      jd_keywords=[{"term": "PyTorch", "importance": "must"}],
                                      reasons=["strong DL fit"], model="m"))
        DraftRepo(s, clock).add(Draft(job_id="j1", variant_map={"b1": "dl"}, cover_note="Hi"))
    with db.session() as s:
        score = ScoreRepo(s, clock).latest("j1")
        assert score.archetype_mix == {"dl": 0.6, "causal": 0.4}
        assert score.jd_keywords[0]["term"] == "PyTorch" and score.created_at == datetime(2026, 11, 30, 2, 0, tzinfo=UTC)
        assert DraftRepo(s, clock).for_job("j1").variant_map == {"b1": "dl"}


def test_ledger_records_and_sums_by_time(db, clock):
    with db.session() as s:
        ledger = LedgerRepo(s, clock)
        ledger.record(purpose="score", model="m", input_tokens=10, output_tokens=2, cost_usd=0.25,
                      prompt_hash="h1")
        clock.advance(hours=2)
        ledger.record(purpose="embed", model="e", input_tokens=5, cost_usd=0.5, prompt_hash="h2", cached=True)
        assert ledger.spend_since(datetime(2026, 11, 30, 0, 0, tzinfo=UTC)) == pytest.approx(0.75)
        assert ledger.spend_since(datetime(2026, 11, 30, 3, 0, tzinfo=UTC)) == pytest.approx(0.5)
        assert [c.purpose for c in ledger.calls_since(datetime(2026, 11, 30, tzinfo=UTC))] == ["score", "embed"]
        assert ledger.cached_response("h1") is None
        ledger.store_response("h1", "m", '{"a": 1}')
        assert ledger.cached_response("h1") == '{"a": 1}'


def test_naive_timestamps_are_refused(db, clock):
    with db.session() as s, pytest.raises(ValueError, match="naive"):
        LedgerRepo(s, clock).spend_since(datetime(2026, 11, 30))

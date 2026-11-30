"""Rank stage: the profile text, cosine similarity, the top-N cut over every NEW job, the profile embedding
coming from cache on later runs, and a clean stop on the budget guard. Embeddings come from a FakeClient
whose vectors the test chooses."""
import dataclasses
import math

import pytest

from jobhunt.config import load_all
from jobhunt.core.stage import RunContext
from jobhunt.llm.client import Budget, FakeClient
from jobhunt.stages.rank import JD_CHARS, RankStage, cosine, jd_text, profile_text
from jobhunt.storage.models import Job, JobStatus
from jobhunt.storage.repos import JobRepo, LedgerRepo, ScoreRepo


class AxisClient(FakeClient):
    """Embeds a JD on the axis named in its title ("fit=0.9" → cosine 0.9 with the profile vector)."""

    def _embed_one(self, spec, text):
        usage = super()._embed_one(spec, text)[1]                # records the call and prices it
        if "fit=" not in text:                                  # the profile text
            return [1.0, 0.0], usage
        fit = float(text.split("fit=")[1].split()[0])
        return [fit, math.sqrt(1 - fit * fit)], usage


@pytest.fixture(scope="module")
def base_cfg(root):
    return load_all(root / "config")


def cfg_keeping(cfg, n):
    return dataclasses.replace(cfg, profile=cfg.profile.model_copy(
        update={"ranking": cfg.profile.ranking.model_copy(update={"keep_top_n_for_llm": n})}))


@pytest.fixture
def stage(base_cfg, db, clock):
    """stage(keep_top_n, cap=1.0) -> (StageResult, AxisClient); one ledger session per call."""
    def _run(n, cap=1.0):
        with db.session() as s:
            ledger = LedgerRepo(s, clock)
            llm = AxisClient(base_cfg.models, ledger, Budget(ledger, cap, clock))
            ctx = RunContext(run_id="t", config=cfg_keeping(base_cfg, n), services={"db": db, "clock": clock, "llm": llm})
            return RankStage().run(ctx), llm
    return _run


def add_jobs(db, clock, *fits, status="NEW"):
    with db.session() as s:
        repo = JobRepo(s, clock)
        for fit in fits:
            repo.add_if_new(Job(id=f"job{fit}", source="test", company="Acme", title=f"Data Scientist fit={fit}",
                                url="https://jobs.example", description="Build models.", scraped_at=clock.now(),
                                status=status))


def statuses(db, clock):
    with db.session() as s:
        return {j.id: j.status for j in JobRepo(s, clock).search()}


def sims(db, clock):
    with db.session() as s:
        scores = ScoreRepo(s, clock)
        return {j.id: scores.latest(j.id).embed_sim for j in JobRepo(s, clock).search() if scores.latest(j.id)}


def test_profile_text_has_summary_bullets_and_skills(bank):
    text = profile_text(bank)
    assert bank.summary[0] in text
    assert all(b.text in text for b in bank.bullets().values())
    assert all(item in text for row in bank.technical_skills for item in row.items)


def test_jd_text_is_title_then_description_cut_at_2000_chars():
    j = Job(id="x", source="t", company="Acme", title="ML Engineer", url="u", description="x" * 5000, scraped_at=None)
    text = jd_text(j)
    assert text.startswith("ML Engineer\n\n") and len(text) == JD_CHARS == 2000


def test_cosine():
    assert cosine([1, 0], [1, 0]) == pytest.approx(1.0)
    assert cosine([1, 0], [0, 2]) == pytest.approx(0.0)
    assert cosine([1, 1], [2, 2]) == pytest.approx(1.0)
    assert cosine([0, 0], [1, 0]) == 0.0


def test_keeps_top_n_and_ranks_out_the_rest(stage, db, clock):
    add_jobs(db, clock, 0.2, 0.9, 0.5, 0.7)
    add_jobs(db, clock, 0.95, status=JobStatus.FILTERED_OUT.value)
    result, _ = stage(2)
    assert (result.processed, result.skipped, result.errors) == (4, 2, [])
    assert statuses(db, clock) == {"job0.9": "NEW", "job0.7": "NEW", "job0.5": "RANKED_OUT", "job0.2": "RANKED_OUT",
                                   "job0.95": "FILTERED_OUT"}
    assert sims(db, clock) == pytest.approx({"job0.9": 0.9, "job0.7": 0.7, "job0.5": 0.5, "job0.2": 0.2})
    with db.session() as s:
        [event] = JobRepo(s, clock).history("job0.2")
    assert event.to_status == "RANKED_OUT" and "0.200" in event.note


def test_rerun_recuts_with_new_jobs_and_reuses_stored_sims_and_cached_profile(stage, db, clock):
    add_jobs(db, clock, 0.6, 0.8)
    stage(2)
    add_jobs(db, clock, 0.9)
    result, llm = stage(2)
    assert llm.calls == [(llm.models.embedding.id, "embed")]       # only the new JD; the profile came from cache
    assert statuses(db, clock) == {"job0.9": "NEW", "job0.8": "NEW", "job0.6": "RANKED_OUT"}
    assert result.processed == 1
    with db.session() as s:
        assert len(ScoreRepo(s, clock).for_job("job0.8")) == 1      # never re-embedded, never a second row


def test_budget_stop_changes_no_status(stage, db, clock):
    add_jobs(db, clock, 0.3, 0.4, 0.5)
    result, llm = stage(1, cap=0.0)
    assert llm.calls == [] and result.errors == []
    assert any("budget" in n for n in result.notes)
    assert set(statuses(db, clock).values()) == {"NEW"}


def test_no_new_jobs_makes_no_calls(stage):
    result, llm = stage(5)
    assert llm.calls == [] and result.processed == 0

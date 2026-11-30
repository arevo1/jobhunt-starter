"""Draft stage: tailored SHORTLISTED jobs (best score first, at most max_drafts_per_day a day) get a cover note and a
referral DM from the drafting model. The prompt holds only the tailored bullets + the posting; word limits and the
number check get one retry, then the draft is rejected and the job stays SHORTLISTED. Every call goes to FakeClient."""
import copy
import dataclasses
import json

import pytest
from pydantic import ValidationError

from jobhunt.config import load_all
from jobhunt.core.stage import RunContext
from jobhunt.llm.client import Budget, FakeClient
from jobhunt.llm.fake import DEFAULT_RESPONSES
from jobhunt.stages.draft import (
    COVER_NOTE_MAX_WORDS,
    NUMBER,
    REFERRAL_DM_MAX_WORDS,
    DraftNotes,
    DraftStage,
    StaleReport,
    selected_bullets,
)
from jobhunt.storage.models import Job, Score
from jobhunt.storage.repos import DraftRepo, JobRepo, LedgerRepo, ScoreRepo

GOOD = DEFAULT_RESPONSES["DraftNotes"]
HYBRID = "tests/golden/hybrid/report.json"


@pytest.fixture(scope="module")
def cfg(root):
    return load_all(root / "config")


@pytest.fixture(scope="module")
def report(root):
    return json.loads((root / HYBRID).read_text(encoding="utf-8"))


def with_cap(cfg, n):
    scoring = cfg.profile.scoring.model_copy(update={"max_drafts_per_day": n})
    return dataclasses.replace(cfg, profile=cfg.profile.model_copy(update={"scoring": scoring}))


def add_tailored(db, clock, root, job_id, llm_score=80, status="SHORTLISTED", report_path=None, tailored=True,
                 description="Build PyTorch models for causal inference and marketing mix modeling."):
    with db.session() as s:
        jobs, scores = JobRepo(s, clock), ScoreRepo(s, clock)
        jobs.add_if_new(Job(id=job_id, source="test", company=f"Company {job_id}", title=f"Role {job_id}",
                            url=f"https://jobs.example/{job_id}", description=description, scraped_at=clock.now(),
                            status=status))
        scores.add(Score(job_id=job_id, embed_sim=0.7, llm_score=llm_score, decision="APPLY", archetype_mix={"dl": 1.0},
                         bank_coverage=1.0, jd_keywords=[{"term": "PyTorch", "importance": "must"}],
                         remote_eligible_from_india="yes", reasons=["fixture"]))
        if tailored:
            DraftRepo(s, clock).save_resume(job_id, report_path=str(report_path or root / HYBRID),
                                            must_coverage_ratio="1/1 in experience bullets", gaps=[])


@pytest.fixture
def draft(cfg, db, clock):
    """draft(responses=None, cap_usd=1.0, config=cfg) -> (StageResult, FakeClient)."""
    def _run(responses=None, cap_usd=1.0, config=None):
        with db.session() as s:
            ledger = LedgerRepo(s, clock)
            llm = FakeClient(cfg.models, ledger, Budget(ledger, cap_usd, clock),
                             responses={"DraftNotes": responses} if responses else None)
            ctx = RunContext(run_id="t", config=config or cfg, services={"db": db, "clock": clock, "llm": llm})
            return DraftStage().run(ctx), llm
    return _run


def state(db, clock, job_id):
    with db.session() as s:
        return JobRepo(s, clock).get(job_id).status, DraftRepo(s, clock).for_job(job_id)


def unused_number(allowed: set[str]) -> str:
    return next(str(n) for n in range(97, 10_000) if str(n) not in allowed)


# --- the tailored bullets -----------------------------------------------------------------------------------

def test_selected_bullets_are_the_tailored_ones_in_their_chosen_framing(cfg, report):
    bank = cfg.bank.bullets()
    ids = [b for projects in report["selected"].values() for ids in projects.values() for b in ids]
    assert selected_bullets(report, cfg.bank) == [bank[b].text for b in ids]      # hybrid: every bullet "default"

    varied = cfg.bank.model_copy(deep=True)
    bullet = varied.experience[0].projects[0].bullets[0]
    bullet.variants = {"dl": "Trained sequence models.", "causal": "Ran matched-control studies."}
    one = {"selected": {"org": {"project": [bullet.id]}}, "variant_map": {bullet.id: "causal"}}
    assert selected_bullets(one, varied) == ["Ran matched-control studies."]

    with pytest.raises(StaleReport, match="no_such_bullet"):
        selected_bullets({"selected": {"o": {"p": ["no_such_bullet"]}}, "variant_map": {}}, cfg.bank)


def test_draft_notes_word_limits():
    assert DraftNotes(cover_note="w " * COVER_NOTE_MAX_WORDS, referral_dm="w " * REFERRAL_DM_MAX_WORDS)
    with pytest.raises(ValidationError, match="151 words"):
        DraftNotes(cover_note="w " * 151, referral_dm="ok")
    with pytest.raises(ValidationError, match="81 words"):
        DraftNotes(cover_note="ok", referral_dm="w " * 81)
    assert (COVER_NOTE_MAX_WORDS, REFERRAL_DM_MAX_WORDS) == (150, 80)            # SPEC §7


# --- the stage ----------------------------------------------------------------------------------------------

def test_drafts_best_score_first_within_the_daily_cap(draft, cfg, db, clock, root):
    add_tailored(db, clock, root, "low", llm_score=70)
    add_tailored(db, clock, root, "top", llm_score=90)
    add_tailored(db, clock, root, "mid", llm_score=80)
    result, llm = draft(config=with_cap(cfg, 2))
    assert (result.processed, result.skipped, result.errors) == (2, 1, [])
    assert len(llm.calls) == 2 and llm.calls[0][0] == cfg.models.drafting.id
    for job_id in ("top", "mid"):
        status, d = state(db, clock, job_id)
        assert status == "DRAFTED" and (d.cover_note, d.referral_dm) == (GOOD["cover_note"], GOOD["referral_dm"])
        assert d.report_path and d.must_coverage_ratio                       # the tailor's fields are kept
    assert state(db, clock, "low")[0] == "SHORTLISTED" and state(db, clock, "low")[1].cover_note is None
    assert any("max_drafts_per_day" in n for n in result.notes)

    again, llm2 = draft(config=with_cap(cfg, 2))                             # same day: the cap is spent
    assert (again.processed, llm2.calls) == (0, []) and any("cap" in n for n in again.notes)
    clock.advance(days=1)
    tomorrow, _ = draft(config=with_cap(cfg, 2))
    assert tomorrow.processed == 1 and state(db, clock, "low")[0] == "DRAFTED"


def test_queue_is_tailored_shortlisted_jobs_without_a_cover_note(draft, db, clock, root):
    add_tailored(db, clock, root, "untailored", tailored=False)
    add_tailored(db, clock, root, "scored_only", status="SCORED")
    add_tailored(db, clock, root, "ready")
    result, llm = draft()
    assert result.processed == 1 and len(llm.calls) == 1
    assert state(db, clock, "ready")[0] == "DRAFTED"
    assert state(db, clock, "untailored")[0] == "SHORTLISTED" and state(db, clock, "scored_only")[0] == "SCORED"
    again, llm2 = draft()
    assert again.processed == 0 and llm2.calls == []                         # idempotent


def test_prompt_holds_only_the_tailored_bullets_and_the_posting(draft, cfg, report, db, clock, root):
    add_tailored(db, clock, root, "a", description="POSTING-MARKER: build causal ML with PyTorch.")
    prompts = []

    def respond(prompt):
        prompts.append(prompt)
        return copy.deepcopy(GOOD)
    draft(respond)
    [p] = prompts
    sent = p.system + p.cached_prefix + p.text
    chosen = selected_bullets(report, cfg.bank)
    assert all(text in sent for text in chosen) and "POSTING-MARKER" in sent
    others = [b.text for b in cfg.bank.bullets().values() if b.text not in chosen]
    assert others and not any(text in sent for text in others)               # unselected bullets stay out
    assert cfg.bank.summary[0] not in sent and cfg.bank.header.email not in sent
    assert "never" in sent.lower() and "Company a" in sent


def test_word_limits_are_enforced_with_one_retry(draft, db, clock, root):
    add_tailored(db, clock, root, "a")
    replies = iter([{**GOOD, "cover_note": "word " * 200}, GOOD])
    prompts = []

    def respond(prompt):
        prompts.append(prompt.text)
        return copy.deepcopy(next(replies))
    result, llm = draft(respond)
    assert result.errors == [] and result.processed == 1 and len(llm.calls) == 2
    assert "200 words" in prompts[1] and "200 words" not in prompts[0]
    assert state(db, clock, "a")[0] == "DRAFTED"


def test_numbers_must_come_from_the_tailored_bullets(draft, cfg, report, db, clock, root):
    allowed = {n for text in selected_bullets(report, cfg.bank) for n in NUMBER.findall(text)}
    real, fake = min(allowed), unused_number(allowed)
    add_tailored(db, clock, root, "honest")
    add_tailored(db, clock, root, "invented", llm_score=70)

    def respond(prompt):
        number = real if "Company honest" in prompt.text else fake
        return {**GOOD, "cover_note": f"I delivered a {number}% gain."}
    result, llm = draft(respond)
    assert result.processed == 1 and len(llm.calls) == 3                    # honest once; invented + its retry
    assert state(db, clock, "honest")[0] == "DRAFTED"
    status, d = state(db, clock, "invented")
    assert status == "SHORTLISTED" and d.cover_note is None                 # rejected, retried next run
    assert len(result.errors) == 1 and "invented" in result.errors[0] and fake in result.errors[0]


def test_budget_stop_is_clean(draft, db, clock, root):
    add_tailored(db, clock, root, "a")
    result, llm = draft(cap_usd=0.0001)
    assert llm.calls == [] and result.errors == [] and result.processed == 0
    assert any("budget" in n for n in result.notes)
    assert llm.budget.refusals and "draft" in llm.budget.refusals[0]          # the digest reports this
    assert state(db, clock, "a")[0] == "SHORTLISTED"


def test_a_missing_report_fails_only_that_job(draft, db, clock, root, tmp_path):
    add_tailored(db, clock, root, "gone", llm_score=90, report_path=tmp_path / "missing.json")
    add_tailored(db, clock, root, "fine", llm_score=80)
    result, _ = draft()
    assert result.processed == 1 and len(result.errors) == 1 and "gone" in result.errors[0]
    assert state(db, clock, "gone")[0] == "SHORTLISTED" and state(db, clock, "fine")[0] == "DRAFTED"

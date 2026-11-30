"""Score stage: bank_coverage (agrees with the tailor report's gap list), the shortlist rule, the prompt's
static/dynamic split, one retry on invalid output (never a 0 score), a clean budget stop, and
`jobhunt list --min-score`. Every LLM call goes to FakeClient."""
import copy
import dataclasses
import json
import shutil

import pytest
from typer.testing import CliRunner

from jobhunt.cli import app
from jobhunt.config import load_all
from jobhunt.core.contracts import JDKeyword, ScoreResult
from jobhunt.core.stage import RunContext
from jobhunt.llm.budget import estimate_cost
from jobhunt.llm.client import Budget, FakeClient
from jobhunt.llm.fake import DEFAULT_RESPONSES
from jobhunt.stages.score import MIN_BANK_COVERAGE, ScoreStage, bank_coverage, bank_evidence, is_shortlisted
from jobhunt.stages.score_prompt import ScorePrompt
from jobhunt.storage.db import Database, sqlite_url
from jobhunt.storage.models import Job, Score
from jobhunt.storage.repos import JobRepo, LedgerRepo, ScoreRepo

from .conftest import request_from

GOOD = DEFAULT_RESPONSES["ScoreResult"]                 # 75, APPLY, musts PyTorch + Python, remote unclear


def result(**kw) -> ScoreResult:
    return ScoreResult.model_validate({**GOOD, **kw})


@pytest.fixture(scope="module")
def base_cfg(root):
    return load_all(root / "config")


@pytest.fixture(scope="module")
def evidence(base_cfg):
    return bank_evidence(base_cfg.bank, base_cfg.vocab)


# --- bank_coverage -------------------------------------------------------------------------------------

def kws(*terms, nice=()):
    return [JDKeyword(term=t, importance="must") for t in terms] + [JDKeyword(term=t, importance="nice") for t in nice]


@pytest.mark.parametrize("keywords, expected", [
    (kws("PyTorch", "Python", "SQL"), 1.0),
    (kws("PyTorch", "Kubernetes"), 0.5),                      # Kubernetes: in the vocabulary, no evidence
    (kws("PyTorch", "Python", "Rust programming"), 2 / 3),    # unmatched term: no evidence either
    (kws("pytorch"), 1.0),                                    # case-insensitive, like the tailor
    (kws("Python", nice=["Kubernetes", "Rust"]), 1.0),        # nice-to-haves don't count
    (kws(nice=["Kubernetes"]), 1.0),                          # no must-haves: nothing required is missing
])
def test_bank_coverage(base_cfg, evidence, keywords, expected):
    assert bank_coverage(keywords, evidence, base_cfg.vocab) == pytest.approx(expected)


@pytest.mark.parametrize("fixture, golden", [("causal_marketing_science", "causal"), ("dl_remote_mle", "dl"),
                                             ("hybrid_causal_dl", "hybrid")])
def test_bank_coverage_agrees_with_the_tailor_gap_list(root, base_cfg, evidence, fixture, golden):
    request = request_from(fixture)
    gaps = set(json.loads((root / "tests/golden" / golden / "report.json").read_text(encoding="utf-8"))["gaps"])
    musts = [k.term for k in request.jd_keywords if k.importance == "must"]
    expected = sum(t not in gaps for t in musts) / len(musts)
    assert bank_coverage(request.jd_keywords, evidence, base_cfg.vocab) == pytest.approx(expected)


# --- shortlist rule -------------------------------------------------------------------------------------

@pytest.mark.parametrize("score, decision, remote, coverage, shortlisted", [
    (75, "APPLY", "yes", 0.8, True),
    (70, "APPLY", "unclear", 0.6, True),          # every bound is inclusive
    (69, "APPLY", "yes", 1.0, False),             # below threshold
    (90, "WATCH", "yes", 1.0, False),             # not APPLY
    (90, "APPLY", "no", 1.0, False),              # not open to India
    (90, "APPLY", "yes", 0.59, False),            # the bank can't back the LLM's optimism
])
def test_shortlist_rule(score, decision, remote, coverage, shortlisted):
    r = result(llm_score=score, decision=decision, remote_eligible_from_india=remote)
    assert is_shortlisted(r, coverage, threshold=70) is shortlisted
    assert MIN_BANK_COVERAGE == 0.6


# --- prompt -------------------------------------------------------------------------------------------

def a_job(i="a", title="ML Engineer", description="Build PyTorch models. 3+ years of experience.", **kw) -> Job:
    return Job(id=i, source="test", company="Acme", title=title, url="https://jobs.example/" + i,
               description=description, location="Hyderabad", scraped_at=kw.pop("scraped_at", None), **kw)


def test_prompt_prefix_is_static_and_the_jd_is_the_suffix(base_cfg):
    p = ScorePrompt(base_cfg)
    one, two = p.for_job(a_job("a", description="Posting ONE text")), p.for_job(a_job("b", description="Posting TWO"))
    assert one.cached_prefix == two.cached_prefix == ScorePrompt(base_cfg).prefix and one.system == two.system
    assert "Posting ONE text" in one.text and "Posting ONE" not in one.cached_prefix
    prefix = one.cached_prefix
    for weight in base_cfg.profile.scoring.rubric_weights.model_dump().items():
        assert f"{weight[0]} ({weight[1]:g})" in prefix
    assert base_cfg.bank.summary[0] in prefix
    assert "at most 6" in prefix and "remote_eligible_from_india" in prefix and "archetype_mix" in prefix
    assert "marketing mix modeling" in prefix                    # vocabulary spellings for jd_keywords


def test_prompt_marks_truncation_and_carries_the_retry_error(base_cfg):
    long = ScorePrompt(base_cfg).for_job(a_job(description="word " * 10_000), retry_error="7 must-haves")
    assert "[description truncated]" in long.text and "7 must-haves" in long.text


def test_prompt_changes_when_the_rubric_changes(base_cfg):
    weights = base_cfg.profile.scoring.rubric_weights.model_copy(update={"role_fit": 0.25, "growth_dl": 0.2})
    other = dataclasses.replace(base_cfg, profile=base_cfg.profile.model_copy(update={
        "scoring": base_cfg.profile.scoring.model_copy(update={"rubric_weights": weights})}))
    assert ScorePrompt(other).prefix != ScorePrompt(base_cfg).prefix


# --- the stage ----------------------------------------------------------------------------------------

def add_ranked(db, clock, *jobs_and_sims, unranked=()):
    with db.session() as s:
        jobs, scores = JobRepo(s, clock), ScoreRepo(s, clock)
        for j, sim in jobs_and_sims:
            j.scraped_at = clock.now()
            jobs.add_if_new(j)
            scores.add(Score(job_id=j.id, embed_sim=sim))
        for j in unranked:
            j.scraped_at = clock.now()
            jobs.add_if_new(j)


@pytest.fixture
def score(base_cfg, db, clock):
    """score(responses=None, cap=1.0) -> (StageResult, FakeClient)."""
    def _run(responses=None, cap=1.0):
        with db.session() as s:
            ledger = LedgerRepo(s, clock)
            llm = FakeClient(base_cfg.models, ledger, Budget(ledger, cap, clock),
                             responses={"ScoreResult": responses} if responses else None)
            ctx = RunContext(run_id="t", config=base_cfg, services={"db": db, "clock": clock, "llm": llm})
            return ScoreStage().run(ctx), llm
    return _run


def state(db, clock, job_id):
    with db.session() as s:
        return JobRepo(s, clock).get(job_id).status, ScoreRepo(s, clock).latest(job_id)


def by_title(**per_title):
    """Canned ScoreResult chosen by the posting title in the dynamic suffix."""
    def respond(prompt):
        title = next(line.split(": ", 1)[1] for line in prompt.text.splitlines() if line.startswith("Title: "))
        return {**copy.deepcopy(GOOD), **per_title[title]}
    return respond


def test_scores_ranked_jobs_and_shortlists_by_the_rule(score, db, clock):
    add_ranked(db, clock, (a_job("a", title="Good"), 0.8), (a_job("b", title="Low"), 0.7),
               (a_job("c", title="Gap"), 0.6), unranked=[a_job("u", title="Unranked")])
    result, llm = score(by_title(Good={}, Low={"llm_score": 50, "decision": "WATCH"},
                                 Gap={"jd_keywords": [{"term": "Kubernetes", "importance": "must"},
                                                      {"term": "Python", "importance": "must"}]}))
    assert (result.processed, result.errors) == (3, [])
    assert len(llm.calls) == 3

    status, s = state(db, clock, "a")
    assert status == "SHORTLISTED"
    assert (s.llm_score, s.decision, s.bank_coverage, s.embed_sim) == (75, "APPLY", 1.0, 0.8)
    assert s.archetype_mix == GOOD["archetype_mix"] and s.reasons == GOOD["reasons"]
    assert s.jd_keywords[0] == {"term": "PyTorch", "importance": "must"}
    assert s.model == llm.models.scoring.id and s.remote_eligible_from_india == "unclear"
    assert state(db, clock, "b")[0] == "SCORED"
    gap_status, gap = state(db, clock, "c")
    assert (gap_status, gap.bank_coverage) == ("SCORED", 0.5)          # APPLY at 75, but the bank backs only half
    assert state(db, clock, "u") == ("NEW", None)                     # not ranked: not scored
    assert any("shortlisted=1" in n for n in result.notes)

    again, llm2 = score()
    assert again.processed == 0 and llm2.calls == []                   # idempotent: nothing left to score


def test_invalid_output_is_retried_once_with_the_error(score, db, clock):
    add_ranked(db, clock, (a_job("a"), 0.9))
    seven = [{"term": f"t{i}", "importance": "must"} for i in range(7)]
    replies = iter([{**GOOD, "jd_keywords": seven}, GOOD])
    seen = []

    def respond(prompt):
        seen.append(prompt.text)
        return copy.deepcopy(next(replies))
    result, llm = score(respond)
    assert result.errors == [] and len(llm.calls) == 2
    assert "must-haves" in seen[1] and "must-haves" not in seen[0]
    assert state(db, clock, "a")[0] == "SHORTLISTED"


def test_invalid_output_twice_is_an_error_and_never_a_zero_score(score, db, clock):
    add_ranked(db, clock, (a_job("a"), 0.9), (a_job("b", title="Fine"), 0.5))
    result, llm = score(by_title(**{"ML Engineer": {"llm_score": 140}, "Fine": {}}))
    assert len(llm.calls) == 3
    assert len(result.errors) == 1 and "a" in result.errors[0] and result.processed == 1
    status, s = state(db, clock, "a")
    assert status == "NEW" and s.llm_score is None                     # left for the next run; no row with a 0
    assert state(db, clock, "b")[0] == "SHORTLISTED"


def test_budget_stop_is_clean(score, db, clock):
    add_ranked(db, clock, (a_job("a"), 0.9), (a_job("b"), 0.8))
    result, llm = score(cap=0.001)
    assert llm.calls == [] and result.errors == [] and result.processed == 0
    assert any("budget" in n and "0 of 2" in n for n in result.notes)
    assert state(db, clock, "a")[0] == "NEW"


def test_budget_stop_midway_keeps_what_was_scored(score, db, clock, base_cfg):
    first = a_job("a", title="First")
    worst_case = estimate_cost(base_cfg.models.scoring, ScorePrompt(base_cfg).for_job(first).chars())
    add_ranked(db, clock, (first, 0.9), (a_job("b", title="Second"), 0.8))
    result, llm = score(cap=worst_case + 0.001)                       # the first call fits; after it, the second doesn't
    assert len(llm.calls) == 1 and result.processed == 1
    assert state(db, clock, "a")[0] == "SHORTLISTED" and state(db, clock, "b")[0] == "NEW"   # best sim goes first
    assert any("budget" in n and "1 of 2" in n for n in result.notes)


# --- CLI ----------------------------------------------------------------------------------------------

def test_cli_list_min_score_and_show(root, tmp_path, clock):
    cfg_dir = tmp_path / "config"
    shutil.copytree(root / "config", cfg_dir)
    db = Database(sqlite_url(tmp_path / "data" / "jobhunt.db"))
    db.create_all()
    with db.session() as s:
        jobs, scores = JobRepo(s, clock), ScoreRepo(s, clock)
        for i, (title, value) in enumerate([("Top Role", 88), ("Mid Role", 72), ("Weak Role", 40)]):
            j = a_job(f"id{i}", title=title, scraped_at=clock.now())
            jobs.add_if_new(j)
            scores.add(Score(job_id=j.id, embed_sim=0.5))
            scores.add(Score(job_id=j.id, embed_sim=0.5, llm_score=value, decision="APPLY", bank_coverage=0.8,
                             remote_eligible_from_india="yes", reasons=[f"reason for {title}"]))
    db.engine.dispose()

    def invoke(*args):
        return CliRunner().invoke(app, ["--config-dir", str(cfg_dir), "--data-dir", str(tmp_path / "data"), *args])
    out = invoke("list", "--min-score", "70")
    assert out.exit_code == 0, out.output
    assert out.output.index("Top Role") < out.output.index("Mid Role") and "Weak Role" not in out.output
    assert "88" in out.output and "2 jobs" in out.output
    shown = invoke("show", "id0")
    assert shown.exit_code == 0 and "88" in shown.output and "reason for Top Role" in shown.output

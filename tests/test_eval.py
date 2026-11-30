"""Eval (SPEC §8 `jobhunt eval`): my labels in data/labels.csv against the scoring model's newest score per job.
precision@10 of llm_score, Spearman vs my_score, decision agreement, the 5 biggest disagreements with the
model's reasons. `jobhunt label` walks unlabeled scored jobs blind (no LLM score shown) and appends labels."""
import math
import re

import pytest
from typer.testing import CliRunner

from jobhunt.cli import app
from jobhunt.eval.evaluate import (
    EvalReport,
    Label,
    LabelError,
    Labelled,
    append_label,
    decision_agreement,
    disagreements,
    evaluate,
    format_report,
    precision_at_k,
    read_labels,
    spearman,
)
from jobhunt.eval.label import label_jobs, unlabeled
from jobhunt.storage.db import Database, sqlite_url
from jobhunt.storage.models import Job, Score
from jobhunt.storage.repos import JobRepo, ScoreRepo


def item(job_id, llm, mine, relevant, decision="APPLY", reasons=("fits",)):
    return Labelled(job_id=job_id, title=f"Role {job_id}", company="Acme", llm_score=llm, decision=decision,
                    reasons=list(reasons), my_relevant=relevant, my_score=mine)


# --- labels.csv --------------------------------------------------------------------------------------------

def test_missing_labels_file_is_empty(tmp_path):
    assert read_labels(tmp_path / "labels.csv") == {}


def test_append_writes_header_once_and_later_rows_win(tmp_path):
    path = tmp_path / "data" / "labels.csv"
    append_label(path, Label(job_id="a1", my_relevant=1, my_score=80))
    append_label(path, Label(job_id="b2", my_relevant=0, my_score=10))
    append_label(path, Label(job_id="a1", my_relevant=0, my_score=40))   # relabelled
    assert path.read_text(encoding="utf-8").splitlines()[0] == "job_id,my_relevant,my_score"
    labels = read_labels(path)
    assert list(labels) == ["a1", "b2"]
    assert labels["a1"] == Label(job_id="a1", my_relevant=0, my_score=40)


def test_hand_edited_file_tolerates_blank_lines_and_spaces(tmp_path):
    path = tmp_path / "labels.csv"
    path.write_text("job_id, my_relevant, my_score\n a1 ,1, 75\n\n", encoding="utf-8")
    assert read_labels(path) == {"a1": Label(job_id="a1", my_relevant=1, my_score=75)}


@pytest.mark.parametrize("body, where", [
    ("job_id,my_relevant,my_score\na1,2,50\n", "line 2"),
    ("job_id,my_relevant,my_score\na1,1,50\nb2,1,101\n", "line 3"),
    ("job_id,my_relevant,my_score\na1,yes,50\n", "line 2"),
    ("job,relevant,score\na1,1,50\n", "header"),
])
def test_bad_rows_fail_loudly_naming_the_line(tmp_path, body, where):
    path = tmp_path / "labels.csv"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(LabelError, match=where):
        read_labels(path)


# --- metrics -----------------------------------------------------------------------------------------------

def test_spearman_perfect_reversed_ties_and_degenerate():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert spearman([1, 2, 3, 4], [40, 30, 20, 10]) == pytest.approx(-1.0)
    # average ranks for ties: x -> 1, 2.5, 2.5, 4 ; y -> 1, 3, 2, 4
    assert spearman([1, 2, 2, 3], [1, 3, 2, 4]) == pytest.approx(4.5 / math.sqrt(4.5 * 5))
    assert spearman([5, 5, 5], [1, 2, 3]) is None      # no spread in one variable
    assert spearman([1], [1]) is None


def test_precision_at_10_uses_the_top_llm_scores():
    items = [item(f"j{i:02d}", llm=100 - i, mine=50, relevant=int(i in {0, 1, 2, 3, 4, 5, 6, 10, 11}))
             for i in range(12)]
    assert precision_at_k(items, 10) == (pytest.approx(0.7), 10)


def test_precision_with_fewer_than_k_labels_uses_what_there_is():
    items = [item("a", 90, 80, 1), item("b", 80, 20, 0), item("c", 70, 60, 1)]
    assert precision_at_k(items, 10) == (pytest.approx(2 / 3), 3)
    assert precision_at_k([], 10) == (None, 0)


def test_precision_ties_break_by_job_id_so_the_result_is_deterministic():
    items = [item("b", 80, 0, 0), item("a", 80, 0, 1)]
    assert precision_at_k(items, 1) == (1.0, 1)


def test_decision_agreement_treats_apply_as_relevant():
    items = [item("a", 90, 90, 1, "APPLY"), item("b", 60, 30, 0, "WATCH"), item("c", 20, 10, 0, "SKIP"),
             item("d", 85, 30, 0, "APPLY"), item("e", 65, 70, 1, "WATCH")]
    rate, table = decision_agreement(items)
    assert rate == pytest.approx(3 / 5)
    assert table == {("APPLY", 1): 1, ("APPLY", 0): 1, ("WATCH", 1): 1, ("WATCH", 0): 1, ("SKIP", 1): 0,
                     ("SKIP", 0): 1}


def test_biggest_disagreements_by_score_gap_with_the_models_reasons():
    items = [item("a", 90, 20, 0, reasons=["strong PyTorch match"]), item("b", 50, 55, 1),
             item("c", 10, 80, 1, "SKIP", ["seniority too high"]), item("d", 70, 60, 1), item("e", 40, 0, 0),
             item("f", 30, 75, 1), item("g", 60, 60, 1)]
    top = disagreements(items, 5)
    assert [d.job_id for d in top] == ["a", "c", "f", "e", "d"]   # gaps 70, 70, 45, 40, 10
    assert top[0].reasons == ["strong PyTorch match"]


# --- report ------------------------------------------------------------------------------------------------

def add_scored(db, clock, job_id, llm_score, decision="APPLY", reasons=("fits",), title=None, description="..."):
    with db.session() as s:
        JobRepo(s, clock).add_if_new(Job(id=job_id, source="test", company=f"Co {job_id}", title=title or f"Role {job_id}",
                                         url=f"https://jobs.example/{job_id}", description=description,
                                         scraped_at=clock.now()))
        ScoreRepo(s, clock).add(Score(job_id=job_id, embed_sim=0.6, llm_score=llm_score, decision=decision,
                                      reasons=list(reasons), remote_eligible_from_india="yes"))


def scored_pairs(db, clock):
    with db.session() as s:
        return ScoreRepo(s, clock).scored()


def test_evaluate_joins_the_newest_score_and_lists_labels_without_one(db, clock):
    add_scored(db, clock, "a1", 40, "SKIP")
    clock.advance(days=1)
    add_scored(db, clock, "a1", 85, "APPLY", ["rescored"])          # newest LLM score wins
    add_scored(db, clock, "b2", 30, "SKIP")
    labels = {"a1": Label(job_id="a1", my_relevant=1, my_score=90), "zz": Label(job_id="zz", my_relevant=1,
                                                                                 my_score=50)}
    report = evaluate(labels, scored_pairs(db, clock))
    assert [i.job_id for i in report.items] == ["a1"]
    assert report.items[0].llm_score == 85 and report.items[0].reasons == ["rescored"]
    assert report.unscored == ["zz"]


def test_report_prints_every_metric_and_warns_under_30_labels():
    items = [item(f"j{i:02d}", llm=95 - 3 * i, mine=90 - 3 * i, relevant=int(i < 8)) for i in range(12)]
    text = "\n".join(format_report(EvalReport(items=items, unscored=["gone"])))
    assert "precision@10" in text and "0.80" in text and "target >= 0.70" in text
    assert "Spearman" in text and "1.00" in text
    assert "decision agreement" in text
    assert "biggest disagreements" in text.lower()
    assert "12 labelled" in text and "fewer than 30" in text
    assert "1 label(s) have no LLM score" in text


# --- labelling walk ----------------------------------------------------------------------------------------

class Script:
    """Answers prompts from a list; records everything shown."""
    def __init__(self, *answers):
        self.answers = list(answers)
        self.shown: list[str] = []

    def ask(self, prompt):
        self.shown.append(prompt)
        return self.answers.pop(0) if self.answers else "q"

    def say(self, line):
        self.shown.append(line)


def test_unlabeled_walks_best_score_first_and_skips_labelled(db, clock):
    for job_id, s in [("a1", 60), ("b2", 90), ("c3", 75)]:
        add_scored(db, clock, job_id, s)
    queue = unlabeled(scored_pairs(db, clock), {"c3": Label(job_id="c3", my_relevant=1, my_score=70)})
    assert [j.id for j, _ in queue] == ["b2", "a1"]


def test_label_jobs_appends_blind_reprompts_and_stops_on_quit(db, clock, tmp_path):
    add_scored(db, clock, "a1", 91, reasons=["SECRET-REASON"], title="ML Engineer", description="Build models.")
    add_scored(db, clock, "b2", 50)
    add_scored(db, clock, "c3", 20)
    path = tmp_path / "labels.csv"
    io = Script("maybe", "y", "eighty", "150", "80", "s", "q")   # bad answers are asked again
    saved = label_jobs(unlabeled(scored_pairs(db, clock), {}), path, ask=io.ask, say=io.say)
    assert saved == 1
    assert read_labels(path) == {"a1": Label(job_id="a1", my_relevant=1, my_score=80)}
    shown = "\n".join(io.shown)
    assert "ML Engineer" in shown and "Build models." in shown
    assert "91" not in shown and "SECRET-REASON" not in shown and "APPLY" not in shown   # blind: no anchoring


def test_quitting_at_the_score_prompt_saves_nothing_for_that_job(db, clock, tmp_path):
    add_scored(db, clock, "a1", 70)
    path = tmp_path / "labels.csv"
    assert label_jobs(unlabeled(scored_pairs(db, clock), {}), path, ask=Script("n", "q").ask, say=print) == 0
    assert not path.exists()


def test_limit_stops_after_n_labels(db, clock, tmp_path):
    for job_id in ("a1", "b2", "c3"):
        add_scored(db, clock, job_id, 70)
    io = Script("y", "70", "n", "10", "y", "90")
    assert label_jobs(unlabeled(scored_pairs(db, clock), {}), tmp_path / "l.csv", ask=io.ask, say=io.say,
                      limit=2) == 2


# --- CLI ---------------------------------------------------------------------------------------------------

@pytest.fixture
def cli(tmp_path, monkeypatch, root):
    data = tmp_path / "data"
    monkeypatch.setenv("JOBHUNT_DB_URL", sqlite_url(data / "jobhunt.db"))
    database = Database(sqlite_url(data / "jobhunt.db"))
    database.create_all()

    def invoke(*args, input=None):
        return CliRunner().invoke(app, ["--config-dir", str(root / "config"), "--data-dir", str(data), *args],
                                  input=input)
    yield invoke, database, data
    database.engine.dispose()


def test_eval_after_30_labels_prints_its_metrics(cli, clock):
    invoke, database, data = cli
    for i in range(30):
        add_scored(database, clock, f"job{i:02d}", llm_score=99 - 3 * i, decision="APPLY" if i < 10 else "SKIP")
        append_label(data / "labels.csv", Label(job_id=f"job{i:02d}", my_relevant=int(i < 9), my_score=95 - 3 * i))
    r = invoke("eval")
    assert r.exit_code == 0, r.output
    assert "30 labelled" in r.output and "fewer than 30" not in r.output
    assert re.search(r"precision@10 +0\.90 ", r.output)
    assert "Spearman" in r.output and "decision agreement" in r.output


def test_eval_without_labels_says_how_to_make_them(cli):
    invoke, _, _ = cli
    r = invoke("eval")
    assert r.exit_code == 1
    assert "jobhunt label" in r.output


def test_eval_reports_a_broken_labels_file(cli):
    invoke, _, data = cli
    (data / "labels.csv").write_text("job_id,my_relevant,my_score\nx,3,50\n", encoding="utf-8")
    r = invoke("eval")
    assert r.exit_code == 1 and "line 2" in r.output


def test_label_command_appends_and_ctrl_d_quits_cleanly(cli, clock):
    invoke, database, data = cli
    add_scored(database, clock, "a1", 88)
    add_scored(database, clock, "b2", 40)
    r = invoke("label", input="y\n85\n")       # input runs out at the second job, like Ctrl-D
    assert r.exit_code == 0, r.output
    assert read_labels(data / "labels.csv") == {"a1": Label(job_id="a1", my_relevant=1, my_score=85)}
    assert "1 label(s) saved" in r.output and "1 scored job(s) still unlabelled" in r.output

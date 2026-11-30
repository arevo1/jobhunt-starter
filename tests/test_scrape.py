"""Scrape stage: dedupe across sources and runs, status never overwritten, per-source and per-query
failure isolation, 429 backoff, and sources picked up purely by registration + config.
Every source here is a stub registered by this module; nothing touches the network."""
import dataclasses
import shutil

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from jobhunt.cli import app
from jobhunt.config import load_all
from jobhunt.core.contracts import RawJob
from jobhunt.core.registry import register
from jobhunt.core.stage import RunContext, run_pipeline
from jobhunt.sources.base import RateLimited, job_id, normalize_to_job
from jobhunt.stages.scrape import ScrapeStage
from jobhunt.storage.db import Database, sqlite_url
from jobhunt.storage.repos import JobRepo


def posting(company: str, title: str = "Data Scientist", location: str | None = "Hyderabad", source: str = "test",
            description: str = "Build models.", **kw) -> RawJob:
    return RawJob(source=source, company=company, title=title, location=location, description=description,
                  url=f"https://jobs.example/{company}/{title}".replace(" ", "-"), **kw)


class Stub:
    """Base for the stub sources: records every (query, location) it is asked for."""
    remote_only = False

    def __init__(self, deps):
        self.deps = deps
        self.calls: list[tuple[str, str | None]] = []

    def fetch(self, query, location, hours_old, limit):
        self.calls.append((query, location))
        return self.jobs(query, location)


@register("source", "test_board_a")
class BoardA(Stub):
    name = "test_board_a"

    def jobs(self, query, location):
        return [posting("Acme", location=location, source="test_board_a"),
                posting("Globex", location=location, source="test_board_a"),
                posting("Initech", location="Hyderabad", source="test_board_a")]   # same job for every location


@register("source", "test_board_b")
class BoardB(Stub):
    """Re-lists Acme@Hyderabad (a cross-board duplicate) with a description board A didn't have."""
    name = "test_board_b"

    def jobs(self, query, location):
        return [posting("Acme Inc.", location="Hyderabad, Telangana, India", source="test_board_b",
                        description="Full JD text.", salary_min=10.0, salary_max=20.0, salary_currency="INR"),
                posting("Umbrella", location=location, source="test_board_b")]


@register("source", "test_broken")
class Broken(Stub):
    name = "test_broken"

    def jobs(self, query, location):
        raise RuntimeError("board is down")


@register("source", "test_half_broken")
class HalfBroken(Stub):
    name = "test_half_broken"

    def jobs(self, query, location):
        if location == "Bengaluru":
            raise ValueError("unexpected payload")
        return [posting("Hooli", location=location, source="test_half_broken")]


@register("source", "test_verbose_failure")
class VerboseFailure(Stub):
    name = "test_verbose_failure"

    def jobs(self, query, location):
        raise RuntimeError("every board failed: " + "x" * 2000)


@register("source", "test_flaky")
class Flaky(Stub):
    """429s `FAILS` times per run, honouring `RETRY_AFTER`, then succeeds."""
    name = "test_flaky"
    FAILS = 2
    RETRY_AFTER: float | None = None

    def jobs(self, query, location):
        if len(self.calls) <= self.FAILS:
            raise RateLimited("429 Too Many Requests", retry_after=self.RETRY_AFTER)
        return [posting("Vandelay", location=location, source="test_flaky")]


@register("source", "test_always_429")
class Always429(Stub):
    name = "test_always_429"

    def jobs(self, query, location):
        raise RateLimited("429 Too Many Requests")


@register("source", "test_remote_board")
class RemoteBoard(Stub):
    name = "test_remote_board"
    remote_only = True

    def jobs(self, query, location):
        return [posting("Remote Co", title=query.title(), location="Worldwide", is_remote=True,
                        source="test_remote_board")]


@register("source", "test_multi_board")
class MultiBoard(Stub):
    """An aggregator (like jobspy) that reports board-level problems through `warnings`."""
    name = "test_multi_board"

    def jobs(self, query, location):
        self.warnings.append("google: no job data returned")
        return [posting("Pied Piper", location=location, source="linkedin"),
                posting("Hooli XYZ", location=location, source="indeed"),
                posting("Raviga", location=location, source="indeed")]

    def __init__(self, deps):
        super().__init__(deps)
        self.warnings: list[str] = []


@pytest.fixture(scope="module")
def base_cfg(root):
    return load_all(root / "config")


def config_for(cfg, sources, *, queries=("data scientist",), locations=("Hyderabad", "Bengaluru"), remote_global=True):
    search = cfg.profile.search.model_copy(update={"queries": list(queries), "india_locations": list(locations),
                                                   "remote_global": remote_global})
    return dataclasses.replace(cfg, profile=cfg.profile.model_copy(update={"search_sources": list(sources),
                                                                           "search": search}))


@pytest.fixture
def sleeps():
    return []


@pytest.fixture
def scrape(base_cfg, db, clock, sleeps):
    """scrape(["test_board_a", ...], **search) -> StageResult, against the test DB with no real sleeping."""
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(599)))

    def _scrape(sources, **search):
        ctx = RunContext(run_id="t", config=config_for(base_cfg, sources, **search),
                         services={"db": db, "clock": clock, "sleep": sleeps.append, "random": lambda: 0.0,
                                   "http": http})
        return ScrapeStage().run(ctx)
    yield _scrape
    http.close()


def all_jobs(db, clock):
    with db.session() as s:
        jobs = JobRepo(s, clock)
        return {j.company: j for j in jobs.by_status(*jobs.count_by_status())}


def test_inserts_new_jobs_and_counts_in_run_duplicates(scrape, db, clock):
    r = scrape(["test_board_a"])
    assert r.ok, r.errors
    # 2 locations x 3 postings = 6 fetched; Initech@Hyderabad is listed for both locations
    assert r.notes == ["test_board_a: fetched=6 new=5 duplicate=1 queries=2/2"]
    assert (r.processed, r.skipped) == (5, 1)
    jobs = all_jobs(db, clock)
    assert jobs["Initech"].id == job_id("Initech", "Data Scientist", "Hyderabad", False)
    assert jobs["Initech"].status == "NEW" and jobs["Initech"].scraped_at.tzinfo is not None


def test_second_run_is_all_duplicates_and_never_overwrites_status(scrape, db, clock):
    scrape(["test_board_a"])
    with db.session() as s:
        jobs = JobRepo(s, clock)
        jobs.set_status(jobs.get(job_id("Acme", "Data Scientist", "Hyderabad", False)), "APPLIED", "sent")
    clock.advance(days=1)
    r = scrape(["test_board_a"])
    assert r.notes == ["test_board_a: fetched=6 new=0 duplicate=6 queries=2/2"]
    with db.session() as s:
        jobs = JobRepo(s, clock)
        assert jobs.get(job_id("Acme", "Data Scientist", "Hyderabad", False)).status == "APPLIED"
        assert jobs.count_by_status() == {"APPLIED": 1, "NEW": 4}


def test_cross_board_duplicate_fills_only_missing_fields(scrape, db, clock):
    scrape(["test_board_a"], locations=["Hyderabad"])
    with db.session() as s:
        jobs = JobRepo(s, clock)
        acme = jobs.get(job_id("Acme", "Data Scientist", "Hyderabad", False))
        acme.description = ""                   # as when a board's detail page was rate-limited
        jobs.session.add(acme)
        jobs.session.commit()
        jobs.set_status(acme, "SHORTLISTED")
    r = scrape(["test_board_b"], locations=["Hyderabad"])
    assert r.notes == ["test_board_b: fetched=2 new=1 duplicate=1 queries=1/1 enriched=1"]
    with db.session() as s:
        acme = JobRepo(s, clock).get(job_id("Acme", "Data Scientist", "Hyderabad", False))
    assert (acme.description, acme.salary_min, acme.salary_currency) == ("Full JD text.", 10.0, "INR")
    assert (acme.source, acme.company, acme.status) == ("test_board_a", "Acme", "SHORTLISTED")   # identity + status kept


def test_one_failing_source_does_not_stop_the_others(scrape, db, clock):
    r = scrape(["test_broken", "test_board_a"])
    assert r.errors == ["test_broken: all 2 queries failed"]
    assert "test_broken: 'data scientist' @ Hyderabad failed: RuntimeError: board is down" in r.notes
    assert "test_board_a: fetched=6 new=5 duplicate=1 queries=2/2" in r.notes
    assert set(all_jobs(db, clock)) == {"Acme", "Globex", "Initech"}


def test_one_failing_query_does_not_stop_the_source(scrape, db, clock):
    r = scrape(["test_half_broken"])
    assert r.ok
    assert r.notes == ["test_half_broken: 'data scientist' @ Bengaluru failed: ValueError: unexpected payload",
                       "test_half_broken: fetched=1 new=1 duplicate=0 queries=1/2"]
    assert set(all_jobs(db, clock)) == {"Hooli"}


def test_long_failure_messages_are_shortened_in_notes(scrape):
    r = scrape(["test_verbose_failure"], locations=["Hyderabad"])
    note = r.notes[0]
    assert note.startswith("test_verbose_failure: 'data scientist' @ Hyderabad failed: RuntimeError: every board failed: x")
    assert len(note) <= 400 and note.endswith("…")


def test_429_backs_off_exponentially_then_succeeds(scrape, sleeps, monkeypatch):
    monkeypatch.setattr(Flaky, "FAILS", 2)
    r = scrape(["test_flaky"], locations=["Hyderabad"])
    assert r.ok and r.notes == ["test_flaky: fetched=1 new=1 duplicate=0 queries=1/1"]
    assert sleeps == [ScrapeStage.backoff_base_s, ScrapeStage.backoff_base_s * 2]


def test_429_honours_retry_after(scrape, sleeps, monkeypatch):
    monkeypatch.setattr(Flaky, "FAILS", 1)
    monkeypatch.setattr(Flaky, "RETRY_AFTER", 7.0)
    assert scrape(["test_flaky"], locations=["Hyderabad"]).ok
    assert sleeps == [7.0]


def test_persistent_429_gives_up_on_that_source_only(scrape, sleeps, db, clock):
    r = scrape(["test_always_429", "test_board_a"], queries=["data scientist", "ml engineer"])
    assert r.errors == ["test_always_429: all 4 queries failed"]
    assert ("test_always_429: 'data scientist' @ Hyderabad still rate-limited after 3 attempts; "
            "skipped its 3 remaining queries") in r.notes
    assert len(sleeps) == ScrapeStage.max_attempts - 1                       # backed off, then stopped asking
    assert "Acme" in all_jobs(db, clock)


def test_remote_only_source_runs_each_query_once_without_a_location(scrape, db, clock):
    r = scrape(["test_remote_board"], queries=["data scientist", "ml engineer"])
    assert r.notes == ["test_remote_board: fetched=2 new=2 duplicate=0 queries=2/2"]
    remote = all_jobs(db, clock)["Remote Co"]
    assert remote.is_remote and remote.id == job_id("Remote Co", remote.title, None, True)


def test_remote_only_source_is_skipped_when_remote_global_is_off(scrape):
    r = scrape(["test_remote_board"], remote_global=False)
    assert r.ok and r.notes == ["test_remote_board: skipped (remote-only board; search.remote_global is off)"]


def test_board_breakdown_and_source_warnings_reach_the_notes(scrape):
    r = scrape(["test_multi_board"])
    assert r.notes == ["test_multi_board: fetched=6 new=6 duplicate=0 queries=2/2 [indeed=4, linkedin=2]",
                       "test_multi_board: google: no job data returned (x2)"]


def test_unregistered_name_at_runtime_is_an_error_not_a_crash(scrape):
    r = scrape(["no_such_board", "test_board_a"])
    assert r.errors[0].startswith("no_such_board: could not start: ")
    assert "test_board_a: fetched=6 new=5 duplicate=1 queries=2/2" in r.notes


# --- a new source is picked up by registration + config alone ---------------------------------------

@register("source", "test_dummy_board")
class DummyBoard(Stub):
    name = "test_dummy_board"

    def jobs(self, query, location):
        return [posting("Dummy Labs", title=f"{query} ({location})", location=location, source="test_dummy_board")]


def config_dir_with(root, tmp_path, **profile_updates):
    cfg_dir = tmp_path / "config"
    shutil.copytree(root / "config", cfg_dir)
    path = cfg_dir / "profile.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for dotted, value in profile_updates.items():
        node = data
        *parents, leaf = dotted.split(".")
        for p in parents:
            node = node[p]
        node[leaf] = value
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return cfg_dir


def test_new_source_is_picked_up_by_registration_and_config_only(root, tmp_path, db, clock):
    cfg_dir = config_dir_with(root, tmp_path, search_sources=["test_dummy_board"],
                              **{"search.queries": ["applied scientist"], "search.india_locations": ["Hyderabad"]})
    cfg = load_all(cfg_dir)
    ctx = RunContext(run_id="t", config=cfg, services={"db": db, "clock": clock})
    [result] = run_pipeline(ctx, ["scrape"])
    assert result.ok and result.notes == ["test_dummy_board: fetched=1 new=1 duplicate=0 queries=1/1"]
    assert all_jobs(db, clock)["Dummy Labs"].title == "applied scientist (Hyderabad)"


# --- CLI ----------------------------------------------------------------------------------------------

@pytest.fixture
def cli(root, tmp_path, monkeypatch):
    monkeypatch.setenv("JOBHUNT_DB_URL", sqlite_url(tmp_path / "data" / "jobhunt.db"))
    cfg_dir = config_dir_with(root, tmp_path, search_sources=["test_board_a", "test_broken"],
                              **{"search.queries": ["data scientist"], "search.india_locations": ["Hyderabad"]})

    def invoke(*args):
        return CliRunner().invoke(app, ["--config-dir", str(cfg_dir), "--data-dir", str(tmp_path / "data"), *args])
    return invoke


def test_cli_scrape_list_show(cli, tmp_path):
    r = cli("scrape")
    assert r.exit_code == 1, r.output                     # test_broken failed every query: reported, not fatal
    assert "test_board_a: fetched=3 new=3 duplicate=0 queries=1/1" in r.output
    assert "test_broken: all 1 queries failed" in r.output and "Manifest:" in r.output
    assert list((tmp_path / "data" / "runs").glob("*/manifest.json"))

    r = cli("list")
    assert r.exit_code == 0, r.output
    assert "3 jobs (NEW=3)" in r.output and "Globex" in r.output and "Data Scientist" in r.output

    acme = job_id("Acme", "Data Scientist", "Hyderabad", False)
    r = cli("show", acme[:8])
    assert r.exit_code == 0, r.output
    for expected in [acme, "Acme", "Data Scientist", "Hyderabad", "NEW", "test_board_a", "Build models."]:
        assert expected in r.output

    assert cli("list", "--status", "APPLIED").output.strip().startswith("0 jobs")
    assert cli("list", "--status", "APLIED").exit_code == 2
    assert cli("show", "ffffffffff").exit_code == 1


def test_cli_output_survives_a_non_utf8_pipe(cli, clock, tmp_path):
    """Windows pipes default to cp1252; a board's 'Hyderābād' must not crash `jobhunt list > file`."""
    db = Database(sqlite_url(tmp_path / "data" / "jobhunt.db"))       # the DB the `cli` fixture points at
    db.create_all()
    with db.session() as s:
        JobRepo(s, clock).upsert(normalize_to_job(posting("Tata", location="Hyderābād, India"), clock.now()))
    db.engine.dispose()
    r = CliRunner(charset="cp1252").invoke(app, ["--data-dir", str(tmp_path / "data"), "list"])
    assert r.exit_code == 0, r.output
    assert "Tata" in r.output

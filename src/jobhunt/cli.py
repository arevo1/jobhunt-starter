"""`jobhunt` CLI (SPEC §8). Thin: parse args → load config → open a run (RunContext) → call features.
Stage commands arrive with their stages; this module never holds pipeline logic."""
from __future__ import annotations

import functools
import io
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Annotated

import typer

from jobhunt.config import PLUGIN_KINDS, AppConfig, ConfigError, load_all
from jobhunt.core import registry
from jobhunt.core.stage import Stage, StageResult, run_pipeline
from jobhunt.eval.evaluate import LABELS_FILE, LabelError, evaluate, format_report, read_labels
from jobhunt.eval.label import label_jobs, unlabeled
from jobhunt.llm.budget import Budget, daily_totals
from jobhunt.runtime import SystemClock, db_url, load_dotenv, open_run
from jobhunt.stages.tailor import TailorStage
from jobhunt.storage.db import Database
from jobhunt.storage.models import Job, JobStatus, Score
from jobhunt.storage.repos import JobRepo, LedgerRepo, ScoreRepo

app = typer.Typer(no_args_is_help=True, add_completion=False,
                  help="Personal job-search pipeline: scrape -> score -> tailor -> draft -> digest.")


@dataclass(frozen=True)
class Paths:
    config_dir: Path
    data_dir: Path


@app.callback()
def main(ctx: typer.Context,
         config_dir: Annotated[Path, typer.Option(envvar="JOBHUNT_CONFIG_DIR", help="YAML config folder.")] = Path("config"),
         data_dir: Annotated[Path, typer.Option(envvar="JOBHUNT_DATA_DIR", help="DB, outputs, run manifests.")] = Path("data")):
    load_dotenv()
    _utf8_when_piped()
    ctx.obj = Paths(config_dir, data_dir)


def _utf8_when_piped() -> None:
    """Board text is full of non-ASCII ('Hyderābād'). Windows pipes and files default to cp1252, which
    would crash `jobhunt list > jobs.txt` or a cron log, so redirected output is written as UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")


def config_errors_exit(fn):
    """Print a ConfigError plainly (it names the file and entry) and exit 1, instead of a traceback."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ConfigError as exc:
            typer.echo(f"Config error: {exc}", err=True)
            raise typer.Exit(1) from None
    return wrapper


def _names(names: list[str]) -> str:
    return ", ".join(names) if names else "(none)"


def _summary(cfg: AppConfig, paths: Paths) -> list[str]:
    p, m, bank = cfg.profile, cfg.models, cfg.bank
    projects = [pr for o in bank.experience for pr in o.projects]
    lines = [f"Config OK: {paths.config_dir} ({len(cfg.file_hashes)} files)"]
    lines += [f"  {name:<18} sha256 {digest[:12]}" for name, digest in cfg.file_hashes.items()]
    lines.append(f"Search:  {len(p.search.queries)} queries x {len(p.search.india_locations)} India locations, "
                 f"remote_global={'on' if p.search.remote_global else 'off'}, last {p.search.hours_old}h")
    lines.append(f"Budget:  ${p.budget.daily_usd_cap:.2f}/day | shortlist >= {p.scoring.shortlist_threshold} | "
                 f"max {p.scoring.max_drafts_per_day} drafts/day")
    lines.append(f"Models:  provider={m.provider}")
    for key in ("scoring", "drafting", "embedding"):
        s = m.spec(key)
        lines.append(f"  {key:<10} {s.id}  (${s.input_per_m:.2f} in / ${s.output_per_m:.2f} out per M tokens)")
    lines.append(f"Resume:  bank has {len(bank.experience)} organisations, {len(projects)} projects, "
                 f"{len(bank.bullets())} bullets")
    lines.append("Configured plugins:")
    lines += [f"  {where}: {_names(names)}" for where, _kind, names in cfg.plugin_refs()]
    lines.append("Registered plugins:")
    lines += [f"  {kind}: {_names(registry.names(kind))}" for kind in PLUGIN_KINDS]
    return lines


@app.command()
@config_errors_exit
def init(ctx: typer.Context):
    """Create the database and validate all config."""
    paths: Paths = ctx.obj
    cfg = load_all(paths.config_dir)
    with open_run(cfg, data_dir=paths.data_dir) as run:
        db = run.ctx.services["db"]
        tables = db.create_all()
        manifest = run.write_manifest([], command="init")
    for line in _summary(cfg, paths):
        typer.echo(line)
    typer.echo(f"Database: {db.url} ({len(tables)} tables: {', '.join(tables)})")
    typer.echo(f"Manifest: {manifest}")


@app.command("run")
@config_errors_exit
def run_cmd(ctx: typer.Context,
            dry_run: Annotated[bool, typer.Option("--dry-run", help="Fake LLM (no spend), no email.")] = False):
    """Run the stages listed in profile.yaml pipeline.stages, in order."""
    paths: Paths = ctx.obj
    cfg = load_all(paths.config_dir)
    if not cfg.profile.pipeline.stages:
        typer.echo("no stages configured (profile.yaml pipeline.stages is empty)")
    _run_stages(paths, cfg, cfg.profile.pipeline.stages, command="run --dry-run" if dry_run else "run",
                dry_run=dry_run)


def _run_stages(paths: Paths, cfg: AppConfig, stages: list[str] | Stage, *, command: str,
                dry_run: bool = False) -> None:
    """Run stages (names, or one stage built with arguments) in one RunContext, print a summary table of the
    StageResults, today's LLM spend and the manifest path; exit 1 if any stage failed."""
    with open_run(cfg, data_dir=paths.data_dir, dry_run=dry_run) as run:
        results = run_pipeline(run.ctx, stages) if isinstance(stages, list) else [stages.run(run.ctx)]
        manifest = run.write_manifest(results, command=command)
        budget = run.ctx.services["llm"].budget
        spent, cap = budget.today_spend(), budget.daily_cap_usd
    for line in results_table(results):
        typer.echo(line)
    typer.echo(f"LLM spend today: ${spent:.4f} of ${cap:.2f} daily cap" + (" (dry run: fake LLM)" if dry_run else ""))
    typer.echo(f"Manifest: {manifest}")
    if not all(r.ok for r in results):
        raise typer.Exit(1)


def results_table(results: list[StageResult]) -> list[str]:
    """One row per stage, then each stage's errors and notes (the why behind the numbers)."""
    lines = [f"{'stage':<10} {'result':<6} {'processed':>9} {'skipped':>7} {'errors':>6}"]
    lines += [f"{r.stage:<10} {'ok' if r.ok else 'FAILED':<6} {r.processed:>9} {r.skipped:>7} {len(r.errors):>6}"
              for r in results]
    for r in results:
        if r.errors or r.notes:
            lines.append(f"{r.stage}:")
            lines += [f"    error: {e}" for e in r.errors] + [f"    {n}" for n in r.notes]
    return lines


@app.command()
@config_errors_exit
def scrape(ctx: typer.Context):
    """Fetch postings from every source in profile.yaml search_sources and store the new ones."""
    paths: Paths = ctx.obj
    _run_stages(paths, load_all(paths.config_dir), ["scrape"], command="scrape")


@app.command("filter")
@config_errors_exit
def filter_cmd(ctx: typer.Context):
    """Apply the profile.yaml filters to NEW jobs; failures become FILTERED_OUT with a reason."""
    paths: Paths = ctx.obj
    _run_stages(paths, load_all(paths.config_dir), ["filter"], command="filter")


@app.command()
@config_errors_exit
def rank(ctx: typer.Context):
    """Embed NEW jobs, keep the top ranking.keep_top_n_for_llm by similarity to the bank, rank out the rest."""
    paths: Paths = ctx.obj
    _run_stages(paths, load_all(paths.config_dir), ["rank"], command="rank")


@app.command()
@config_errors_exit
def score(ctx: typer.Context):
    """Score ranked-in jobs with the scoring model (within the daily budget) and shortlist the best."""
    paths: Paths = ctx.obj
    _run_stages(paths, load_all(paths.config_dir), ["score"], command="score")


@app.command()
@config_errors_exit
def tailor(ctx: typer.Context,
           job_id: Annotated[str | None, typer.Argument(help="Job id, or a unique prefix of it.")] = None,
           all_shortlisted: Annotated[bool, typer.Option("--all-shortlisted",
                                                         help="Every SHORTLISTED job without a draft.")] = False):
    """Tailor the resume (no LLM) into data/outputs/<job_id>/: one scored job, or every new shortlisted one."""
    paths: Paths = ctx.obj
    if (job_id is None) == (not all_shortlisted):
        raise typer.BadParameter("give either JOB_ID or --all-shortlisted (not both)")
    cfg = load_all(paths.config_dir)
    if all_shortlisted:
        _run_stages(paths, cfg, ["tailor"], command="tailor --all-shortlisted")
        return
    with _repos(paths) as (jobs, _):
        job = _one_job(jobs, job_id)
    _run_stages(paths, cfg, TailorStage(job_ids=[job.id]), command=f"tailor {job.id}")


@app.command()
@config_errors_exit
def draft(ctx: typer.Context,
          dry_run: Annotated[bool, typer.Option("--dry-run", help="Fake LLM (no spend).")] = False):
    """Write a cover note + referral DM for tailored jobs (best score first, max_drafts_per_day a day)."""
    paths: Paths = ctx.obj
    _run_stages(paths, load_all(paths.config_dir), ["draft"], command="draft --dry-run" if dry_run else "draft",
                dry_run=dry_run)


@app.command()
@config_errors_exit
def digest(ctx: typer.Context,
           dry_run: Annotated[bool, typer.Option("--dry-run", help="Write data/outputs/digest_<date>.html instead "
                                                                    "of sending.")] = False):
    """Send today's digest through every notifier in profile.yaml digest.notifiers."""
    paths: Paths = ctx.obj
    _run_stages(paths, load_all(paths.config_dir), ["digest"], command="digest --dry-run" if dry_run else "digest",
                dry_run=dry_run)


def _one_job(jobs: JobRepo, id_prefix: str) -> Job:
    """The job a unique id prefix names; exit 1 when none or several match."""
    matches = jobs.search(id_prefix=id_prefix, limit=2)
    if len(matches) != 1:
        typer.echo(f"{'no job' if not matches else 'more than one job'} matches {id_prefix!r}", err=True)
        raise typer.Exit(1)
    return matches[0]


@contextmanager
def _repos(paths: Paths) -> Iterator[tuple[JobRepo, ScoreRepo]]:
    db = Database(db_url(paths.data_dir))
    db.create_all()
    try:
        with db.session() as s:
            yield JobRepo(s, SystemClock()), ScoreRepo(s, SystemClock())
    finally:
        db.engine.dispose()


def _when(dt: datetime | None) -> str:
    """Local calendar date. SQLite hands timestamps back naive; they were stored as UTC."""
    if dt is None:
        return "-"
    return (dt.replace(tzinfo=UTC) if dt.utcoffset() is None else dt).astimezone().strftime("%Y-%m-%d")


@app.command("list")
def list_cmd(ctx: typer.Context,
             status: Annotated[JobStatus | None, typer.Option(help="Only jobs in this status.")] = None,
             limit: Annotated[int, typer.Option(min=1, help="At most this many rows.")] = 50,
             min_score: Annotated[int | None, typer.Option(min=0, max=100,
                                                           help="Only scored jobs with llm_score >= N, best first.")] = None):
    """Stored jobs, newest scraped first (or best score first with --min-score)."""
    if min_score is not None:
        _list_scored(ctx.obj, min_score, status, limit)
        return
    with _repos(ctx.obj) as (jobs, _):
        counts = jobs.count_by_status()
        rows = jobs.search(status=status.value if status else None, limit=limit)
    total = counts.get(status.value, 0) if status else sum(counts.values())
    breakdown = ", ".join(f"{k}={v}" for k, v in counts.items())
    typer.echo(f"{total} jobs" + (f" ({breakdown})" if breakdown and not status else ""))
    for j in rows:
        where = "remote" if j.is_remote else (j.location or "-")
        typer.echo(f"{j.id[:10]}  {j.status:<12} {_when(j.posted_at):<10}  {j.source:<10} "
                   f"{j.company[:28]:<28}  {j.title[:50]:<50}  {where[:30]}")
    if len(rows) < total:
        typer.echo(f"(showing {len(rows)} of {total}; --limit for more)")


def _list_scored(paths: Paths, min_score: int, status: JobStatus | None, limit: int) -> None:
    with _repos(paths) as (_, scores):
        rows = scores.scored(min_score=min_score, status=status.value if status else None)
    typer.echo(f"{len(rows)} jobs with llm_score >= {min_score}" + (f" in {status.value}" if status else ""))
    typer.echo(f"{'id':<10}  {'status':<12} {'score':>5} {'decision':<8} {'cov':>4} {'remote':<7} "
               f"{'company':<28}  title")
    for j, s in rows[:limit]:
        typer.echo(f"{j.id[:10]}  {j.status:<12} {s.llm_score:>5} {s.decision or '-':<8} "
                   f"{s.bank_coverage if s.bank_coverage is not None else 0:>4.2f} {s.remote_eligible_from_india or '-':<7} "
                   f"{j.company[:28]:<28}  {j.title[:60]}")
    if len(rows) > limit:
        typer.echo(f"(showing {limit} of {len(rows)}; --limit for more)")


@app.command()
def show(ctx: typer.Context, job_id: Annotated[str, typer.Argument(help="Job id, or a unique prefix of it.")]):
    """One job in full: fields, status history and description."""
    with _repos(ctx.obj) as (jobs, scores):
        j = _one_job(jobs, job_id)
        history = jobs.history(j.id)
        latest = scores.latest(j.id)
    salary = (f"{j.salary_min or '?'}-{j.salary_max or '?'} {j.salary_currency or ''}".strip()
              if j.salary_min or j.salary_max else "-")
    for label, value in [("id", j.id), ("title", j.title), ("company", j.company),
                         ("location", j.location or "-"), ("remote", "yes" if j.is_remote else "no"),
                         ("status", j.status + (f" ({j.filter_reason})" if j.filter_reason else "")),
                         ("source", j.source + (f" ({j.source_job_id})" if j.source_job_id else "")),
                         ("url", j.url), ("posted", _when(j.posted_at)), ("scraped", _when(j.scraped_at)),
                         ("salary", salary)]:
        typer.echo(f"{label:<9} {value}")
    for e in history:
        typer.echo(f"{'history':<9} {_when(e.ts)} {e.from_status} -> {e.to_status}" + (f"  {e.note}" if e.note else ""))
    for line in _score_lines(latest):
        typer.echo(line)
    typer.echo("")
    typer.echo(j.description or "(no description)")


@app.command("status")
def status_cmd(ctx: typer.Context,
               job_id: Annotated[str, typer.Argument(help="Job id, or a unique prefix of it.")],
               new_status: Annotated[JobStatus, typer.Argument(case_sensitive=False, help="e.g. APPLIED, INTERVIEW.")],
               note: Annotated[str | None, typer.Option(help="Why, kept in the job's status history.")] = None):
    """Move a job to a new status (APPLIED, INTERVIEW, REJECTED, OFFER, SKIPPED, ...), recorded with the note."""
    with _repos(ctx.obj) as (jobs, _):
        job = _one_job(jobs, job_id)
        old = job.status
        event = jobs.set_status(job, new_status.value, note=note)
    if event is None:
        typer.echo(f"{job.id[:10]}  already {old}")
    else:
        typer.echo(f"{job.id[:10]}  {old} -> {new_status.value}" + (f"  ({note})" if note else ""))


def _score_lines(s: Score | None) -> list[str]:
    if s is None:
        return []
    lines = [f"{'embed_sim':<9} {s.embed_sim:.3f}" if s.embed_sim is not None else f"{'embed_sim':<9} -"]
    if s.llm_score is None:
        return lines
    mix = ", ".join(f"{k} {v:.2f}" for k, v in sorted(s.archetype_mix.items(), key=lambda kv: -kv[1]))
    musts = [k["term"] for k in s.jd_keywords if k["importance"] == "must"]
    nices = [k["term"] for k in s.jd_keywords if k["importance"] == "nice"]
    lines += [(f"{'score':<9} {s.llm_score} {s.decision} | bank_coverage {s.bank_coverage:.2f} | "
               f"remote from India: {s.remote_eligible_from_india} | {s.model}"),
              f"{'mix':<9} {mix}",
              f"{'musts':<9} {', '.join(musts) or '-'}" + (f"  (missing: {', '.join(s.missing_must_haves)})"
                                                           if s.missing_must_haves else ""),
              f"{'nice':<9} {', '.join(nices) or '-'}"]
    lines += [f"{'reason':<9} {r}" for r in s.reasons]
    return lines


@app.command()
@config_errors_exit
def cost(ctx: typer.Context,
         days: Annotated[int, typer.Option(min=1, help="How many days back, including today.")] = 7):
    """LLM spend from the ledger, per day and purpose."""
    paths: Paths = ctx.obj
    cfg = load_all(paths.config_dir)
    clock = SystemClock()
    now = clock.now()
    since = datetime.combine(now.date() - timedelta(days=days - 1), time(), tzinfo=now.tzinfo)
    db = Database(db_url(paths.data_dir))
    db.create_all()
    try:
        with db.session() as s:
            ledger = LedgerRepo(s, clock)
            rows = daily_totals(ledger.calls_since(since), now.tzinfo)
            today = Budget(ledger, cfg.profile.budget.daily_usd_cap, clock).today_spend()
    finally:
        db.engine.dispose()
    typer.echo(f"{'day':<11} {'purpose':<8} {'calls':>6} {'cached':>6} {'in_tok':>9} {'out_tok':>8} {'cost':>10}")
    for r in rows:
        typer.echo(f"{r.day.isoformat():<11} {r.purpose:<8} {r.calls:>6} {r.cached:>6} {r.input_tokens:>9} "
                   f"{r.output_tokens:>8} {'$' + format(r.cost_usd, '.4f'):>10}")
    typer.echo(f"Total ({days} days): ${sum(r.cost_usd for r in rows):.4f} over {sum(r.calls for r in rows)} calls")
    cap = cfg.profile.budget.daily_usd_cap
    typer.echo(f"Today: ${today:.4f} of ${cap:.2f} daily cap" + (f" ({today / cap:.0%})" if cap else ""))


LabelsOption = Annotated[Path | None, typer.Option("--labels", help="Labels CSV (default: <data-dir>/labels.csv).")]


def _labels(paths: Paths, labels: Path | None) -> tuple[Path, dict]:
    path = labels or paths.data_dir / LABELS_FILE
    try:
        return path, read_labels(path)
    except LabelError as exc:
        typer.echo(f"Labels error: {exc}", err=True)
        raise typer.Exit(1) from None


@app.command("eval")
def eval_cmd(ctx: typer.Context, labels: LabelsOption = None):
    """Compare my labels with the scoring model: precision@10, Spearman, decision agreement, worst misses."""
    path, labelled = _labels(ctx.obj, labels)
    if not labelled:
        typer.echo(f"no labels in {path}; run `jobhunt label` first", err=True)
        raise typer.Exit(1)
    with _repos(ctx.obj) as (_, scores):
        report = evaluate(labelled, scores.scored())
    for line in format_report(report):
        typer.echo(line)


@app.command()
def label(ctx: typer.Context, labels: LabelsOption = None,
          limit: Annotated[int | None, typer.Option(min=1, help="Stop after this many labels.")] = None):
    """Label scored jobs blind (best LLM score first), appending to labels.csv for `jobhunt eval`."""
    path, labelled = _labels(ctx.obj, labels)
    with _repos(ctx.obj) as (_, scores):
        queue = unlabeled(scores.scored(), labelled)
    typer.echo(f"{len(queue)} scored job(s) unlabelled; labels go to {path}")

    def ask(prompt: str) -> str:
        try:
            return typer.prompt(prompt, default="", show_default=False)
        except typer.Abort:          # Ctrl-C / Ctrl-D: stop; every answered job is already saved
            return "q"

    saved = label_jobs(queue, path, ask=ask, say=typer.echo, limit=limit)
    typer.echo(f"{saved} label(s) saved; {len(queue) - saved} scored job(s) still unlabelled")

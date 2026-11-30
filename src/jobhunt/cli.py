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
from jobhunt.core.stage import run_pipeline
from jobhunt.llm.budget import Budget, daily_totals
from jobhunt.runtime import SystemClock, db_url, load_dotenv, open_run
from jobhunt.storage.db import Database
from jobhunt.storage.models import JobStatus
from jobhunt.storage.repos import JobRepo, LedgerRepo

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


def _run_stages(paths: Paths, cfg: AppConfig, stages: list[str], *, command: str, dry_run: bool = False) -> None:
    """Run stages in one RunContext, print each StageResult, write the manifest; exit 1 if any failed."""
    with open_run(cfg, data_dir=paths.data_dir, dry_run=dry_run) as run:
        results = run_pipeline(run.ctx, stages)
        manifest = run.write_manifest(results, command=command)
    for r in results:
        typer.echo(f"{r.stage:<10} processed={r.processed} skipped={r.skipped} errors={len(r.errors)}")
        for line in [*r.errors, *r.notes]:
            typer.echo(f"    {line}")
    typer.echo(f"Manifest: {manifest}")
    if not all(r.ok for r in results):
        raise typer.Exit(1)


@app.command()
@config_errors_exit
def scrape(ctx: typer.Context):
    """Fetch postings from every source in profile.yaml search_sources and store the new ones."""
    paths: Paths = ctx.obj
    _run_stages(paths, load_all(paths.config_dir), ["scrape"], command="scrape")


@contextmanager
def _jobs(paths: Paths) -> Iterator[JobRepo]:
    db = Database(db_url(paths.data_dir))
    db.create_all()
    try:
        with db.session() as s:
            yield JobRepo(s, SystemClock())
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
             limit: Annotated[int, typer.Option(min=1, help="At most this many rows.")] = 50):
    """Stored jobs, newest scraped first."""
    with _jobs(ctx.obj) as jobs:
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


@app.command()
def show(ctx: typer.Context, job_id: Annotated[str, typer.Argument(help="Job id, or a unique prefix of it.")]):
    """One job in full: fields, status history and description."""
    with _jobs(ctx.obj) as jobs:
        matches = jobs.search(id_prefix=job_id, limit=2)
        if len(matches) != 1:
            typer.echo(f"{'no job' if not matches else 'more than one job'} matches {job_id!r}", err=True)
            raise typer.Exit(1)
        j = matches[0]
        history = jobs.history(j.id)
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
    typer.echo("")
    typer.echo(j.description or "(no description)")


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

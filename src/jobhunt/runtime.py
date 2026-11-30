"""Run wiring for the CLI: the system clock, .env loading, building a RunContext with its services, and
the run manifest (SPEC §10.6). Kept out of cli.py so it is testable without a terminal."""
from __future__ import annotations

import json
import os
import secrets
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import jobhunt
from jobhunt.config import AppConfig
from jobhunt.core.contracts import CONTRACT_VERSION
from jobhunt.core.stage import RunContext, StageResult
from jobhunt.llm.client import Budget, make_llm
from jobhunt.notify.base import NotifierDeps, build_notifiers
from jobhunt.storage.db import DEFAULT_DB_FILE, Database, sqlite_url
from jobhunt.storage.repos import LedgerRepo

ROOT = Path(__file__).resolve().parents[2]


class SystemClock:
    """The only wall clock. Everything else gets time from RunContext.services["clock"]."""

    def now(self) -> datetime:
        return datetime.now().astimezone()


def load_dotenv(path: Path | str = ".env") -> None:
    """Minimal KEY=VALUE loader. Real environment variables always win."""
    path = Path(path)
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def db_url(data_dir: Path) -> str:
    return os.environ.get("JOBHUNT_DB_URL") or sqlite_url(Path(data_dir) / DEFAULT_DB_FILE)


def new_run_id(now: datetime) -> str:
    return f"{now:%Y%m%dT%H%M%S}-{secrets.token_hex(3)}"


@dataclass
class Run:
    ctx: RunContext
    data_dir: Path
    started_at: datetime

    def write_manifest(self, results: list[StageResult], *, command: str) -> Path:
        return write_manifest(self, results, command=command)


@contextmanager
def open_run(config: AppConfig, *, data_dir: Path | str = "data", dry_run: bool = False,
             clock=None) -> Iterator[Run]:
    """Create the DB if needed and yield a Run whose RunContext has services {"db", "llm", "clock",
    "notifier", "outputs", "root"}. "notifier" is the list of configured notifier plugins (digest.notifiers),
    in order, or only the file notifier in a dry run; "outputs" is <data_dir>/outputs (one folder per job, plus
    dry-run digests); "root" is the repo root (bundled fonts)."""
    clock = clock or SystemClock()
    data_dir = Path(data_dir)
    outputs = data_dir / "outputs"
    db = Database(db_url(data_dir))
    db.create_all()
    try:
        with db.session() as session:
            ledger = LedgerRepo(session, clock)
            budget = Budget(ledger, config.profile.budget.daily_usd_cap, clock)
            services = {
                "db": db,
                "llm": make_llm(config, ledger, budget, dry_run=dry_run),
                "clock": clock,
                "notifier": build_notifiers(config.profile.digest.notifiers, NotifierDeps(config, outputs, clock),
                                            dry_run=dry_run),
                "outputs": outputs,
                "root": ROOT,
            }
            started = clock.now()
            ctx = RunContext(run_id=new_run_id(started), config=config, services=services, dry_run=dry_run)
            yield Run(ctx, data_dir, started)
    finally:
        db.engine.dispose()


def _git(*args: str) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True, timeout=10)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def write_manifest(run: Run, results: list[StageResult], *, command: str) -> Path:
    """data/runs/<run_id>/manifest.json: what ran, on which code and config, and what each stage did."""
    ctx = run.ctx
    status = _git("status", "--porcelain")
    manifest = {
        "run_id": ctx.run_id,
        "command": command,
        "dry_run": ctx.dry_run,
        "started_at": run.started_at.isoformat(),
        "finished_at": ctx.services["clock"].now().isoformat(),
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": bool(status) if status is not None else None,
        "package_version": jobhunt.__version__,
        "contract_version": CONTRACT_VERSION,
        "llm_provider": ctx.services["llm"].provider,
        "config_hashes": ctx.config.file_hashes,
        "stages": [{**asdict(r), "ok": r.ok} for r in results],
    }
    path = run.data_dir / "runs" / ctx.run_id / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path

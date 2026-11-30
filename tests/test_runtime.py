"""Run context, run manifest and the `jobhunt init` / `jobhunt cost` commands."""
import hashlib
import json
import re
import shutil
import subprocess

import pytest
import yaml
from typer.testing import CliRunner

import jobhunt
from jobhunt.cli import app
from jobhunt.config import load_all
from jobhunt.core.contracts import CONTRACT_VERSION
from jobhunt.core.stage import StageResult
from jobhunt.llm.client import BedrockClient, FakeClient
from jobhunt.runtime import open_run
from jobhunt.storage.db import Database, sqlite_url
from jobhunt.storage.repos import LedgerRepo


@pytest.fixture
def cfg(root):
    return load_all(root / "config")


def git_head(root) -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def test_run_context_has_the_spec_services(cfg, tmp_path, clock):
    with open_run(cfg, data_dir=tmp_path, clock=clock, dry_run=True) as run:
        ctx = run.ctx
        assert set(ctx.services) == {"db", "llm", "clock", "notifier", "outputs", "root"}
        assert isinstance(ctx.services["llm"], FakeClient) and ctx.services["clock"] is clock
        assert ctx.services["outputs"] == tmp_path / "outputs"
        assert (ctx.services["root"] / cfg.resume.fonts_dir).is_dir()
        assert ctx.config is cfg and ctx.dry_run and ctx.run_id.startswith("20261130T073000-")
    with open_run(cfg, data_dir=tmp_path, clock=clock) as run:
        assert isinstance(run.ctx.services["llm"], BedrockClient)


def test_manifest_contents(cfg, root, tmp_path, clock):
    with open_run(cfg, data_dir=tmp_path, clock=clock, dry_run=True) as run:
        path = run.write_manifest([StageResult("demo", processed=3, notes=["why"])], command="test")
    ctx = run.ctx
    assert path == tmp_path / "runs" / ctx.run_id / "manifest.json"
    m = json.loads(path.read_text(encoding="utf-8"))
    assert m["run_id"] == ctx.run_id and m["command"] == "test" and m["dry_run"] is True
    assert m["package_version"] == jobhunt.__version__ and m["contract_version"] == CONTRACT_VERSION
    assert m["git_commit"] == git_head(root)
    assert m["started_at"] == "2026-11-30T07:30:00+05:30"
    assert m["llm_provider"] == "fake"
    assert m["config_hashes"] == {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                  for p in sorted((root / "config").glob("*.yaml"))}
    assert m["stages"] == [{"stage": "demo", "processed": 3, "skipped": 0, "errors": [], "notes": ["why"],
                            "ok": True}]


def invoke(tmp_path, cfg_dir, *args):
    return CliRunner().invoke(app, ["--config-dir", str(cfg_dir), "--data-dir", str(tmp_path / "data"), *args])


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBHUNT_DB_URL", sqlite_url(tmp_path / "data" / "jobhunt.db"))


def test_init_creates_db_validates_config_and_writes_manifest(root, tmp_path):
    r = invoke(tmp_path, root / "config", "init")
    assert r.exit_code == 0, r.output
    assert (tmp_path / "data" / "jobhunt.db").exists()
    [manifest] = (tmp_path / "data" / "runs").glob("*/manifest.json")
    assert json.loads(manifest.read_text(encoding="utf-8"))["command"] == "init"
    for expected in ["Config OK", "Registered plugins", "global.anthropic.", "$0.50/day", "6 tables"]:
        assert expected in r.output
    assert re.search(r"^  renderer: .*markdown.*typst", r.output, re.MULTILINE)   # other tests may add more


def test_init_fails_loudly_on_an_unknown_plugin(root, tmp_path):
    cfg_dir = tmp_path / "config"
    shutil.copytree(root / "config", cfg_dir)
    data = yaml.safe_load((cfg_dir / "profile.yaml").read_text(encoding="utf-8"))
    data["pipeline"]["stages"] = ["scrapee"]
    (cfg_dir / "profile.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    r = invoke(tmp_path, cfg_dir, "init")
    assert r.exit_code == 1 and "'scrapee' is not a registered stage plugin" in r.output
    assert not (tmp_path / "data" / "runs").exists()


def test_cost_reports_the_ledger(root, tmp_path, clock):
    db = Database(sqlite_url(tmp_path / "data" / "jobhunt.db"))
    db.create_all()
    with db.session() as s:
        LedgerRepo(s, clock).record(purpose="score", model="m", input_tokens=900, output_tokens=100,
                                    cost_usd=0.0123, prompt_hash="h")
    db.engine.dispose()
    r = invoke(tmp_path, root / "config", "cost", "--days", "36500")
    assert r.exit_code == 0, r.output
    assert "2026-11-30" in r.output and "score" in r.output and "$0.0123" in r.output


def test_run_with_no_stages_configured_still_writes_a_manifest(root, tmp_path):
    cfg_dir = tmp_path / "config"
    shutil.copytree(root / "config", cfg_dir)
    data = yaml.safe_load((cfg_dir / "profile.yaml").read_text(encoding="utf-8"))
    data["pipeline"]["stages"] = []            # the shipped config scrapes, which would need the network
    (cfg_dir / "profile.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    r = invoke(tmp_path, cfg_dir, "run", "--dry-run")
    assert r.exit_code == 0, r.output
    assert "no stages configured" in r.output
    assert list((tmp_path / "data" / "runs").glob("*/manifest.json"))

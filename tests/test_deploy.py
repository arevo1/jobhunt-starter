"""Deployment invariants: secrets and personal data never enter the image, CI runs the same gate as local
(`make check`) on every push without secrets, and the schedule really is 07:30 IST."""
import re

import yaml


def test_image_never_contains_secrets_or_data(root):
    ignored = {line.strip().rstrip("/") for line in (root / ".dockerignore").read_text(encoding="utf-8").splitlines()}
    assert {".env", "data", "config", ".venv", ".git"} <= ignored
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY assets/fonts" in dockerfile                       # rendering never needs the network
    assert re.search(r'VOLUME \["/app/config", ?"/app/data"\]', dockerfile)


def test_ci_runs_make_check_on_every_push_without_secrets(root):
    text = (root / ".github/workflows/check.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    triggers = wf.get("on", wf.get(True))          # YAML 1.1 reads a bare `on` key as True
    assert "push" in (triggers if isinstance(triggers, (list, dict)) else [triggers])
    steps = [s.get("run", "") for job in wf["jobs"].values() for s in job["steps"]]
    assert any(r.strip() == "make check" for r in steps)
    assert "secrets." not in text


def test_cron_example_runs_daily_at_0730_ist(root):
    lines = [ln.split() for ln in (root / "scripts/cron.example").read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.lstrip().startswith("#") and "=" not in ln.split()[0]]
    assert lines, "no active cron entry"
    minute, hour, dom, month, dow = lines[0][:5]
    assert (minute, hour, dom, month, dow) == ("30", "7", "*", "*", "*")
    assert "CRON_TZ=Asia/Kolkata" in (root / "scripts/cron.example").read_text(encoding="utf-8")

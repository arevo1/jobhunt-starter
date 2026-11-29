from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from jobhunt.core.contracts import TailorRequest
from jobhunt.resume.bank import load_bank
from jobhunt.resume.engine import tailor
from jobhunt.resume.matching import Vocabulary
from jobhunt.resume.settings import load_settings

ROOT = Path(__file__).resolve().parent.parent
JDS = ROOT / "reference" / "jds"


@pytest.fixture(scope="session")
def root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def bank():
    return load_bank(ROOT / "config/resume_bank.yaml")


@pytest.fixture(scope="session")
def vocab():
    return Vocabulary.load(ROOT / "config/aliases.yaml")


@pytest.fixture(scope="session")
def settings():
    return load_settings(ROOT / "config/resume.yaml")


def request_from(name: str) -> TailorRequest:
    return TailorRequest.model_validate_json((JDS / f"{name}.json").read_text(encoding="utf-8"))


IST = timezone(timedelta(hours=5, minutes=30))


class FixedClock:
    """Injected clock for tests: time only moves when a test moves it."""
    def __init__(self, now: datetime):
        self._now = now

    def now(self) -> datetime:
        return self._now

    def advance(self, **delta) -> None:
        self._now += timedelta(**delta)


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(datetime(2026, 11, 30, 7, 30, tzinfo=IST))


@pytest.fixture
def db(tmp_path):
    """A fresh SQLite file per test, with every table created."""
    from jobhunt.storage.db import Database, sqlite_url
    database = Database(sqlite_url(tmp_path / "test.db"))
    database.create_all()
    yield database
    database.engine.dispose()


@pytest.fixture
def run(bank, vocab, settings, tmp_path):
    """run("dl_remote_mle", max_pages=None) -> TailorResult, written to a temp folder."""
    def _run(jd_name: str, max_pages: int | None = None, **overrides):
        return tailor(bank=overrides.get("bank", bank), vocab=vocab, request=request_from(jd_name),
                      settings=overrides.get("settings", settings), out_dir=tmp_path / jd_name, root=ROOT,
                      max_pages=max_pages)
    return _run

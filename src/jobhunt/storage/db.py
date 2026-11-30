"""Engine and sessions. `Database` is what RunContext.services["db"] holds; stages open a session and
build the repos they need from it."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlmodel import Session, SQLModel, create_engine

DEFAULT_DB_FILE = "jobhunt.db"


def sqlite_url(path: Path | str) -> str:
    return f"sqlite:///{Path(path).as_posix()}"


class Database:
    def __init__(self, url: str):
        self.url = url
        parsed = make_url(url)
        is_sqlite = parsed.get_backend_name() == "sqlite"
        if is_sqlite and parsed.database not in (None, "", ":memory:"):
            Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(url, connect_args={"check_same_thread": False} if is_sqlite else {})
        if is_sqlite:
            event.listen(self.engine, "connect", _sqlite_foreign_keys)

    def create_all(self) -> list[str]:
        """Create missing tables and add missing nullable columns (idempotent). Returns the table names."""
        from . import models  # noqa: F401  (tables register on import)
        SQLModel.metadata.create_all(self.engine)
        _add_missing_columns(self.engine)
        return sorted(SQLModel.metadata.tables)

    @contextmanager
    def session(self) -> Iterator[Session]:
        with Session(self.engine, expire_on_commit=False) as s:
            yield s


def _add_missing_columns(engine: Engine) -> None:
    """Additive migration: a nullable column added to a model is added to an existing table. Anything else
    (a NOT NULL column, a type change) needs a real migration, so it fails loudly instead of guessing."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            present = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in present:
                    continue
                if not col.nullable:
                    raise RuntimeError(f"table {table.name!r} lacks NOT NULL column {col.name!r}; migrate it by hand")
                kind = col.type.compile(dialect=engine.dialect)
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {kind}'))


def _sqlite_foreign_keys(dbapi_conn, _record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()

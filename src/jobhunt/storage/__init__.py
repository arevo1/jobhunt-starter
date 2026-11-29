"""Storage: SQLModel tables (SPEC §5) over SQLite. ORM only, so Postgres is a URL change.

    db.py      Database (engine + sessions)
    models.py  tables
    repos.py   JobRepo, ScoreRepo, DraftRepo, LedgerRepo: the only code that issues queries
"""

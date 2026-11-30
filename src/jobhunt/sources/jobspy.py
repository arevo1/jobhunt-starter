"""LinkedIn, Indeed, Glassdoor, Google Jobs and Naukri through python-jobspy (one call per query ×
India location, all boards concurrently inside jobspy).

jobspy never raises for a board: it puts per-board failures in `df.attrs["errors"]` and per-posting
problems (e.g. a 429 on a LinkedIn detail page, which leaves that posting without a description) in
`df.attrs["warnings"]`. Those become `self.warnings` for the stage's notes. Only when every board
failed is the call a failure, and a `RateLimited` one if any board was blocked, so the stage backs off.
`RawJob.source` is the board ("linkedin", "naukri", ...), not "jobspy".
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from typing import Any

from jobhunt.core.contracts import RawJob
from jobhunt.core.registry import register

from .base import RateLimited, SourceDeps

BLOCKED = re.compile(r"\b(403|406|429)\b|blocked|rate.?limit|recaptcha", re.IGNORECASE)


def _scrape_jobs(**kwargs: Any):
    from jobspy import scrape_jobs  # imported on first use: it pulls in pandas and curl_cffi
    return scrape_jobs(**kwargs)


def _value(v: Any) -> Any:
    """pandas missing values (NaN, NaT, NA) → None."""
    from pandas import isna  # already loaded: the rows came from a DataFrame
    return None if v is None or (not isinstance(v, list | tuple | dict) and isna(v)) else v


def _posted_at(v: Any) -> datetime | None:
    v = _value(v)
    if isinstance(v, datetime):        # includes pandas.Timestamp
        return v
    if isinstance(v, date):
        return datetime.combine(v, time(), tzinfo=UTC)
    return None


@register("source", "jobspy")
class JobSpySource:
    name = "jobspy"
    remote_only = False
    min_interval_s = 5.0
    BOARDS = ("linkedin", "indeed", "glassdoor", "google", "naukri")
    COUNTRY = "India"                  # country_indeed: Indeed and Glassdoor domain

    def __init__(self, deps: SourceDeps, scrape: Callable[..., Any] | None = None):
        self.deps = deps
        self.scrape = scrape or _scrape_jobs
        self.warnings: list[str] = []

    def fetch(self, query: str, location: str | None, hours_old: int, limit: int) -> list[RawJob]:
        self.deps.throttle.wait()
        df = self.scrape(site_name=list(self.BOARDS), search_term=query, location=location, results_wanted=limit,
                         hours_old=hours_old, country_indeed=self.COUNTRY,
                         fetch_description=True,         # filter/rank/score need the JD text
                         enforce_annual_salary=True, verbose=0)
        errors: dict[str, str] = df.attrs.get("errors") or {}
        rows = df.to_dict("records")
        if not rows and set(errors) >= set(self.BOARDS):
            detail = "; ".join(f"{b}: {errors[b]}" for b in self.BOARDS)
            if any(BLOCKED.search(m) for m in errors.values()):
                raise RateLimited(f"every board blocked: {detail}")
            raise RuntimeError(f"every board failed: {detail}")
        self.warnings += [f"{board}: {msg}" for board, msg in sorted(errors.items())]
        for board, msgs in sorted((df.attrs.get("warnings") or {}).items()):
            self.warnings += [f"{board}: {re.sub(r'^job \S+: ', '', m)}" for m in msgs]
        return [self._to_raw(r) for r in rows]

    def _to_raw(self, r: dict) -> RawJob:
        v = {k: _value(x) for k, x in r.items()}
        return RawJob(source=v.get("site") or self.name, source_job_id=v.get("id"), company=v.get("company") or "",
                      title=v.get("title") or "", location=v.get("location"), is_remote=bool(v.get("is_remote")),
                      url=v.get("job_url") or "", description=v.get("description") or "",
                      posted_at=_posted_at(r.get("date_posted")), salary_min=v.get("min_amount"),
                      salary_max=v.get("max_amount"), salary_currency=v.get("currency"))

"""Scrape stage (SPEC §7): run every source in profile.yaml `search_sources`, normalise each posting
to a Job and upsert it by id, so a seen job is never reprocessed and its status never changes.

Failures are isolated twice: a source that can't start or whose every query fails is a StageResult
error, and a single failing query is a note; either way the other queries and sources still run.
A 429 (`RateLimited`) is retried with exponential backoff + jitter (or the board's Retry-After); if
it persists, that source's remaining queries are skipped rather than hammering it. Requests to one
board are spaced by its `min_interval_s` + jitter. Services used: db, clock, and optionally http
(an httpx.Client), sleep and random (injected by tests; real ones otherwise).
"""
from __future__ import annotations

import logging
import random
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx

import jobhunt
from jobhunt.config import Search
from jobhunt.core import registry
from jobhunt.core.registry import register
from jobhunt.core.stage import RunContext, StageResult
from jobhunt.sources.base import RateLimited, SourceDeps, Throttle, normalize_to_job
from jobhunt.storage.repos import JobRepo

log = logging.getLogger(__name__)

USER_AGENT = f"jobhunt/{jobhunt.__version__} (personal job search; one run a day)"
MAX_ERROR_CHARS = 300                # notes land in the manifest and digest; the full error is in the log


def _describe(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text if len(text) <= MAX_ERROR_CHARS else text[:MAX_ERROR_CHARS - 1] + "…"


@dataclass
class SourceStats:
    planned: int = 0
    ok: int = 0
    fetched: int = 0
    outcomes: Counter = field(default_factory=Counter)      # new | enriched | duplicate | invalid
    boards: Counter = field(default_factory=Counter)        # RawJob.source → postings fetched

    def summary(self, name: str) -> str:
        o = self.outcomes
        line = (f"{name}: fetched={self.fetched} new={o['new']} duplicate={o['duplicate'] + o['enriched']} "
                f"queries={self.ok}/{self.planned}")
        line += "".join(f" {k}={o[k]}" for k in ("enriched", "invalid") if o[k])
        if set(self.boards) - {name}:
            line += " [" + ", ".join(f"{b}={n}" for b, n in sorted(self.boards.items())) + "]"
        return line


def search_plan(source, search: Search) -> list[tuple[str, str | None]]:
    """(query, location) pairs: queries × India locations, or each query once for remote-only boards."""
    if getattr(source, "remote_only", False):
        return [(q, None) for q in search.queries] if search.remote_global else []
    return [(q, loc) for q in search.queries for loc in (search.india_locations or [None])]


@register("stage", "scrape")
class ScrapeStage:
    name = "scrape"
    max_attempts = 3                 # per query, on 429
    backoff_base_s = 10.0
    backoff_max_s = 120.0
    jitter_s = 2.0                   # uniform(0, jitter_s) added to every throttle gap and backoff
    default_interval_s = 2.0         # for sources that don't declare min_interval_s

    def run(self, ctx: RunContext) -> StageResult:
        result = StageResult(stage=self.name)
        self.sleep = ctx.services.get("sleep", time.sleep)
        self.rand = ctx.services.get("random", random.random)
        clock = ctx.services["clock"]
        with self._http(ctx) as http, ctx.services["db"].session() as session:
            jobs = JobRepo(session, clock)
            for name in ctx.config.profile.search_sources:
                self._run_source(name, ctx.config.profile.search, http, clock, jobs, result)
        return result

    @contextmanager
    def _http(self, ctx: RunContext) -> Iterator[httpx.Client]:
        """The injected client (left open: its owner closes it), else one owned by this run."""
        if "http" in ctx.services:
            yield ctx.services["http"]
            return
        with httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as http:
            yield http

    def _run_source(self, name: str, search: Search, http: httpx.Client, clock, jobs: JobRepo,
                    result: StageResult) -> None:
        try:
            cls = registry.get("source", name)
            throttle = Throttle(getattr(cls, "min_interval_s", self.default_interval_s), self.jitter_s,
                                self.sleep, self.rand)
            source = cls(SourceDeps(http=http, clock=clock, throttle=throttle))
            plan = search_plan(source, search)
        except Exception as exc:
            log.exception("source %s could not start", name)
            result.errors.append(f"{name}: could not start: {_describe(exc)}")
            return
        if not plan:
            result.notes.append(f"{name}: skipped (remote-only board; search.remote_global is off)")
            return

        stats = SourceStats(planned=len(plan))
        for i, (query, location) in enumerate(plan):
            where = f"{query!r} @ {location or 'anywhere'}"
            try:
                raws = self._fetch(source, query, location, search)
            except RateLimited:
                left = len(plan) - i - 1
                result.notes.append(f"{name}: {where} still rate-limited after {self.max_attempts} attempts; "
                                    f"skipped its {left} remaining queries")
                break
            except Exception as exc:
                log.warning("source %s %s failed: %s", name, where, exc, exc_info=True)
                result.notes.append(f"{name}: {where} failed: {_describe(exc)}")
                continue
            stats.ok += 1
            for raw in raws:
                stats.fetched += 1
                stats.boards[raw.source] += 1
                try:
                    job = normalize_to_job(raw, clock.now())
                except ValueError as exc:
                    log.warning("%s", exc)
                    stats.outcomes["invalid"] += 1
                    continue
                stats.outcomes[jobs.upsert(job)] += 1

        result.notes.append(stats.summary(name))
        for warning, n in Counter(getattr(source, "warnings", [])).items():
            result.notes.append(f"{name}: {warning}" + (f" (x{n})" if n > 1 else ""))
        if stats.ok == 0:
            result.errors.append(f"{name}: all {len(plan)} queries failed")
        result.processed += stats.outcomes["new"]
        result.skipped += stats.outcomes["duplicate"] + stats.outcomes["enriched"]

    def _fetch(self, source, query: str, location: str | None, search: Search):
        for attempt in range(1, self.max_attempts + 1):
            try:
                return source.fetch(query, location, search.hours_old, search.results_per_query)
            except RateLimited as exc:
                if attempt == self.max_attempts:
                    raise
                wait = exc.retry_after if exc.retry_after is not None else self.backoff_base_s * 2 ** (attempt - 1)
                wait = min(wait, self.backoff_max_s) + self.jitter_s * self.rand()
                log.warning("source %s rate-limited (%s); retry %d/%d in %.0fs", source.name, exc, attempt,
                            self.max_attempts - 1, wait)
                self.sleep(wait)
        raise AssertionError("unreachable")

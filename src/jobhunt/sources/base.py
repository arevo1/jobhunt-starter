"""The source plugin contract (SPEC §7 Scrape), the Job.id hash (SPEC §5) and small helpers shared by
the board adapters.

A source is constructed with `SourceDeps` (http client, clock, throttle) and implements
`fetch(query, location, hours_old, limit) -> list[RawJob]`. It calls `deps.throttle.wait()` before
every outbound request and raises `RateLimited` on HTTP 429; the scrape stage owns the backoff, the
dedupe and the failure isolation. Optional attributes the stage reads:

    remote_only: bool      True → each query is fetched once with location=None, not once per India location
    min_interval_s: float  minimum gap between this board's requests (the stage adds jitter)
    warnings: list[str]    board-level problems that didn't fail the call (summarised in StageResult.notes)
"""
from __future__ import annotations

import hashlib
import random
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from typing import Any, Protocol, runtime_checkable

import httpx

from jobhunt.core.contracts import RawJob
from jobhunt.storage.models import Job, JobStatus


class Clock(Protocol):
    def now(self) -> datetime: ...


class RateLimited(Exception):
    """The board answered 429 (or the equivalent). `retry_after` is in seconds when the board said."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class Throttle:
    """Sleep + jitter between consecutive requests to one board. The first request goes straight out."""

    def __init__(self, interval_s: float, jitter_s: float, sleep: Callable[[float], None],
                 rand: Callable[[], float] = random.random):
        self.interval_s = interval_s
        self.jitter_s = jitter_s
        self.sleep = sleep
        self.rand = rand
        self._started = False

    def wait(self) -> None:
        if self._started:
            self.sleep(self.interval_s + self.jitter_s * self.rand())
        self._started = True


@dataclass
class SourceDeps:
    http: httpx.Client
    clock: Clock
    throttle: Throttle


@runtime_checkable
class Source(Protocol):
    name: str

    def fetch(self, query: str, location: str | None, hours_old: int, limit: int) -> list[RawJob]: ...


# --- Job.id: sha1(normalized company | normalized title | normalized location) -----------------------

_LEGAL_SUFFIXES = frozenset({"inc", "incorporated", "llc", "llp", "ltd", "limited", "pvt", "private", "corp",
                             "corporation", "co", "gmbh", "plc", "pte", "ag", "bv", "sa", "srl"})
_TITLE_NOISE = frozenset({"remote", "hybrid"})          # trailing work-mode tags boards append to titles
_CITY_ALIASES = {"bangalore": "bengaluru", "gurgaon": "gurugram", "bombay": "mumbai", "new delhi": "delhi",
                 "calcutta": "kolkata", "madras": "chennai", "poona": "pune", "trivandrum": "thiruvananthapuram"}


def normalize_text(text: str | None) -> str:
    """Accent-folded, case-folded words: punctuation becomes a space, '&' becomes 'and'."""
    folded = unicodedata.normalize("NFKD", text or "")
    folded = "".join(c for c in folded if not unicodedata.combining(c)).casefold().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", folded).split())


def normalize_company(company: str | None) -> str:
    words = normalize_text(company).split()
    while len(words) > 1 and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def normalize_title(title: str | None) -> str:
    words = normalize_text(title).split()
    while len(words) > 1 and words[-1] in _TITLE_NOISE:
        words.pop()
    return " ".join(words)


def normalize_location(location: str | None, is_remote: bool) -> str:
    """'remote' for remote jobs (boards describe eligibility differently); else the canonical city,
    i.e. the first comma-separated part ('Hyderabad, Telangana, India' → 'hyderabad')."""
    if is_remote:
        return "remote"
    first = normalize_text((location or "").split(",")[0])
    return _CITY_ALIASES.get(first, first)


def job_id(company: str | None, title: str | None, location: str | None, is_remote: bool) -> str:
    key = f"{normalize_company(company)}|{normalize_title(title)}|{normalize_location(location, is_remote)}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def _clean(text: str | None) -> str:
    return " ".join((text or "").split())


def as_utc(dt: datetime | None) -> datetime | None:
    """Board timestamps without an offset are read as UTC."""
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.utcoffset() is None else dt.astimezone(UTC)


def normalize_to_job(raw: RawJob, scraped_at: datetime) -> Job:
    """RawJob → a NEW Job keyed by `job_id`. Display text keeps its case; only whitespace is tidied.
    Raises ValueError when the posting has no company, title or url (it can't be identified)."""
    company, title, url = _clean(raw.company), _clean(raw.title), raw.url.strip()
    if not (company and title and url):
        raise ValueError(f"{raw.source}: posting without company/title/url: {raw.model_dump(include={'company', 'title', 'url'})}")
    location = _clean(raw.location) or None
    return Job(id=job_id(company, title, location, raw.is_remote), source=raw.source,
               source_job_id=raw.source_job_id, company=company, title=title, location=location,
               is_remote=raw.is_remote, url=url, description=raw.description.strip(),
               posted_at=as_utc(raw.posted_at), salary_min=raw.salary_min, salary_max=raw.salary_max,
               salary_currency=raw.salary_currency, scraped_at=as_utc(scraped_at), status=JobStatus.NEW.value)


# --- helpers for HTTP boards -----------------------------------------------------------------------

def get_json(deps: SourceDeps, url: str, params: dict[str, Any] | None = None) -> Any:
    """Throttled GET → parsed JSON. 429 → RateLimited (with Retry-After seconds); other errors raise."""
    deps.throttle.wait()
    resp = deps.http.get(url, params=params)
    if resp.status_code == 429:
        raise RateLimited(f"{url}: HTTP 429", retry_after=_retry_after(resp.headers.get("Retry-After")))
    resp.raise_for_status()
    return resp.json()


def _retry_after(value: str | None) -> float | None:
    try:
        return max(0.0, float(value)) if value is not None else None
    except ValueError:
        return None                                    # an HTTP-date; fall back to the stage's backoff


def since(clock: Clock, hours_old: int) -> datetime:
    return as_utc(clock.now()) - timedelta(hours=hours_old)


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def matches_query(query: str, *texts: str) -> bool:
    """Every word of the query appears among the words of `texts` (case/accent/plural-insensitive).
    Used by boards whose API serves its whole feed, so search happens here."""
    have = {_stem(w) for t in texts for w in normalize_text(t).split()}
    return all(_stem(w) in have for w in normalize_text(query).split())


class FeedSource:
    """A remote board whose API serves its whole current feed in one response (no useful search). The
    feed is downloaded once per run, on the first fetch, and each query is matched locally, so a run
    costs the board one request however many queries are configured."""
    name = ""
    remote_only = True

    def __init__(self, deps: SourceDeps):
        self.deps = deps
        self._feed: list[tuple[RawJob, str]] | None = None

    def load_feed(self) -> list[tuple[RawJob, str]]:
        """Every posting, paired with the text a query is matched against (title, tags, category)."""
        raise NotImplementedError

    def fetch(self, query: str, location: str | None, hours_old: int, limit: int) -> list[RawJob]:
        if self._feed is None:
            self._feed = self.load_feed()
        cutoff = since(self.deps.clock, hours_old)
        hits = [job for job, text in self._feed
                if matches_query(query, text) and (job.posted_at is None or as_utc(job.posted_at) >= cutoff)]
        hits.sort(key=lambda j: as_utc(j.posted_at) or datetime.min.replace(tzinfo=UTC), reverse=True)
        return hits[:limit]


class _TextExtractor(HTMLParser):
    BLOCK = frozenset({"p", "div", "br", "ul", "ol", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self.parts.append("\n- ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def html_to_text(html: str | None) -> str:
    """Board HTML → plain text with one line per block and '- ' bullets (for filters and embeddings)."""
    parser = _TextExtractor()
    parser.feed(html or "")
    parser.close()
    lines = (" ".join(line.replace("\xa0", " ").split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)

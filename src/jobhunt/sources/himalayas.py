"""Himalayas (remote jobs) via its public search API.

Verified 2026-11-30 against https://himalayas.app/docs/remote-jobs-api: GET
https://himalayas.app/jobs/api/search with q, country (one per request), worldwide, seniority,
employment_type, company, timezone, sort, page (1-based, 20 results a page, no limit param).
`country=India` returns jobs open to India, including worldwide ones. Unkeyed requests share a public
allowance; a 429 may carry Retry-After. Terms: "Every Apply action must use the API's
`applicationLink`", show a visible Himalayas source credit with a link back, and don't pass jobs on to
other job boards or aggregators. So `Job.url` is the applicationLink.
"""
from __future__ import annotations

from datetime import UTC, datetime

from jobhunt.core.contracts import RawJob
from jobhunt.core.registry import register

from .base import SourceDeps, get_json, html_to_text, since

URL = "https://himalayas.app/jobs/api/search"
PAGE_SIZE = 20


@register("source", "himalayas")
class HimalayasSource:
    name = "himalayas"
    remote_only = True
    min_interval_s = 2.0
    COUNTRY = "India"                # eligibility filter on the board's side; the profile targets India

    def __init__(self, deps: SourceDeps):
        self.deps = deps

    def fetch(self, query: str, location: str | None, hours_old: int, limit: int) -> list[RawJob]:
        cutoff = since(self.deps.clock, hours_old)
        jobs: list[RawJob] = []
        page = 1
        while len(jobs) < limit:
            data = get_json(self.deps, URL, {"q": query, "country": self.COUNTRY, "sort": "recent", "page": page})
            batch = data.get("jobs") or []
            fresh = [j for j in (self._to_raw(b) for b in batch) if j.posted_at is None or j.posted_at >= cutoff]
            jobs += fresh
            # sorted newest first, so one stale posting means the rest are stale too
            if len(fresh) < len(batch) or len(batch) < PAGE_SIZE or page * PAGE_SIZE >= data.get("totalCount", 0):
                break
            page += 1
        return jobs[:limit]

    def _to_raw(self, j: dict) -> RawJob:
        pub = j.get("pubDate")
        return RawJob(source=self.name, source_job_id=j.get("guid"), company=j.get("companyName") or "",
                      title=j.get("title") or "", location=", ".join(j.get("locationRestrictions") or []) or None,
                      is_remote=True, url=j.get("applicationLink") or j.get("guid") or "",
                      description=html_to_text(j.get("description")),
                      posted_at=datetime.fromtimestamp(pub, UTC) if pub else None,
                      salary_min=j.get("minSalary"), salary_max=j.get("maxSalary"), salary_currency=j.get("currency"))

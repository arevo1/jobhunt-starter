"""Remote OK (remote jobs) via its public JSON feed.

Verified 2026-11-30: GET https://remoteok.com/api returns a JSON array whose first element is the
legal notice, then the latest postings (`?tag=` narrows to one tag, too coarse for our queries).
Terms, from that notice: "Please link back (with follow, and without nofollow!) to the URL on Remote
OK and mention Remote OK as a source"; don't use the logo. So: one request per run, queries matched
locally against position + tags, and `Job.url` keeps the Remote OK URL. Salaries are USD; 0 = not given.
"""
from __future__ import annotations

from datetime import datetime

from jobhunt.core.contracts import RawJob
from jobhunt.core.registry import register

from .base import FeedSource, get_json, html_to_text

URL = "https://remoteok.com/api"


@register("source", "remoteok")
class RemoteOKSource(FeedSource):
    name = "remoteok"
    min_interval_s = 10.0

    def load_feed(self) -> list[tuple[RawJob, str]]:
        feed = []
        for j in get_json(self.deps, URL):
            if "legal" in j or "position" not in j:
                continue
            lo, hi = j.get("salary_min") or None, j.get("salary_max") or None
            job = RawJob(source=self.name, source_job_id=str(j.get("id") or "") or None, company=j.get("company") or "",
                         title=j.get("position") or "", location=j.get("location") or None, is_remote=True,
                         url=j.get("url") or "", description=html_to_text(j.get("description")),
                         posted_at=datetime.fromisoformat(j["date"]) if j.get("date") else None,
                         salary_min=lo, salary_max=hi, salary_currency="USD" if (lo or hi) else None)
            feed.append((job, " ".join([job.title, *(j.get("tags") or [])])))
        return feed

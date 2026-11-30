"""Remotive (remote jobs) via its public API.

Verified 2026-11-30: GET https://remotive.com/api/remote-jobs (docs: https://remotive.com/api-documentation,
which redirects to https://github.com/remotive-io/remote-jobs-api). Params: category, company_name,
search, limit. Terms, from the response's "0-legal-notice" and the README: link back to the Remotive
URL and name Remotive as the source; don't resubmit jobs to other job boards; jobs are delayed 24h;
"we advise max. 4 times a day"; more than 2 requests a minute are blocked. So this source makes ONE
request per run (the whole feed) and matches queries locally. `Job.url` keeps the Remotive URL.
"""
from __future__ import annotations

from datetime import datetime

from jobhunt.core.contracts import RawJob
from jobhunt.core.registry import register

from .base import FeedSource, as_utc, get_json, html_to_text

URL = "https://remotive.com/api/remote-jobs"


@register("source", "remotive")
class RemotiveSource(FeedSource):
    name = "remotive"
    min_interval_s = 35.0            # "more than 2x per minute will be blocked"; only matters on a retry

    def load_feed(self) -> list[tuple[RawJob, str]]:
        data = get_json(self.deps, URL)
        feed = []
        for j in data.get("jobs", []):
            job = RawJob(source=self.name, source_job_id=str(j["id"]), company=(j.get("company_name") or "").strip(),
                         title=(j.get("title") or "").strip(), location=j.get("candidate_required_location") or None,
                         is_remote=True, url=j.get("url") or "", description=html_to_text(j.get("description")),
                         posted_at=as_utc(datetime.fromisoformat(j["publication_date"]))
                         if j.get("publication_date") else None)    # no offset given; Remotive serves UTC
            feed.append((job, " ".join([job.title, j.get("category") or "", *(j.get("tags") or [])])))
        return feed

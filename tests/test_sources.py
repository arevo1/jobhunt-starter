"""Source plugins: job-id normalisation, RawJob → Job, and each board adapter over canned responses.
Nothing here touches the network: httpx sources run on a MockTransport, jobspy on a stub scrape()."""
import hashlib
from datetime import UTC, date, datetime

import httpx
import pandas as pd
import pytest

from jobhunt.core.contracts import RawJob
from jobhunt.sources.base import (
    RateLimited,
    SourceDeps,
    Throttle,
    html_to_text,
    job_id,
    matches_query,
    normalize_company,
    normalize_location,
    normalize_title,
    normalize_to_job,
)
from jobhunt.sources.himalayas import HimalayasSource
from jobhunt.sources.jobspy import JobSpySource
from jobhunt.sources.remoteok import RemoteOKSource
from jobhunt.sources.remotive import RemotiveSource

NOW = datetime(2026, 11, 30, 2, 0, tzinfo=UTC)


class Clock:
    def now(self):
        return NOW


# --- id normalisation ---------------------------------------------------------------------------------

@pytest.mark.parametrize("a, b", [
    ("Nexvia Technologies Pvt Ltd", "nexvia technologies"),
    ("Acme, Inc.", "ACME"),
    ("Chryselys Services Private Limited", "Chryselys Services"),
    ("Procter & Gamble", "procter and gamble"),
])
def test_company_normalisation_merges_spellings(a, b):
    assert normalize_company(a) == normalize_company(b)


def test_company_normalisation_keeps_a_lone_suffix_word():
    assert normalize_company("Limited") == "limited"


@pytest.mark.parametrize("a, b", [
    ("Senior  Data Scientist", "senior data scientist"),
    ("AI/ML Engineer", "AI ML engineer"),
    ("Data Scientist (Remote)", "Data Scientist"),
    ("Analyst – Business Analytics", "analyst business analytics"),
])
def test_title_normalisation(a, b):
    assert normalize_title(a) == normalize_title(b)


@pytest.mark.parametrize("location, is_remote, key", [
    ("Hyderābād, India", False, "hyderabad"),
    ("Hyderabad, Telangana, India", False, "hyderabad"),
    ("Bangalore, Karnataka", False, "bengaluru"),
    ("Bengaluru", False, "bengaluru"),
    ("Gurgaon, Haryana, India", False, "gurugram"),
    (None, False, ""),
    ("Europe, EMEA", True, "remote"),
    (None, True, "remote"),
])
def test_location_normalisation(location, is_remote, key):
    assert normalize_location(location, is_remote) == key


def test_job_id_is_sha1_of_normalised_company_title_location():
    expected = hashlib.sha1(b"amgen|senior associate data scientist|hyderabad").hexdigest()
    assert job_id("Amgen Inc.", "Senior Associate Data Scientist", "Hyderabad, Telangana, India", False) == expected
    assert job_id("AMGEN", "senior associate  data scientist", "Hyderābād, India", False) == expected
    assert job_id("Amgen", "Senior Associate Data Scientist", "Bengaluru", False) != expected


def raw(**kw) -> RawJob:
    fields = {"source": "test", "company": " Acme  Corp ", "title": "Data Scientist ", "url": "https://x/1",
              "description": "  Build models.  ", "location": "Hyderabad, India"}
    return RawJob(**{**fields, **kw})


def test_normalize_to_job_keeps_display_text_and_stamps_utc():
    job = normalize_to_job(raw(posted_at=datetime(2026, 11, 29, 10, 0)), NOW)
    assert job.id == job_id("Acme Corp", "Data Scientist", "Hyderabad, India", False)
    assert (job.company, job.title, job.description, job.status) == ("Acme Corp", "Data Scientist", "Build models.", "NEW")
    assert job.posted_at == datetime(2026, 11, 29, 10, 0, tzinfo=UTC)      # naive board timestamps are read as UTC
    assert job.scraped_at == NOW


@pytest.mark.parametrize("bad", [{"company": "  "}, {"title": ""}, {"url": " "}])
def test_normalize_to_job_rejects_blank_identity_fields(bad):
    with pytest.raises(ValueError):
        normalize_to_job(raw(**bad), NOW)


def test_html_to_text_and_query_matching():
    text = html_to_text("<p>Build <strong>models</strong>&nbsp;&amp; ship.</p><ul><li>PyTorch</li><li>AWS</li></ul>")
    assert text == "Build models & ship.\n- PyTorch\n- AWS"
    assert matches_query("machine learning engineer", "AI ML Engineer", "machine learning, deep learning")
    assert matches_query("data scientist", "Senior Data Scientists")          # plural still matches
    assert not matches_query("data scientist", "Data Engineer")


def test_throttle_waits_between_requests_with_jitter():
    sleeps = []
    t = Throttle(2.0, 1.0, sleeps.append, rand=lambda: 0.5)
    t.wait()
    t.wait()
    t.wait()
    assert sleeps == [2.5, 2.5]


# --- httpx board adapters -----------------------------------------------------------------------------

def deps(handler, sleeps=None) -> SourceDeps:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return SourceDeps(http=http, clock=Clock(), throttle=Throttle(0, 0, (sleeps if sleeps is not None else []).append))


def recorder(payload_for):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return payload_for(request)
    return handler, seen


REMOTIVE = {"0-legal-notice": "...", "job-count": 3, "jobs": [
    {"id": 1, "url": "https://remotive.com/remote-jobs/data/ml-1", "title": "Machine Learning Engineer",
     "company_name": "Acme ", "category": "Data", "tags": ["pytorch"], "publication_date": "2026-11-29T08:00:00",
     "candidate_required_location": "Worldwide", "salary": "", "description": "<p>Train <b>models</b></p>"},
    {"id": 2, "url": "https://remotive.com/remote-jobs/support/2", "title": "Support Agent", "company_name": "B",
     "category": "Customer Service", "tags": [], "publication_date": "2026-11-29T09:00:00",
     "candidate_required_location": "USA", "salary": "", "description": "<p>Help</p>"},
    {"id": 3, "url": "https://remotive.com/remote-jobs/data/3", "title": "Machine Learning Engineer", "company_name": "Old",
     "category": "Data", "tags": [], "publication_date": "2026-11-20T09:00:00",
     "candidate_required_location": "Worldwide", "salary": "", "description": "<p>Old</p>"},
]}


def test_remotive_fetches_the_feed_once_and_matches_each_query_locally():
    handler, seen = recorder(lambda r: httpx.Response(200, json=REMOTIVE))
    src = RemotiveSource(deps(handler))
    jobs = src.fetch("machine learning engineer", None, 48, 50)
    assert src.fetch("support agent", None, 48, 50)[0].company == "B"
    assert len(seen) == 1 and seen[0].url.host == "remotive.com" and seen[0].url.path == "/api/remote-jobs"
    [job] = jobs                                                     # the 10-day-old posting is outside hours_old
    assert (job.source, job.source_job_id, job.company, job.is_remote) == ("remotive", "1", "Acme", True)
    assert job.url == "https://remotive.com/remote-jobs/data/ml-1" and job.description == "Train models"
    assert job.location == "Worldwide" and job.posted_at == datetime(2026, 11, 29, 8, 0, tzinfo=UTC)


REMOTEOK = [
    {"last_updated": 1795981247, "legal": "API Terms of Service: Please link back ..."},
    {"id": "1137619", "date": "2026-11-29T10:43:35+00:00", "company": "Docusketch", "position": "AI ML Engineer",
     "tags": ["machine learning", "deep learning", "PyTorch"], "description": "<p>3D <br>vision</p>", "location": "",
     "salary_min": 10000, "salary_max": 120000, "url": "https://remoteOK.com/remote-jobs/remote-ai-ml-1137619"},
    {"id": "2", "date": "2026-11-29T10:00:00+00:00", "company": "X", "position": "Rails Developer", "tags": ["ruby"],
     "description": "", "location": "Europe", "salary_min": 0, "salary_max": 0, "url": "https://remoteOK.com/2"},
]


def test_remoteok_skips_the_legal_notice_and_matches_tags():
    handler, seen = recorder(lambda r: httpx.Response(200, json=REMOTEOK))
    src = RemoteOKSource(deps(handler))
    [job] = src.fetch("machine learning engineer", None, 48, 50)
    assert src.fetch("data scientist", None, 48, 50) == []
    assert len(seen) == 1 and str(seen[0].url) == "https://remoteok.com/api"
    assert (job.source, job.company, job.title, job.is_remote) == ("remoteok", "Docusketch", "AI ML Engineer", True)
    assert (job.salary_min, job.salary_max, job.salary_currency) == (10000, 120000, "USD")
    assert job.description == "3D\nvision" and job.location is None


def hima_job(i: int, pub: int) -> dict:
    return {"title": f"Data Scientist {i}", "companyName": f"Co{i}", "employmentType": "Full Time",
            "minSalary": None, "maxSalary": None, "currency": None, "locationRestrictions": ["India"],
            "description": "<p>Models</p>", "pubDate": pub,
            "applicationLink": f"https://himalayas.app/companies/co{i}/jobs/ds?utm_source=api",
            "guid": f"https://himalayas.app/companies/co{i}/jobs/ds"}


def test_himalayas_pages_search_for_india_and_stops_at_limit():
    fresh = int(datetime(2026, 11, 29, tzinfo=UTC).timestamp())

    def page(request):
        n = int(request.url.params["page"])
        return httpx.Response(200, json={"totalCount": 100, "jobs": [hima_job(n * 100 + i, fresh) for i in range(20)]})
    handler, seen = recorder(page)
    sleeps = []
    src = HimalayasSource(deps(handler, sleeps))
    jobs = src.fetch("data scientist", None, 48, 30)
    assert len(jobs) == 30 and len(seen) == 2
    assert dict(seen[0].url.params) == {"q": "data scientist", "country": "India", "sort": "recent", "page": "1"}
    assert seen[0].url.path == "/jobs/api/search"
    j = jobs[0]
    assert (j.source, j.is_remote, j.location) == ("himalayas", True, "India")
    assert j.url.startswith("https://himalayas.app/companies/co100/jobs/ds?utm_source=api")   # terms: apply via applicationLink
    assert j.posted_at == datetime(2026, 11, 29, tzinfo=UTC)


def test_himalayas_stops_paging_at_postings_older_than_hours_old():
    old = int(datetime(2026, 11, 1, tzinfo=UTC).timestamp())
    fresh = int(datetime(2026, 11, 29, tzinfo=UTC).timestamp())
    body = {"totalCount": 100, "jobs": [hima_job(1, fresh), hima_job(2, old)]}
    handler, seen = recorder(lambda r: httpx.Response(200, json=body))
    assert [j.title for j in HimalayasSource(deps(handler)).fetch("x", None, 48, 50)] == ["Data Scientist 1"]
    assert len(seen) == 1


def test_http_429_raises_rate_limited_with_retry_after():
    handler, _ = recorder(lambda r: httpx.Response(429, headers={"Retry-After": "7"}))
    with pytest.raises(RateLimited) as info:
        HimalayasSource(deps(handler)).fetch("x", None, 48, 50)
    assert info.value.retry_after == 7.0


def test_other_http_errors_raise():
    handler, _ = recorder(lambda r: httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        RemoteOKSource(deps(handler)).fetch("x", None, 48, 50)


# --- jobspy -------------------------------------------------------------------------------------------

def jobspy_frame(rows: list[dict], errors=None, warnings=None) -> pd.DataFrame:
    cols = ["id", "site", "job_url", "title", "company", "location", "date_posted", "min_amount", "max_amount",
            "currency", "is_remote", "description"]
    df = pd.DataFrame(rows, columns=cols)
    df.attrs = {"errors": errors or {}, "warnings": warnings or {}}
    return df


JOBSPY_ROWS = [
    {"id": "li-1", "site": "linkedin", "job_url": "https://www.linkedin.com/jobs/view/1", "title": "Data Scientist",
     "company": "Amgen", "location": "Hyderabad, Telangana, India", "date_posted": date(2026, 11, 29),
     "min_amount": float("nan"), "max_amount": float("nan"), "currency": float("nan"), "is_remote": False,
     "description": float("nan")},
    {"id": "in-2", "site": "indeed", "job_url": "https://in.indeed.com/viewjob?jk=2", "title": "ML Engineer",
     "company": "Genesys", "location": "TS, India", "date_posted": date(2026, 11, 28), "min_amount": 865000.0,
     "max_amount": 1200000.0, "currency": "INR", "is_remote": False, "description": "**Build** things"},
]


def test_jobspy_maps_rows_and_passes_india_settings():
    calls = []

    def scrape(**kw):
        calls.append(kw)
        return jobspy_frame(JOBSPY_ROWS, errors={"google": "no job data returned"},
                            warnings={"linkedin": ["job 4407866688: response status code 429 (blocked: use a proxy)"]})
    src = JobSpySource(deps(lambda r: httpx.Response(500)), scrape=scrape)
    li, ind = src.fetch("data scientist", "Hyderabad", 48, 50)
    [kw] = calls
    assert kw["site_name"] == ["linkedin", "indeed", "glassdoor", "google", "naukri"]
    assert (kw["search_term"], kw["location"], kw["hours_old"], kw["results_wanted"]) == ("data scientist", "Hyderabad", 48, 50)
    assert kw["country_indeed"] == "India" and kw["fetch_description"] is True
    assert (li.source, li.source_job_id, li.description, li.salary_min) == ("linkedin", "li-1", "", None)
    assert li.posted_at == datetime(2026, 11, 29, tzinfo=UTC)
    assert (ind.source, ind.salary_min, ind.salary_currency) == ("indeed", 865000.0, "INR")
    assert src.warnings == ["google: no job data returned", "linkedin: response status code 429 (blocked: use a proxy)"]


def test_jobspy_raises_rate_limited_when_every_board_is_blocked():
    errors = {s: "response status code 429 (blocked: use a proxy)" for s in JobSpySource.BOARDS}
    src = JobSpySource(deps(lambda r: httpx.Response(500)), scrape=lambda **kw: jobspy_frame([], errors=errors))
    with pytest.raises(RateLimited):
        src.fetch("x", "Hyderabad", 48, 5)


def test_jobspy_with_some_boards_empty_is_not_a_failure():
    src = JobSpySource(deps(lambda r: httpx.Response(500)),
                       scrape=lambda **kw: jobspy_frame([], errors={"google": "no job data returned"}))
    assert src.fetch("x", "Hyderabad", 48, 5) == []

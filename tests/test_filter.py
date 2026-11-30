"""Filter stage: every rule table-driven, the years-of-experience parser, and the stage (only NEW jobs are
judged, FILTERED_OUT + filter_reason + a StatusEvent, and a rerun changes nothing)."""
import pytest

from jobhunt.config import Filters
from jobhunt.core.stage import RunContext
from jobhunt.stages.filter import (
    RULES,
    FilterStage,
    below_pay_floor,
    excluded_company,
    excluded_description,
    excluded_title,
    filter_reason,
    required_years,
    too_many_years,
)
from jobhunt.storage.models import Job, JobStatus
from jobhunt.storage.repos import JobRepo

FILTERS = Filters(
    exclude_title_keywords=["intern", "principal", "director", "staff", "sales"],
    exclude_companies=["Evil Corp"],
    exclude_description_patterns=[r"\bUS[- ]only\b", "must be (legally )?authorized to work in the (US|United States)",
                                   "security clearance"],
    min_years_cap=6,
    pay_floor_inr_lpa=12,
)


def job(title="Data Scientist", company="Acme", description="Build ML models.", **kw) -> Job:
    return Job(id=kw.pop("id", f"{company}|{title}"), source="test", company=company, title=title,
               url="https://jobs.example/1", description=description, scraped_at=kw.pop("scraped_at", None), **kw)


@pytest.mark.parametrize("title, hit", [
    ("Data Science Intern", "intern"),
    ("Principal ML Engineer", "principal"),
    ("STAFF Data Scientist", "staff"),
    ("Director, Data Science", "director"),
    ("Pre-Sales Data Scientist", "sales"),
    ("Data Scientist", None),
    ("Internal Tools ML Engineer", None),             # whole words only: "internal" is not "intern"
    ("Salesforce Data Analyst", None),                # nor is "salesforce" "sales"
    ("International Analytics Lead", None),
])
def test_title_rule(title, hit):
    reason = excluded_title(job(title=title), FILTERS)
    assert (reason is None) if hit is None else (hit in reason)


@pytest.mark.parametrize("company, excluded", [
    ("Evil Corp", True), ("evil corp", True), ("Evil Corp Pvt Ltd", True),
    ("Evil Corporation", False), ("Acme", False),
])
def test_company_rule(company, excluded):
    assert (excluded_company(job(company=company), FILTERS) is not None) == excluded


@pytest.mark.parametrize("text, excluded", [
    ("This role is US-only.", True),
    ("Remote (US only)", True),
    ("Candidates must be legally authorized to work in the United States.", True),
    ("Requires an active Security Clearance.", True),
    ("Remote within India. We sponsor visas for the US office.", False),
    ("Business across the US and India.", False),
])
def test_description_rule(text, excluded):
    assert (excluded_description(job(description=text), FILTERS) is not None) == excluded


@pytest.mark.parametrize("text, years", [
    ("5+ years of experience in machine learning", 5),
    ("5 + yrs experience", 5),
    ("3-5 years of experience", 3),
    ("3 – 5 years' experience with Python", 3),
    ("3 to 5 years of relevant experience", 3),
    ("A minimum of 4 years in data science", 4),
    ("Minimum 4 years of hands-on work", 4),
    ("at least seven years of professional experience", 7),
    ("Experience: 2.5+ years", 2.5),
    ("8+ years overall experience, including 3+ years of experience with deep learning", 8),   # the binding one
    ("We have been around for 20 years and serve clients worldwide.", None),             # not an experience ask
    ("Our 10 years old platform. 3+ years experience required.", 3),
    # from the first real run: company boilerplate, and a "+" inside a range
    (("With 15+ years of experience in technology services and consulting, we work with global clients. "
      "4+ years of experience required."), 4),
    ("A business school with more than 30 years of academic and industry-oriented legacy.", None),
    ("4+ to 7 years of professional software engineering experience", 4),
    ("We are looking for a Data Scientist having 7+ years of experience.", 7),          # "we" before is fine
    ("No experience requirement mentioned.", None),
    ("", None),
])
def test_required_years(text, years):
    assert required_years(text) == years


@pytest.mark.parametrize("text, excluded", [
    ("7+ years of experience", True),
    ("6+ years of experience", False),                # cap is inclusive: drop only if > cap
    ("3-8 years of experience", False),               # a range's floor is what is required
    ("no years mentioned", False),
])
def test_years_rule(text, excluded):
    assert (too_many_years(job(description=text), FILTERS) is not None) == excluded


@pytest.mark.parametrize("salary, excluded", [
    ({"salary_min": 600_000, "salary_max": 900_000, "salary_currency": "INR"}, True),
    ({"salary_min": 1_000_000, "salary_max": 1_500_000, "salary_currency": "INR"}, False),   # the top reaches 12 LPA
    ({"salary_min": 900_000, "salary_max": None, "salary_currency": "INR"}, True),
    ({"salary_min": 50_000, "salary_max": 60_000, "salary_currency": "USD"}, False),         # no FX: other currencies pass
    ({}, False),                                                                              # no salary: never filtered
])
def test_pay_floor_rule(salary, excluded):
    assert (below_pay_floor(job(**salary), FILTERS) is not None) == excluded


def test_pay_floor_off_when_unset():
    cheap = job(salary_min=100_000, salary_max=200_000, salary_currency="INR")
    assert below_pay_floor(cheap, FILTERS.model_copy(update={"pay_floor_inr_lpa": None})) is None


def test_years_rule_off_when_cap_unset():
    assert too_many_years(job(description="15+ years of experience"),
                          FILTERS.model_copy(update={"min_years_cap": None})) is None


def test_first_matching_rule_names_the_reason_and_new_rules_are_one_function():
    both = job(title="Staff Data Scientist", description="10+ years of experience")
    assert "staff" in filter_reason(both, FILTERS)
    assert filter_reason(job(), FILTERS) is None

    def no_crypto(j, f):
        return "crypto company" if "crypto" in j.description.lower() else None
    assert filter_reason(job(description="A crypto exchange"), FILTERS, [*RULES, no_crypto]) == "crypto company"


# --- the stage ---------------------------------------------------------------------------------------

@pytest.fixture
def jobs(db, clock):
    with db.session() as s:
        yield JobRepo(s, clock)


def test_stage_filters_new_jobs_only_and_is_idempotent(base_cfg, db, clock, jobs):
    keep = job(id="keep", scraped_at=clock.now())
    drop = job(id="drop", title="Sales Engineer", scraped_at=clock.now())
    already = job(id="old", title="Data Science Intern", scraped_at=clock.now(), status=JobStatus.SCORED.value)
    for j in (keep, drop, already):
        jobs.add_if_new(j)
    ctx = RunContext(run_id="t", config=base_cfg, services={"db": db, "clock": clock})

    result = FilterStage().run(ctx)
    assert (result.processed, result.skipped, result.errors) == (1, 1, [])
    assert any("sales" in n for n in result.notes)

    with db.session() as s:
        repo = JobRepo(s, clock)
        got = {j.id: (j.status, j.filter_reason) for j in repo.search()}
        [event] = repo.history("drop")
    assert got["keep"] == ("NEW", None)
    assert got["drop"][0] == "FILTERED_OUT" and "sales" in got["drop"][1]
    assert got["old"] == ("SCORED", None)                         # not NEW: never re-judged
    assert (event.from_status, event.to_status) == ("NEW", "FILTERED_OUT") and "sales" in event.note

    again = FilterStage().run(ctx)
    assert (again.processed, again.skipped) == (0, 1)              # the kept job is judged again, unchanged


@pytest.fixture(scope="module")
def base_cfg(root):
    from jobhunt.config import load_all
    return load_all(root / "config")

"""Filter stage (SPEC §7, stage 1, free): judge every NEW job against the rules in profile.yaml `filters`.
The first rule that objects moves the job to FILTERED_OUT with its reason in `filter_reason` (and the
StatusEvent note); a job no rule objects to stays NEW for the rank stage.

A rule is a pure function `(job, filters) -> reason | None`. A new rule is one function plus one entry in
RULES; the stage never changes. Matching is case-insensitive and on whole words, so "intern" excludes
"Data Science Intern" but not "Internal Tools", and "sales" doesn't exclude "Salesforce".
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable

from jobhunt.config import Filters
from jobhunt.core.registry import register
from jobhunt.core.stage import RunContext, StageResult
from jobhunt.storage.models import Job, JobStatus
from jobhunt.storage.repos import JobRepo

Rule = Callable[[Job, Filters], str | None]


def _word(term: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.IGNORECASE)


def excluded_title(job: Job, f: Filters) -> str | None:
    hit = next((k for k in f.exclude_title_keywords if _word(k).search(job.title)), None)
    return f"title has {hit!r}" if hit else None


def excluded_company(job: Job, f: Filters) -> str | None:
    hit = next((c for c in f.exclude_companies if _word(c).search(job.company)), None)
    return f"company {hit!r} excluded" if hit else None


def excluded_description(job: Job, f: Filters) -> str | None:
    hit = next((p for p in f.exclude_description_patterns if re.search(p, job.description or "", re.IGNORECASE)),
               None)
    return f"description matches {hit!r}" if hit else None


# --- years of experience -------------------------------------------------------------------------------

_WORDS = {w: i for i, w in enumerate(["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
                                      "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen"])}
_NUM = r"\d{1,2}(?:\.\d+)?|" + "|".join(_WORDS)
_YEARS = re.compile(rf"(?<![\w.])(?P<lo>{_NUM})(?:\s*\+?\s*(?:-|–|—|to)\s*(?P<hi>{_NUM}))?\s*\+?\s*(?:years?|yrs?)\b",
                    re.IGNORECASE)
# A number of years only counts when the words around it, within the same sentence, ask for experience:
# "5+ years of experience", "minimum of 4 years", "Experience: 3-5 years". Not "founded 20 years ago", and
# not the company describing itself: "With 15+ years of experience in consulting, we ..." (_COMPANY).
_BEFORE = re.compile(r"\b(experience|exp|minimum|min|at least|requires?|required)\b(\s+of)?\W*$", re.IGNORECASE)
_AFTER = re.compile(r"^\W*(\w+\W+){0,3}?(experience|exp|working|work|hands-on|industry|professional|relevant)\b",
                    re.IGNORECASE)
_COMPANY = re.compile(r"\b(we|our|legacy|history|heritage)\b", re.IGNORECASE)
_CONTEXT_CHARS = 40
_SENTENCE_CHARS = 200


def _number(text: str) -> float:
    return float(_WORDS.get(text.lower(), text))


def _sentence_tail(text: str) -> str:
    return re.split(r"[.;\n](?=\s|$)", text)[-1] if text else text


def required_years(text: str) -> float | None:
    """The years of experience a posting requires: the largest floor among its experience asks
    ("3-5 years" asks for 3; "8+ years overall, 3+ with PyTorch" asks for 8). None if it states none."""
    found = []
    for m in _YEARS.finditer(text or ""):
        before = _sentence_tail(text[max(0, m.start() - _CONTEXT_CHARS):m.start()])
        after = re.split(r"[.;\n]", text[m.end():m.end() + _CONTEXT_CHARS])[0]
        rest_of_sentence = re.split(r"[.;\n]", text[m.end():m.end() + _SENTENCE_CHARS])[0]
        if _COMPANY.search(rest_of_sentence):
            continue
        if _BEFORE.search(before) or _AFTER.search(after):
            years = _number(m["lo"])
            if 0 < years <= 30:
                found.append(years)
    if not found:
        return None
    top = max(found)
    return int(top) if top.is_integer() else top


def too_many_years(job: Job, f: Filters) -> str | None:
    if f.min_years_cap is None:
        return None
    years = required_years(job.description)
    return f"requires {years:g}+ years (cap {f.min_years_cap})" if years is not None and years > f.min_years_cap else None


# --- pay -----------------------------------------------------------------------------------------------

LAKH = 100_000


def below_pay_floor(job: Job, f: Filters) -> str | None:
    """Only INR salaries are checked (sources store annual amounts; there is no FX conversion), and only
    when even the top of the band is under the floor."""
    if f.pay_floor_inr_lpa is None or (job.salary_currency or "").upper() != "INR":
        return None
    top = job.salary_max or job.salary_min
    if not top or top >= f.pay_floor_inr_lpa * LAKH:
        return None
    return f"pays at most {top / LAKH:g} LPA (floor {f.pay_floor_inr_lpa:g})"


RULES: list[Rule] = [excluded_title, excluded_company, excluded_description, too_many_years, below_pay_floor]


def filter_reason(job: Job, f: Filters, rules: list[Rule] = RULES) -> str | None:
    """The first rule's objection, or None if the job passes every rule."""
    return next((reason for rule in rules if (reason := rule(job, f))), None)


@register("stage", "filter")
class FilterStage:
    name = "filter"

    def run(self, ctx: RunContext) -> StageResult:
        result = StageResult(stage=self.name)
        filters = ctx.config.profile.filters
        reasons: Counter[str] = Counter()
        with ctx.services["db"].session() as session:
            jobs = JobRepo(session, ctx.services["clock"])
            for job in jobs.by_status(JobStatus.NEW):
                reason = filter_reason(job, filters)
                if reason is None:
                    result.skipped += 1
                    continue
                job.filter_reason = reason
                jobs.set_status(job, JobStatus.FILTERED_OUT, note=reason)
                reasons[reason] += 1
                result.processed += 1
        result.notes.append(f"filtered out {result.processed}, kept {result.skipped}")
        result.notes += [f"{n} x {reason}" for reason, n in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))]
        return result

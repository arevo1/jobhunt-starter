"""Digest stage (SPEC §7 "Digest"): today's results as one HTML message (stages/templates/digest.html.j2), sent
through every notifier in services["notifier"] (profile.yaml `digest.notifiers`; only the file notifier in a dry run).

- "Today" is the clock's local day, so a second run on the same day sends an up-to-date digest of the whole day.
- Summary: postings scraped, filtered out, ranked, scored, shortlisted and drafted today (Job.scraped_at, Score
  rows, StatusEvents); LLM spend today per purpose against the daily cap; every call the budget refused in this run;
  work still waiting.
- Cards: jobs drafted today first, then the other jobs scored today, best LLM score first; `digest.top_n` cards, but
  a drafted job is never cut. Each card: score, decision, archetype mix, must-have coverage (the tailor report's
  ratio, else the bank coverage), missing must-haves, the gap list, reasons, link, cover note + referral DM.
- The tailored PDF of every card with a cover note is attached; one missing on disk is a note.
- A notifier that fails is a StageResult error; the others still send. `processed` = cards in the digest.
"""
from __future__ import annotations

import functools
import logging
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from sqlmodel import Session

from jobhunt.config import AppConfig
from jobhunt.core.registry import register
from jobhunt.core.stage import RunContext, StageResult
from jobhunt.llm.budget import DayTotal, daily_totals
from jobhunt.notify.base import Attachment
from jobhunt.storage.models import Draft, Job, JobStatus, Score
from jobhunt.storage.repos import DraftRepo, JobRepo, LedgerRepo, ScoreRepo, local_day_start

log = logging.getLogger(__name__)

TEMPLATES = Path(__file__).parent / "templates"


@dataclass(frozen=True)
class Summary:
    day: date
    scraped: int
    filtered_out: int
    ranked: int
    scored: int
    shortlisted: int
    drafted: int
    spend: list[DayTotal]                    # today's ledger, per purpose
    spent_usd: float
    cap_usd: float
    budget_stops: list[str]                  # calls the budget refused in this run
    waiting: list[str]


@dataclass(frozen=True)
class Card:
    rank: int
    job: Job
    score: Score
    draft: Draft | None
    url: str | None                          # only http(s) links are rendered
    mix: list[tuple[str, float]]             # archetype → weight, largest first
    musts: list[str]
    coverage: str                            # "4/5 in experience bullets" (tailored) or "4/5 in the bank"
    missing: list[str]                       # must-haves the scorer found no evidence for
    gaps: list[str] | None                   # the tailor report's honest gap list (None before tailoring)
    attachment: Attachment | None


@dataclass(frozen=True)
class DigestData:
    summary: Summary
    cards: list[Card]
    notes: list[str]

    @property
    def attachments(self) -> list[Attachment]:
        return [c.attachment for c in self.cards if c.attachment is not None]

    @property
    def subject(self) -> str:
        s = self.summary
        return (f"Job digest {s.day.isoformat()}: {s.drafted} drafted, {s.shortlisted} shortlisted, "
                f"${s.spent_usd:.2f} spent")


def slug(text: str, limit: int = 40) -> str:
    ascii_text = unicodedata.normalize("NFKD", text.replace("&", " and ")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:limit].rstrip("-") or "job"


def collect(session: Session, cfg: AppConfig, clock, budget_stops: list[str]) -> DigestData:
    """Everything the digest shows, from the DB and the ledger. Pure reads."""
    jobs, scores, drafts = JobRepo(session, clock), ScoreRepo(session, clock), DraftRepo(session, clock)
    now = clock.now()
    since = local_day_start(now)
    reached: dict[str, set[str]] = defaultdict(set)
    for event in jobs.events_since(since):
        reached[event.to_status].add(event.job_id)
    spend = daily_totals(LedgerRepo(session, clock).calls_since(since), now.tzinfo)
    summary = Summary(
        day=now.date(), scraped=jobs.count_scraped_since(since), filtered_out=len(reached[JobStatus.FILTERED_OUT]),
        ranked=scores.ranked_since(since), scored=len(reached[JobStatus.SCORED] | reached[JobStatus.SHORTLISTED]),
        shortlisted=len(reached[JobStatus.SHORTLISTED]), drafted=len(reached[JobStatus.DRAFTED]),
        spend=spend, spent_usd=sum(t.cost_usd for t in spend), cap_usd=cfg.profile.budget.daily_usd_cap,
        budget_stops=list(budget_stops), waiting=_waiting(jobs, scores, drafts))

    drafted = reached[JobStatus.DRAFTED]
    pool = {j.id: (j, s) for j, s in scores.scored(since=since) if j.status != JobStatus.SKIPPED}
    for job_id in sorted(drafted - pool.keys()):
        rows = [s for s in scores.for_job(job_id) if s.llm_score is not None]
        if rows:
            pool[job_id] = (jobs.get(job_id), rows[-1])
    ordered = sorted(pool.values(), key=lambda js: (js[0].id not in drafted, -js[1].llm_score, js[0].id))
    keep = max(cfg.profile.digest.top_n, sum(j.id in drafted for j, _ in ordered))
    cards, notes = [], []
    for rank, (job, score) in enumerate(ordered[:keep], start=1):
        cards.append(_card(rank, job, score, drafts.for_job(job.id), notes))
    return DigestData(summary, cards, notes)


def _waiting(jobs: JobRepo, scores: ScoreRepo, drafts: DraftRepo) -> list[str]:
    unscored = 0
    for job in jobs.by_status(JobStatus.NEW):
        latest = scores.latest(job.id)
        unscored += latest is not None and latest.embed_sim is not None and latest.llm_score is None
    untailored = undrafted = 0
    for job in jobs.by_status(JobStatus.SHORTLISTED):
        d = drafts.for_job(job.id)
        untailored += d is None or not d.report_path
        undrafted += d is not None and bool(d.report_path) and not d.cover_note
    lines = [(unscored, "ranked, not scored yet"), (untailored, "shortlisted, not tailored yet"),
             (undrafted, "tailored, waiting for a cover note")]
    return [f"{n} {what}" for n, what in lines if n]


def _card(rank: int, job: Job, score: Score, draft: Draft | None, notes: list[str]) -> Card:
    musts = [k["term"] for k in score.jd_keywords if k["importance"] == "must"]
    if draft is not None and draft.must_coverage_ratio:
        coverage = draft.must_coverage_ratio
    elif musts:
        coverage = f"{round((score.bank_coverage or 0) * len(musts))}/{len(musts)} in the bank"
    else:
        coverage = "no must-haves stated"
    attachment = None
    if draft is not None and draft.cover_note and draft.resume_pdf_path:
        pdf = Path(draft.resume_pdf_path)
        if pdf.is_file():
            attachment = Attachment(f"{rank:02d}_{slug(job.company)}_{slug(job.title)}.pdf", pdf)
        else:
            notes.append(f"{job.id[:10]}: resume PDF missing at {pdf}; not attached")
    url = job.url if job.url.lower().startswith(("https://", "http://")) else None
    mix = sorted(score.archetype_mix.items(), key=lambda kv: (-kv[1], kv[0]))
    return Card(rank=rank, job=job, score=score, draft=draft, url=url, mix=mix, musts=musts, coverage=coverage,
                missing=list(score.missing_must_haves), gaps=draft.gaps if draft is not None else None,
                attachment=attachment)


@functools.cache
def _environment() -> Environment:
    return Environment(loader=FileSystemLoader(TEMPLATES), undefined=StrictUndefined, autoescape=True,
                       trim_blocks=True, lstrip_blocks=True)


def render(data: DigestData, run_id: str) -> str:
    return _environment().get_template("digest.html.j2").render(
        subject=data.subject, s=data.summary, cards=data.cards, attachments=data.attachments, run_id=run_id)


@register("stage", "digest")
class DigestStage:
    name = "digest"

    def run(self, ctx: RunContext) -> StageResult:
        result = StageResult(stage=self.name)
        budget_stops = ctx.services["llm"].budget.refusals
        with ctx.services["db"].session() as session:
            data = collect(session, ctx.config, ctx.services["clock"], budget_stops)
        html = render(data, ctx.run_id)
        result.processed = len(data.cards)
        result.notes += data.notes
        notifiers = ctx.services["notifier"]
        if not notifiers:
            result.notes.append("no notifiers configured (profile.yaml digest.notifiers); digest not sent")
        for notifier in notifiers:
            try:
                where = notifier.send(data.subject, html, data.attachments)
            except Exception as exc:
                log.exception("notifier %s failed", notifier.name)
                result.errors.append(f"{notifier.name}: {type(exc).__name__}: {exc}")
                continue
            result.notes.append(f"{notifier.name}: {where or 'sent'}")
        result.notes.append(f"{len(data.cards)} card(s), {len(data.attachments)} PDF(s) attached")
        return result

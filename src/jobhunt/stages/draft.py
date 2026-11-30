"""Draft stage (SPEC §7 "Draft"): one drafting-model call per tailored job → a cover note and a referral DM.

- Queue: SHORTLISTED jobs whose draft has a tailored resume (report.json) and no cover note, highest LLM score
  first, capped at `scoring.max_drafts_per_day` minus the jobs already DRAFTED today (the clock's local day).
  Jobs over the cap are `skipped` and wait for the next day.
- The prompt (llm/prompts/draft.j2) gets ONLY the bullets the tailor selected, each in the framing it chose
  (report.json `selected` + `variant_map`, text from the bank), and the posting. It tells the model never to add facts.
- The reply must validate as DraftNotes (cover_note ≤ 150 words, referral_dm ≤ 80) and pass the number check:
  every number in either text appears in the selected bullets. Either failure gets one retry with the reason
  appended; a second failure rejects the draft (logged, a StageResult error) and the job stays SHORTLISTED.
- Accepted: the notes go on the job's draft and the job becomes DRAFTED.
- The LLM client runs the budget guard before every uncached call. When it refuses, the stage stops cleanly with
  a note; whatever was drafted is kept.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from jobhunt.config import AppConfig
from jobhunt.core.registry import register
from jobhunt.core.stage import RunContext, StageResult
from jobhunt.llm.client import BudgetExceeded, LLMClient, Prompt, StructuredOutputError
from jobhunt.llm.templates import template
from jobhunt.resume.bank import Bank
from jobhunt.storage.models import Job, JobStatus
from jobhunt.storage.repos import DraftRepo, JobRepo, ScoreRepo, local_day_start

log = logging.getLogger(__name__)

COVER_NOTE_MAX_WORDS = 150
REFERRAL_DM_MAX_WORDS = 80
MAX_JD_CHARS = 10_000          # ~2,500 tokens of Sonnet input; the requirements are rarely further down
MAX_RETRY_CHARS = 600         # the rejection reason appended to the retry prompt
MAX_ERROR_CHARS = 300         # StageResult lines land in the manifest; the full error is in the log
MAX_CONSECUTIVE_FAILURES = 3   # provider errors in a row: stop instead of failing every job
NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")     # the same pattern as the resume's numbers_subset validator
SYSTEM = ("You write concise, specific job-application messages. You never state a fact, skill or number "
          "that the candidate's resume bullets don't contain.")


def _words(limit: int):
    def check(text: str) -> str:
        n = len(text.split())
        if n > limit:
            raise ValueError(f"{n} words; at most {limit} allowed")
        return text
    return check


class DraftNotes(BaseModel):
    """A cover note and a referral DM for one job application, using only the given resume bullets."""
    cover_note: str = Field(min_length=1, description=f"At most {COVER_NOTE_MAX_WORDS} words, plain text.")
    referral_dm: str = Field(min_length=1, description=f"At most {REFERRAL_DM_MAX_WORDS} words, plain text.")

    _cover_words = field_validator("cover_note")(_words(COVER_NOTE_MAX_WORDS))
    _dm_words = field_validator("referral_dm")(_words(REFERRAL_DM_MAX_WORDS))


class StaleReport(ValueError):
    """report.json names a bullet the bank no longer has: re-tailor the job."""


class DraftRejected(ValueError):
    """The drafting model's answer failed validation or the number check twice."""


def selected_bullets(report: dict, bank: Bank) -> list[str]:
    """The tailored resume's bullets in resume order, each in the framing the tailor chose for it."""
    bullets, out = bank.bullets(), []
    for projects in report["selected"].values():
        for ids in projects.values():
            for bullet_id in ids:
                if bullet_id not in bullets:
                    raise StaleReport(f"report.json names bullet {bullet_id!r}, which the bank no longer has; "
                                      f"re-tailor the job")
                bullet, variant = bullets[bullet_id], report["variant_map"].get(bullet_id, "default")
                out.append(bullet.text if variant == "default" else bullet.variants[variant])
    return out


def unsupported_numbers(notes: DraftNotes, bullets: list[str]) -> list[str]:
    allowed = {n for text in bullets for n in NUMBER.findall(text)}
    used = NUMBER.findall(notes.cover_note) + NUMBER.findall(notes.referral_dm)
    return sorted(set(used) - allowed)


def draft_prompt(job: Job, bullets: list[str], retry_error: str | None = None) -> Prompt:
    description = (job.description or "").strip()
    if retry_error and len(retry_error) > MAX_RETRY_CHARS:
        retry_error = retry_error[:MAX_RETRY_CHARS - 1] + "…"
    text = str(template("draft.j2").request(
        job=job, bullets=bullets, description=description[:MAX_JD_CHARS], truncated=len(description) > MAX_JD_CHARS,
        cover_words=COVER_NOTE_MAX_WORDS, dm_words=REFERRAL_DM_MAX_WORDS, retry_error=retry_error)).strip()
    return Prompt(text=text, system=SYSTEM)


def _short(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text if len(text) <= MAX_ERROR_CHARS else text[:MAX_ERROR_CHARS - 1] + "…"


@register("stage", "draft")
class DraftStage:
    name = "draft"

    def run(self, ctx: RunContext) -> StageResult:
        result = StageResult(stage=self.name)
        cfg: AppConfig = ctx.config
        llm: LLMClient = ctx.services["llm"]
        clock = ctx.services["clock"]
        with ctx.services["db"].session() as session:
            jobs, scores, drafts = JobRepo(session, clock), ScoreRepo(session, clock), DraftRepo(session, clock)
            ready = [job for job, _ in scores.scored(status=JobStatus.SHORTLISTED)
                     if (d := drafts.for_job(job.id)) is not None and d.report_path and not d.cover_note]
            cap = cfg.profile.scoring.max_drafts_per_day
            done_today = len({e.job_id for e in jobs.events_since(local_day_start(clock.now()))
                              if e.to_status == JobStatus.DRAFTED})
            queue = ready[:max(0, cap - done_today)]
            result.skipped = len(ready) - len(queue)
            if not ready:
                result.notes.append("no tailored jobs waiting for a draft")
                return result
            if result.skipped:
                result.notes.append(f"{result.skipped} tailored job(s) wait for the next day: max_drafts_per_day={cap}, "
                                    f"{done_today} drafted earlier today" + (" (daily draft cap reached)"
                                                                             if not queue else ""))
            failures = 0
            for job in queue:
                try:
                    report = json.loads(Path(drafts.for_job(job.id).report_path).read_text(encoding="utf-8"))
                    bullets = selected_bullets(report, cfg.bank)
                    notes = self._draft(llm, job, bullets)
                except BudgetExceeded as exc:
                    result.notes.append(f"budget: stopped after drafting {result.processed} of {len(queue)} jobs; "
                                        f"the rest stay SHORTLISTED for the next run ({exc})")
                    break
                except (DraftRejected, StaleReport, OSError, KeyError, ValueError) as exc:
                    log.warning("draft %s rejected: %s", job.id, exc)
                    result.errors.append(f"{job.id[:10]} {job.title[:40]!r}: {_short(exc)} (left SHORTLISTED)")
                    continue
                except Exception as exc:
                    log.exception("draft %s failed", job.id)
                    result.errors.append(f"{job.id[:10]} {job.title[:40]!r}: {_short(exc)}")
                    failures += 1
                    if failures >= MAX_CONSECUTIVE_FAILURES:
                        result.notes.append(f"stopped after {failures} failed calls in a row")
                        break
                    continue
                failures = 0
                drafts.save_notes(job.id, cover_note=notes.cover_note, referral_dm=notes.referral_dm)
                jobs.set_status(job, JobStatus.DRAFTED, note=f"cover note {len(notes.cover_note.split())} words, "
                                                             f"referral DM {len(notes.referral_dm.split())} words")
                result.processed += 1
        result.notes.append(f"drafted {result.processed} of {len(queue)}, rejected={len(result.errors)}")
        return result

    @staticmethod
    def _draft(llm: LLMClient, job: Job, bullets: list[str]) -> DraftNotes:
        error: str | None = None
        for attempt in (1, 2):
            try:
                notes = llm.structured("drafting", draft_prompt(job, bullets, retry_error=error), DraftNotes)
            except StructuredOutputError as exc:
                error = str(exc)
            else:
                extra = unsupported_numbers(notes, bullets)
                if not extra:
                    return notes
                error = f"it uses numbers that are not in the resume bullets: {', '.join(extra)}"
            log.info("draft %s: attempt %d rejected: %s", job.id, attempt, error)
        raise DraftRejected(f"rejected twice; last reason: {error}")

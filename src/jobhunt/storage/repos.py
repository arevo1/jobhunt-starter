"""Repositories: the only code that issues queries. Each takes a Session and the injected clock
(anything with `now() -> aware datetime`); writes commit immediately so a failed stage never loses
what it already recorded (stages are idempotent and resume from DB state)."""
from __future__ import annotations

from datetime import UTC, datetime, time
from typing import Protocol

from sqlalchemy import func
from sqlmodel import Session, select

from .models import Draft, Job, JobStatus, LLMCall, PromptCache, Score, StatusEvent


class Clock(Protocol):
    def now(self) -> datetime: ...


def to_utc(dt: datetime) -> datetime:
    """Every stored or compared timestamp is aware UTC. A naive one is ambiguous, so it is refused."""
    if dt.utcoffset() is None:
        raise ValueError(f"naive datetime {dt.isoformat()}: pass a timezone-aware value")
    return dt.astimezone(UTC)


def local_day_start(now: datetime) -> datetime:
    """Midnight at the start of `now`'s local day. "Today" (draft cap, digest) is the injected clock's local day."""
    return datetime.combine(now.date(), time(), tzinfo=now.tzinfo)


def _empty(value) -> bool:
    return value is None or value == ""


class _Repo:
    def __init__(self, session: Session, clock: Clock):
        self.session = session
        self.clock = clock

    def _now(self) -> datetime:
        return to_utc(self.clock.now())

    def _save(self, *rows):
        self.session.add_all(rows)
        self.session.commit()
        return rows[0]


class JobRepo(_Repo):
    def get(self, job_id: str) -> Job | None:
        return self.session.get(Job, job_id)

    def add_if_new(self, job: Job) -> bool:
        """Insert unless a job with this id exists. A seen job is never overwritten (its status is kept)."""
        if self.get(job.id) is not None:
            return False
        self._save(job)
        return True

    # Field groups a later sighting may fill when the stored job has none of them (e.g. a board whose
    # detail page was rate-limited stored no description). Salary moves as one unit so amounts never
    # pair with another board's currency.
    ENRICHABLE: tuple[tuple[str, ...], ...] = (("description",), ("posted_at",),
                                               ("salary_min", "salary_max", "salary_currency"))

    def upsert(self, job: Job) -> str:
        """Insert a new job ("new"), or fill the stored job's empty field groups from this sighting
        ("enriched"), else "duplicate". Identity, source, status and filter_reason are never changed."""
        existing = self.get(job.id)
        if existing is None:
            self._save(job)
            return "new"
        filled = False
        for group in self.ENRICHABLE:
            if all(_empty(getattr(existing, f)) for f in group) and not all(_empty(getattr(job, f)) for f in group):
                for f in group:
                    setattr(existing, f, getattr(job, f))
                filled = True
        if not filled:
            return "duplicate"
        self._save(existing)
        return "enriched"

    def search(self, *, status: str | None = None, id_prefix: str | None = None,
               limit: int | None = None) -> list[Job]:
        """Jobs newest-scraped first, optionally by status and/or id prefix."""
        q = select(Job)
        if status is not None:
            q = q.where(Job.status == JobStatus(status).value)
        if id_prefix:
            q = q.where(Job.id.startswith(id_prefix.lower()))
        q = q.order_by(Job.scraped_at.desc(), Job.id).limit(limit)
        return list(self.session.exec(q))

    def by_status(self, *statuses: str) -> list[Job]:
        q = select(Job).where(Job.status.in_([JobStatus(s).value for s in statuses])).order_by(Job.id)
        return list(self.session.exec(q))

    def count_by_status(self) -> dict[str, int]:
        q = select(Job.status, func.count()).group_by(Job.status).order_by(Job.status)
        return dict(self.session.exec(q).all())

    def set_status(self, job: Job, new: str, note: str | None = None) -> StatusEvent | None:
        """Move a job to `new` and append a StatusEvent. Unknown statuses raise; a no-op writes nothing."""
        try:
            new = JobStatus(new).value
        except ValueError:
            raise ValueError(f"unknown job status {new!r}; expected one of {[s.value for s in JobStatus]}") from None
        if job.status == new:
            return None
        event = StatusEvent(job_id=job.id, from_status=job.status, to_status=new, ts=self._now(), note=note)
        job.status = new
        return self._save(event, job)

    def events_since(self, since: datetime) -> list[StatusEvent]:
        q = select(StatusEvent).where(StatusEvent.ts >= to_utc(since)).order_by(StatusEvent.ts, StatusEvent.id)
        return list(self.session.exec(q))

    def count_scraped_since(self, since: datetime) -> int:
        return self.session.exec(select(func.count()).select_from(Job).where(Job.scraped_at >= to_utc(since))).one()

    def history(self, job_id: str) -> list[StatusEvent]:
        q = select(StatusEvent).where(StatusEvent.job_id == job_id).order_by(StatusEvent.ts, StatusEvent.id)
        return list(self.session.exec(q))


class ScoreRepo(_Repo):
    def add(self, score: Score) -> Score:
        score.created_at = score.created_at or self._now()
        return self._save(score)

    def latest(self, job_id: str) -> Score | None:
        q = select(Score).where(Score.job_id == job_id).order_by(Score.created_at.desc(), Score.id.desc())
        return self.session.exec(q).first()

    def for_job(self, job_id: str) -> list[Score]:
        q = select(Score).where(Score.job_id == job_id).order_by(Score.created_at, Score.id)
        return list(self.session.exec(q))

    def ranked_since(self, since: datetime) -> int:
        """Jobs the rank stage embedded since `since`, kept or ranked out (a row with embed_sim and no LLM fields)."""
        q = (select(func.count(func.distinct(Score.job_id)))
             .where(Score.created_at >= to_utc(since), Score.embed_sim.is_not(None), Score.llm_score.is_(None)))
        return self.session.exec(q).one()

    def scored(self, *, min_score: int = 0, status: str | None = None, limit: int | None = None,
               since: datetime | None = None) -> list[tuple[Job, Score]]:
        """(job, its newest LLM score) with llm_score >= min_score, best first; with `since`, only jobs whose
        newest LLM score is that recent."""
        newest = (select(func.max(Score.id)).where(Score.llm_score.is_not(None)).group_by(Score.job_id)).scalar_subquery()
        q = (select(Job, Score).join(Score, Score.job_id == Job.id)
             .where(Score.id.in_(newest), Score.llm_score >= min_score))
        if status is not None:
            q = q.where(Job.status == JobStatus(status).value)
        if since is not None:
            q = q.where(Score.created_at >= to_utc(since))
        q = q.order_by(Score.llm_score.desc(), Job.id).limit(limit)
        return list(self.session.exec(q).all())


class DraftRepo(_Repo):
    def add(self, draft: Draft) -> Draft:
        draft.created_at = draft.created_at or self._now()
        return self._save(draft)

    def for_job(self, job_id: str) -> Draft | None:
        q = select(Draft).where(Draft.job_id == job_id).order_by(Draft.created_at.desc(), Draft.id.desc())
        return self.session.exec(q).first()

    RESUME_FIELDS = ("resume_pdf_path", "resume_typ_path", "resume_md_path", "report_path", "variant_map",
                     "must_coverage_ratio", "gaps")

    def save_resume(self, job_id: str, **fields) -> Draft:
        """Set the tailored-resume fields on the job's newest draft, or start one. Re-tailoring updates in
        place, so the cover note and approval already on that draft are kept."""
        unknown = set(fields) - set(self.RESUME_FIELDS)
        if unknown:
            raise ValueError(f"not resume fields: {sorted(unknown)}")
        draft = self.for_job(job_id)
        if draft is None:
            return self.add(Draft(job_id=job_id, **fields))
        for name, value in fields.items():
            setattr(draft, name, value)
        return self._save(draft)

    def save_notes(self, job_id: str, *, cover_note: str, referral_dm: str) -> Draft:
        """Put the drafting model's notes on the job's newest draft (the one the tailor stage started)."""
        draft = self.for_job(job_id)
        if draft is None:
            raise ValueError(f"job {job_id} has no draft to add notes to (run tailor first)")
        draft.cover_note, draft.referral_dm = cover_note, referral_dm
        return self._save(draft)


class LedgerRepo(_Repo):
    """LLM call ledger and the prompt-hash response cache."""

    def record(self, *, purpose: str, model: str, prompt_hash: str, input_tokens: int = 0,
               output_tokens: int = 0, cache_read_tokens: int = 0, cache_write_tokens: int = 0,
               cost_usd: float = 0.0, cached: bool = False) -> LLMCall:
        return self._save(LLMCall(ts=self._now(), purpose=purpose, model=model, input_tokens=input_tokens,
                                  output_tokens=output_tokens, cache_read_tokens=cache_read_tokens,
                                  cache_write_tokens=cache_write_tokens, cost_usd=cost_usd,
                                  prompt_hash=prompt_hash, cached=cached))

    def spend_since(self, since: datetime) -> float:
        q = select(func.coalesce(func.sum(LLMCall.cost_usd), 0.0)).where(LLMCall.ts >= to_utc(since))
        return float(self.session.exec(q).one())

    def calls_since(self, since: datetime) -> list[LLMCall]:
        q = select(LLMCall).where(LLMCall.ts >= to_utc(since)).order_by(LLMCall.ts, LLMCall.id)
        return list(self.session.exec(q))

    def cached_response(self, prompt_hash: str) -> str | None:
        row = self.session.get(PromptCache, prompt_hash)
        return row.response_json if row else None

    def store_response(self, prompt_hash: str, model: str, response_json: str) -> None:
        row = self.session.get(PromptCache, prompt_hash) or PromptCache(prompt_hash=prompt_hash, model=model,
                                                                        response_json=response_json,
                                                                        created_at=self._now())
        row.response_json = response_json
        self._save(row)

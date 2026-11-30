"""SQLModel tables from SPEC §5. Timestamps are timezone-aware and stored as UTC (repos stamp them
from the injected clock).
Status and enum-like fields are stored as plain strings so adding a value never needs a migration;
the repos validate them."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel


class JobStatus(StrEnum):
    NEW = "NEW"
    FILTERED_OUT = "FILTERED_OUT"
    RANKED_OUT = "RANKED_OUT"
    SCORED = "SCORED"
    SHORTLISTED = "SHORTLISTED"
    DRAFTED = "DRAFTED"
    APPLIED = "APPLIED"
    INTERVIEW = "INTERVIEW"
    REJECTED = "REJECTED"
    OFFER = "OFFER"
    SKIPPED = "SKIPPED"


def _json(default=dict):
    return Field(default_factory=default, sa_column=Column(JSON, nullable=False))


class Job(SQLModel, table=True):
    id: str = Field(primary_key=True)      # sha1(normalized company|title|location)
    source: str
    source_job_id: str | None = None
    company: str
    title: str
    location: str | None = None
    is_remote: bool = False
    url: str
    description: str
    posted_at: datetime | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    scraped_at: datetime
    status: str = Field(default=JobStatus.NEW.value, index=True)
    filter_reason: str | None = None


class Score(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(foreign_key="job.id", index=True)
    embed_sim: float | None = None
    llm_score: int | None = None            # 0–100
    decision: str | None = None             # APPLY | WATCH | SKIP
    archetype_mix: dict[str, float] = _json()
    bank_coverage: float | None = None      # computed in code, not by the LLM
    jd_keywords: list[dict] = _json(list)   # [{term, importance}]
    missing_must_haves: list[str] = _json(list)
    remote_eligible_from_india: str | None = None   # yes | no | unclear
    reasons: list[str] = _json(list)
    model: str | None = None
    created_at: datetime | None = Field(default=None, nullable=False)   # set by ScoreRepo.add


class Draft(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(foreign_key="job.id", index=True)
    resume_pdf_path: str | None = None
    resume_typ_path: str | None = None
    resume_md_path: str | None = None
    report_path: str | None = None
    variant_map: dict[str, str] = _json()   # bullet_id → variant_key
    must_coverage_ratio: str | None = None  # e.g. "5/5 in experience bullets" (report.json)
    gaps: list[str] | None = Field(default=None, sa_column=Column(JSON))   # JD terms the bank can't evidence
    cover_note: str | None = None
    referral_dm: str | None = None
    approved: bool = False
    created_at: datetime | None = Field(default=None, nullable=False)   # set by DraftRepo.add


class LLMCall(SQLModel, table=True):
    """Ledger: one row per LLM request, including cache hits (cost 0) and calls whose output failed validation."""
    id: int | None = Field(default=None, primary_key=True)
    ts: datetime = Field(index=True)
    purpose: str                            # score | draft | embed
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    prompt_hash: str = Field(index=True)
    cached: bool = False


class PromptCache(SQLModel, table=True):
    prompt_hash: str = Field(primary_key=True)
    model: str
    response_json: str
    created_at: datetime


class StatusEvent(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str = Field(foreign_key="job.id", index=True)
    from_status: str | None = None
    to_status: str
    ts: datetime
    note: str | None = None

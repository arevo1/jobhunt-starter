"""Data contracts between stages. Changing a field here is a contract change: bump CONTRACT_VERSION,
record it in DECISIONS.md, and update every producer/consumer in the same change."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = 1

Archetype = Literal["dl", "genai", "causal", "pharma", "general"]
MAX_MUST_HAVES = 6


class RawJob(BaseModel):
    """What a source adapter returns, before normalisation and dedupe."""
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


class JDKeyword(BaseModel):
    term: str
    importance: Literal["must", "nice"]


class ScoreResult(BaseModel):
    """Structured output of the scoring LLM call (validated; invalid output triggers one retry)."""
    llm_score: int = Field(ge=0, le=100)
    decision: Literal["APPLY", "WATCH", "SKIP"]
    archetype_mix: dict[Archetype, float]
    jd_keywords: list[JDKeyword]
    missing_must_haves: list[str] = []
    remote_eligible_from_india: Literal["yes", "no", "unclear"]
    reasons: list[str] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def _check(self) -> ScoreResult:
        musts = sum(k.importance == "must" for k in self.jd_keywords)
        if musts > MAX_MUST_HAVES:
            raise ValueError(f"{musts} must-haves; at most {MAX_MUST_HAVES} allowed")
        if self.archetype_mix and abs(sum(self.archetype_mix.values()) - 1) > 0.05:
            raise ValueError("archetype_mix must sum to 1")
        return self

    def to_tailor_request(self, job_title: str) -> TailorRequest:
        return TailorRequest(job_title=job_title, archetype_mix=dict(self.archetype_mix),
                             jd_keywords=self.jd_keywords)


class TailorRequest(BaseModel):
    """Everything the resume engine needs to know about a posting. Built from ScoreResult in the
    pipeline, or loaded from a JSON fixture (reference/jds/*.json) for tests and manual runs."""
    model_config = ConfigDict(extra="ignore")

    job_title: str
    archetype_mix: dict[str, float] = {}
    jd_keywords: list[JDKeyword]

    @model_validator(mode="before")
    @classmethod
    def _legacy_single_archetype(cls, data):
        if isinstance(data, dict) and not data.get("archetype_mix") and data.get("archetype"):
            data = {**data, "archetype_mix": {data["archetype"]: 1.0}}
        return data

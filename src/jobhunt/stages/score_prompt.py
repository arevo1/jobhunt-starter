"""The scoring prompt (llm/prompts/score.j2), split for prompt caching:

- `prefix`: rubric weights and shortlist threshold from profile.yaml, the candidate profile from the resume
  bank, the output rules and the alias vocabulary. Rendered once per run and identical for every posting, so
  Bedrock caches it. It has to reach Haiku 4.5's 4,096-token cache minimum, or the cache point is silently
  ignored; the full bullet text gets it there.
- `for_job(job)`: the posting itself, plus the validation error when retrying an invalid answer.
"""
from __future__ import annotations

from jobhunt.config import AppConfig
from jobhunt.core.contracts import MAX_MUST_HAVES, Archetype
from jobhunt.llm.client import Prompt
from jobhunt.llm.templates import template
from jobhunt.storage.models import Job

MAX_KEYWORDS = 15              # bounds output tokens; musts are capped separately by ScoreResult
MAX_JD_CHARS = 15_000          # ~3,750 tokens; longer postings are cut and marked as cut
MAX_ERROR_CHARS = 600
SYSTEM = "You are a precise, skeptical job-fit screener. You never invent experience the candidate doesn't show."


def vocabulary_terms(cfg: AppConfig) -> list[str]:
    seen: dict[str, None] = {}
    for canonical in cfg.vocab.canon.values():
        for term in canonical.terms:
            seen.setdefault(term, None)
    return list(seen)


class ScorePrompt:
    def __init__(self, cfg: AppConfig):
        p = cfg.profile
        self._tpl = template("score.j2")
        self.prefix = str(self._tpl.prefix(
            weights=p.scoring.rubric_weights.model_dump(), threshold=p.scoring.shortlist_threshold,
            india_locations=p.search.india_locations or ["India"], archetypes=list(Archetype.__args__),
            max_musts=MAX_MUST_HAVES, max_keywords=MAX_KEYWORDS, bank=cfg.bank, vocab_terms=vocabulary_terms(cfg),
        )).strip()

    def for_job(self, job: Job, retry_error: str | None = None) -> Prompt:
        description = (job.description or "").strip()
        truncated = len(description) > MAX_JD_CHARS
        if retry_error and len(retry_error) > MAX_ERROR_CHARS:
            retry_error = retry_error[:MAX_ERROR_CHARS - 1] + "…"
        text = str(self._tpl.posting(job=job, description=description[:MAX_JD_CHARS], truncated=truncated,
                                     retry_error=retry_error)).strip()
        return Prompt(text=text, system=SYSTEM, cached_prefix=self.prefix)

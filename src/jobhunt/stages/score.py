"""Score stage (SPEC §7, stage 3): one scoring-model call per ranked-in job, best embed_sim first.

- Queue: NEW jobs the rank stage kept (their newest Score row has `embed_sim` and no `llm_score`).
- Output must validate as `ScoreResult` (≤ 6 must-haves, archetype_mix sums to 1). An invalid answer is
  retried once with the validation error appended to the posting; a second failure is a StageResult error
  and the job stays NEW for the next run. No Score row is written for it, so there is never a placeholder 0.
- `bank_coverage` is computed here, not by the model: the share of must-haves the resume bank evidences
  anywhere, using the same sources and vocabulary as the tailor's gap list.
- SHORTLISTED when llm_score ≥ shortlist_threshold, decision APPLY, remote_eligible_from_india != "no" and
  bank_coverage ≥ 0.6; otherwise SCORED.
- The LLM client runs the budget guard before every uncached call (retries included). When it refuses,
  the stage stops cleanly with a note; whatever was scored is kept.
"""
from __future__ import annotations

import logging

from jobhunt.config import AppConfig
from jobhunt.core.contracts import JDKeyword, ScoreResult
from jobhunt.core.registry import register
from jobhunt.core.stage import RunContext, StageResult
from jobhunt.llm.client import BudgetExceeded, LLMClient, StructuredOutputError
from jobhunt.resume.bank import Bank
from jobhunt.resume.matching import Vocabulary
from jobhunt.storage.models import Job, JobStatus, Score
from jobhunt.storage.repos import JobRepo, ScoreRepo

from .score_prompt import ScorePrompt

log = logging.getLogger(__name__)

MIN_BANK_COVERAGE = 0.6
MAX_CONSECUTIVE_FAILURES = 3        # provider errors (not invalid output) in a row: stop instead of failing every job
MAX_ERROR_CHARS = 300


def bank_evidence(bank: Bank, vocab: Vocabulary) -> frozenset[str]:
    """Canonicals evidenced anywhere in the bank: summary, competencies, skill items, project titles and
    tags, bullet text and tags. The same sources as the tailor report's gap list, so the two never disagree."""
    found: set[str] = set()
    for text in [*bank.summary, *bank.competencies, *(i for row in bank.technical_skills for i in row.items)]:
        found |= vocab.tags(text)
    for org in bank.experience:
        for project in org.projects:
            found |= vocab.tags(project.title, project.tags)
            for bullet in project.bullets:
                found |= vocab.tags(bullet.text, bullet.tags)
    return frozenset(found)


def bank_coverage(keywords: list[JDKeyword], evidence: frozenset[str], vocab: Vocabulary) -> float:
    """Must-haves with evidence in the bank ÷ must-haves. A term outside the vocabulary has no evidence.
    With no must-haves nothing required is missing, so coverage is 1.0."""
    musts = [k.term for k in keywords if k.importance == "must"]
    if not musts:
        return 1.0
    return sum(bool(vocab.cids(term) & evidence) for term in musts) / len(musts)


def is_shortlisted(result: ScoreResult, coverage: float, threshold: int) -> bool:
    return (result.llm_score >= threshold and result.decision == "APPLY"
            and result.remote_eligible_from_india != "no" and coverage >= MIN_BANK_COVERAGE)


def _short(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text if len(text) <= MAX_ERROR_CHARS else text[:MAX_ERROR_CHARS - 1] + "…"


@register("stage", "score")
class ScoreStage:
    name = "score"

    def run(self, ctx: RunContext) -> StageResult:
        result = StageResult(stage=self.name)
        cfg: AppConfig = ctx.config
        llm: LLMClient = ctx.services["llm"]
        with ctx.services["db"].session() as session:
            jobs, scores = JobRepo(session, ctx.services["clock"]), ScoreRepo(session, ctx.services["clock"])
            queue, unranked = [], 0
            for job in jobs.by_status(JobStatus.NEW):
                latest = scores.latest(job.id)
                if latest is None or latest.embed_sim is None:
                    unranked += 1
                else:
                    queue.append((job, latest.embed_sim))
            queue.sort(key=lambda js: (-js[1], js[0].id))
            if unranked:
                result.notes.append(f"{unranked} NEW jobs not ranked yet (run rank first); not scored")
            if not queue:
                result.notes.append("no ranked jobs to score")
                return result

            prompt, evidence = ScorePrompt(cfg), bank_evidence(cfg.bank, cfg.vocab)
            threshold = cfg.profile.scoring.shortlist_threshold
            shortlisted = failures = 0
            for job, sim in queue:
                try:
                    scored = self._score(llm, prompt, job)
                except BudgetExceeded as exc:
                    result.notes.append(f"budget: stopped after scoring {result.processed} of {len(queue)} jobs; "
                                        f"the rest stay NEW for the next run ({exc})")
                    break
                except StructuredOutputError as exc:
                    log.warning("score %s: invalid output twice: %s", job.id, exc)
                    result.errors.append(f"{job.id[:10]} {job.title[:40]!r}: invalid output twice, left NEW: {_short(exc)}")
                    continue
                except Exception as exc:
                    log.exception("score %s failed", job.id)
                    result.errors.append(f"{job.id[:10]} {job.title[:40]!r}: {_short(exc)}")
                    failures += 1
                    if failures >= MAX_CONSECUTIVE_FAILURES:
                        result.notes.append(f"stopped after {failures} failed calls in a row")
                        break
                    continue
                failures = 0
                coverage = bank_coverage(scored.jd_keywords, evidence, cfg.vocab)
                scores.add(Score(job_id=job.id, embed_sim=sim, llm_score=scored.llm_score, decision=scored.decision,
                                 archetype_mix=dict(scored.archetype_mix), bank_coverage=coverage,
                                 jd_keywords=[k.model_dump() for k in scored.jd_keywords],
                                 missing_must_haves=list(scored.missing_must_haves),
                                 remote_eligible_from_india=scored.remote_eligible_from_india,
                                 reasons=list(scored.reasons), model=cfg.models.scoring.id))
                status = JobStatus.SHORTLISTED if is_shortlisted(scored, coverage, threshold) else JobStatus.SCORED
                jobs.set_status(job, status, note=f"llm_score {scored.llm_score} {scored.decision}, bank_coverage "
                                                  f"{coverage:.2f}, remote_from_india {scored.remote_eligible_from_india}")
                result.processed += 1
                shortlisted += status == JobStatus.SHORTLISTED
        result.notes.append(f"scored {result.processed} of {len(queue)}: shortlisted={shortlisted}, "
                            f"scored_only={result.processed - shortlisted}, failed={len(result.errors)}")
        return result

    @staticmethod
    def _score(llm: LLMClient, prompt: ScorePrompt, job: Job) -> ScoreResult:
        try:
            return llm.structured("scoring", prompt.for_job(job), ScoreResult)
        except StructuredOutputError as exc:
            log.info("score %s: invalid output, retrying once: %s", job.id, exc)
            return llm.structured("scoring", prompt.for_job(job, retry_error=str(exc)), ScoreResult)

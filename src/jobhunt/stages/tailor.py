"""Tailor stage (SPEC §7, deterministic, no LLM): run the resume engine for each shortlisted job and store
what it wrote.

- Queue: SHORTLISTED jobs with no draft yet, in id order. With explicit `job_ids` (the CLI's
  `jobhunt tailor JOB_ID`), exactly those jobs, in any status, re-tailored even when a draft exists.
- The request is the job's newest LLM score turned back into a `ScoreResult`, then
  `ScoreResult.to_tailor_request(job.title)`. The engine (`resume.engine.tailor`) is called as-is with the
  loaded config; its outputs go to `<outputs>/<job_id>/` (resume.pdf/.typ/.md + report.json).
- The Draft row gets the output paths plus `variant_map`, `must_coverage_ratio` and `gaps` from the report.
  Re-tailoring updates the newest draft in place, so a cover note on it survives. The status is unchanged:
  DRAFTED comes with the cover note (draft stage).
- A FitError or ResumeValidationError (or a job with no usable score) is that job's StageResult error; the
  job keeps its status and no draft, so the next run tries again. Any other exception is a bug and stops the stage.
"""
from __future__ import annotations

import logging
from pathlib import Path

from jobhunt.config import AppConfig
from jobhunt.core.contracts import ScoreResult
from jobhunt.core.registry import register
from jobhunt.core.stage import RunContext, StageResult
from jobhunt.resume import engine
from jobhunt.resume.fit import FitError
from jobhunt.resume.validate import ResumeValidationError
from jobhunt.storage.models import Job, JobStatus, Score
from jobhunt.storage.repos import DraftRepo, JobRepo, ScoreRepo

log = logging.getLogger(__name__)


class NoScore(ValueError):
    """The job has no LLM score to tailor from (or the stored one no longer validates)."""


def score_result(row: Score) -> ScoreResult:
    """The stored Score row as the contract the scorer produced."""
    return ScoreResult(llm_score=row.llm_score, decision=row.decision, archetype_mix=row.archetype_mix,
                       jd_keywords=row.jd_keywords, missing_must_haves=row.missing_must_haves,
                       remote_eligible_from_india=row.remote_eligible_from_india, reasons=row.reasons)


def _latest_scored(scores: ScoreRepo, job_id: str) -> ScoreResult:
    rows = [s for s in scores.for_job(job_id) if s.llm_score is not None]
    if not rows:
        raise NoScore("no LLM score (run score first)")
    try:
        return score_result(rows[-1])
    except ValueError as exc:
        raise NoScore(f"stored score does not validate: {exc}") from None


@register("stage", "tailor")
class TailorStage:
    name = "tailor"

    def __init__(self, job_ids: list[str] | None = None):
        self.job_ids = job_ids

    def run(self, ctx: RunContext) -> StageResult:
        result = StageResult(stage=self.name)
        cfg: AppConfig = ctx.config
        outputs, root = Path(ctx.services["outputs"]), Path(ctx.services["root"])
        clock = ctx.services["clock"]
        with ctx.services["db"].session() as session:
            jobs, scores, drafts = JobRepo(session, clock), ScoreRepo(session, clock), DraftRepo(session, clock)
            queue = self._queue(jobs, drafts, result)
            if not queue and not result.errors:
                result.notes.append("no shortlisted jobs without a draft")
            for job in queue:
                try:
                    request = _latest_scored(scores, job.id).to_tailor_request(job.title)
                    tailored = engine.tailor(bank=cfg.bank, vocab=cfg.vocab, request=request, settings=cfg.resume,
                                             out_dir=outputs / job.id, root=root)
                except (FitError, ResumeValidationError, NoScore) as exc:
                    log.warning("tailor %s: %s", job.id, exc)
                    result.errors.append(f"{job.id[:10]} {job.title[:40]!r}: {type(exc).__name__}: {exc}")
                    continue
                report, paths = tailored.report, tailored.outputs
                drafts.save_resume(job.id, resume_pdf_path=_s(paths.get("pdf")), resume_typ_path=_s(paths.get("typ")),
                                   resume_md_path=_s(paths.get("md")), report_path=_s(paths["report"]),
                                   variant_map=report["variant_map"],
                                   must_coverage_ratio=report["must_coverage_ratio"], gaps=report["gaps"])
                result.processed += 1
                result.notes.append(f"{job.id[:10]} {job.title[:40]!r}: {tailored.pages} page(s), must-haves "
                                    f"{report['must_coverage_ratio']}, gaps: {', '.join(report['gaps']) or 'none'} "
                                    f"-> {paths['report']}")
        return result

    def _queue(self, jobs: JobRepo, drafts: DraftRepo, result: StageResult) -> list[Job]:
        if self.job_ids is None:
            return [j for j in jobs.by_status(JobStatus.SHORTLISTED) if drafts.for_job(j.id) is None]
        queue = []
        for job_id in self.job_ids:
            job = jobs.get(job_id)
            if job is None:
                result.errors.append(f"{job_id}: no such job")
            else:
                queue.append(job)
        return queue


def _s(path: Path | None) -> str | None:
    return str(path) if path is not None else None

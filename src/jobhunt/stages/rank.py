"""Rank stage (SPEC §7, stage 2, ~free): cosine similarity between the resume bank and each NEW job,
then a cut: the top `ranking.keep_top_n_for_llm` stay NEW for the score stage, the rest are RANKED_OUT.

- Profile text = summary + every bullet's text + skill items, from the resume bank. Its embedding comes
  from the LLM client's prompt-hash cache, so it is re-embedded (and paid for) only when that text changes.
- JD text = title + description, first 2,000 chars. Embedded once per job; the similarity is stored as a
  Score row with only `embed_sim` set, which is also how the score stage knows a job was ranked in.
- The cut runs over every NEW job, including ranked-in jobs a previous run didn't get to score, so the
  scoring queue never exceeds N however many days it spans.
- If the budget guard stops an embedding, nothing is ranked out this run: a cut on partial data would
  drop jobs that were never compared.
"""
from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence

from jobhunt.core.registry import register
from jobhunt.core.stage import RunContext, StageResult
from jobhunt.llm.client import BudgetExceeded
from jobhunt.resume.bank import Bank
from jobhunt.storage.models import Job, JobStatus, Score
from jobhunt.storage.repos import JobRepo, ScoreRepo

JD_CHARS = 2000


def profile_text(bank: Bank) -> str:
    bullets = [b.text for b in bank.bullets().values()]
    skills = [f"{row.label}: {', '.join(row.items)}" for row in bank.technical_skills]
    return "\n".join([*bank.summary, *bullets, *skills])


def jd_text(job: Job) -> str:
    return f"{job.title}\n\n{job.description or ''}"[:JD_CHARS]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


@register("stage", "rank")
class RankStage:
    name = "rank"

    def run(self, ctx: RunContext) -> StageResult:
        result = StageResult(stage=self.name)
        keep = ctx.config.profile.ranking.keep_top_n_for_llm
        llm = ctx.services["llm"]
        with ctx.services["db"].session() as session:
            jobs, scores = JobRepo(session, ctx.services["clock"]), ScoreRepo(session, ctx.services["clock"])
            pending = jobs.by_status(JobStatus.NEW)
            if not pending:
                result.notes.append("no NEW jobs to rank")
                return result

            sims: dict[str, float] = {}
            to_embed = []
            for job in pending:
                latest = scores.latest(job.id)
                if latest is not None and latest.embed_sim is not None:
                    sims[job.id] = latest.embed_sim
                else:
                    to_embed.append(job)
            try:
                if to_embed:
                    text = profile_text(ctx.config.bank)
                    [profile] = llm.embed([text])
                    result.notes.append(f"profile text sha256 {hashlib.sha256(text.encode()).hexdigest()[:12]} "
                                        f"({len(text)} chars)")
                for job in to_embed:
                    [vector] = llm.embed([jd_text(job)])
                    sims[job.id] = cosine(profile, vector)
                    scores.add(Score(job_id=job.id, embed_sim=sims[job.id]))
                    result.processed += 1
            except BudgetExceeded as exc:
                result.notes.append(f"budget: stopped after embedding {result.processed} of {len(to_embed)} new jobs; "
                                    f"nothing ranked out this run ({exc})")
                return result

            ranked = sorted(pending, key=lambda j: (-sims[j.id], j.id))
            for job in ranked[keep:]:
                jobs.set_status(job, JobStatus.RANKED_OUT, note=f"embed_sim {sims[job.id]:.3f} below the top {keep}")
                result.skipped += 1
        kept = ranked[:keep]
        result.notes.append(f"ranked {len(ranked)} NEW jobs ({result.processed} embedded now): kept {len(kept)}, "
                            f"ranked out {result.skipped}; kept embed_sim {sims[kept[-1].id]:.3f}..{sims[kept[0].id]:.3f}")
        return result

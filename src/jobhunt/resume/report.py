"""report.json: everything needed to explain (and debug) one tailored resume."""
from __future__ import annotations

from jobhunt.core.contracts import TailorRequest

from .bank import Bank
from .doc import ResumeDoc
from .fit import FitState
from .matching import JDProfile
from .selection import Relevance, gaps, must_coverage


def build_report(*, request: TailorRequest, jd: JDProfile, rel: Relevance, bank: Bank, state: FitState,
                 doc: ResumeDoc, pages: int | None, repairs: list[str], substitutions: set[str]) -> dict:
    always_shown = " ".join([*bank.summary, *(c.plain for c in doc.competencies),
                             *(i.plain for r in doc.skills for i in r.items)])
    terms = [(k.term, k.importance) for k in request.jd_keywords]
    cov = must_coverage(state.plan, rel, terms, always_shown)
    return {
        "job": request.job_title,
        "archetype_preference": jd.arch_pref,
        "pages": pages,
        "selected": {op.org.id: {pp.project.id: [x.id for x in pp.bullets] for pp in op.projects}
                     for op in state.plan},
        "dropped_for_space": state.dropped,
        "coverage_repairs": repairs,
        "must_coverage": cov,
        "must_coverage_ratio": f"{sum(isinstance(v, list) for v in cov.values())}/{len(cov)} in experience bullets",
        "variant_map": {ln.source_id: ln.variant for ln in doc.lines() if ln.kind == "bullet"},
        "competencies": [c.plain for c in doc.competencies],
        "substitutions": sorted(substitutions),
        "gaps": gaps(bank, rel, jd.unmatched, [t for t, _ in terms]),
    }

"""The one entry point for tailoring: tailor(...) → TailorResult. Pure orchestration; every decision lives
in a module or plugin, so changes land in one place (see docs/EXTENDING.md)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from jobhunt.core import registry
from jobhunt.core.contracts import TailorRequest

from . import plugins  # noqa: F401  (registers built-in plugins)
from .bank import Bank
from .doc import ResumeDoc, build_doc
from .fit import FitError, FitState
from .matching import JDProfile, Vocabulary
from .report import build_report
from .selection import Relevance, order_skills, rank_competencies, repair_coverage, select_plan
from .settings import ResumeSettings
from .transforms import TransformContext, TransformPipeline
from .validate import ValidationContext, run_validators


@dataclass
class TailorResult:
    doc: ResumeDoc
    report: dict
    pages: int | None
    outputs: dict[str, Path] = field(default_factory=dict)


def check_bank_vocabulary(bank: Bank, vocab: Vocabulary) -> None:
    unknown = vocab.unknown(bank.explicit_tags())
    if unknown:
        raise ValueError(f"resume bank uses tags missing from aliases.yaml: {sorted(unknown)}")


def tailor(*, bank: Bank, vocab: Vocabulary, request: TailorRequest, settings: ResumeSettings,
           out_dir: Path, root: Path, max_pages: int | None = None) -> TailorResult:
    check_bank_vocabulary(bank, vocab)
    w = settings.weights
    jd = JDProfile.build(request, vocab, {"must": w.must, "nice": w.nice})
    rel = Relevance(vocab, jd, w)

    plan = select_plan(bank, rel)
    repairs = repair_coverage(plan, bank, rel)
    state = FitState(plan, rank_competencies(bank, rel, settings.layout.max_competencies))
    skills = order_skills(bank, rel)

    transforms = TransformPipeline(settings.transforms)
    renderers = registry.build("renderer", settings.renderers, settings, root)
    measuring = next(r for r in renderers if r.measures_pages)
    steps = registry.build("drop_step", settings.drop_steps)
    limit = max_pages or settings.layout.max_pages
    out_dir = Path(out_dir)

    while True:
        tctx = TransformContext(vocab, jd)                    # fresh log: report only the final document's swaps
        doc = build_doc(bank, state.plan, state.competencies, state.show_positions, skills, rel,
                        lambda text, kind, c=tctx: transforms.apply(text, kind, c))
        run_validators(settings.validators, doc, ValidationContext(bank, transforms, tctx))
        result = measuring.render(doc, out_dir)
        if result.pages is not None and result.pages <= limit:
            break
        note = next((n for n in (s.apply(state, rel, settings.layout) for s in steps) if n), None)
        if note is None:
            raise FitError(f"cannot fit in {limit} page(s) without dropping a must-have's only evidence")
        state.dropped.append(note)

    outputs = dict(result.paths)
    for r in renderers:
        if r is not measuring:
            outputs.update(r.render(doc, out_dir).paths)
    report = build_report(request=request, jd=jd, rel=rel, bank=bank, state=state, doc=doc,
                          pages=result.pages, repairs=repairs, substitutions=tctx.substitutions)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    outputs["report"] = out_dir / "report.json"
    return TailorResult(doc=doc, report=report, pages=result.pages, outputs=outputs)

"""Validators: the truthfulness gate. Every configured validator runs on every built ResumeDoc; any
error stops the build. Add a rule = add a plugin + list it in config/resume.yaml (validators)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar, Protocol

from jobhunt.core.registry import get, register

from .bank import Bank
from .doc import Line, ResumeDoc
from .transforms import TransformContext, TransformPipeline

NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")


class ResumeValidationError(ValueError):
    pass


@dataclass
class ValidationContext:
    bank: Bank
    transforms: TransformPipeline
    tctx: TransformContext

    def originals(self, line: Line) -> list[str]:
        """Bank text(s) a line may come from: [chosen text] + all variants for bullets."""
        b = self.bank
        kind, sid = line.kind, line.source_id
        if kind in ("bullet", "achievement"):
            bullet = b.bullets()[sid]
            chosen = bullet.text if (line.variant in (None, "default")) else bullet.variants[line.variant]
            return [chosen, *bullet.all_texts()]
        idx = [int(x) for x in sid.split(":")[1:]]
        if kind == "summary":
            return [b.summary[idx[0]]]
        if kind == "competency":
            return [b.competencies[idx[0]]]
        if kind == "skill_item":
            return [b.technical_skills[idx[0]].items[idx[1]]]
        if kind == "education":
            return [b.education[idx[0]]]
        if kind == "por":
            return [b.positions_of_responsibility[idx[0]].bullets[idx[1]]]
        raise ResumeValidationError(f"unknown line kind {kind!r}")


class Validator(Protocol):
    name: ClassVar[str]

    def check(self, doc: ResumeDoc, ctx: ValidationContext) -> list[str]: ...


@register("validator", "bank_text")
class BankText:
    """Every line equals its bank text after word-changing transforms only (bold markers stripped)."""
    name = "bank_text"

    def check(self, doc: ResumeDoc, ctx: ValidationContext) -> list[str]:
        errors = []
        for ln in doc.lines():
            expected = ctx.transforms.expected_words(ctx.originals(ln)[0], ln.kind, ctx.tctx)
            if ln.plain != expected:
                errors.append(f"[{ln.kind}:{ln.source_id}] text differs from the bank")
        return errors


@register("validator", "frozen_fields")
class FrozenFields:
    """Organisations, designations, dates and project/position titles are byte-identical to the bank."""
    name = "frozen_fields"

    def check(self, doc: ResumeDoc, ctx: ValidationContext) -> list[str]:
        errors = []
        orgs = {o.id: o for o in ctx.bank.experience}
        for ob in doc.experience:
            o = orgs[ob.id]
            if (ob.org, ob.designation, ob.dates) != (o.org, o.designation, o.dates):
                errors.append(f"[org:{ob.id}] frozen field changed")
            titles = {p.id: p.title for p in o.projects}
            errors += [f"[project:{pb.id}] title changed" for pb in ob.projects if pb.title != titles[pb.id]]
        bank_titles = [p.title for p in ctx.bank.positions_of_responsibility]
        errors += [f"[por] title changed: {p.title}" for p in doc.positions if p.title not in bank_titles]
        return errors


@register("validator", "numbers_subset")
class NumbersSubset:
    """No number may appear that isn't already in that line's bank text (any variant)."""
    name = "numbers_subset"

    def check(self, doc: ResumeDoc, ctx: ValidationContext) -> list[str]:
        errors = []
        for ln in doc.lines():
            allowed = {n for t in ctx.originals(ln) for n in NUM.findall(t)}
            extra = set(NUM.findall(ln.plain)) - allowed
            if extra:
                errors.append(f"[{ln.kind}:{ln.source_id}] numbers not in the bank: {sorted(extra)}")
        return errors


def run_validators(names: list[str], doc: ResumeDoc, ctx: ValidationContext) -> None:
    errors = [e for n in names for e in get("validator", n)().check(doc, ctx)]
    if errors:
        raise ResumeValidationError("resume failed validation:\n  " + "\n  ".join(errors))

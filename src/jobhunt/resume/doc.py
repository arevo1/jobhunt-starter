"""ResumeDoc: the tailored resume as data, independent of any output format.

Selection decides WHAT goes in; transforms decide HOW each line reads; renderers only lay it out.
Every Line keeps its source (kind + source_id + variant) so validators can trace it back to the bank
and so a future UI/diff tool can explain where each line came from.
"""
from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel

from .bank import Bank, Header
from .selection import Plan, Relevance


class Line(BaseModel):
    kind: str                       # summary | competency | bullet | achievement | skill_item | education | por
    source_id: str                  # bullet id, or e.g. "summary:2", "skill:4:1", "por:0:1"
    text: str                       # may contain **bold** spans; nothing else is markup
    variant: str | None = None      # bullets only: which framing was used

    @property
    def plain(self) -> str:
        return self.text.replace("**", "")


class ProjectBlock(BaseModel):
    id: str
    title: str
    pinned: bool
    bullets: list[Line]


class OrgBlock(BaseModel):
    id: str
    org: str
    designation: str
    dates: str
    projects: list[ProjectBlock]


class SkillRowBlock(BaseModel):
    label: str
    items: list[Line]


class PositionBlock(BaseModel):
    title: str
    bullets: list[Line]


class ResumeDoc(BaseModel):
    header: Header
    summary: list[Line]
    competencies: list[Line]
    experience: list[OrgBlock]
    skills: list[SkillRowBlock]
    education: list[Line]
    positions: list[PositionBlock]

    def lines(self):
        """Every Line in reading order (used by validators and reports)."""
        yield from self.summary
        yield from self.competencies
        for o in self.experience:
            for p in o.projects:
                yield from p.bullets
        for r in self.skills:
            yield from r.items
        yield from self.education
        for p in self.positions:
            yield from p.bullets


Apply = Callable[[str, str], str]          # (text, kind) -> transformed text


def build_doc(bank: Bank, plan: Plan, competencies: list[tuple[int, str]], show_positions: bool,
              skills: list[tuple[int, str, list[tuple[int, str]]]], rel: Relevance, apply: Apply) -> ResumeDoc:
    def line(kind: str, source_id: str, text: str, variant: str | None = None) -> Line:
        return Line(kind=kind, source_id=source_id, text=apply(text, kind), variant=variant)

    experience = []
    for op in plan:
        blocks = []
        for pp in op.projects:
            if pp.project.pinned:
                bullets = [line("achievement", b.id, b.text) for b in pp.bullets]
            else:
                bullets = [line("bullet", b.id, rel.bullet_text(b)[1], rel.bullet_text(b)[0]) for b in pp.bullets]
            blocks.append(ProjectBlock(id=pp.project.id, title=pp.project.title, pinned=pp.project.pinned,
                                       bullets=bullets))
        experience.append(OrgBlock(id=op.org.id, org=op.org.org, designation=op.org.designation,
                                   dates=op.org.dates, projects=blocks))
    return ResumeDoc(
        header=bank.header,
        summary=[line("summary", f"summary:{i}", s) for i, s in enumerate(bank.summary)],
        competencies=[line("competency", f"competency:{i}", c) for i, c in competencies],
        experience=experience,
        skills=[SkillRowBlock(label=label, items=[line("skill_item", f"skill:{ri}:{ii}", it) for ii, it in items])
                for ri, label, items in skills],
        education=[line("education", f"education:{i}", e) for i, e in enumerate(bank.education)],
        positions=[PositionBlock(title=p.title, bullets=[line("por", f"por:{pi}:{bi}", b)
                                                         for bi, b in enumerate(p.bullets)])
                   for pi, p in enumerate(bank.positions_of_responsibility)] if show_positions else [],
    )

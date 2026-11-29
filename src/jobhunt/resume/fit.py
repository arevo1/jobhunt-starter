"""Fitting the page budget. When the measured page count exceeds layout.max_pages, the engine asks the
configured drop steps, in order, to remove one thing; the first step that can, does. Leads and the last
bullet evidencing any must-have are never dropped. Add a strategy = new plugin + config entry."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Protocol

from jobhunt.core.registry import register

from .selection import Plan, Relevance, last_covers
from .settings import Layout


class FitError(RuntimeError):
    pass


@dataclass
class FitState:
    plan: Plan
    competencies: list[tuple[int, str]]
    show_positions: bool = True
    dropped: list[str] = field(default_factory=list)


class DropStep(Protocol):
    name: ClassVar[str]

    def apply(self, state: FitState, rel: Relevance, layout: Layout) -> str | None:
        """Remove one item and return a note for the report, or None if this step has nothing to drop."""


@register("drop_step", "redundant_bullet")
class RedundantBullet:
    """Lowest marginal-value bullet above its project minimum (never a lead or a must-have's last cover)."""
    name = "redundant_bullet"

    def apply(self, state: FitState, rel: Relevance, layout: Layout) -> str | None:
        protected = last_covers(state.plan, rel)
        cands = [(rel.contribution(x, state.plan), pp, x) for op in state.plan for pp in op.projects
                 if not pp.project.pinned and len(pp.bullets) > pp.project.min_bullets
                 for x in pp.bullets if x is not pp.project.bullets[0] and id(x) not in protected]
        if not cands:
            return None
        _, pp, victim = min(cands, key=lambda c: c[0])
        pp.bullets.remove(victim)
        return victim.id


@register("drop_step", "low_value_project")
class LowValueProject:
    """Lowest-value project above its organisation's minimum, unless it holds a must-have's last cover."""
    name = "low_value_project"

    def apply(self, state: FitState, rel: Relevance, layout: Layout) -> str | None:
        protected = last_covers(state.plan, rel)
        cands = [(sum(rel.contribution(x, state.plan) for x in pp.bullets), op, pp) for op in state.plan
                 if sum(not q.project.pinned for q in op.projects) > op.org.min_projects
                 for pp in op.projects if not pp.project.pinned and not any(id(x) in protected for x in pp.bullets)]
        if not cands:
            return None
        _, op, victim = min(cands, key=lambda c: c[0])
        op.projects.remove(victim)
        return victim.project.id


@register("drop_step", "positions_of_responsibility")
class DropPositions:
    name = "positions_of_responsibility"

    def apply(self, state: FitState, rel: Relevance, layout: Layout) -> str | None:
        if not state.show_positions:
            return None
        state.show_positions = False
        return "positions_of_responsibility"


@register("drop_step", "trim_competencies")
class TrimCompetencies:
    name = "trim_competencies"

    def apply(self, state: FitState, rel: Relevance, layout: Layout) -> str | None:
        if len(state.competencies) <= layout.min_competencies:
            return None
        return "competency: " + state.competencies.pop()[1]


@register("drop_step", "soft_min_bullets")
class SoftMinBullets:
    """Last resort: project minimums become soft. Leads and must-have last covers still stay."""
    name = "soft_min_bullets"

    def apply(self, state: FitState, rel: Relevance, layout: Layout) -> str | None:
        protected = last_covers(state.plan, rel)
        cands = [(rel.contribution(x, state.plan), pp, x) for op in state.plan for pp in op.projects
                 if not pp.project.pinned for x in pp.bullets
                 if x is not pp.project.bullets[0] and id(x) not in protected]
        if not cands:
            return None
        _, pp, victim = min(cands, key=lambda c: c[0])
        pp.bullets.remove(victim)
        return f"{victim.id} (below min_bullets)"

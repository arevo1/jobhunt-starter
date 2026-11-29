"""Which projects and bullets a posting gets. Pure logic over bank + vocabulary + JD profile; no I/O.

Rules (SPEC §7 Tailor):
- relevance is additive over every JD keyword, so hybrid postings pull from several domains;
- each bullet's framing (variant) is chosen by its own keyword fit, archetype mix only breaks ties;
- every must-have the bank can evidence keeps at least one bullet (coverage repair + protection).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .bank import Bank, Bullet, Organisation, Project
from .matching import JDProfile, Vocabulary
from .settings import Weights


@dataclass
class ProjectPick:
    project: Project
    bullets: list[Bullet]


@dataclass
class OrgPick:
    org: Organisation
    projects: list[ProjectPick]


Plan = list[OrgPick]


class Relevance:
    """Scores bullets and projects for one posting (cached per bullet)."""

    def __init__(self, vocab: Vocabulary, jd: JDProfile, weights: Weights):
        self.vocab, self.jd, self.w = vocab, jd, weights
        self._text: dict[str, tuple[str, str]] = {}
        self._tags: dict[str, set[str]] = {}

    def tags(self, text: str, extra=()) -> set[str]:
        return self.vocab.tags(text, extra)

    def match(self, tags: set[str]) -> float:
        return sum(self.jd.weights.get(t, 0) for t in tags)

    def bullet_text(self, b: Bullet) -> tuple[str, str]:
        """(variant name, text): the framing that best fits THIS posting; archetype mix breaks ties."""
        if b.id not in self._text:
            pref = self.jd.arch_pref

            def fit(cand: tuple[str, str]):
                name, text = cand
                rank = (len(pref) - pref.index(name)) if name in pref else (0.5 if name == "default" else 0)
                return self.match(self.tags(text, b.tags)), rank
            self._text[b.id] = max([("default", b.text), *b.variants.items()], key=fit)
        return self._text[b.id]

    def btags(self, b: Bullet) -> set[str]:
        if b.id not in self._tags:
            self._tags[b.id] = self.tags(self.bullet_text(b)[1], b.tags)
        return self._tags[b.id]

    def bullet_score(self, b: Bullet) -> tuple[float, float]:
        m = self.match(self.btags(b))
        return m, m + self.w.priority * b.priority

    def project_score(self, p: Project) -> tuple[float, float]:
        m = sum(self.bullet_score(b)[0] for b in p.bullets) + self.match(self.tags(p.title, p.tags))
        return m, m + self.w.priority * p.priority

    def contribution(self, x: Bullet, plan: Plan) -> float:
        """Marginal value: a keyword already shown by k bullets is worth w/k to each, so redundancy goes first."""
        counts = Counter(c for y in selected_bullets(plan) for c in self.btags(y) if c in self.jd.weights)
        return sum(self.jd.weights[c] / counts[c] for c in self.btags(x) if c in self.jd.weights) \
            + self.w.priority * x.priority


def selected_bullets(plan: Plan) -> list[Bullet]:
    return [x for op in plan for pp in op.projects if not pp.project.pinned for x in pp.bullets]


def select_plan(bank: Bank, rel: Relevance) -> Plan:
    plan: Plan = []
    for org in bank.experience:
        normal = [p for p in org.projects if not p.pinned]
        ranked = sorted(normal, key=lambda p: -rel.project_score(p)[1])
        chosen = [p for p in ranked if rel.project_score(p)[0] > 0][:org.max_projects]
        for p in ranked:
            if len(chosen) >= org.min_projects:
                break
            if p not in chosen:
                chosen.append(p)
        chosen.sort(key=lambda p: -rel.project_score(p)[1])
        picks = []
        for p in chosen:
            rb = sorted(p.bullets, key=lambda b: -rel.bullet_score(b)[1])
            keep = [b for b in rb if rel.bullet_score(b)[0] > 0][:p.max_bullets]
            for b in rb:
                if len(keep) >= p.min_bullets:
                    break
                if b not in keep:
                    keep.append(b)
            lead = p.bullets[0]                                  # the opening bullet gives the project context
            if lead not in keep:
                if len(keep) >= p.max_bullets:
                    keep.remove(min(keep, key=lambda b: rel.bullet_score(b)[1]))
                keep.append(lead)
            picks.append(ProjectPick(p, [b for b in p.bullets if b in keep]))
        picks += [ProjectPick(p, list(p.bullets)) for p in org.projects if p.pinned]
        plan.append(OrgPick(org, picks))
    return plan


def repair_coverage(plan: Plan, bank: Bank, rel: Relevance) -> list[str]:
    """Every must-have the bank can evidence gets at least one bullet, even past project caps."""
    repairs = []
    for c in sorted(rel.jd.must):
        if any(c in rel.btags(x) for x in selected_bullets(plan)):
            continue
        cands = [(rel.bullet_score(x)[1], oi, p, x) for oi, org in enumerate(bank.experience)
                 for p in org.projects if not p.pinned for x in p.bullets if c in rel.btags(x)]
        if not cands:
            continue                                             # no evidence anywhere: a gap, not a selection bug
        _, oi, p, x = max(cands, key=lambda t: t[0])
        op = plan[oi]
        pp = next((q for q in op.projects if q.project is p), None)
        if pp is None:
            pp = ProjectPick(p, [])
            normal = [q for q in op.projects if not q.project.pinned] + [pp]
            normal.sort(key=lambda q: -rel.project_score(q.project)[1])
            op.projects = normal + [q for q in op.projects if q.project.pinned]
        keep = {id(y) for y in pp.bullets} | {id(x), id(p.bullets[0])}
        pp.bullets = [y for y in p.bullets if id(y) in keep]
        repairs.append(f"{c}: added {x.id}")
    return repairs


def last_covers(plan: Plan, rel: Relevance) -> set[int]:
    """ids of bullets that are the only remaining evidence for some must-have (never dropped for space)."""
    sel = selected_bullets(plan)
    out = set()
    for c in rel.jd.must:
        hits = [x for x in sel if c in rel.btags(x)]
        if len(hits) == 1:
            out.add(id(hits[0]))
    return out


def rank_competencies(bank: Bank, rel: Relevance, n: int) -> list[tuple[int, str]]:
    scored = sorted(enumerate(bank.competencies), key=lambda e: (-rel.match(rel.tags(e[1])), e[0]))
    return scored[:n]


def order_skills(bank: Bank, rel: Relevance) -> list[tuple[int, str, list[tuple[int, str]]]]:
    """Rows and items reordered by relevance; nothing added or removed."""
    rows = []
    for ri, row in enumerate(bank.technical_skills):
        items = sorted(((-rel.match(rel.tags(item)), ii, item) for ii, item in enumerate(row.items)))
        rows.append((sum(s for s, _, _ in items), ri, row.label, [(ii, item) for _, ii, item in items]))
    return [(ri, label, items) for _, ri, label, items in sorted(rows)]


def must_coverage(plan: Plan, rel: Relevance, jd_terms: list[tuple[str, str]], always_shown: str) -> dict:
    """Per must-have term: bullet ids that show it, or 'skills/summary only', or 'missing'."""
    always = rel.tags(always_shown)
    out = {}
    for term, importance in jd_terms:
        if importance != "must":
            continue
        cids = rel.vocab.cids(term)
        hits = [x.id for x in selected_bullets(plan) if rel.btags(x) & cids]
        out[term] = hits or ("skills/summary only" if cids & always else "missing")
    return out


def gaps(bank: Bank, rel: Relevance, unmatched: list[str], jd_terms: list[str]) -> list[str]:
    """JD terms with no evidence anywhere in the bank (honest gap list; never papered over)."""
    texts = [*bank.summary, *bank.competencies, *(i for r in bank.technical_skills for i in r.items)]
    evidenced: set[str] = set()
    for org in bank.experience:
        for p in org.projects:
            evidenced |= rel.tags(p.title, p.tags)
            for x in p.bullets:
                evidenced |= rel.tags(x.text, x.tags)
    for t in texts:
        evidenced |= rel.tags(t)
    out = list(unmatched)
    for term in jd_terms:
        cids = rel.vocab.cids(term)
        if cids and not (cids & evidenced):
            out.append(term)
    return out

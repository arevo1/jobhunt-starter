"""Vocabulary (config/aliases.yaml) and the JD profile: which canonical concepts a posting asks for,
how much each weighs, and which exact synonym the posting used."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from jobhunt.core.contracts import TailorRequest


def bound(term: str) -> str:
    """Whole-term regex: not glued to letters, digits, '/' or '-' on either side."""
    return r"(?<![\w/-])" + re.escape(term) + r"(?![\w/-])"


@dataclass(frozen=True)
class Canonical:
    id: str
    forms: tuple[str, ...]          # true synonyms: may be written into text
    terms: tuple[str, ...]          # forms + match_only: everything that counts as a match
    substitute: bool


class Vocabulary:
    def __init__(self, raw: dict):
        self.canon: dict[str, Canonical] = {}
        self.lookup: dict[str, set[str]] = {}
        for cid, spec in raw.items():
            forms = tuple(spec.get("forms", []))
            terms = forms + tuple(spec.get("match_only", []))
            self.canon[cid] = Canonical(cid, forms, terms, spec.get("substitute", True))
            for t in terms:
                self.lookup.setdefault(t.lower(), set()).add(cid)
        self._patterns = {cid: [re.compile(bound(t), re.IGNORECASE) for t in c.terms] for cid, c in self.canon.items()}
        self._cache: dict[str, frozenset[str]] = {}

    @classmethod
    def load(cls, path: Path) -> Vocabulary:
        return cls(yaml.safe_load(Path(path).read_text(encoding="utf-8")))

    def tags(self, text: str, extra=()) -> set[str]:
        """Canonicals whose terms literally appear in `text` (auto-tagging), plus explicit extras."""
        if text not in self._cache:
            self._cache[text] = frozenset(
                cid for cid, pats in self._patterns.items() if any(p.search(text) for p in pats))
        return set(self._cache[text]) | set(extra)

    def cids(self, term: str) -> set[str]:
        t = term.lower()
        return set(self.lookup.get(t) or self.lookup.get(t.rstrip("s")) or ())

    def unknown(self, tags: set[str]) -> set[str]:
        return {t for t in tags if t not in self.canon}


@dataclass
class JDProfile:
    weights: dict[str, float] = field(default_factory=dict)   # canonical → weight
    must: set[str] = field(default_factory=set)
    jd_form: dict[str, str] = field(default_factory=dict)     # canonical → exact synonym the JD used
    unmatched: list[str] = field(default_factory=list)        # JD terms not in the vocabulary
    arch_pref: list[str] = field(default_factory=list)        # archetypes by weight, for tie-breaks

    @classmethod
    def build(cls, request: TailorRequest, vocab: Vocabulary, importance: dict[str, float]) -> JDProfile:
        jd = cls()
        for kw in request.jd_keywords:
            cids = vocab.cids(kw.term)
            if not cids:
                jd.unmatched.append(kw.term)
                continue
            for cid in sorted(cids):
                jd.weights[cid] = max(jd.weights.get(cid, 0), importance[kw.importance])
                if kw.importance == "must":
                    jd.must.add(cid)
                c = vocab.canon[cid]
                exact = [f for f in c.forms if f.lower() == kw.term.lower()]
                if exact and c.substitute:
                    jd.jd_form[cid] = exact[0]                      # the bank's casing of the JD's wording
        jd.arch_pref = [k for k, _ in sorted(request.archetype_mix.items(), key=lambda kv: -kv[1])]
        return jd

"""Text transforms applied while building the ResumeDoc, in the order listed in config/resume.yaml.

Each transform declares which line kinds it may touch and whether it changes words (validators replay
word-changing transforms when computing the expected text, so nothing else may change words).

Line kinds: summary, competency, bullet, achievement, skill_item, education, por.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import ClassVar, Protocol

from jobhunt.core.registry import get, register

from .matching import JDProfile, Vocabulary, bound


@dataclass
class TransformContext:
    vocab: Vocabulary
    jd: JDProfile
    substitutions: set[str] = field(default_factory=set)   # log of swaps made (for the report)


class Transform(Protocol):
    name: ClassVar[str]
    applies_to: ClassVar[frozenset[str]]
    changes_words: ClassVar[bool]

    def apply(self, text: str, kind: str, ctx: TransformContext) -> str: ...


# ----------------------------------------------------------------- primitives

def fix_article(text: str, pos: int) -> str:
    m = re.search(r"\b([Aa])(n?)\s+$", text[:pos])
    if not m:
        return text
    art = m.group(1) + ("n" if text[pos:pos + 1].lower() in "aeiou" else "")
    return text[:m.start()] + art + text[m.start() + len(m.group(1) + m.group(2)):]


def substitute(text: str, vocab: Vocabulary, jd_form: dict[str, str], log: set[str] | None = None) -> str:
    """Swap one true synonym for the JD's exact wording: first occurrence, a/an fixed, sentence case kept."""
    for cid, target in jd_form.items():
        if re.search(bound(target), text, re.IGNORECASE):
            continue                                            # already uses the JD's wording
        forms = vocab.canon[cid].forms
        for src in sorted((f for f in forms if f.lower() != target.lower()), key=len, reverse=True):
            m = re.search(bound(src), text, re.IGNORECASE)
            if not m:
                continue
            at_start = m.start() == 0 or text[:m.start()].rstrip().endswith((".", ":"))
            rep = target[0].upper() + target[1:] if at_start else target
            text = fix_article(text[:m.start()] + rep + text[m.end():], m.start())
            if log is not None:
                log.add(f"{m.group(0)} → {rep}")
            break
    return text


def _inside_bold(text: str, pos: int) -> bool:
    return text[:pos].count("**") % 2 == 1


def embolden(text: str, must: set[str], vocab: Vocabulary) -> str:
    """Bold the first mention of each must-have (true synonyms before match-only terms)."""
    for cid in sorted(must):
        c = vocab.canon[cid]
        rest = [t for t in c.terms if t not in c.forms]
        for term in sorted(c.forms, key=len, reverse=True) + sorted(rest, key=len, reverse=True):
            m = re.search(bound(term), text, re.IGNORECASE)
            if m and "**" not in text[max(0, m.start() - 2):m.end() + 2] and not _inside_bold(text, m.start()):
                text = text[:m.start()] + "**" + m.group(0) + "**" + text[m.end():]
                break
    return text


# ----------------------------------------------------------------- plugins

@register("transform", "synonym_swap")
class SynonymSwap:
    name = "synonym_swap"
    applies_to = frozenset({"bullet", "skill_item"})           # never frozen fields
    changes_words = True

    def apply(self, text: str, kind: str, ctx: TransformContext) -> str:
        return substitute(text, ctx.vocab, ctx.jd.jd_form, ctx.substitutions)


@register("transform", "bold_must_haves")
class BoldMustHaves:
    name = "bold_must_haves"
    applies_to = frozenset({"summary", "competency", "bullet"})
    changes_words = False

    def apply(self, text: str, kind: str, ctx: TransformContext) -> str:
        return embolden(text, ctx.jd.must, ctx.vocab)


@register("transform", "bold_must_skill_items")
class BoldMustSkillItems:
    name = "bold_must_skill_items"
    applies_to = frozenset({"skill_item"})
    changes_words = False

    def apply(self, text: str, kind: str, ctx: TransformContext) -> str:
        return f"**{text}**" if ctx.vocab.tags(text) & ctx.jd.must else text


class TransformPipeline:
    def __init__(self, names: list[str]):
        self.transforms = [get("transform", n)() for n in names]

    def apply(self, text: str, kind: str, ctx: TransformContext) -> str:
        for t in self.transforms:
            if kind in t.applies_to:
                text = t.apply(text, kind, ctx)
        return text

    def expected_words(self, text: str, kind: str, ctx: TransformContext) -> str:
        """The text after word-changing transforms only (what validators compare against)."""
        for t in self.transforms:
            if t.changes_words and kind in t.applies_to:
                text = t.apply(text, kind, TransformContext(ctx.vocab, ctx.jd))
        return text

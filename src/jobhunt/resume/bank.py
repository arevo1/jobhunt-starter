"""The resume bank (config/resume_bank.yaml): content only, validated on load.

Unknown keys are rejected (extra="forbid") so a typo in the YAML fails loudly instead of silently
changing output. Adding a new resume section = add a model field here, a block in doc.py, and a
renderer block; see docs/EXTENDING.md.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Header(_Strict):
    name: str
    email: str
    phone: str
    linkedin: str


class Bullet(_Strict):
    id: str
    text: str                                         # verbatim default framing
    tags: list[str] = []                              # concepts not literally named in the text
    priority: int = 1                                 # 0–3 tie-breaker
    variants: dict[str, str] = {}                     # optional alternate framings (your own words)

    def all_texts(self) -> list[str]:
        return [self.text, *self.variants.values()]


class Project(_Strict):
    id: str
    title: str                                        # FROZEN
    tags: list[str] = []
    priority: int = 1
    min_bullets: int = 1
    max_bullets: int = 3
    pinned: bool = False                              # always shown, all bullets, last in its organisation
    bullets: list[Bullet] = Field(min_length=1)

    @model_validator(mode="after")
    def _bounds(self) -> Project:
        if self.min_bullets > self.max_bullets:
            raise ValueError(f"project {self.id}: min_bullets > max_bullets")
        return self


class Organisation(_Strict):
    id: str
    org: str                                          # FROZEN
    designation: str                                  # FROZEN
    dates: str                                        # FROZEN
    min_projects: int = 1
    max_projects: int = 3
    projects: list[Project]


class SkillRow(_Strict):
    label: str                                        # FROZEN
    items: list[str]


class Position(_Strict):
    title: str                                        # FROZEN
    bullets: list[str]


class Bank(_Strict):
    header: Header
    summary: list[str]                                # FROZEN, always shown in full
    competencies: list[str]                           # FROZEN items; top N shown
    experience: list[Organisation]
    technical_skills: list[SkillRow]
    education: list[str]                              # FROZEN
    positions_of_responsibility: list[Position] = []  # FROZEN

    @model_validator(mode="after")
    def _unique_ids(self) -> Bank:
        seen: set[str] = set()
        for o in self.experience:
            for ident in [o.id, *(p.id for p in o.projects), *(b.id for p in o.projects for b in p.bullets)]:
                if ident in seen:
                    raise ValueError(f"duplicate id in resume bank: {ident}")
                seen.add(ident)
        return self

    def bullets(self) -> dict[str, Bullet]:
        return {b.id: b for o in self.experience for p in o.projects for b in p.bullets}

    def explicit_tags(self) -> set[str]:
        tags = {t for o in self.experience for p in o.projects for t in p.tags}
        return tags | {t for b in self.bullets().values() for t in b.tags}


def load_bank(path: Path) -> Bank:
    return Bank.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))

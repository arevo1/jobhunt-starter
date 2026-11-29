"""Markdown renderer: plain, ATS-friendly text; `pandoc resume.md -o resume.docx` when a recruiter asks for Word."""
from __future__ import annotations

from pathlib import Path

from jobhunt.core.registry import register

from ..doc import ResumeDoc
from ..settings import ResumeSettings
from .base import RenderResult


@register("renderer", "markdown")
class MarkdownRenderer:
    name = "markdown"
    measures_pages = False

    def __init__(self, settings: ResumeSettings, root: Path):
        pass

    def source(self, doc: ResumeDoc) -> str:
        h = doc.header
        M = [f"# {h.name}", f"{h.email} | {h.phone} | [LinkedIn]({h.linkedin})", "", "## Profile Summary"]
        M += [f"- {x.text}" for x in doc.summary]
        M += ["", "## Core Competencies", *[f"- {c.text}" for c in doc.competencies], "", "## Work Experience"]
        for o in doc.experience:
            M += ["", f"**{o.org} | {o.designation}** — {o.dates}"]
            for p in o.projects:
                M += ["", f"*{p.title}*", *[f"- {x.text}" for x in p.bullets]]
        M += ["", "## Technical Skills",
              *[f"- **{r.label}:** {', '.join(i.text for i in r.items)}" for r in doc.skills]]
        M += ["", "## Education & Certifications", *[f"- {x.text}" for x in doc.education]]
        if doc.positions:
            M += ["", "## Position of Responsibility"]
            for p in doc.positions:
                M += ["", f"*{p.title}*", *[f"- {x.text}" for x in p.bullets]]
        return "\n".join(M) + "\n"

    def render(self, doc: ResumeDoc, out_dir: Path) -> RenderResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "resume.md"
        path.write_text(self.source(doc), encoding="utf-8")
        return RenderResult(paths={"md": path})

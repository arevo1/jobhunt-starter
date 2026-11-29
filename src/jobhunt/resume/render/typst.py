"""Typst renderer: single-column A4 layout, teal accents, projects nested under organisations.
Compiles offline with the bundled fonts (assets/fonts). Style knobs live in config/resume.yaml (style)."""
from __future__ import annotations

import re
from pathlib import Path

import typst
from pypdf import PdfReader

from jobhunt.core.registry import register

from ..doc import Line, ResumeDoc
from ..settings import ResumeSettings
from .base import RenderResult


def esc(s: str) -> str:
    return re.sub(r'([\\#$*_<>@\[\]~`/])', r"\\\1", s)


def inline(s: str) -> str:
    """**bold** spans → #strong[...]; everything else escaped."""
    parts = s.split("**")
    return "".join(f"#strong[{esc(p)}]" if i % 2 else esc(p) for i, p in enumerate(parts))


def _n(x: float) -> str:
    return f"{x:g}"


@register("renderer", "typst")
class TypstRenderer:
    name = "typst"
    measures_pages = True

    def __init__(self, settings: ResumeSettings, root: Path):
        self.style = settings.style
        self.fonts = Path(root) / settings.fonts_dir

    def source(self, doc: ResumeDoc) -> str:
        s, h = self.style, doc.header
        L = [
            f'#set document(title: "{h.name} - Resume", author: "{h.name}")',
            (f'#set page(paper: "{s.paper}", margin: (x: {_n(s.margin_x_cm)}cm, top: {_n(s.margin_y_cm)}cm, '
             f'bottom: {_n(s.margin_y_cm)}cm))'),
            f'#set text(font: "{s.font}", size: {_n(s.size_pt)}pt, lang: "en", hyphenate: false)',
            "#set par(justify: false, leading: 0.5em, spacing: 0.5em)",
            f'#let accent = rgb("{s.accent}")',
            "#set list(marker: text(fill: accent)[•], indent: 0.15em, body-indent: 0.5em, spacing: 0.42em)",
            "#show link: set text(fill: accent)",
            ("#let section(title) = block(above: 0.85em, below: 0.45em, width: 100%, sticky: true, "
             "stroke: (bottom: 0.6pt + accent), inset: (bottom: 2.5pt), "
             "text(size: 10.5pt, weight: \"bold\", fill: accent, tracking: 0.06em, upper(title)))"),
            ("#let role(left, right) = block(above: 0.8em, below: 0.4em, sticky: true, grid(columns: (1fr, auto), "
             "column-gutter: 1em, text(weight: \"bold\", left), text(weight: \"bold\", fill: accent, right)))"),
            (f'#let proj(title) = block(above: 0.6em, below: 0.32em, sticky: true, text(weight: "bold", '
             f'fill: rgb("{s.project_color}"), title))'),
            "",
            "#align(center)[",
            f'  #text(size: 21pt, weight: "bold", fill: accent)[{esc(h.name)}] \\',
            (f'  #v(-0.2em)#text(size: 9.5pt)[{esc(h.email)} #h(0.5em)|#h(0.5em) {esc(h.phone)} '
             f'#h(0.5em)|#h(0.5em) #link("{h.linkedin}")[LinkedIn]]'),
            "]",
            "#section[Profile Summary]",
        ]
        L += [f"- {inline(x.text)}" for x in doc.summary]

        L.append("#section[Core Competencies]")
        comps = doc.competencies
        half = (len(comps) + 1) // 2                     # two independent lists; left holds the top matches

        def col(items: list[Line]) -> str:
            return "[" + "\n".join(f"- {inline(c.text)}" for c in items) + "]"
        L.append(f"#block(breakable: false, grid(columns: (1fr, 1fr), column-gutter: 1.2em, "
                 f"{col(comps[:half])}, {col(comps[half:])}))")

        L.append("#section[Work Experience]")
        for o in doc.experience:
            L.append(f"#role([{esc(o.org)} | {esc(o.designation)}], [{esc(o.dates)}])")
            for p in o.projects:
                L.append(f"#proj[{esc(p.title)}]")
                L += [f"- {inline(x.text)}" for x in p.bullets]

        L.append("#section[Technical Skills]")
        rows = ", ".join(f"[#strong[{esc(r.label)}:]], [{inline(', '.join(i.text for i in r.items))}]"
                         for r in doc.skills)
        L.append(f"#block(breakable: false, grid(columns: (2.6cm, 1fr), column-gutter: 0.6em, "
                 f"row-gutter: 0.45em, {rows}))")

        L.append("#section[Education & Certifications]")
        L += [f"- {inline(x.text)}" for x in doc.education]

        if doc.positions:
            L.append("#section[Position of Responsibility]")
            for p in doc.positions:
                L.append(f"#proj[{esc(p.title)}]")
                L += [f"- {inline(x.text)}" for x in p.bullets]
        return "\n".join(L) + "\n"

    def render(self, doc: ResumeDoc, out_dir: Path) -> RenderResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        src, pdf = out_dir / "resume.typ", out_dir / "resume.pdf"
        src.write_text(self.source(doc), encoding="utf-8")
        typst.compile(str(src), output=str(pdf), font_paths=[str(self.fonts)])
        return RenderResult(paths={"typ": src, "pdf": pdf}, pages=len(PdfReader(pdf).pages))

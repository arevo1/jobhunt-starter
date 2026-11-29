"""Renderer contract. A renderer turns a ResumeDoc into files; it never decides content.

    @register("renderer", "docx")
    class DocxRenderer:
        name = "docx"; measures_pages = False
        def __init__(self, settings, root): ...
        def render(self, doc, out_dir) -> RenderResult: ...
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Protocol

from ..doc import ResumeDoc


@dataclass
class RenderResult:
    paths: dict[str, Path] = field(default_factory=dict)
    pages: int | None = None          # set by page-measuring renderers (drives the fit loop)


class Renderer(Protocol):
    name: ClassVar[str]
    measures_pages: ClassVar[bool]

    def render(self, doc: ResumeDoc, out_dir: Path) -> RenderResult: ...

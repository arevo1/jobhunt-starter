"""Policy for the resume engine (config/resume.yaml): layout, weights, style and which plugins run in
which order. Tuning behaviour = editing this file, not code."""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Layout(_Strict):
    max_pages: int = 2
    max_competencies: int = 8
    min_competencies: int = 4


class Weights(_Strict):
    must: float = 3
    nice: float = 1
    priority: float = 0.5            # tie-breaker weight per priority point


class Style(_Strict):
    paper: str = "a4"
    font: str = "Source Sans 3"
    size_pt: float = 10
    margin_x_cm: float = 1.6
    margin_y_cm: float = 1.3
    accent: str = "#215868"
    project_color: str = "#1B3E50"


class ResumeSettings(_Strict):
    layout: Layout = Layout()
    weights: Weights = Weights()
    style: Style = Style()
    fonts_dir: str = "assets/fonts"
    transforms: list[str]            # applied in order to every line whose kind they declare
    validators: list[str]
    drop_steps: list[str]            # tried in order whenever the page budget is exceeded
    renderers: list[str]             # the first page-measuring renderer drives the fit loop


def load_settings(path: Path) -> ResumeSettings:
    return ResumeSettings.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))

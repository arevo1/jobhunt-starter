"""Prompt templates (llm/prompts/*.j2), rendered with Jinja2. Plain text, no autoescaping; StrictUndefined
makes a missing variable fail loudly instead of rendering as an empty string.

A template exposes its parts as macros, so one file can hold a prompt's static prefix and its dynamic
suffix: `template("score.j2").prefix(...)`, `template("score.j2").posting(...)`."""
from __future__ import annotations

import functools
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

PROMPTS_DIR = Path(__file__).parent / "prompts"


@functools.cache
def environment() -> Environment:
    return Environment(loader=FileSystemLoader(PROMPTS_DIR), undefined=StrictUndefined, autoescape=False,
                       trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=False)


def template(name: str) -> Any:
    """The template's module: each top-level macro is a callable returning text."""
    return environment().get_template(name).module

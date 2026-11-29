"""Pipeline stages.

Each stage is a plugin with one job (scrape, filter, rank, score, tailor, draft, digest). The pipeline
order comes from config (`pipeline.stages`), not code. Stages talk to each other only through the
database and the Pydantic contracts in `jobhunt.core.contracts`; services (db, llm, notifier, clock)
are injected through `RunContext`, so every stage can be tested with fakes.

    @register("stage", "score")
    class ScoreStage:
        name = "score"
        def run(self, ctx: RunContext) -> StageResult: ...
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from . import registry

log = logging.getLogger(__name__)


@dataclass
class RunContext:
    run_id: str
    config: Any                                              # typed settings object (jobhunt.config)
    services: dict[str, Any] = field(default_factory=dict)   # "db", "llm", "notifier", "clock", ...
    dry_run: bool = False


@dataclass
class StageResult:
    stage: str
    processed: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@runtime_checkable
class Stage(Protocol):
    name: str

    def run(self, ctx: RunContext) -> StageResult: ...


def run_pipeline(ctx: RunContext, stage_names: list[str], stop_on_error: bool = False) -> list[StageResult]:
    """Run stages in order. A failing stage is recorded and, by default, does not stop later stages:
    stages are idempotent and work off database state, so the next run picks up where this one failed."""
    results: list[StageResult] = []
    for name in stage_names:
        stage = registry.get("stage", name)()
        try:
            result = stage.run(ctx)
        except Exception as exc:
            log.exception("stage %s failed", name)
            result = StageResult(stage=name, errors=[f"{type(exc).__name__}: {exc}"])
        results.append(result)
        if stop_on_error and not result.ok:
            break
    return results

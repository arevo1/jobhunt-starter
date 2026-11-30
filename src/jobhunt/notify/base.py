"""The notifier contract: `send(subject, html, attachments)`.

A notifier is built once per run as `cls(NotifierDeps(config, outputs, clock))`, in profile.yaml
`digest.notifiers` order, and must not need its credentials until `send` (most commands never send).
`send` may return a short "where it went" line for the digest stage's notes.

A dry run builds only DRY_RUN_NOTIFIERS (the file notifier) whatever is configured, so nothing leaves
the machine (SPEC §8)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from jobhunt.core import registry

if TYPE_CHECKING:
    from jobhunt.config import AppConfig

DRY_RUN_NOTIFIERS = ["file"]


class NotifierError(RuntimeError):
    """A notifier can't deliver (missing settings, refused by the server). The message says what to fix."""


class Clock(Protocol):
    def now(self) -> datetime: ...


@dataclass(frozen=True)
class Attachment:
    filename: str                  # what the recipient sees
    path: Path


@dataclass(frozen=True)
class NotifierDeps:
    config: AppConfig
    outputs: Path                  # <data_dir>/outputs
    clock: Clock


@runtime_checkable
class Notifier(Protocol):
    name: str

    def send(self, subject: str, html: str, attachments: list[Attachment]) -> str | None: ...


def build_notifiers(names: list[str], deps: NotifierDeps, *, dry_run: bool = False) -> list[Notifier]:
    return registry.build("notifier", DRY_RUN_NOTIFIERS if dry_run else names, deps)

"""Tiny plugin registry.

A plugin is any class registered under a *kind* and a *name*:

    @register("renderer", "typst")
    class TypstRenderer: ...

Config files pick plugins by name and order (e.g. `renderers: [typst, markdown]`), so adding a feature
means adding one module plus one config entry. No core code changes, no if/else chains.

Kinds in use: stage, source, notifier, renderer, transform, validator, drop_step.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import Any, TypeVar

T = TypeVar("T")
_REGISTRY: dict[str, dict[str, Any]] = defaultdict(dict)


def register(kind: str, name: str) -> Callable[[T], T]:
    def deco(obj: T) -> T:
        if name in _REGISTRY[kind]:
            raise ValueError(f"duplicate {kind} plugin {name!r}")
        _REGISTRY[kind][name] = obj
        return obj
    return deco


def get(kind: str, name: str) -> Any:
    try:
        return _REGISTRY[kind][name]
    except KeyError:
        raise KeyError(f"no {kind} plugin named {name!r}; registered: {names(kind)}") from None


def names(kind: str) -> list[str]:
    return sorted(_REGISTRY[kind])


def build(kind: str, selected: list[str], *args: Any, **kwargs: Any) -> list[Any]:
    """Instantiate the configured plugins of one kind, in config order."""
    return [get(kind, n)(*args, **kwargs) for n in selected]

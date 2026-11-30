"""Cost arithmetic and the daily spend guard (SPEC §7 "Budget").

Before every uncached LLM call the client estimates its worst-case cost; if today's ledger total plus
that estimate exceeds `budget.daily_usd_cap`, BudgetExceeded is raised before anything is sent, so the
stage can stop cleanly and say so. Cache hits cost 0 and are always allowed. "Today" is the local day
of the injected clock."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, tzinfo
from typing import Protocol

from jobhunt.config import ModelSpec

CHARS_PER_TOKEN = 4                 # rough, conservative-enough estimate for English prompts


class BudgetExceeded(RuntimeError):
    """Raised before an LLM call that would push today's spend past the daily cap."""


class Clock(Protocol):
    def now(self) -> datetime: ...


class SpendSource(Protocol):
    def spend_since(self, since: datetime) -> float: ...


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


def cost_usd(spec: ModelSpec, usage: Usage) -> float:
    write_per_m = spec.cache_write_per_m if spec.cache_write_per_m is not None else 1.25 * spec.input_per_m
    return (usage.input_tokens * spec.input_per_m
            + usage.output_tokens * spec.output_per_m
            + usage.cache_read_tokens * spec.cache_read_per_m
            + usage.cache_write_tokens * write_per_m) / 1_000_000


def estimate_tokens(chars: int) -> int:
    return chars // CHARS_PER_TOKEN + 1


def estimate_cost(spec: ModelSpec, prompt_chars: int, output_tokens: int | None = None) -> float:
    """Worst case: every prompt token at the uncached price, and a full-length reply."""
    out = spec.max_output_tokens if output_tokens is None else output_tokens
    return cost_usd(spec, Usage(estimate_tokens(prompt_chars), out))


class Budget:
    """One per run. `refusals` lists every call it refused in this run, so the digest can say why work stopped."""

    def __init__(self, ledger: SpendSource, daily_cap_usd: float, clock: Clock):
        self.ledger = ledger
        self.daily_cap_usd = daily_cap_usd
        self.clock = clock
        self.refusals: list[str] = []

    def today_spend(self) -> float:
        now = self.clock.now()
        return self.ledger.spend_since(datetime.combine(now.date(), time(), tzinfo=now.tzinfo))

    def can_spend(self, estimate: float) -> bool:
        return self.today_spend() + estimate <= self.daily_cap_usd

    def require(self, estimate: float, what: str) -> None:
        spent = self.today_spend()
        if spent + estimate > self.daily_cap_usd:
            message = (f"{what}: today's spend ${spent:.4f} + estimate ${estimate:.4f} would exceed "
                       f"the daily cap ${self.daily_cap_usd:.2f}")
            self.refusals.append(message)
            raise BudgetExceeded(message)


@dataclass(frozen=True)
class DayTotal:
    day: date
    purpose: str
    calls: int
    cached: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


def daily_totals(calls: Iterable, tz: tzinfo | None) -> list[DayTotal]:
    """Ledger rows (anything with ts, purpose, cached, tokens, cost_usd) grouped by local day and purpose."""
    groups: dict[tuple[date, str], list] = defaultdict(list)
    for c in calls:
        groups[(c.ts.astimezone(tz).date(), c.purpose)].append(c)
    return [DayTotal(day, purpose, len(rows), sum(r.cached for r in rows), sum(r.input_tokens for r in rows),
                     sum(r.output_tokens for r in rows), sum(r.cost_usd for r in rows))
            for (day, purpose), rows in sorted(groups.items())]

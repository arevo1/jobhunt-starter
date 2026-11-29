"""The import surface for LLM access, and the factory keyed by models.yaml `provider`.

    llm = make_llm(config, ledger, budget, dry_run=ctx.dry_run)
    result = llm.structured("scoring", Prompt(system=..., cached_prefix=rubric, text=jd), ScoreResult)
    vectors = llm.embed([jd[:2000]])

New provider → llm/<provider>.py subclassing LedgeredClient + one entry in PROVIDERS. Stages don't change."""
from __future__ import annotations

from jobhunt.config import AppConfig, ConfigError

from .base import EMBED_DIMS, Ledger, LedgeredClient, LLMClient, Prompt, StructuredOutputError, tool_spec
from .bedrock import BedrockClient
from .budget import Budget, BudgetExceeded, Usage
from .fake import FakeClient

__all__ = ["EMBED_DIMS", "PROVIDERS", "BedrockClient", "Budget", "BudgetExceeded", "FakeClient", "LLMClient",
           "Ledger", "LedgeredClient", "Prompt", "StructuredOutputError", "Usage", "make_llm", "tool_spec"]

PROVIDERS: dict[str, type[LedgeredClient]] = {"bedrock": BedrockClient, "fake": FakeClient}


def make_llm(config: AppConfig, ledger: Ledger, budget: Budget, *, dry_run: bool = False) -> LLMClient:
    """Dry runs always use the fake: no network, no spend."""
    provider = "fake" if dry_run else config.models.provider
    try:
        cls = PROVIDERS[provider]
    except KeyError:
        raise ConfigError(f"models.yaml provider: {provider!r} is not a known LLM provider; "
                          f"known: {sorted(PROVIDERS)}") from None
    return cls(config.models, ledger, budget)

"""The LLMClient protocol and the provider-independent half of every client: prompt-hash cache,
budget guard, ledger row per call and output validation. Providers only implement the wire call
(`_structured`, `_embed_one`), so a new provider never re-implements cost or caching rules."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from jobhunt.config import ModelsConfig, ModelSpec

from .budget import Budget, Usage, cost_usd, estimate_cost

T = TypeVar("T", bound=BaseModel)
EMBED_DIMS = 512                     # SPEC §3: Titan v2, 512 dims, normalized
PURPOSES = {"scoring": "score", "drafting": "draft", "embedding": "embed"}   # models.yaml key → ledger purpose


class StructuredOutputError(ValueError):
    """The model's reply did not validate against the requested schema. The call is still ledgered
    (it was billed) but never cached, so a retry really calls the model again."""

    def __init__(self, message: str, raw: Any):
        super().__init__(message)
        self.raw = raw


@dataclass(frozen=True)
class Prompt:
    """`cached_prefix` is the static part (rubric, profile); providers mark a prompt-cache point after it.
    `text` is the per-call dynamic suffix (the JD)."""
    text: str
    system: str = ""
    cached_prefix: str = ""

    def chars(self) -> int:
        return len(self.system) + len(self.cached_prefix) + len(self.text)


class Ledger(Protocol):
    """What a client needs from storage (LedgerRepo satisfies it); llm never imports storage."""
    def record(self, *, purpose: str, model: str, prompt_hash: str, input_tokens: int = 0, output_tokens: int = 0,
               cache_read_tokens: int = 0, cache_write_tokens: int = 0, cost_usd: float = 0.0,
               cached: bool = False) -> Any: ...
    def cached_response(self, prompt_hash: str) -> str | None: ...
    def store_response(self, prompt_hash: str, model: str, response_json: str) -> None: ...


class LLMClient(Protocol):
    budget: Budget

    def structured(self, model_key: str, prompt: Prompt | str, schema: type[T]) -> T: ...
    def embed(self, texts: list[str]) -> list[list[float]]: ...


def inline_refs(schema: dict) -> dict:
    """Pydantic puts nested models under $defs; inline them so every provider accepts the schema."""
    defs = schema.get("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].rsplit("/", 1)[-1]])
            return {k: resolve(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)


def tool_spec(schema: type[BaseModel]) -> dict:
    doc = (schema.__doc__ or "").strip().split("\n")[0]
    return {"name": schema.__name__, "description": doc or f"Return a {schema.__name__}.",
            "schema": inline_refs(schema.model_json_schema())}


def prompt_hash(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


class LedgeredClient:
    provider: str = ""

    def __init__(self, models: ModelsConfig, ledger: Ledger, budget: Budget):
        self.models = models
        self.ledger = ledger
        self.budget = budget

    # provider hooks -------------------------------------------------------------------------------
    def _structured(self, spec: ModelSpec, prompt: Prompt, tool: dict) -> tuple[Any, Usage]:
        raise NotImplementedError

    def _embed_one(self, spec: ModelSpec, text: str) -> tuple[list[float], Usage]:
        raise NotImplementedError

    # public API -----------------------------------------------------------------------------------
    def structured(self, model_key: str, prompt: Prompt | str, schema: type[T]) -> T:
        spec = self.models.spec(model_key)
        prompt = prompt if isinstance(prompt, Prompt) else Prompt(text=prompt)
        tool = tool_spec(schema)
        h = prompt_hash(spec.id, prompt.system, prompt.cached_prefix, prompt.text, tool)
        purpose = PURPOSES[model_key]

        cached = self.ledger.cached_response(h)
        if cached is not None:
            self.ledger.record(purpose=purpose, model=spec.id, prompt_hash=h, cached=True)
            return schema.model_validate_json(cached)

        self.budget.require(estimate_cost(spec, prompt.chars()), f"{purpose} call to {spec.id}")
        raw, usage = self._structured(spec, prompt, tool)
        self._record(purpose, spec, h, usage)
        try:
            result = schema.model_validate(raw)
        except ValidationError as exc:
            raise StructuredOutputError(f"{spec.id} returned no valid {schema.__name__}: {exc}", raw) from exc
        self.ledger.store_response(h, spec.id, result.model_dump_json())
        return result

    def embed(self, texts: list[str]) -> list[list[float]]:
        spec = self.models.spec("embedding")
        out = []
        for text in texts:
            h = prompt_hash(spec.id, EMBED_DIMS, text)
            cached = self.ledger.cached_response(h)
            if cached is not None:
                self.ledger.record(purpose="embed", model=spec.id, prompt_hash=h, cached=True)
                out.append(json.loads(cached))
                continue
            self.budget.require(estimate_cost(spec, len(text), 0), f"embed call to {spec.id}")
            vector, usage = self._embed_one(spec, text)
            self._record("embed", spec, h, usage)
            self.ledger.store_response(h, spec.id, json.dumps(vector))
            out.append(vector)
        return out

    def _record(self, purpose: str, spec: ModelSpec, h: str, usage: Usage) -> None:
        self.ledger.record(purpose=purpose, model=spec.id, prompt_hash=h, input_tokens=usage.input_tokens,
                           output_tokens=usage.output_tokens, cache_read_tokens=usage.cache_read_tokens,
                           cache_write_tokens=usage.cache_write_tokens, cost_usd=cost_usd(spec, usage))

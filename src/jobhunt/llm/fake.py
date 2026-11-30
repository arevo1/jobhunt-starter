"""FakeClient: deterministic canned outputs for tests and `--dry-run`. Same cache, ledger and budget
path as a real provider, with token counts estimated from text length, so costs are non-zero and stable."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import struct
from collections.abc import Callable, Mapping
from typing import Any

from jobhunt.config import ModelsConfig, ModelSpec

from .base import EMBED_DIMS, Ledger, LedgeredClient, Prompt
from .budget import Budget, Usage, estimate_tokens

Canned = dict | Callable[[Prompt], dict]

DEFAULT_RESPONSES: dict[str, Canned] = {
    "ScoreResult": {
        "llm_score": 75, "decision": "APPLY", "archetype_mix": {"dl": 0.6, "general": 0.4},
        "jd_keywords": [{"term": "PyTorch", "importance": "must"}, {"term": "Python", "importance": "must"},
                        {"term": "AWS", "importance": "nice"}],
        "missing_must_haves": [], "remote_eligible_from_india": "unclear",
        "reasons": ["fake: canned dry-run score"],
    },
    "DraftNotes": {                                     # no digits, so it always passes the draft number check
        "cover_note": "fake: canned dry-run cover note. A real run asks the drafting model for a note built only "
                      "from the tailored resume bullets and this posting.",
        "referral_dm": "fake: canned dry-run referral message asking an employee for a referral to this role.",
    },
}


def fake_vector(text: str, dims: int = EMBED_DIMS) -> list[float]:
    """Deterministic unit vector derived from the text's hash."""
    raw = b"".join(hashlib.sha256(f"{i}:{text}".encode()).digest() for i in range(math.ceil(dims * 4 / 32)))
    ints = struct.unpack(f"<{dims}I", raw[:dims * 4])
    vec = [i / 0xFFFFFFFF * 2 - 1 for i in ints]
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


class FakeClient(LedgeredClient):
    provider = "fake"

    def __init__(self, models: ModelsConfig, ledger: Ledger, budget: Budget,
                 responses: Mapping[str, Canned] | None = None):
        super().__init__(models, ledger, budget)
        self.responses = {**DEFAULT_RESPONSES, **(responses or {})}
        self.calls: list[tuple[str, str]] = []              # (model id, schema name | "embed"), provider calls only

    def _structured(self, spec: ModelSpec, prompt: Prompt, tool: dict) -> tuple[Any, Usage]:
        name = tool["name"]
        if name not in self.responses:
            raise KeyError(f"FakeClient has no canned response for {name}; pass responses={{{name!r}: ...}}")
        canned = self.responses[name]
        payload = canned(prompt) if callable(canned) else copy.deepcopy(canned)
        self.calls.append((spec.id, name))
        return payload, Usage(estimate_tokens(prompt.chars()), estimate_tokens(len(json.dumps(payload))))

    def _embed_one(self, spec: ModelSpec, text: str) -> tuple[list[float], Usage]:
        self.calls.append((spec.id, "embed"))
        return fake_vector(text), Usage(estimate_tokens(len(text)))

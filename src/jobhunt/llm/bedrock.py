"""BedrockClient: Claude through the Converse API with a forced tool for structured output (the tool's
input schema is the Pydantic model), Titan v2 embeddings through InvokeModel, and explicit
exponential backoff with jitter on throttling. Prices and ids come from models.yaml."""
from __future__ import annotations

import json
import logging
import os
import random
import time
from collections.abc import Callable
from typing import Any

from botocore.exceptions import ClientError

from jobhunt.config import ModelsConfig, ModelSpec

from .base import EMBED_DIMS, Ledger, LedgeredClient, Prompt
from .budget import Budget, Usage

log = logging.getLogger(__name__)

RETRYABLE = frozenset({"ThrottlingException", "TooManyRequestsException", "ServiceUnavailableException",
                       "ModelNotReadyException", "InternalServerException"})


class BedrockClient(LedgeredClient):
    provider = "bedrock"

    def __init__(self, models: ModelsConfig, ledger: Ledger, budget: Budget, runtime: Any = None, *,
                 max_attempts: int = 6, base_delay_s: float = 1.0, max_delay_s: float = 30.0,
                 sleep: Callable[[float], None] = time.sleep,
                 jitter: Callable[[], float] = lambda: 0.5 + random.random()):
        super().__init__(models, ledger, budget)
        self._runtime = runtime
        self.max_attempts = max_attempts
        self.base_delay_s = base_delay_s
        self.max_delay_s = max_delay_s
        self.sleep = sleep
        self.jitter = jitter

    @property
    def runtime(self) -> Any:
        """Created on first use, so building a RunContext never needs AWS credentials or network."""
        if self._runtime is None:
            import boto3
            from botocore.config import Config
            # botocore reads AWS_DEFAULT_REGION only; .env / Docker conventionally set AWS_REGION.
            region = self.models.region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
            self._runtime = boto3.client("bedrock-runtime", region_name=region,
                                         config=Config(retries={"total_max_attempts": 1}, read_timeout=120))
        return self._runtime

    def _with_backoff(self, op: str, **kwargs: Any) -> Any:
        for attempt in range(self.max_attempts):
            try:
                return getattr(self.runtime, op)(**kwargs)
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code")
                if code not in RETRYABLE or attempt == self.max_attempts - 1:
                    raise
                delay = min(self.base_delay_s * 2 ** attempt, self.max_delay_s) * self.jitter()
                log.warning("bedrock %s %s (attempt %d/%d); retrying in %.1fs", op, code, attempt + 1,
                            self.max_attempts, delay)
                self.sleep(delay)
        raise AssertionError("unreachable")

    def _structured(self, spec: ModelSpec, prompt: Prompt, tool: dict) -> tuple[Any, Usage]:
        name = tool["name"]
        content: list[dict] = []
        if prompt.cached_prefix:
            content += [{"text": prompt.cached_prefix}, {"cachePoint": {"type": "default"}}]
        content.append({"text": prompt.text})
        request: dict[str, Any] = {
            "modelId": spec.id,
            "messages": [{"role": "user", "content": content}],
            "inferenceConfig": {"maxTokens": spec.max_output_tokens},
            "toolConfig": {
                "tools": [{"toolSpec": {"name": name, "description": tool["description"],
                                        "inputSchema": {"json": tool["schema"]}}}],
                "toolChoice": {"tool": {"name": name}} if spec.tool_choice == "tool" else {"auto": {}},
            },
        }
        if prompt.system:
            request["system"] = [{"text": prompt.system}]
        resp = self._with_backoff("converse", **request)
        u = resp.get("usage", {})
        usage = Usage(u.get("inputTokens", 0), u.get("outputTokens", 0), u.get("cacheReadInputTokens", 0),
                      u.get("cacheWriteInputTokens", 0))
        blocks = resp.get("output", {}).get("message", {}).get("content", [])
        payload = next((b["toolUse"]["input"] for b in blocks
                        if "toolUse" in b and b["toolUse"].get("name") == name), None)
        if payload is None:
            log.warning("bedrock %s: no %s tool call (stopReason=%s)", spec.id, name, resp.get("stopReason"))
        return payload, usage

    def _embed_one(self, spec: ModelSpec, text: str) -> tuple[list[float], Usage]:
        body = {"inputText": text, "dimensions": EMBED_DIMS, "normalize": True}
        resp = self._with_backoff("invoke_model", modelId=spec.id, body=json.dumps(body),
                                  contentType="application/json", accept="application/json")
        data = json.loads(resp["body"].read())
        return data["embedding"], Usage(data.get("inputTextTokenCount", 0))

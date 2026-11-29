"""LLM client: ledger row per call, prompt-hash cache, budget guard, Bedrock request shape and backoff.
Everything runs offline: FakeClient, or BedrockClient over a stub runtime."""
import dataclasses
import json
import math
from datetime import UTC, datetime

import pytest
from botocore.exceptions import ClientError
from pydantic import BaseModel

from jobhunt.config import ConfigError, ModelsConfig, ModelSpec, load_all
from jobhunt.core.contracts import ScoreResult
from jobhunt.llm.budget import Budget, BudgetExceeded, cost_usd, daily_totals
from jobhunt.llm.client import BedrockClient, FakeClient, Prompt, StructuredOutputError, Usage, make_llm, tool_spec
from jobhunt.storage.repos import LedgerRepo

MODELS = ModelsConfig(
    scoring=ModelSpec(id="global.test-haiku", input_per_m=1.0, output_per_m=5.0, cache_read_per_m=0.1),
    drafting=ModelSpec(id="global.test-sonnet", input_per_m=3.0, output_per_m=15.0, cache_read_per_m=0.3),
    embedding=ModelSpec(id="amazon.titan-embed-text-v2:0", input_per_m=0.02),
)


class Echo(BaseModel):
    answer: str


@pytest.fixture
def ledger(db, clock):
    with db.session() as s:
        yield LedgerRepo(s, clock)


def fake(ledger, clock, cap=1.0, responses=None) -> FakeClient:
    return FakeClient(MODELS, ledger, Budget(ledger, cap, clock), responses={"Echo": {"answer": "hi"}, **(responses or {})})


def all_calls(ledger):
    return ledger.calls_since(datetime(2000, 1, 1, tzinfo=UTC))


def test_cost_math():
    spec = MODELS.scoring
    assert cost_usd(spec, Usage(1000, 200, cache_read_tokens=500)) == pytest.approx(0.00205)
    assert cost_usd(spec, Usage(0, 0, cache_write_tokens=1000)) == pytest.approx(0.00125)   # default: 1.25 × input
    priced = spec.model_copy(update={"cache_write_per_m": 2.0})
    assert cost_usd(priced, Usage(0, 0, cache_write_tokens=1000)) == pytest.approx(0.002)


def test_call_writes_ledger_row_with_cost(ledger, clock):
    out = fake(ledger, clock).structured("scoring", "Say hi", Echo)
    assert out == Echo(answer="hi")
    [row] = all_calls(ledger)
    assert (row.purpose, row.model, row.cached) == ("score", "global.test-haiku", False)
    assert row.input_tokens > 0 and row.output_tokens > 0 and len(row.prompt_hash) == 64
    assert row.cost_usd == pytest.approx(cost_usd(MODELS.scoring, Usage(row.input_tokens, row.output_tokens)))
    assert row.cost_usd > 0


def test_cache_hit_costs_zero_and_skips_the_provider(ledger, clock):
    llm = fake(ledger, clock)
    first = llm.structured("scoring", "Say hi", Echo)
    second = llm.structured("scoring", "Say hi", Echo)
    assert first == second and len(llm.calls) == 1
    miss, hit = all_calls(ledger)
    assert miss.prompt_hash == hit.prompt_hash
    assert (hit.cached, hit.cost_usd, hit.input_tokens, hit.output_tokens) == (True, 0.0, 0, 0)
    llm.structured("scoring", Prompt(text="Say hi", system="be brief"), Echo)    # any change is a miss
    assert len(llm.calls) == 2


def test_invalid_output_is_ledgered_but_never_cached(ledger, clock):
    llm = fake(ledger, clock, responses={"Echo": {"wrong": 1}})
    for _ in range(2):
        with pytest.raises(StructuredOutputError):
            llm.structured("scoring", "Say hi", Echo)
    assert len(llm.calls) == 2                        # retried for real, not served from cache
    assert all(not c.cached and c.cost_usd > 0 for c in all_calls(ledger))


def test_budget_guard_stops_before_the_call(ledger, clock):
    llm = fake(ledger, clock, cap=0.0)
    with pytest.raises(BudgetExceeded, match="daily cap"):
        llm.structured("scoring", "Say hi", Echo)
    assert llm.calls == [] and all_calls(ledger) == []


def test_cache_hits_still_work_once_the_budget_is_spent(ledger, clock):
    llm = fake(ledger, clock, cap=1.0)
    llm.structured("scoring", "Say hi", Echo)
    llm.budget.daily_cap_usd = 0.0
    assert llm.structured("scoring", "Say hi", Echo) == Echo(answer="hi")
    with pytest.raises(BudgetExceeded):
        llm.structured("scoring", "Something new", Echo)


def test_today_spend_counts_only_the_local_day(ledger, clock):
    budget = Budget(ledger, 0.5, clock)
    clock.advance(days=-1)
    ledger.record(purpose="score", model="m", cost_usd=0.4, prompt_hash="old")
    clock.advance(days=1, hours=-7)                  # 00:30 IST today = 19:00 UTC yesterday
    ledger.record(purpose="score", model="m", cost_usd=0.1, prompt_hash="new")
    assert budget.today_spend() == pytest.approx(0.1)
    assert budget.can_spend(0.39) and not budget.can_spend(0.41)


def test_daily_totals_group_by_local_day(ledger, clock):
    ledger.record(purpose="score", model="m", input_tokens=10, cost_usd=0.2, prompt_hash="a")
    ledger.record(purpose="score", model="m", cost_usd=0.0, prompt_hash="a", cached=True)
    clock.advance(days=-1)
    ledger.record(purpose="embed", model="e", input_tokens=4, cost_usd=0.01, prompt_hash="b")
    days = daily_totals(all_calls(ledger), clock.now().tzinfo)
    assert [(d.day.isoformat(), d.purpose, d.calls, d.cached, d.cost_usd) for d in days] == [
        ("2026-11-29", "embed", 1, 0, 0.01), ("2026-11-30", "score", 2, 1, 0.2)]


def test_embeddings_are_deterministic_normalized_and_cached(ledger, clock):
    llm = fake(ledger, clock)
    a, b = llm.embed(["deep learning", "causal inference"])
    assert len(a) == 512 and math.isclose(sum(x * x for x in a), 1.0) and a != b
    assert llm.embed(["deep learning"]) == [a]
    assert [(c.purpose, c.cached) for c in all_calls(ledger)] == [("embed", False), ("embed", False), ("embed", True)]


def test_fake_has_a_valid_default_score_result(ledger, clock):
    out = FakeClient(MODELS, ledger, Budget(ledger, 1.0, clock)).structured("scoring", "jd", ScoreResult)
    assert isinstance(out, ScoreResult)


def test_tool_spec_inlines_refs():
    spec = tool_spec(ScoreResult)
    assert spec["name"] == "ScoreResult"
    text = json.dumps(spec["schema"])
    assert "$ref" not in text and "$defs" not in text and '"importance"' in text


# --- Bedrock over a stub runtime -------------------------------------------------------------------

def throttled() -> ClientError:
    return ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "Converse")


class StubRuntime:
    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    def converse(self, **kwargs):
        self.requests.append(kwargs)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def invoke_model(self, **kwargs):
        self.requests.append(kwargs)
        return self.responses.pop(0)


def tool_reply(payload, **usage):
    return {"output": {"message": {"role": "assistant", "content": [
                {"toolUse": {"toolUseId": "t1", "name": "Echo", "input": payload}}]}},
            "stopReason": "tool_use",
            "usage": {"inputTokens": 1200, "outputTokens": 80, **usage}}


def bedrock(ledger, clock, runtime, sleeps=None) -> BedrockClient:
    return BedrockClient(MODELS, ledger, Budget(ledger, 1.0, clock), runtime=runtime,
                         sleep=(sleeps if sleeps is not None else []).append, jitter=lambda: 1.0)


def test_bedrock_request_shape_and_priced_usage(ledger, clock):
    rt = StubRuntime(tool_reply({"answer": "hi"}, cacheReadInputTokens=3000, cacheWriteInputTokens=0))
    out = bedrock(ledger, clock, rt).structured(
        "scoring", Prompt(system="You score jobs.", cached_prefix="RUBRIC", text="JD text"), Echo)
    assert out == Echo(answer="hi")
    [req] = rt.requests
    assert req["modelId"] == "global.test-haiku"
    assert req["system"] == [{"text": "You score jobs."}]
    assert req["messages"][0]["content"] == [{"text": "RUBRIC"}, {"cachePoint": {"type": "default"}}, {"text": "JD text"}]
    tool = req["toolConfig"]["tools"][0]["toolSpec"]
    assert tool["name"] == "Echo" and tool["inputSchema"]["json"]["required"] == ["answer"]
    assert req["toolConfig"]["toolChoice"] == {"tool": {"name": "Echo"}}
    [row] = all_calls(ledger)
    assert (row.input_tokens, row.output_tokens, row.cache_read_tokens) == (1200, 80, 3000)
    assert row.cost_usd == pytest.approx((1200 * 1.0 + 80 * 5.0 + 3000 * 0.1) / 1e6)


def test_bedrock_auto_tool_choice_for_models_that_reject_forcing(ledger, clock):
    models = MODELS.model_copy(update={"drafting": MODELS.drafting.model_copy(update={"tool_choice": "auto"})})
    rt = StubRuntime(tool_reply({"answer": "hi"}))
    BedrockClient(models, ledger, Budget(ledger, 1.0, clock), runtime=rt).structured("drafting", "x", Echo)
    assert rt.requests[0]["toolConfig"]["toolChoice"] == {"auto": {}}


def test_bedrock_backs_off_on_throttling(ledger, clock):
    sleeps = []
    rt = StubRuntime(throttled(), throttled(), tool_reply({"answer": "hi"}))
    assert bedrock(ledger, clock, rt, sleeps).structured("scoring", "x", Echo).answer == "hi"
    assert len(rt.requests) == 3 and sleeps == [1.0, 2.0]
    assert len(all_calls(ledger)) == 1                 # one billed call, not three


def test_bedrock_gives_up_and_never_retries_other_errors(ledger, clock):
    llm = bedrock(ledger, clock, StubRuntime(*[throttled()] * 10))
    with pytest.raises(ClientError, match="Throttling"):
        llm.structured("scoring", "x", Echo)
    denied = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "Converse")
    rt = StubRuntime(denied)
    with pytest.raises(ClientError, match="AccessDenied"):
        bedrock(ledger, clock, rt).structured("scoring", "x", Echo)
    assert len(rt.requests) == 1 and all_calls(ledger) == []


def test_bedrock_text_instead_of_tool_use_is_an_error_but_still_billed(ledger, clock):
    reply = {"output": {"message": {"content": [{"text": "I think..."}]}}, "stopReason": "end_turn",
             "usage": {"inputTokens": 50, "outputTokens": 10}}
    with pytest.raises(StructuredOutputError):
        bedrock(ledger, clock, StubRuntime(reply)).structured("scoring", "x", Echo)
    assert all_calls(ledger)[0].cost_usd > 0


def test_bedrock_titan_embedding(ledger, clock):
    class Body:
        def read(self):
            return json.dumps({"embedding": [0.6, 0.8], "inputTextTokenCount": 7}).encode()
    rt = StubRuntime({"body": Body()})
    assert bedrock(ledger, clock, rt).embed(["hello"]) == [[0.6, 0.8]]
    body = json.loads(rt.requests[0]["body"])
    assert body == {"inputText": "hello", "dimensions": 512, "normalize": True}
    [row] = all_calls(ledger)
    assert row.purpose == "embed" and row.cost_usd == pytest.approx(7 * 0.02 / 1e6)


def test_make_llm_is_keyed_by_models_yaml(root, ledger, clock):
    cfg = load_all(root / "config")
    budget = Budget(ledger, 1.0, clock)
    assert isinstance(make_llm(cfg, ledger, budget), BedrockClient)          # lazy: no AWS call yet
    assert isinstance(make_llm(cfg, ledger, budget, dry_run=True), FakeClient)
    bad = dataclasses.replace(cfg, models=cfg.models.model_copy(update={"provider": "openia"}))
    with pytest.raises(ConfigError, match="openia"):
        make_llm(bad, ledger, budget)


def test_ledger_timestamps_follow_the_clock(ledger, clock):
    fake(ledger, clock).structured("scoring", "Say hi", Echo)
    ts = all_calls(ledger)[0].ts
    assert ts == clock.now() and ts.tzinfo == UTC


def test_bedrock_region_comes_from_models_yaml_or_aws_region(ledger, clock, monkeypatch):
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    budget = Budget(ledger, 1.0, clock)
    assert BedrockClient(MODELS, ledger, budget).runtime.meta.region_name == "ap-south-1"
    pinned = MODELS.model_copy(update={"region": "us-east-1"})
    assert BedrockClient(pinned, ledger, budget).runtime.meta.region_name == "us-east-1"

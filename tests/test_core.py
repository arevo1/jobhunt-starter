"""Core contracts, registry and stage runner."""
import pytest
from pydantic import ValidationError

from jobhunt.core import registry
from jobhunt.core.contracts import ScoreResult, TailorRequest
from jobhunt.core.stage import RunContext, StageResult, run_pipeline
from jobhunt.resume import plugins  # noqa: F401
from jobhunt.resume.bank import Bank
from jobhunt.resume.engine import check_bank_vocabulary


def test_registry_rejects_duplicates_and_explains_unknowns():
    @registry.register("test_kind", "a")
    class A: ...
    with pytest.raises(ValueError):
        registry.register("test_kind", "a")(A)
    with pytest.raises(KeyError, match="registered: \\['a'\\]"):
        registry.get("test_kind", "b")


def test_every_configured_plugin_exists(settings):
    for kind, names in [("transform", settings.transforms), ("validator", settings.validators),
                        ("drop_step", settings.drop_steps), ("renderer", settings.renderers)]:
        for n in names:
            registry.get(kind, n)


def test_stage_runner_records_failures_and_keeps_going():
    @registry.register("stage", "t_ok")
    class Ok:
        name = "t_ok"
        def run(self, ctx): return StageResult(stage=self.name, processed=1)

    @registry.register("stage", "t_fail")
    class Fail:
        name = "t_fail"
        def run(self, ctx): raise RuntimeError("boom")

    ctx = RunContext(run_id="r1", config=None)
    results = run_pipeline(ctx, ["t_fail", "t_ok"])
    assert [r.stage for r in results] == ["t_fail", "t_ok"]
    assert results[0].errors == ["RuntimeError: boom"] and results[1].ok
    assert len(run_pipeline(ctx, ["t_fail", "t_ok"], stop_on_error=True)) == 1


def test_score_result_caps_must_haves():
    kws = [{"term": f"t{i}", "importance": "must"} for i in range(7)]
    with pytest.raises(ValidationError, match="at most 6"):
        ScoreResult(llm_score=80, decision="APPLY", archetype_mix={"dl": 1.0}, jd_keywords=kws,
                    remote_eligible_from_india="yes")


def test_legacy_single_archetype_becomes_mix():
    req = TailorRequest.model_validate({"job_title": "x", "archetype": "dl", "jd_keywords": []})
    assert req.archetype_mix == {"dl": 1.0}


def test_bank_rejects_unknown_keys_and_tags(bank, vocab):
    data = bank.model_dump()
    data["headline"] = "typo'd section"
    with pytest.raises(ValidationError):
        Bank.model_validate(data)
    bad = bank.model_copy(deep=True)
    bad.experience[0].projects[0].bullets[0].tags.append("deep_learnin")
    with pytest.raises(ValueError, match="deep_learnin"):
        check_bank_vocabulary(bad, vocab)

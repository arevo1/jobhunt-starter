"""The truthfulness gate must catch anything that didn't come from the bank."""
import pytest

from jobhunt.resume.transforms import TransformContext, TransformPipeline
from jobhunt.resume.validate import ResumeValidationError, ValidationContext, run_validators


def ctx_for(result, bank, settings, vocab):
    from jobhunt.core.contracts import TailorRequest  # noqa: F401
    from jobhunt.resume.matching import JDProfile
    from tests.conftest import request_from
    jd = JDProfile.build(request_from("dl_remote_mle"), vocab, {"must": 3, "nice": 1})
    return ValidationContext(bank, TransformPipeline(settings.transforms), TransformContext(vocab, jd))


def test_clean_output_passes(run, bank, settings, vocab):
    r = run("dl_remote_mle")
    run_validators(settings.validators, r.doc, ctx_for(r, bank, settings, vocab))


def test_invented_number_is_caught(run, bank, settings, vocab):
    r = run("dl_remote_mle")
    doc = r.doc.model_copy(deep=True)
    line = doc.experience[0].projects[0].bullets[0]
    line.text = line.text.rstrip(".") + ", improving accuracy by 99%."
    with pytest.raises(ResumeValidationError, match=r"numbers not in the bank: \['99'\]"):
        run_validators(settings.validators, doc, ctx_for(r, bank, settings, vocab))


def test_reworded_frozen_summary_is_caught(run, bank, settings, vocab):
    r = run("dl_remote_mle")
    doc = r.doc.model_copy(deep=True)
    doc.summary[0].text = doc.summary[0].text.replace("Data science professional", "Seasoned data scientist")
    with pytest.raises(ResumeValidationError, match=r"\[summary:summary:0\] text differs"):
        run_validators(settings.validators, doc, ctx_for(r, bank, settings, vocab))


def test_changed_designation_is_caught(run, bank, settings, vocab):
    r = run("dl_remote_mle")
    doc = r.doc.model_copy(deep=True)
    doc.experience[0].designation = "Lead Data Scientist"
    with pytest.raises(ResumeValidationError, match="frozen field changed"):
        run_validators(settings.validators, doc, ctx_for(r, bank, settings, vocab))

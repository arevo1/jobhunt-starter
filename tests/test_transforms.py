import pytest

from jobhunt.core.contracts import TailorRequest
from jobhunt.resume.matching import JDProfile
from jobhunt.resume.transforms import embolden, substitute


def jd(vocab, *terms, importance="must"):
    req = TailorRequest(job_title="t", jd_keywords=[{"term": t, "importance": importance} for t in terms])
    return JDProfile.build(req, vocab, {"must": 3, "nice": 1})


@pytest.mark.parametrize("text, terms, expected", [
    ("Owned end-to-end MMM backend.", ["media mix modeling"], "Owned end-to-end media mix modeling backend."),
    ("MMM pipeline scaled.", ["media mix modeling"], "Media mix modeling pipeline scaled."),      # sentence case
    ("Built an MMM model.", ["media mix modeling"], "Built a media mix modeling model."),          # a/an fixed
    ("Ran MMMs weekly.", ["media mix modeling"], "Ran MMMs weekly."),                              # word boundary
    ("Used media mix modeling and MMM.", ["media mix modeling"], "Used media mix modeling and MMM."),  # already JD wording
    ("LightGBM, XG Boost", ["XGBoost"], "LightGBM, XGBoost"),                                      # true synonym
    ("Ran test-control lift analysis.", ["experimentation"], "Ran test-control lift analysis."),  # match-only: never written
    ("Gradient Boosting (LightGBM/XGBoost)", ["LightGBM"], "Gradient Boosting (LightGBM/XGBoost)"),
])
def test_substitute(vocab, text, terms, expected):
    assert substitute(text, vocab, jd(vocab, *terms).jd_form) == expected


def test_lightgbm_never_becomes_xgboost(vocab):
    assert "XGBoost" not in substitute("Tuned LightGBM.", vocab, jd(vocab, "XGBoost").jd_form)


def test_embolden_first_mention_only(vocab):
    out = embolden("PyTorch and PyTorch", jd(vocab, "PyTorch").must, vocab)
    assert out == "**PyTorch** and PyTorch"


def test_embolden_prefers_true_synonym_over_match_only(vocab):
    out = embolden("A deep learning model with a neural network", jd(vocab, "deep learning").must, vocab)
    assert out.startswith("A **deep learning** model")

"""Per-bullet framing choice: keyword fit first, archetype mix only breaks ties."""
import pytest

from jobhunt.core.contracts import TailorRequest
from jobhunt.resume.bank import Bullet
from jobhunt.resume.matching import JDProfile
from jobhunt.resume.selection import Relevance
from jobhunt.resume.settings import Weights

BULLET = Bullet(id="t1", text="Built a model.", variants={
    "dl": "Built a deep learning model.",
    "causal": "Built a causal inference model.",
})


def chosen(vocab, terms, mix=None):
    req = TailorRequest(job_title="t", archetype_mix=mix or {},
                        jd_keywords=[{"term": t, "importance": "must"} for t in terms])
    rel = Relevance(vocab, JDProfile.build(req, vocab, {"must": 3, "nice": 1}), Weights())
    return rel.bullet_text(BULLET)[0]


@pytest.mark.parametrize("terms, mix, expected", [
    (["deep learning"], None, "dl"),
    (["causal inference"], None, "causal"),
    (["deep learning", "causal inference"], {"causal": 0.6, "dl": 0.4}, "causal"),   # tie → mix order
    (["Kubernetes"], {"dl": 0.7, "causal": 0.3}, "dl"),                              # no fit → mix order
    (["Kubernetes"], None, "default"),                                               # no fit, no mix → default
])
def test_variant_choice(vocab, terms, mix, expected):
    assert chosen(vocab, terms, mix) == expected

"""Golden-file tests: any change to selection, wording, layout or reports shows up as a diff here.

If a diff is intended (a fix or feature), regenerate and review it like code:
    UPDATE_GOLDEN=1 pytest tests/test_golden.py && git diff tests/golden
"""
import os
import shutil
from pathlib import Path

import pytest

GOLDEN = Path(__file__).parent / "golden"
CASES = {"dl": "dl_remote_mle", "causal": "causal_marketing_science", "hybrid": "hybrid_causal_dl"}
FILES = ["resume.typ", "resume.md", "report.json"]


@pytest.mark.parametrize("case", sorted(CASES))
def test_golden(case, run):
    result = run(CASES[case])
    out_dir = result.outputs["report"].parent
    if os.environ.get("UPDATE_GOLDEN"):
        (GOLDEN / case).mkdir(parents=True, exist_ok=True)
        for f in FILES:
            shutil.copy(out_dir / f, GOLDEN / case / f)
        pytest.skip("golden files updated")
    for f in FILES:
        expected = (GOLDEN / case / f).read_text(encoding="utf-8")
        actual = (out_dir / f).read_text(encoding="utf-8")
        assert actual == expected, f"{case}/{f} changed; if intended, run UPDATE_GOLDEN=1 and review the diff"
    assert result.pages <= 2

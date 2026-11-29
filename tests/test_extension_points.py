"""Architecture guard: new behaviour must be addable as plugins + config only, with no engine edits.
If this test breaks, someone hard-coded something that should have stayed pluggable."""
from jobhunt.core.registry import register
from jobhunt.resume.render.base import RenderResult

CALLS = {"validator": 0}


@register("transform", "test_expand_mmm_once")
class ExpandMMMOnce:
    name = "test_expand_mmm_once"
    applies_to = frozenset({"bullet"})
    changes_words = True

    def apply(self, text, kind, ctx):
        return text.replace("MMM", "MMM (marketing mix modeling)", 1)


@register("validator", "test_counting_validator")
class CountingValidator:
    name = "test_counting_validator"

    def check(self, doc, ctx):
        CALLS["validator"] += 1
        return []


@register("drop_step", "test_drop_achievements_first")
class DropAchievementsFirst:
    name = "test_drop_achievements_first"

    def apply(self, state, rel, layout):
        for op in state.plan:
            for pp in op.projects:
                if pp.project.pinned:
                    op.projects.remove(pp)
                    return f"dropped {pp.project.id}"
        return None


@register("renderer", "test_plaintext")
class PlainText:
    name = "test_plaintext"
    measures_pages = False

    def __init__(self, settings, root):
        pass

    def render(self, doc, out_dir):
        path = out_dir / "resume.txt"
        path.write_text("\n".join(ln.plain for ln in doc.lines()), encoding="utf-8")
        return RenderResult(paths={"txt": path})


def test_plugins_added_by_config_only(run, settings):
    custom = settings.model_copy(update={
        "transforms": ["test_expand_mmm_once", *settings.transforms],
        "validators": [*settings.validators, "test_counting_validator"],
        "drop_steps": ["test_drop_achievements_first", *settings.drop_steps],
        "renderers": [*settings.renderers, "test_plaintext"],
    })
    r = run("causal_marketing_science", max_pages=1, settings=custom)
    text = r.outputs["txt"].read_text(encoding="utf-8")
    assert "MMM (media mix modeling)" in text            # new transform ran; synonym swap then used the JD's wording
    assert CALLS["validator"] >= 1                       # new validator ran on every build
    assert r.report["dropped_for_space"][0] == "dropped zs_achievements"   # new drop step ran first
    assert r.pages == 1

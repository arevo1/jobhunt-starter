# Extending jobhunt

Every change follows the same loop (SPEC §10): **failing test → change one extension point → `make check` → review golden diffs → CHANGELOG (+ ADR if a rule/contract/default changed).**

Plugins register themselves with `@register(kind, name)` and are switched on by listing the name in config. Built-in plugin modules are imported in `src/jobhunt/resume/plugins.py` (resume) and `src/jobhunt/plugins.py` (everything else). A new module needs one import line there.

---

## Content and vocabulary (no code)

**Add a synonym or skill.** Edit `config/aliases.yaml`:
- `forms`: true synonyms that may be swapped into your text ("AWS Bedrock" ↔ "Amazon Bedrock").
- `match_only`: terms that count as evidence but are never written ("experimentation" for test-control work).
- `substitute: false`: match only, never rewrite (anything where a swap would overclaim, e.g. LightGBM ≠ XGBoost).

Then add a case to `tests/test_transforms.py` if the term could be swapped.

**Add work to the bank.** Add a project under the right organisation in `config/resume_bank.yaml`. Put the opening context bullet first (it's the project's lead). Add `tags` only for concepts the text doesn't literally name. Every number must already be in the text. Then run `make golden` and review the diff.

**Add an alternate framing.** Add `variants: {dl: "...", causal: "..."}` to a bullet, in your own words, with the same facts and numbers. The engine picks whichever framing best fits each posting.

**Tune behaviour.** Use `config/resume.yaml`: page budget, weights, competencies count, style, plugin order. Then run `make golden` and review the diff.

---

## Resume engine plugins

**Transform** (changes how a line reads). Example: expand an acronym the first time it appears.
```python
# src/jobhunt/resume/transforms_extra.py   (+ import it in resume/plugins.py)
from jobhunt.core.registry import register

@register("transform", "expand_mmm_once")
class ExpandMMMOnce:
    name = "expand_mmm_once"
    applies_to = frozenset({"bullet"})        # never frozen kinds unless intended
    changes_words = True                      # validators replay word-changing transforms

    def apply(self, text, kind, ctx):
        return text.replace("MMM", "MMM (marketing mix modeling)", 1)
```
Add `expand_mmm_once` to `transforms:` in `config/resume.yaml`, then add a test.

**Validator** (a new truthfulness or quality rule). Return error strings; any error stops the build.
```python
@register("validator", "max_bullet_length")
class MaxBulletLength:
    name = "max_bullet_length"
    def check(self, doc, ctx):
        return [f"[bullet:{ln.source_id}] longer than 330 chars"
                for ln in doc.lines() if ln.kind == "bullet" and len(ln.plain) > 330]
```

**Drop step** (a new way to save space when over the page budget). Return a note if you dropped something, else `None`.
```python
@register("drop_step", "drop_achievements_block")
class DropAchievements:
    name = "drop_achievements_block"
    def apply(self, state, rel, layout):
        for op in state.plan:
            for pp in op.projects:
                if pp.project.pinned:
                    op.projects.remove(pp)
                    return f"dropped {pp.project.id}"
        return None
```
Its position in `drop_steps:` decides when it runs.

**Renderer** (a new output format). Renderers only lay out a `ResumeDoc`; they never decide content.
```python
# src/jobhunt/resume/render/docx.py   (+ import it in resume/render/__init__.py)
from jobhunt.core.registry import register
from .base import RenderResult

@register("renderer", "docx")
class DocxRenderer:
    name = "docx"
    measures_pages = False
    def __init__(self, settings, root): ...
    def render(self, doc, out_dir) -> RenderResult:
        ...  # python-docx: doc.summary, doc.experience[*].projects[*].bullets, doc.skills, ...
        return RenderResult(paths={"docx": out_dir / "resume.docx"})
```

**New resume section** (e.g. Publications):
1. `resume/bank.py`: add the field (`publications: list[str] = []`).
2. `resume/doc.py`: add it to `ResumeDoc`, `lines()` and `build_doc` with a new line kind (`"publication"`).
3. `resume/validate.py`: teach `ValidationContext.originals()` the new kind.
4. Every renderer: add the block.
5. Add a test, then run `make golden`.

---

## Pipeline plugins (after the build prompts)

**Job source:** `sources/<name>.py` with `@register("source", "<name>")` implementing `fetch(query, location, hours_old, limit) -> list[RawJob]`. Add the name to `search_sources` in `profile.yaml`. Test with fixture responses; tests never hit the network.
```python
# src/jobhunt/sources/myboard.py   (+ import it in src/jobhunt/plugins.py)
from jobhunt.core.contracts import RawJob
from jobhunt.core.registry import register
from .base import SourceDeps, get_json, html_to_text

@register("source", "myboard")
class MyBoard:
    name = "myboard"
    remote_only = True          # each query once, location=None (skipped if search.remote_global is off)
    min_interval_s = 2.0        # gap between this board's requests; the stage adds jitter

    def __init__(self, deps: SourceDeps):     # deps.http (httpx.Client), deps.clock, deps.throttle
        self.deps = deps

    def fetch(self, query, location, hours_old, limit) -> list[RawJob]:
        data = get_json(self.deps, "https://myboard.example/api", {"q": query})   # throttled; 429 → RateLimited
        return [RawJob(source=self.name, company=j["company"], title=j["title"], url=j["url"], is_remote=True,
                       description=html_to_text(j["html"])) for j in data["jobs"]][:limit]
```
Leave a comment with the API/terms URL you checked and the date. A board that serves its whole feed in one response can subclass `FeedSource` and implement `load_feed()`. It is then fetched once per run and matched locally. Test the adapter on an `httpx.MockTransport` (see `tests/test_sources.py`). The stage handles dedupe, backoff and failure isolation, so the adapter doesn't.

**Stage:** `stages/<name>.py` with `@register("stage", "<name>")`, a `name` and `run(ctx) -> StageResult`. Get services from `ctx.services` (db, llm, clock, notifier). Insert the name into `pipeline.stages`. Stages must be idempotent: they select work by DB status, so re-runs are safe. Example: a `followups` stage that flags APPLIED jobs older than 7 days with no reply.

**Notifier:** `notify/<name>.py` with `@register("notifier", "<name>")`, a `name`, `__init__(self, deps: NotifierDeps)` (config, outputs dir, clock) and `send(subject, html, attachments) -> str | None` (attachments are `Attachment(filename, path)`; return a short "where it went" line for the run summary). Read credentials from the environment inside `send`, not `__init__`: every command builds the notifiers, only the digest sends. Add the name to `digest.notifiers` and import the module in `plugins.py`. A dry run builds only the `file` notifier, so a new channel never fires during `--dry-run`. Example: a `telegram` notifier that posts the subject plus a link-free summary and uploads the PDFs. Test it the way `tests/test_notify.py` tests email (patch the client) and `tests/test_digest.py` shows config alone is enough.

**Scoring field / contract change:** edit `ScoreResult` (or another model) in `core/contracts.py`, bump `CONTRACT_VERSION`, write an ADR, and update the prompt template, every producer/consumer and the tests in the same change.

**LLM provider:** implement the `LLMClient` protocol in `llm/<provider>.py` and add it to the factory keyed by `models.yaml`. The stages don't change.

---

## Debugging a surprising resume

1. Open `report.json`: `selected`, `dropped_for_space`, `coverage_repairs`, `must_coverage`, `variant_map`, `substitutions`, `gaps`.
2. Reproduce it with `python reference/tailor.py <jd.json> out/x`. Save the posting's keywords as `reference/jds/<case>.json`.
3. Turn it into a test: add the case to `CASES` in `tests/test_golden.py`, fix the issue, `make golden`, and review the diff.

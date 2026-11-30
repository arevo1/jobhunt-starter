# jobhunt

Personal job-search pipeline: **scrape → filter → rank → score → tailor → draft → digest**. It never auto-applies.

## Status

| Part | State |
|---|---|
| `src/jobhunt/core/` (plugin registry, stage runner, contracts) | ✅ built, tested |
| `src/jobhunt/resume/` (truthful, deterministic resume tailoring) | ✅ built, tested (golden files) |
| config, storage, LLM client, run context + `jobhunt init`/`cost`/`run` | ✅ built, tested (prompt 1) |
| sources (jobspy, remotive, remoteok, himalayas) + `scrape` stage + `jobhunt scrape`/`list`/`show` | ✅ built, tested (prompt 2) |
| filter/rank/score/tailor/draft/digest stages, notifier, Docker | 🔜 built by `PROMPTS.md`, following `SPEC.md` §10 |

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
make install          # pip install -e ".[dev]"
make check            # ruff + tests (incl. golden resume outputs)
cp .env.example .env  # AWS profile/region, SMTP
jobhunt init          # create data/jobhunt.db, validate all config, list registered plugins
python scripts/bedrock_smoke.py   # one real Haiku call -> one ledger row; `jobhunt cost` shows it
jobhunt scrape        # every source in profile.yaml search_sources -> data/jobhunt.db (re-runs report duplicates)
jobhunt list --status NEW         # then `jobhunt show <id prefix>` for one posting in full
python reference/tailor.py reference/jds/dl_remote_mle.json out/dl        # tailor to one posting
python reference/tailor.py reference/jds/hybrid_causal_dl.json out/h 1    # stress test: force 1 page
```
Outputs land in the folder you pass: `resume.pdf`, `resume.typ`, `resume.md` (`pandoc resume.md -o resume.docx` for Word), and `report.json` (which bullets were picked and why, must-have coverage, swaps, gaps).

## Where things live

| File | What it holds | You edit it when… |
|---|---|---|
| `config/resume_bank.yaml` | **content**: your verbatim resume (frozen fields + bullets) | you add or reword work |
| `config/aliases.yaml` | **vocabulary**: true synonyms vs match-only terms | a posting's wording isn't recognised |
| `config/resume.yaml` | **policy**: page budget, weights, style, plugin order | you want different behaviour, no code |
| `src/jobhunt/resume/` | the engine (one module per responsibility) | a recipe in `docs/EXTENDING.md` says so |

## Read next
- `SPEC.md`: what to build, and the architecture rules (§10) every change follows.
- `PROMPTS.md`: the 6 build prompts, plus a change-request template for after the MVP.
- `docs/EXTENDING.md`: step-by-step recipes for every kind of change.
- `DECISIONS.md`: why things are the way they are. `CHANGELOG.md`: what changed.

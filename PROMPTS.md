# MVP Build — 6 Prompts for the Coding Agent

**How to use:** paste one prompt at a time. Don't send the next until its "Done when" checks pass on your machine. Start each prompt in a fresh session if context gets long. SPEC.md is the source of truth, and §10 (architecture rules) applies to every prompt.

**The kit already contains** `src/jobhunt/core/` (plugin registry, stage runner, contracts) and `src/jobhunt/resume/` (the complete resume engine), with 33 passing tests. The prompts build everything else *around* them; they never rewrite them. Golden tests must stay green throughout.

**Before Prompt 1 (your homework, ~1 hr):**
- `config/resume_bank.yaml` is already built word-for-word from your current resume. Write up the PENDING items listed at the bottom of that file (LSTM engagement, Meridian, anomaly pipeline, KDA, rare-disease prediction) as projects under the right organisation. Add `variants` only where you want an alternate framing. Then run `UPDATE_GOLDEN=1 pytest tests/test_golden.py` and review the diff: your new content will change the example outputs, which is expected.
- Enable Bedrock model access (Haiku 4.5, Sonnet, Titan Embed v2) and note the **global** inference profile IDs.
- Create a Gmail app password for SMTP.

**Paste this at the top of every prompt** (or keep it in CLAUDE.md):
```
Rules: follow SPEC.md §10. New behaviour = new module registered as a plugin + one config entry.
Do not edit src/jobhunt/core/ or src/jobhunt/resume/ unless this prompt says so; if you think you must,
stop and propose an ADR instead. Write tests first. Finish with `make check` green and a CHANGELOG line.
```

---

## Prompt 1 — Foundation: config, storage, LLM client, run context

```
Read SPEC.md fully (especially §4 and §10) and README.md before writing code. Run `pytest` first: all 33 tests must pass before and after your change.

Build the foundation around the existing core:
1. Add deps to pyproject (sqlmodel, typer, boto3, httpx, jinja2) and a Makefile: install, check (ruff + pytest), test, run, dry-run. Add .env.example and .gitignore (data/, .env).
2. src/jobhunt/config.py: Pydantic models (extra="forbid") for profile.yaml and models.yaml exactly as in SPEC §6, plus a load_all() that also loads resume.yaml via jobhunt.resume.settings and validates that every plugin name in config resolves in jobhunt.core.registry. Ship example profile.yaml/models.yaml.
3. src/jobhunt/storage/: db.py (engine, session), models.py (all SQLModel tables from SPEC §5 incl. StatusEvent), repos.py (JobRepo, ScoreRepo, DraftRepo, LedgerRepo — the only code that issues queries) with set_status(job, new, note) writing a StatusEvent.
4. src/jobhunt/llm/: client.py with an LLMClient Protocol (structured(model_key, prompt, schema) and embed(texts)), BedrockClient (Converse API, tool schema from the Pydantic model, backoff on throttling, prompt-hash cache, ledger row per call with cost from models.yaml) and FakeClient (deterministic canned outputs). A make_llm(config) factory keyed by models.yaml. budget.py: today_spend(), can_spend(estimate).
5. src/jobhunt/plugins.py importing every built-in plugin module, and src/jobhunt/cli.py (Typer) with `jobhunt init` (create DB, load_all(), print a summary incl. registered plugins) and `jobhunt cost`. The CLI builds a RunContext (jobhunt.core.stage) with services {"db", "llm", "clock", "notifier"} and writes data/runs/<run_id>/manifest.json (git commit, version, config hashes).
6. Tests: config validation incl. an unknown plugin name failing loudly, the budget guard, cache hit path (cost 0), ledger writes, manifest contents — all with FakeClient and a temp SQLite file.

Don't implement any pipeline stages yet.
```
**Done when:** `make check` is green (33 old + new tests), `jobhunt init` passes, and a single real Haiku call via a tiny script writes a ledger row with a sane cost.

---

## Prompt 2 — Sources + scrape stage

```
Re-read SPEC §7 "Scrape" and §10. Sources are plugins.
1. src/jobhunt/sources/base.py: Source Protocol (name, fetch(query, location, hours_old, limit) -> list[RawJob]) using RawJob from jobhunt.core.contracts, plus normalize_to_job() and the Job.id hash from SPEC §5.
2. One module per source, each @register("source", ...): jobspy (python-jobspy; profile.search.queries × india_locations for linkedin, indeed with country_indeed="India", glassdoor, google; add naukri if JobSpy supports it), remotive, remoteok, himalayas (httpx; verify each current endpoint/terms first and leave a comment with the URL you verified; is_remote=True).
3. src/jobhunt/stages/scrape.py, @register("stage", "scrape"): run every source listed in profile.yaml search_sources, normalize, upsert through JobRepo (never overwrite an existing job's status), rate-limit with jitter, back off on 429, isolate failures per source and per query; StageResult.notes holds fetched/new/duplicate per source.
4. CLI: `jobhunt scrape`, `jobhunt list`, `jobhunt show` (via run_pipeline(ctx, ["scrape"]) for the stage).
5. Tests: id normalization, dedupe, one failing source not stopping others, and a test proving a new source is picked up purely by registration + config (a dummy source in the test).
```
**Done when:** a real `jobhunt scrape` loads 100+ jobs, a second run reports mostly duplicates, and one broken source doesn't stop the others.

---

## Prompt 3 — Filter → rank → score stages

```
Re-read SPEC §7 "Filter", "Rank", "Score", "Budget" and §10. Each step is its own stage plugin.
1. stages/filter.py ("filter"): all rules from profile.filters as small pure functions in a list (one function per rule, so new rules are one function), incl. a years-of-experience parser ("5+ years", "3-5 years", "minimum of 4 years"). Set FILTERED_OUT + filter_reason.
2. stages/rank.py ("rank"): profile text from the resume bank (summary + bullet texts + skills; load it with jobhunt.resume.bank), embedded and cached by the bank's hash; embed JD[:2000] for NEW jobs; cosine sim; keep top ranking.keep_top_n_for_llm, mark the rest RANKED_OUT.
3. stages/score.py ("score"): use ScoreResult from jobhunt.core.contracts (already validates ≤6 musts and archetype_mix). Prompt in llm/prompts/score.j2 with a cached STATIC prefix (rubric weights from config, profile summary, output rules: judge remote_eligible_from_india from the JD text, archetype_mix as weights, at most 6 musts) and the JD as dynamic suffix. Compute bank_coverage in code with jobhunt.resume.matching.Vocabulary over the bank. Retry once on invalid output, then log — never write a 0. Shortlist rule from SPEC incl. bank_coverage ≥ 0.6. Respect the budget guard before every call.
4. CLI: `jobhunt filter|rank|score`, `jobhunt list --min-score`.
5. Tests: filter rules table-driven, years parser, bank_coverage, shortlist rule, budget stop — with FakeClient.
```
**Done when:** one real run scores ≤40 jobs, `jobhunt cost` shows roughly ≤$0.20 for the stage, and the top 10 by llm_score look sensible to you when you skim them.

---

## Prompt 4 — Tailor stage (wire in the existing engine)

```
Re-read SPEC §7 "Tailor" and §10. The resume engine already exists in src/jobhunt/resume/ (entry point engine.tailor, tests in tests/). DO NOT reimplement or modify it; integrate it.
1. stages/tailor.py ("tailor"): for SHORTLISTED jobs without a draft, build a TailorRequest via ScoreResult.to_tailor_request(job.title), call engine.tailor(...) with config from load_all(), write to data/outputs/{job_id}/, store paths + report fields (variant_map, must_coverage_ratio, gaps) through DraftRepo. A FitError or ResumeValidationError marks that job's StageResult error and moves on.
2. CLI: `jobhunt tailor JOB_ID`, `jobhunt tailor --all-shortlisted`.
3. Tests: the stage with a fake ScoreResult (no LLM), error isolation for one bad job, and the existing tests/test_golden.py still green.
```
**Done when:** tailoring two very different shortlisted jobs gives visibly different PDFs (≤ 2 pages) in data/outputs, every bullet traces back to your bank (report.json), and `make check` is green.

---

## Prompt 5 — Draft + digest stages, notifier, full run

```
Re-read SPEC §7 "Draft", "Digest", §8 and §10.
1. stages/draft.py ("draft"): for tailored jobs (cap max_drafts_per_day, highest score first) call the drafting model with ONLY the tailored bullets (from the stored doc/report) + JD → Pydantic {cover_note, referral_dm}, word limits enforced (retry once). Post-check: every number ⊆ numbers in the selected bullets; reject and log otherwise. Status → DRAFTED.
2. src/jobhunt/notify/base.py (Notifier Protocol: send(subject, html, attachments)) and notify/email.py (@register("notifier", "email"), SMTP from .env). In dry-run, a "file" notifier writes data/outputs/digest_{date}.html instead.
3. stages/digest.py ("digest"): Jinja2 HTML per SPEC (run summary with counts and $ spent, top-N cards with archetype mix and must-have coverage, gaps, inline cover note + DM, attached PDFs), sent through every notifier in digest.notifiers.
4. `jobhunt run [--dry-run]` = run_pipeline(ctx, profile.pipeline.stages) with a summary table from the StageResults and the run manifest. `jobhunt status JOB_ID NEW_STATUS --note`.
5. Tests: dry-run end to end with fixtures produces the digest HTML; a test that adding a dummy notifier to config makes it receive the digest without code changes.
```
**Done when:** `jobhunt run` delivers a real email with up to 5 tailored PDFs attached, and the total day cost is ≲ ₹30.

---

## Prompt 6 — Docker, schedule, eval, CI

```
Final MVP prompt.
1. Dockerfile (python:3.12-slim, uv, the `typst` wheel; fonts from assets/fonts so rendering needs no network), config/ and data/ as volumes, AWS creds via env or a mounted ~/.aws. Makefile targets: build, run, dry-run.
2. scripts/cron.example to run daily at 07:30 IST, plus README instructions for macOS launchd or Linux cron.
3. eval/evaluate.py + `jobhunt eval`: read data/labels.csv (job_id, my_relevant 0/1, my_score 0-100); report precision@10 of llm_score, Spearman vs my_score, decision agreement, and the 5 biggest disagreements with the LLM's reasons. `jobhunt label` walks unlabeled scored jobs in the terminal and appends labels.
4. CI: .github/workflows/check.yml running `make check` on every push (works even if you only use GitHub as a backup).
5. README: setup, daily workflow, cost table, and a v2 roadmap (LangGraph HITL drafting, LLM bullet-suggest transform with diff + validator, Postgres, Telegram notifier) — each roadmap item naming the extension point it uses (SPEC §10 table).
```
**Done when:** the container runs the full pipeline on schedule, CI is green, and after labelling 30 jobs `jobhunt eval` prints its metrics. Aim for precision@10 ≥ 0.7 before trusting the shortlist blindly.

---

## After the MVP: change-request template

Use this for every fix or feature once the MVP runs. It keeps changes small, tested and in the right place.

```
Change request: <one sentence: what's wrong or what you want>
Example: <job id / file / output that shows it>
Expected: <what should happen instead>

Follow SPEC.md §10 and docs/EXTENDING.md:
1. Say which extension point this belongs to (table in §10) and which files you'll touch. Wait for my OK if it touches core/, a contract, or more than one extension point.
2. Write a failing test that reproduces it.
3. Make the smallest change that passes; no drive-by refactors.
4. `make check` green. If golden files change, show me `git diff tests/golden` and explain each change.
5. Add a CHANGELOG line, and an ADR in DECISIONS.md if a contract, default or rule changed.
```

# Changelog

## [Unreleased]
- Foundation (prompt 1): strict `profile.yaml`/`models.yaml` config with `load_all()` that fails loudly on unregistered plugin names; SQLModel storage (all SPEC §5 tables, repos, `StatusEvent` on every status change); LLM client (Bedrock Converse with tool-schema structured output, throttling backoff, prompt-hash cache, ledger row per call, daily budget guard; deterministic `FakeClient`); `jobhunt init`, `jobhunt cost`, `jobhunt run [--dry-run]` with a run manifest in `data/runs/<run_id>/`; `scripts/bedrock_smoke.py` for one real Haiku call; Makefile `run`/`dry-run`; `.env.example`. 41 new tests (74 total).
- Sources + scrape (prompt 2): source plugins `jobspy` (LinkedIn, Indeed, Glassdoor, Google Jobs, Naukri for India), `remotive`, `remoteok`, `himalayas` (remote, open to India), each checked against its live API and terms on 2026-11-30. New `scrape` stage: normalises to `Job` (id hash per ADR-013); upserts without ever changing a seen job's status, and only fills in fields the stored job is missing; spaces requests with jitter and backs off on 429; isolates failures per source and per query; notes `fetched/new/duplicate` per source. New commands `jobhunt scrape`, `jobhunt list [--status] [--limit]` and `jobhunt show JOB_ID` (a unique id prefix is enough). `profile.yaml` now enables all four sources and `pipeline.stages: [scrape]`. Adds the `python-jobspy` dependency. When output is redirected (a pipe, a file, a cron log) the CLI writes UTF-8, so non-ASCII board text no longer crashes it on Windows. 50 new tests (124 total).
- Still to come: build prompts 3–6 (filter/rank/score, tailor, draft/digest/notifier, Docker, CI).

## [0.1.0] — 2026-11-30
### Added
- `core`: plugin registry, stage runner (`RunContext`, `StageResult`, `run_pipeline`), contracts (`RawJob`, `ScoreResult`, `TailorRequest`).
- `resume` engine: verbatim bank with frozen fields; organisation → project → bullet selection; per-bullet framing choice; must-have coverage protection for mixed postings; true-synonym swaps; must-have bolding; validators (bank text, frozen fields, numbers); a page-budget loop with pluggable drop steps; Typst (PDF) and Markdown renderers; `report.json` with coverage and gaps.
- Config split: `resume_bank.yaml` (content), `aliases.yaml` (vocabulary), `resume.yaml` (policy).
- 33 tests: golden outputs for DL, marketing-science and hybrid postings, plus an architecture guard proving plugins can be added by config alone.

### Known gaps
- Work not yet in the bank: LSTM engagement, Meridian (Bayesian MMM), anomaly pipeline, key driver analysis, rare-disease prediction.
- The example resumes need a human pass before sending.

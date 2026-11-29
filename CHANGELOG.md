# Changelog

## [Unreleased]
- Foundation (prompt 1): strict `profile.yaml`/`models.yaml` config with `load_all()` that fails loudly on unregistered plugin names; SQLModel storage (all SPEC §5 tables, repos, `StatusEvent` on every status change); LLM client (Bedrock Converse with tool-schema structured output, throttling backoff, prompt-hash cache, ledger row per call, daily budget guard; deterministic `FakeClient`); `jobhunt init`, `jobhunt cost`, `jobhunt run [--dry-run]` with a run manifest in `data/runs/<run_id>/`; `scripts/bedrock_smoke.py` for one real Haiku call; Makefile `run`/`dry-run`; `.env.example`. 41 new tests (74 total).
- Still to come: build prompts 2–6 (sources, stages, notifier, Docker, CI).

## [0.1.0] — 2026-11-30
### Added
- `core`: plugin registry, stage runner (`RunContext`, `StageResult`, `run_pipeline`), contracts (`RawJob`, `ScoreResult`, `TailorRequest`).
- `resume` engine: verbatim bank with frozen fields; organisation → project → bullet selection; per-bullet framing choice; must-have coverage protection for mixed postings; true-synonym swaps; must-have bolding; validators (bank text, frozen fields, numbers); a page-budget loop with pluggable drop steps; Typst (PDF) and Markdown renderers; `report.json` with coverage and gaps.
- Config split: `resume_bank.yaml` (content), `aliases.yaml` (vocabulary), `resume.yaml` (policy).
- 33 tests: golden outputs for DL, marketing-science and hybrid postings, plus an architecture guard proving plugins can be added by config alone.

### Known gaps
- Work not yet in the bank: LSTM engagement, Meridian (Bayesian MMM), anomaly pipeline, key driver analysis, rare-disease prediction.
- The example resumes need a human pass before sending.

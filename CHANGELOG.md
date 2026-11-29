# Changelog

## [Unreleased]
- Build prompts 1–6 (config, storage, LLM client, sources, stages, notifier, Docker, CI).

## [0.1.0] — 2026-11-30
### Added
- `core`: plugin registry, stage runner (`RunContext`, `StageResult`, `run_pipeline`), contracts (`RawJob`, `ScoreResult`, `TailorRequest`).
- `resume` engine: verbatim bank with frozen fields; organisation → project → bullet selection; per-bullet framing choice; must-have coverage protection for mixed postings; true-synonym swaps; must-have bolding; validators (bank text, frozen fields, numbers); a page-budget loop with pluggable drop steps; Typst (PDF) and Markdown renderers; `report.json` with coverage and gaps.
- Config split: `resume_bank.yaml` (content), `aliases.yaml` (vocabulary), `resume.yaml` (policy).
- 33 tests: golden outputs for DL, marketing-science and hybrid postings, plus an architecture guard proving plugins can be added by config alone.

### Known gaps
- Work not yet in the bank: LSTM engagement, Meridian (Bayesian MMM), anomaly pipeline, key driver analysis, rare-disease prediction.
- The example resumes need a human pass before sending.

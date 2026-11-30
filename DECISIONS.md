# Decisions (ADR log)

One entry per decision that changes a contract, a default or a rule. Newest last. Template at the bottom.

**ADR-001: Resume tailoring is deterministic; no LLM touches resume text** (2026-11-30)
The resume path is selection + true-synonym swaps + bolding over a verbatim bank. That keeps it truthful, reproducible, free and testable. LLM-suggested rewording is v2, and only as a `transform` whose output the validators check.

**ADR-002: The bank is verbatim; some fields are frozen** (2026-11-30)
The summary, organisations, designations, dates, project titles, education, achievements and positions of responsibility are copied exactly from the current resume and never rewritten. Bullets may only be selected, swapped through `forms` synonyms, or bolded. Enforced by the `bank_text`, `frozen_fields` and `numbers_subset` validators.

**ADR-003: Synonyms are split into `forms` and `match_only`, with `substitute: false` where needed** (2026-11-30)
Only true synonyms are ever written. Related terms count as evidence without being claimed: "A/B testing" is not "matched-control", and LightGBM must never become XGBoost.

**ADR-004: A custom Typst renderer replaces RenderCV** (2026-11-30)
Projects must nest under their organisation, which RenderCV can't do. The fonts are bundled, so rendering is offline. The renderer is a plugin, so DOCX or other formats can be added later.

**ADR-005: The page budget is a two-page ceiling, never a target** (2026-11-30)
With the frozen summary, a one-page limit cut core evidence (the MMM platform from a marketing-science resume). Nothing irrelevant is added to fill space, and type and margins never shrink to fit.

**ADR-006: Mixed postings are handled by coverage, not by labels** (2026-11-30)
Relevance is additive across all keywords, and each bullet's framing is chosen by its own keyword fit, with `archetype_mix` only breaking ties. Every must-have the bank can evidence keeps at least one bullet: coverage repair can exceed caps, and the last bullet covering a must-have is never dropped. Redundant bullets are dropped first.

**ADR-007: Behaviour that varies is a plugin; order comes from config** (2026-11-30)
A registry plus config-driven ordering for stages, sources, notifiers, renderers, transforms, validators and drop steps. Core never imports features. New behaviour is a new module, not an edit.

**ADR-008: Golden files gate behaviour changes** (2026-11-30)
The DL, marketing-science and hybrid outputs (`.typ`, `.md`, `report.json`) are compared byte-for-byte. Intended changes are regenerated with `make golden` and reviewed as diffs.

**ADR-009: Bedrock global inference profiles** (2026-11-30)
Structured outputs aren't supported for Haiku 4.5 through the India geographic profile. Model IDs live in `models.yaml`.

**ADR-010: Shortlist guard: ≤6 must-haves and bank coverage ≥ 0.6** (2026-11-30)
This stops keyword-stuffed postings from flattening weights, and gives a deterministic cross-check on the LLM's score.

**ADR-011: Config is split into content, vocabulary and policy** (2026-11-30)
`resume_bank.yaml` (what's true), `aliases.yaml` (how it may be worded) and `resume.yaml` (how the engine behaves) change for different reasons, so they live in different files.

**ADR-012: One LLM client base owns cache, ledger and budget; providers only make the wire call** (2026-11-30)
Context: every LLM call must be cached, costed, ledgered and budget-checked, and tests must run offline. Decision: `llm/base.py` `LedgeredClient` does the prompt-hash cache (`PromptCache`), a ledger row per call (cache hits at $0, invalid outputs billed but never cached), output validation and the budget guard (`BudgetExceeded` before any uncached call whose worst-case estimate would pass `daily_usd_cap`; "today" is the injected clock's local day). `BedrockClient` and `FakeClient` implement only `_structured`/`_embed_one`; `make_llm` picks one by `models.yaml` `provider` (`--dry-run` forces the fake). `models.yaml` gains optional keys beyond SPEC §6, all defaulted so the spec example still validates: `provider`, `region`, `cache_write_per_m` (default 1.25 × input), `max_output_tokens`, `tool_choice` (`auto` for models that reject forced tool use). `LLMCall` gains `cache_write_tokens`. Timestamps are timezone-aware, stored as UTC. Consequences: a new provider is one module plus a `PROVIDERS` entry; stages can't bypass the budget. Run wiring (clock, RunContext, manifest) lives in `runtime.py` so `cli.py` stays thin. `profile.yaml` ships with empty plugin lists, and each build prompt adds its names once the plugins exist, because `load_all` refuses unregistered names. Tests: `tests/test_config.py`, `test_storage.py`, `test_llm.py`, `test_runtime.py`.

**ADR-013: How Job.id normalises, what a re-sighting may change, and how sources are built** (2026-11-30)
Context: SPEC §5 says `id = sha1(normalized company|title|location)` but not what "normalized" means, and boards spell the same posting differently ("Hyderābād, India", "Hyderabad, Telangana, India", "Acme Pvt Ltd" vs "Acme"). LinkedIn also rate-limits detail pages, so a posting can arrive without its description. Decision: (1) normalisation (`sources/base.py`) accent-folds and case-folds, turns punctuation into spaces and `&` into "and"; drops trailing legal suffixes from companies (Inc, Ltd, Pvt, Private, Limited, LLC, GmbH, …) and trailing "remote"/"hybrid" from titles; a location is its first comma-separated part through a small city-alias table (Bangalore → bengaluru, Gurgaon → gurugram, …), and every remote job's location key is "remote". Display text is stored as scraped. (2) `JobRepo.upsert` inserts a new id. For a seen id it only fills field groups that are empty on the stored job (description; posted_at; salary min/max/currency as one unit). Identity, source, status and filter_reason never change, so a seen job is never reprocessed. (3) A source is built as `cls(SourceDeps(http, clock, throttle))`. It may declare `remote_only` (each query runs once with no location; skipped when `search.remote_global` is off), `min_interval_s`, and a `warnings` list that the stage summarises into notes. The stage owns the 429 backoff (3 attempts, 10 s × 2ⁿ or Retry-After, + jitter), then skips that source's remaining queries. A source whose every query fails is a StageResult error; a single failing query is only a note. (4) Boards that serve one feed (Remotive, Remote OK) are downloaded once per run and matched locally, which keeps us inside Remotive's "max 4 times a day". Consequences: cross-board duplicates merge when the city is named; Indeed's state-only locations ("TS, India") don't merge with the city form. Two same-titled openings at one company in one city share an id. `jobhunt run`/`scrape` exits 1 only when a whole source fails. Tests: `tests/test_sources.py`, `tests/test_scrape.py`, `test_storage.py::test_upsert_*`.

---
**ADR-NNN: <decision>** (YYYY-MM-DD)
Context: what forced the decision. Decision: what we do now. Consequences: what this makes easier or harder, and which tests or config changed.

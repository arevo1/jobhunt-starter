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

---
**ADR-NNN: <decision>** (YYYY-MM-DD)
Context: what forced the decision. Decision: what we do now. Consequences: what this makes easier or harder, and which tests or config changed.

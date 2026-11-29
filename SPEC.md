# Job Hunt Pipeline — MVP Spec

> Put this file in the repo root. If you use Claude Code, also copy it to `CLAUDE.md` (or `AGENTS.md` for other agents) so it's read automatically on every prompt.
>
> **Already built in this kit (tested, don't rewrite):** `src/jobhunt/core/` (plugin registry, stage runner, contracts) and `src/jobhunt/resume/` (the complete resume engine), with golden-file and unit tests in `tests/`. Everything else is built around them by following §10.

## 1. Goal

A personal, self-hosted pipeline that runs once a day:

```
scrape → dedupe → filter (rules) → rank (embeddings) → score (LLM) → tailor resume (deterministic) → draft notes (LLM) → email digest → track status
```

It helps me apply to **fewer, better-fit roles faster**. It never auto-submits applications and never logs into job boards.

## 2. Non-goals (MVP)

- No auto-apply, no browser automation, no LinkedIn login.
- No web UI (CLI + email only).
- No LangGraph in the MVP. Drafting is a plain function with CLI approval. LangGraph + human-in-the-loop comes in v2.
- No LLM "suggest edits" mode for resume bullets (v2).

## 3. Stack (fixed — don't substitute)

| Concern | Choice |
|---|---|
| Language | Python 3.12 |
| Packaging | `uv`, `pyproject.toml` |
| CLI | Typer |
| DB | SQLite via SQLModel (keep it ORM-only so Postgres is a URL change) |
| Validation | Pydantic v2 everywhere (config, LLM I/O) |
| Scraping | `python-jobspy` + small HTTP adapters for remote boards (`httpx`) |
| Embeddings | Bedrock `amazon.titan-embed-text-v2:0`, 512 dims, normalized |
| Scoring LLM | Claude Haiku 4.5 on Bedrock, **global** cross-region inference profile |
| Drafting LLM | Claude Sonnet (latest available on Bedrock), global profile |
| Bedrock client | `boto3` `bedrock-runtime`, Converse API, tool-use / JSON schema for structured output |
| Resume render | Typst source generated in Python → `typst` Python package → PDF (+ Markdown for pandoc → .docx). Fonts bundled in `assets/fonts/` (Source Sans 3, OFL), so rendering needs no network |
| Email | `smtplib` over SMTP (Gmail app password), HTML body + PDF attachments |
| Templates | Jinja2 |
| Tests / lint | pytest, ruff |
| Runtime | Local, Docker image, cron schedule |

**Important:** Do NOT use the India geo inference profile (`in.anthropic...`) for Haiku 4.5. Structured outputs aren't supported there. Model IDs live in config, never hard-coded. Verify exact IDs in the Bedrock console.

## 4. Repo layout

✅ = already in the kit. Everything else is built by the prompts, in these places and nowhere else.
```
jobhunt/
  pyproject.toml                  ✅ (prompts add deps)
  README.md SPEC.md DECISIONS.md CHANGELOG.md   ✅
  docs/EXTENDING.md               ✅ recipes for every extension point
  Makefile .env.example Dockerfile
  config/
    resume_bank.yaml              ✅ content: frozen fields + bullets (you edit this)
    aliases.yaml                  ✅ vocabulary: synonyms and match-only terms
    resume.yaml                   ✅ resume policy: layout, weights, style, plugin order
    profile.yaml                  search, filters, scoring thresholds, budget, pipeline.stages, features
    models.yaml                   model ids + per-token prices
  src/jobhunt/
    core/                         ✅ registry.py, stage.py (RunContext/StageResult/run_pipeline), contracts.py
    resume/                       ✅ bank, matching, selection, transforms, validate, fit, doc, render/, report, engine, cli
    config.py                     Pydantic models for profile.yaml + models.yaml (extra="forbid")
    storage/                      db.py (engine/session), models.py (SQLModel tables), repos.py (JobRepo, ScoreRepo, ...)
    llm/                          client.py (LLMClient protocol, BedrockClient, FakeClient), budget.py, prompts/*.j2
    sources/                      one module per board: @register("source", "<name>")
    stages/                       one module per stage: @register("stage", "<name>"); scrape, filter, rank, score, tailor, draft, digest
    notify/                       @register("notifier", "email"); more channels later
    eval/                         evaluate.py
    plugins.py                    imports every built-in plugin module (registration happens on import)
    cli.py                        Typer; thin: parse args → build RunContext → run_pipeline / engine
  tests/                          ✅ golden/ + unit tests; every new module adds its tests here
  reference/                      ✅ jds/*.json fixtures + tailor.py shim
  assets/fonts/                   ✅ Source Sans 3 (OFL)
  data/                           gitignored: jobhunt.db, outputs/, runs/<run_id>/manifest.json, labels.csv
```

## 5. Data model (SQLModel)

**Job**
- `id` = sha1(normalized company + "|" + normalized title + "|" + normalized location), primary key
- `source`, `source_job_id`, `company`, `title`, `location`, `is_remote`, `url`, `description`, `posted_at`, `salary_min`, `salary_max`, `salary_currency`, `scraped_at`
- `status`: `NEW | FILTERED_OUT | RANKED_OUT | SCORED | SHORTLISTED | DRAFTED | APPLIED | INTERVIEW | REJECTED | OFFER | SKIPPED`
- `filter_reason` (nullable)

**Score**
- `job_id` FK, `embed_sim` float, `llm_score` int 0–100, `decision` (`APPLY | WATCH | SKIP`), `archetype_mix` JSON (weights over `dl | genai | causal | pharma | general`, summing to 1; postings are often hybrid), `bank_coverage` float (must-haves with evidence anywhere in the bank ÷ must-haves; computed in code, not by the LLM)
- `jd_keywords` JSON: `[{term, importance: "must"|"nice"}]`
- `missing_must_haves` JSON, `remote_eligible_from_india` (`yes | no | unclear`), `reasons` JSON (≤3 strings)
- `model`, `created_at`

**Draft**
- `job_id` FK, `resume_pdf_path`, `resume_typ_path`, `resume_md_path`, `variant_map` JSON (`bullet_id → variant_key`), `cover_note`, `referral_dm`, `approved` bool, `created_at`

**LLMCall** (ledger)
- `id`, `ts`, `purpose` (`score | draft | embed`), `model`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cost_usd`, `prompt_hash`, `cached` bool

**PromptCache**
- `prompt_hash` PK, `model`, `response_json`, `created_at`

**Status changes** are appended to `StatusEvent(job_id, from_status, to_status, ts, note)` so I can measure funnel conversion later.

## 6. Config schemas

### profile.yaml
```yaml
search:
  queries: ["data scientist", "machine learning engineer", "applied scientist", "deep learning"]
  india_locations: ["Hyderabad", "Bengaluru", "India"]
  remote_global: true
  hours_old: 48
  results_per_query: 50
filters:
  exclude_title_keywords: ["intern", "principal", "director", "staff", "sales"]
  exclude_companies: []
  exclude_description_patterns:   # case-insensitive regex
    - "\\bUS[- ]only\\b"
    - "must be (legally )?authorized to work in the (US|United States)"
    - "security clearance"
  min_years_cap: 6               # drop if JD requires > this many years
  pay_floor_inr_lpa: null        # applied only when salary is present
ranking:
  keep_top_n_for_llm: 40         # embedding stage cutoff
scoring:
  shortlist_threshold: 70
  max_drafts_per_day: 5
  rubric_weights: {role_fit: 0.35, stack_match: 0.25, seniority_fit: 0.15, remote_fit: 0.15, growth_dl: 0.10}
budget:
  daily_usd_cap: 0.50
digest:
  to: "me@example.com"
  top_n: 10
  notifiers: [email]              # notifier plugins, in order
pipeline:
  stages: [scrape, filter, rank, score, tailor, draft, digest]   # stage plugins, in order
search_sources: [jobspy, remotive, remoteok, himalayas]          # source plugins
features:                         # flags for not-yet-default behaviour; read only when enabling plugins
  llm_bullet_suggest: false
```

### resume.yaml
Resume-engine policy, separate from content. The full file is `config/resume.yaml`.
```yaml
layout: {max_pages: 2, max_competencies: 8, min_competencies: 4}
weights: {must: 3, nice: 1, priority: 0.5}
style: {paper: a4, font: Source Sans 3, size_pt: 10, margin_x_cm: 1.6, margin_y_cm: 1.3, accent: "#215868", project_color: "#1B3E50"}
transforms: [synonym_swap, bold_must_haves, bold_must_skill_items]
validators: [bank_text, frozen_fields, numbers_subset]
drop_steps: [redundant_bullet, low_value_project, positions_of_responsibility, trim_competencies, soft_min_bullets]
renderers: [typst, markdown]
```

### resume_bank.yaml
Built word-for-word from my current resume. The full file is `config/resume_bank.yaml`. Shape:
```yaml
header: {name, email, phone, linkedin}
summary: [...]                          # FROZEN: current profile summary, verbatim, always in full
competencies: [...]                     # FROZEN items; the top N by JD relevance are shown
experience:
  - id: chryselys
    org: "Chryselys, Hyderabad"         # FROZEN
    designation: "Senior Data Scientist"   # FROZEN
    dates: "January 2026 – Present"     # FROZEN
    min_projects: 1
    max_projects: 2
    projects:
      - id: chr_mmm_platform
        title: "Marketing Mix Modeling & Agentic Budget Optimization Platform (Pharma Commercial Analytics)"  # FROZEN
        tags: [marketing_analytics]     # only concepts the title/bullets don't literally name
        priority: 3                     # 0–3 tie-breaker
        min_bullets: 2
        max_bullets: 4
        bullets:
          - id: chr_mmm_backend
            tags: [econometrics]
            priority: 2
            text: "Owned end-to-end MMM backend architecture in Python, ..."   # verbatim
            variants: {dl: "...", causal: "..."}   # optional, my own words only
      - id: zs_achievements
        title: Achievements
        pinned: true                    # always shown, all bullets, last under its organisation
technical_skills: [{label: "ML", items: [...]}]   # FROZEN labels and items
education: [...]                                  # FROZEN lines
positions_of_responsibility: [{title: "...", bullets: [...]}]   # FROZEN
```
There is no `metrics` field: allowed numbers are the ones already in that bullet's own text and variants. Projects never form a separate section. They always render under their organisation.

### aliases.yaml
```yaml
# forms:      true synonyms. A bullet's form may be swapped for the JD's exact wording.
# match_only: count as a JD match, never written into text (e.g. "experimentation", "uplift"-style loose terms).
# substitute: false = match only, never rewrite (e.g. lightgbm must never become "XGBoost").
mmm:          {forms: ["marketing mix modeling", "media mix modeling", "MMM"], match_only: ["MMx"]}
test_control: {forms: ["test-control", "test/control"], match_only: ["matched-control", "experimentation"]}
ab_testing:   {forms: ["A/B testing"], match_only: ["experimentation", "controlled experiments"], substitute: false}
xgboost:      {forms: ["XGBoost", "XG Boost"]}
bedrock:      {forms: ["AWS Bedrock", "Amazon Bedrock"]}
```
A JD term may map to several canonicals (e.g. "experimentation" → `ab_testing` + `test_control`). The same terms auto-tag bullet text, so a bullet that says "PyTorch" is tagged `pytorch` without listing it.

### models.yaml
```yaml
scoring: {id: "<global Haiku 4.5 profile id>", input_per_m: 1.00, output_per_m: 5.00, cache_read_per_m: 0.10}
drafting: {id: "<global Sonnet profile id>", input_per_m: 3.00, output_per_m: 15.00, cache_read_per_m: 0.30}
embedding: {id: "amazon.titan-embed-text-v2:0", input_per_m: 0.02}
```

## 7. Pipeline rules

**Scrape:** Every adapter implements `fetch(query, location, hours_old, limit) -> list[RawJob]`. Normalize to `Job`. Upsert on `id`, so seen jobs are never reprocessed. Rate-limit (sleep + jitter), back off on 429, and a failing source never kills the run (log and continue).

**Filter (stage 1, free):** title excludes, company excludes, description regexes, years-of-experience parse, pay floor. Set `FILTERED_OUT` + `filter_reason`.

**Rank (stage 2, ~free):** embed the JD (first 2,000 chars) and a "profile text" built from the resume bank (cached on disk, re-embedded only when the bank's hash changes). Cosine sim. Keep top `keep_top_n_for_llm`. Others → `RANKED_OUT`.

**Score (stage 3):** one Haiku call per job. The static prefix (rubric + profile summary) is prompt-cached. Output must validate against the Pydantic `ScoreResult` (fields in §5). The prompt marks **at most 6** keywords as `must` (requirements stated as required); everything else is `nice`. Otherwise keyword-stuffed postings flatten the weights. Invalid JSON → retry once, then mark the error (never write score 0). `llm_score ≥ shortlist_threshold` and `decision == APPLY` and `remote_eligible_from_india != "no"` and `bank_coverage ≥ 0.6` → `SHORTLISTED`. The coverage check is a deterministic cross-check on the LLM's optimism.

**Tailor (deterministic, no LLM).** Implemented in `src/jobhunt/resume/` (entry point `engine.tailor`) and locked by tests. The `tailor` stage only loads the job's `ScoreResult`, calls `engine.tailor`, and stores the outputs. Change behaviour through its plugins and config (§10), never by rewriting it. The rules it implements:
1. Map `jd_keywords` to canonicals via `aliases.yaml` (`forms` + `match_only`, case-insensitive, singular fallback; one term can hit several canonicals). Unmatched terms go straight to the gap list.
2. Tags = explicit `tags` ∪ canonicals whose terms literally appear in the text. Bullet relevance = Σ tag weights (must = 3, nice = 1) + 0.5 × priority. Project relevance = Σ bullet relevance + matches from its title and tags.
3. Per organisation: projects with a match, ranked, capped at `max_projects`, filled to `min_projects`; most relevant first. Pinned blocks (Achievements) always come last.
4. Per project: matching bullets capped at `max_bullets`, filled to `min_bullets`. The project's first (lead) bullet is always kept for context, and bullets keep their bank order.
5. Variant, **chosen per bullet**: the framing (`text` or any variant) whose own keywords score highest against this JD; `archetype_mix` order only breaks ties. A hybrid posting can get a DL framing on one bullet and a causal framing on another.
5b. **Must-have coverage:** every must-have the bank can evidence keeps at least one bullet. If selection missed one, add its best bullet (plus that project's lead), even past `max_projects`/`max_bullets`, and log it in `coverage_repairs`.
6. Keyword substitution in bullets and skill items only, never in frozen fields. It applies only when the JD's term is exactly one of a canonical's `forms` and `substitute` isn't false: first occurrence, a/an fix, capitalize at sentence start, skip if the JD's wording is already used.
7. Bold the first mention of each must-have per line (`forms` before `match_only`), including in the summary and competencies.
8. Competencies: the top `max_competencies` by relevance, bank order on ties, in two independent columns (left = top matches). Skills: rows and items reordered by relevance, must-have items bolded, nothing added or removed.
9. Generate Typst with the reference layout: A4, Source Sans 3 10pt, teal `#215868`, single column, sticky headings, unbreakable skill/competency blocks. Compile, then count pages. Over `max_pages`, drop in this order: (1) the bullet above its project minimum with the lowest **marginal value**: Σ keyword weight ÷ number of selected bullets already showing that keyword, + 0.5 × priority. Redundant evidence goes first. (2) the lowest-value project above its organisation's minimum; (3) Positions of Responsibility; (4) competencies, down to 4; (5) `min_bullets` becomes soft. A project's lead bullet and the **last remaining bullet for any must-have** are never dropped. If it still doesn't fit, fail loudly. Never pad to fill pages, and never shrink type or margins.
10. **Validator (must pass):** every bullet minus `**` equals its bank text after step 6 only, and its numbers ⊆ the numbers in that bullet's bank text/variants. Every frozen field is identical to the bank.
11. Write `resume.pdf`, `resume.typ`, `resume.md` and `report.json`. The report holds the selected ids per organisation/project, `variant_map`, drops for space, `coverage_repairs`, `must_coverage` (per must-have: the bullet ids showing it, `"skills/summary only"`, or `"missing"`) with a ratio like `5/5 in experience bullets`, substitutions, and the honest **gap list** (JD terms with no evidence anywhere in the bank). Show the gaps in the digest. Never paper over them.

**Draft:** for each shortlisted job (cap `max_drafts_per_day`), one Sonnet call → `{cover_note ≤150 words, referral_dm ≤80 words}`. The prompt receives ONLY the selected bullets + JD. Instruct it never to add facts. Post-check: every number ⊆ numbers in the selected bullets.

**Budget:** before every LLM call, estimate the cost; if today's ledger + estimate > `daily_usd_cap`, stop the stage cleanly and note it in the digest. Cache hits cost 0.

**Digest:** HTML email: run summary (scraped / filtered / ranked / scored / shortlisted, $ spent), then the top N cards (title, company, score, decision, archetype mix, must-have coverage e.g. `4/5`, 3 reasons, missing must-haves, link). Tailored PDFs for drafted jobs attached. Cover note + DM inline.

## 8. CLI

```
jobhunt init                     # create DB, validate all config
jobhunt run [--dry-run]          # full pipeline
jobhunt scrape | filter | rank | score | tailor [JOB_ID] | draft | digest
jobhunt list [--status S] [--min-score N]
jobhunt show JOB_ID
jobhunt status JOB_ID NEW_STATUS [--note TEXT]
jobhunt cost [--days 7]
jobhunt eval
```
`--dry-run` makes no LLM calls (uses fakes) and sends no email (writes the HTML to `data/outputs/`).

## 9. Conventions

- Secrets only in `.env` (AWS profile/region, SMTP creds). Commit `.env.example`.
- Every stage is idempotent and resumable.
- Structured logging (`logging` + JSON formatter), one log file per run.
- Unit tests for: id hashing, filters, alias substitution, tailor selection, per-bullet variant choice, must-have coverage under a tight page budget (`reference/jds/hybrid_causal_dl.json` forced to 1 page must still cover 5/5), validator, budget guard, ScoreResult parsing. The LLM client must be mockable (an interface plus a fake implementation).
- Type hints everywhere; ruff clean; `make check` (ruff + pytest) green before every commit.
- Frozen fields (summary, organisations, designations, dates, project titles, education, achievements, positions of responsibility) never pass through substitution. The validator checks them verbatim.

## 10. Architecture & extension rules (read before every change)

**Principles**
1. **Layers.** `core` ← features (`resume`, `sources`, `llm`, `stages`, `notify`, `storage`) ← `cli`. Core imports nothing from features, and features never import each other's internals: they share contracts.
2. **Plugins, not branches.** Every behaviour that varies is a registered plugin picked by name in config. The kinds are `stage`, `source`, `notifier`, `renderer`, `transform`, `validator` and `drop_step`. New behaviour = a new module + one config line. No `if name == ...` chains, and no edits to existing plugins to add a sibling.
3. **Contracts at boundaries.** Stages exchange data only through DB rows and the Pydantic models in `core/contracts.py`. A contract change means bumping `CONTRACT_VERSION`, adding an ADR, and updating every producer/consumer in the same change.
4. **Pure logic, I/O at the edges.** Matching, selection, transforms, validators and scoring rules are pure functions. Network, DB, LLM, clock and filesystem are adapters injected via `RunContext.services`. Every test runs offline with fakes.
5. **Config over code.** Thresholds, weights, plugin order, stage order and feature flags live in YAML validated with `extra="forbid"`. A typo fails loudly.
6. **Deterministic and explainable.** Same inputs → same outputs: sorted iteration, no wall-clock in logic except through the injected clock. Every stage records why it did what it did: `report.json`, score reasons, `StageResult.notes`. Each run writes `data/runs/<run_id>/manifest.json` (git commit, package version, hashes of every config file, stage results).
7. **Invariants are tests, not habits.** Truthfulness (validators), behaviour (golden files) and contracts (model validation) are enforced in CI.

**Where each kind of change goes**

| You want to… | Add | Register as | Turn on in |
|---|---|---|---|
| a new job board | `sources/<name>.py` | `source` | `profile.yaml` `search_sources` |
| a new pipeline step | `stages/<name>.py` | `stage` | `profile.yaml` `pipeline.stages` |
| a new alert channel (e.g. Telegram) | `notify/<name>.py` | `notifier` | `profile.yaml` `digest.notifiers` |
| a new resume output (e.g. DOCX) | `resume/render/<name>.py` | `renderer` | `resume.yaml` `renderers` |
| a new wording rule | a `transform` plugin | `transform` | `resume.yaml` `transforms` |
| a new truthfulness check | a `validator` plugin | `validator` | `resume.yaml` `validators` |
| a new way to save space | a `drop_step` plugin | `drop_step` | `resume.yaml` `drop_steps` |
| a new resume section | field in `resume/bank.py` + block in `resume/doc.py` + each renderer | — | `resume_bank.yaml` |
| a synonym or skill | — | — | `aliases.yaml` |
| a new LLM provider | `llm/<provider>.py` implementing `LLMClient` | factory keyed by `models.yaml` | `models.yaml` |
| a new scoring field | `ScoreResult` in `core/contracts.py` (+ADR) + prompt template | — | — |

Step-by-step recipes for each row are in `docs/EXTENDING.md`.

**Change workflow (every change, by you or an agent)**
1. Start with a failing test: reproduce the bug, or pin the new behaviour.
2. Change only the extension point involved. If you need to touch `core/`, stop and write an ADR first.
3. Run `make check`. If golden files change, regenerate them (`UPDATE_GOLDEN=1 pytest tests/test_golden.py`) only when the change is intended, and review `git diff tests/golden` like code.
4. Add an ADR to `DECISIONS.md` when a contract, default or rule changes, and a line to `CHANGELOG.md` for anything user-visible.
5. Keep modules under ~300 lines; split by responsibility when they grow.


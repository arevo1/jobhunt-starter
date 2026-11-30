# Development log

Notes on what each build step delivered and how it was checked. Design decisions live in `DECISIONS.md` and
user-visible changes in `CHANGELOG.md`; this file records verification and open items.

## ⚑ Next steps and priorities (as of 2026-11-30)

This list gathers the open items from every prompt below, checked against the repo on 2026-11-30. The build is
finished and all seven stages are wired up, but **nothing has run against the real services yet**:

- There is no `.env`.
- The LLM ledger is empty ($0 spent).
- The real database holds only scrape and filter output: 365 NEW and 79 FILTERED_OUT.
- There is no `data/labels.csv`.

Work top to bottom: each P0 either blocks the P1 checks or puts real data at risk.

### P0: blockers and risks

1. **CI is failing (new finding).** The code is pushed (`master` matches `origin/master`). The `check` workflow
   failed on both pushed commits (`74aa69a`, `72b5878`): `make install` succeeds and then `make check` exits with
   code 2. The log needs a signed-in GitHub session, so the cause isn't known yet. Locally, ruff and pytest pass on
   Windows, so the cause is probably Linux-specific or in the CI environment. **Next:** open the failed run in the
   repo's Actions tab, read the `make check` step, then reproduce the failure in a failing test and fix it.
2. **No credentials, so nothing real can run.** Copy `.env.example` to `.env`, then fill in `AWS_REGION` with an
   AWS profile or keys, plus `SMTP_USER` and `SMTP_PASSWORD` (a Gmail app password). Set `digest.to` in
   `config/profile.yaml`; the email notifier refuses the placeholder address. Every P1 item waits on this.
3. **Dry runs overwrite the real database.** `jobhunt run --dry-run`, `make local-dry-run` and `make dry-run`
   (which mounts the real `data/` read-write) all store the fake scores. They also move jobs to DRAFTED with fake
   cover notes, and a real run never drafts those jobs afterwards. **Until this is fixed**, always pass
   `--data-dir <scratch>` to a dry run. **The fix:** a code change so that dry runs work on a throwaway copy of
   the database, starting with a failing test.
4. **Six jobs are still wrongly filtered.** They were dropped by the years-parser bugs fixed in prompt 3, and they
   are still FILTERED_OUT. Restore them **before the first real `rank`** so they are included in the ranking:
   `jobhunt status <id> NEW` for `36da022e3e`, `f4aec1ec07`, `44a3738518`, `6b1c16ee99`, `4f3c1f6eec` and
   `7441be573d`, then run `jobhunt filter`. The last two are Assistant Professor postings, which may rightly stay
   out: skip them with `SKIPPED` instead.

### P1: unchecked "done when" items (need P0 #2)

5. **Confirm the Bedrock model ids in the AWS console:**
   - Scoring: `global.anthropic.claude-haiku-4-5-20251001-v1:0`.
   - Drafting: Sonnet 4.5 (`global.anthropic.claude-sonnet-4-5-20250929-v1:0`), a stand-in for the newest Sonnet.
     For Sonnet 5.x, also set `tool_choice: auto`.

   Then run `scripts/bedrock_smoke.py` twice. The second run should be a $0 cache hit, which `jobhunt cost --days 1`
   should show.
6. **The first real day, one stage at a time:**
   1. `jobhunt rank && jobhunt score`. Check that at most 40 jobs were scored, that the cost is about $0.20 or less,
      and that the top 10 make sense (`jobhunt list --min-score 0 --limit 10`).
   2. `jobhunt tailor --all-shortlisted`.
   3. `jobhunt run`. The email should arrive with up to 5 PDFs, and the day should cost ≲ ₹30.
7. **Check that the scores are worth trusting:** label 30 jobs with `jobhunt label`, then confirm that
   `jobhunt eval` shows precision@10 of 0.70 or more.
8. **Set up the schedule on the machine that will run it:**
   - Linux: `scripts/cron.example`. On Debian/Ubuntu, use the 02:00 UTC line.
   - macOS: launchd, as described in the README.
   - Windows: there are no instructions yet. It would need a Task Scheduler job that calls `docker run` directly.

### P2: quality and upkeep

9. **Split `src/jobhunt/cli.py`.** It is 417 lines, over the ~300-line guideline (SPEC §10.5), and has grown with
   every prompt since prompt 4.
10. **Fill the gaps in the resume bank.** You add these to `config/resume_bank.yaml` by hand:
    - Missing work: LSTM/sequence models, Meridian/Bayesian MMM, the anomaly pipeline, key driver analysis and
      rare-disease prediction.
    - Variants: no bullet has `variants` yet, so choosing a framing per bullet never takes effect.
11. **Improve scrape yield:**
    - LinkedIn returns 429s.
    - Naukri returns 406s.
    - Google Jobs returns nothing.
    - Remotive returns 16 stale jobs and Remote OK returns about one relevant job.

    Consider dropping Remotive, and lowering `search.results_per_query` to shorten the ~27-minute run.
12. **Update the CI actions.** `actions/checkout@v4` and `setup-python@v5` trigger a warning that Node 20 is
    deprecated. Bump them when fixing P0 #1.
13. **Known limits, low priority:**
    - The years parser takes the largest floor when a posting lists alternative paths.
    - Indeed's state-only locations ("TS, India") don't merge with the city version of the same job from other boards.
    - Two openings with the same title at the same company in the same city get the same id.

## 2026-11-30 — Prompt 6: Docker, schedule, eval, CI

The container runs the whole pipeline. All 264 tests pass and ruff is clean. On the Windows dev machine there is
no `make`, so ruff and pytest were run directly.

### Verified

- **Image:** `docker build` succeeds.
- **Offline run in the container:** run with `--network none` against scratch copies of the DB and config, so the
  real `data/` was untouched and no job boards were hit. The run went filter → rank → score (fake LLM) → tailor →
  draft → digest and produced 40 two-page resume PDFs, 5 drafts and the digest HTML. The PDFs embed the bundled
  Source Sans 3 font, so rendering needs no network.
- **Credentials and settings:** a mounted `.env` is picked up inside the container. The container runs as a
  non-root user on India time (`TZ=Asia/Kolkata`), so "today" means the Indian day.
- **Eval:** a test confirms that `jobhunt eval` prints every metric after 30 labels.

### Not verified yet

- **CI:** not yet run on GitHub; nothing has been pushed.
- **Scrape:** no scrape was run from inside the container.
- **Real run:** no real `make run` with Bedrock and Gmail.
- **Scheduling:** the cron and launchd setups haven't been installed on an actual Mac or Linux host.

### Cost

A dry run reports a simulated spend (about $0.23 for a 40-job day): the fake LLM records estimated costs from the
real prompt sizes, and the real ledger was empty at the time. Those prompt sizes give the README cost table:
about **$0.20/day (≈ ₹17)**, under the $0.50 daily cap.

### Decisions worth checking

- **`make run` and `make dry-run` now use Docker,** as the prompt asked. The old local versions are renamed
  `make local-run` and `make local-dry-run`, and `make shell` opens a shell inside the container.
- **`jobhunt label` is blind:** it never shows the model's score, decision or reasons, so they can't anchor the
  answer.
- **Decision agreement** counts the model's APPLY as "relevant" and WATCH/SKIP as "not relevant". A full table is
  printed alongside so WATCH's split is visible.
- **Scheduling:** `scripts/cron.example` pins 07:30 using `CRON_TZ=Asia/Kolkata`, but Debian/Ubuntu cron ignores
  that setting. For those hosts there's a commented 02:00 UTC line, which is the same time since India has no
  daylight saving.

All of this is recorded in ADR-017 in `DECISIONS.md`.

### Open items

- **CLI file size:** `src/jobhunt/cli.py` is 417 lines, over the spec's ~300-line guideline (it was already 371).
  It wasn't refactored as part of this change; splitting it would be a separate change.
- **Windows scheduling:** the schedule instructions cover macOS and Linux only. If a Windows machine runs the
  daily job, it needs a Task Scheduler setup that calls `docker run` directly (no `make` there).
- **Remaining "done when" steps:** push to see CI go green, label 30 jobs with `jobhunt label`, then check that
  precision@10 reaches 0.70 or more in `jobhunt eval`.

### Files

New: [Dockerfile](../Dockerfile), [.dockerignore](../.dockerignore), [scripts/cron.example](../scripts/cron.example),
[.github/workflows/check.yml](../.github/workflows/check.yml), [src/jobhunt/eval/](../src/jobhunt/eval/),
[tests/test_eval.py](../tests/test_eval.py), [tests/test_deploy.py](../tests/test_deploy.py).
Rewritten: [README.md](../README.md).

## 2026-11-30 — Prompt 5: Draft and digest stages, notifiers, full run

The pipeline now runs all seven stages and emails a daily digest. All 238 tests passed (25 new) and ruff was clean
at the time. `make` isn't installed on the Windows dev machine, so ruff and pytest were run directly. Nothing was
committed as part of this step.

### Delivered

- **`draft` stage** ([stages/draft.py](../src/jobhunt/stages/draft.py)):
  - The queue is jobs that are SHORTLISTED, already tailored, and have no cover note. They go highest score first,
    at most `max_drafts_per_day` per local calendar day.
  - The drafting model sees only the tailored bullets plus the job posting. The resume summary, contact details and
    bullets the tailor didn't select are left out.
  - Word limits (cover note ≤150 words, referral DM ≤80) and a number check share one retry. The number check
    requires every number in the drafts to appear in the selected bullets.
  - A draft that fails twice is rejected and logged, and the job stays SHORTLISTED. An accepted draft moves the
    job to DRAFTED.
- **Notifiers** ([notify/](../src/jobhunt/notify/)):
  - `email` sends over SMTP with settings read from `.env` when it sends. It refuses the placeholder `digest.to`
    address.
  - `file` writes `data/outputs/digest_<date>.html`.
  - `--dry-run` builds only `file`, whatever the config lists, so nothing is sent.
- **`digest` stage** ([stages/digest.py](../src/jobhunt/stages/digest.py)) covers the local day:
  - The summary has today's counts, LLM spend against the daily cap, and any calls the budget refused in this run.
  - Cards come next, drafted jobs first. Each shows coverage, gaps, reasons, the cover note and the DM.
  - Drafted jobs' PDFs are attached. Posting text is HTML-escaped. A failing notifier doesn't stop the others.
- **CLI:**
  - `jobhunt run` prints a stage table, then each stage's notes, today's LLM spend and the run manifest path.
  - New commands: `jobhunt draft`, `jobhunt digest`, and `jobhunt status JOB_ID NEW_STATUS --note`.
  - `profile.yaml` now runs all seven stages and notifies by email.

### Verified

- **Full dry run on real postings:** run without the scrape stage on a scratch copy of the real database (the real
  `data/` was untouched). It scored 40 jobs, tailored 40, drafted 5, and produced a 10-card digest with 5 PDFs in
  33 seconds.
- **Tests:** an end-to-end `run --dry-run` from stored postings to the digest HTML. A separate test shows that a
  notifier added only in config receives the digest, with no code change.

### Not verified

- **Real run:** there was no run with Bedrock and Gmail, so the "done when" isn't verified: a real email with up to
  5 PDFs and a day cost of ≲ ₹30. It needs credentials, costs money and sends email.
- **To run it for real:**
  1. Copy `.env.example` to `.env` and fill in the AWS values, `SMTP_USER` and `SMTP_PASSWORD` (a Gmail app password).
  2. Set `digest.to` in `config/profile.yaml`.
  3. Run `jobhunt run`, then `jobhunt cost` to check the day's spend.

### Cost estimate

About $0.20 for scoring 40 jobs plus about $0.07 for 5 drafts, roughly **$0.28/day (≈ ₹24)**. This is an
estimate from prompt sizes, not a measured spend. The hard cap is $0.50 (≈ ₹43); `daily_usd_cap: 0.35` would make
₹30 the ceiling.

### Decisions worth checking

- **One retry covers both checks.** The prompt only specified a retry for word limits. Without one for numbers, a
  single bad number would permanently block a job's draft.
- **A job rejected for invented numbers stays rejected.** The model's answer is cached, so later runs reject it
  again at no cost until the bullets or the posting change. `jobhunt status <id> SKIPPED` takes it out of the queue.
- **Budget stops reach the digest through `Budget.refusals`.** Each refused call is recorded on the run's budget
  object, which avoids adding a new table or changing `core/`.

All of this is recorded in ADR-016 in `DECISIONS.md`.

### Findings and open items

- **Dry runs write to the real database (still open).** `jobhunt run --dry-run` against the real `data/` stores the
  fake model's scores (true since the score stage was added). It now also moves jobs to DRAFTED with fake cover
  notes, and a real run then never drafts those jobs. Until dry runs use a throwaway copy of the database, point
  them elsewhere with `--data-dir`.
- **CLI file size:** `src/jobhunt/cli.py` grew from 320 to 371 lines in this step, over the spec's ~300-line
  guideline. Not refactored here.
- **One slow test run:** one run of `tests/test_digest.py` took 24 minutes. Every rerun took about 14 seconds and
  the full suite about a minute. It wasn't reproduced; possibly OneDrive syncing new files.

### Files

New: [stages/draft.py](../src/jobhunt/stages/draft.py), [stages/digest.py](../src/jobhunt/stages/digest.py),
[stages/templates/digest.html.j2](../src/jobhunt/stages/templates/digest.html.j2),
[llm/prompts/draft.j2](../src/jobhunt/llm/prompts/draft.j2), [notify/](../src/jobhunt/notify/),
[tests/test_draft.py](../tests/test_draft.py), [tests/test_notify.py](../tests/test_notify.py),
[tests/test_digest.py](../tests/test_digest.py).
Changed: `cli.py`, `runtime.py`, `plugins.py`, `llm/budget.py`, `llm/fake.py`, `storage/repos.py`,
`config/profile.yaml`, `.env.example`, `docs/EXTENDING.md`, `DECISIONS.md`, `CHANGELOG.md`.

## 2026-11-30 — Prompt 4: Tailor stage

The `tailor` stage connects the existing resume engine to the pipeline. The engine itself was not changed: nothing
in `src/jobhunt/resume/` or `src/jobhunt/core/` was edited. All 213 tests passed (7 new), including
`tests/test_golden.py`, and ruff was clean. `make` isn't installed on the Windows dev machine, so ruff and pytest
were run directly from `.venv`. Nothing was committed as part of this step.

### Delivered

- **`tailor` stage** ([stages/tailor.py](../src/jobhunt/stages/tailor.py)):
  - The queue is SHORTLISTED jobs that have no draft yet.
  - Each job's newest LLM score is rebuilt as a `ScoreResult`, turned into a `TailorRequest` with
    `ScoreResult.to_tailor_request(job.title)`, and passed to `engine.tailor` unchanged with the loaded config.
  - Outputs go to `data/outputs/<job_id>/`: `resume.pdf`, `resume.typ`, `resume.md` and `report.json`.
  - The Draft row stores those paths plus `variant_map`, `must_coverage_ratio` and `gaps` from the report.
  - A `FitError` or `ResumeValidationError` (or a job with no usable score) is an error for that job only. It
    keeps its status and gets no draft, so the next run retries it. Any other exception is treated as a bug and
    fails the stage.
- **CLI:** `jobhunt tailor JOB_ID` (a unique id prefix is enough) or `jobhunt tailor --all-shortlisted`. Exactly
  one of the two is required; neither or both is a usage error.
  - With a JOB_ID, any job with an LLM score can be tailored, and re-tailoring updates the existing draft in
    place, so a cover note on it is kept.
- **Database:** the `draft` table gains `report_path`, `must_coverage_ratio` and `gaps`.
  `Database.create_all` now adds missing nullable columns to existing tables, so `data/jobhunt.db` upgrades in
  place (`jobhunt init` was run on it and upgraded fine). A missing NOT NULL column fails loudly instead.
- **Run wiring:** `open_run` adds two services: `outputs` (`<data_dir>/outputs`) and `root` (the repo root, for
  the bundled fonts).
- **Config:** `tailor` is added to `pipeline.stages` in `profile.yaml`.

### Verified

- **Tests** ([tests/test_tailor.py](../tests/test_tailor.py)): two different jobs, one bad job among good ones,
  re-tailoring in place, the database upgrade and both CLI forms. All run offline with scores taken from the
  reference postings, not an LLM.
- **Two different postings, real CLI:** the real `data/jobhunt.db` had no scored jobs, so a scratch database was
  seeded with two shortlisted jobs scored from `reference/jds/dl_remote_mle.json` and
  `reference/jds/causal_marketing_science.json`, then `jobhunt tailor --all-shortlisted` was run on it:

  | | DL job | Marketing-science job |
  |---|---|---|
  | Pages | 2 | 2 |
  | Projects first in order | `chr_mmm_platform`, then the clinical-trial project (`zs_clinical`) | Campaign impact, MMM, then `zs_mmm_pipeline` |
  | Must-haves in experience bullets | 3/4 (sequence models missing) | 3/4 (Bayesian modeling missing) |
  | Bullets | 4 only in this one | 9 only in this one (7 shared) |

- **Traceable to the bank:** every bullet in both resumes is a bank bullet in one of its own framings, and each
  `report.json` matched its golden file byte for byte.
- **Idempotent:** a second `--all-shortlisted` run tailored nothing ("no shortlisted jobs without a draft").

### Not verified

- **Real postings:** no tailored resumes exist yet in the real `data/outputs`, because the real database had no
  scored jobs. Scoring for real costs money on Bedrock, and a `--dry-run` doesn't help: the fake scorer gives
  every job the same score, so the resumes wouldn't differ.
- **To do it for real:** run `jobhunt rank && jobhunt score` (within the $0.50 daily cap), then
  `jobhunt tailor --all-shortlisted`.

### Decisions worth checking

- **Tailoring doesn't change the job's status.** A job only becomes DRAFTED once the draft stage writes the cover
  note. The prompt didn't say either way. (Prompt 5's draft stage kept this rule.)
- **Only the two resume errors are isolated per job.** Other exceptions fail the whole stage so bugs surface; the
  stage is idempotent, so a rerun picks up the remaining jobs.

All of this is recorded in ADR-015 in `DECISIONS.md`.

### Findings and open items

- **Gaps are real:** the missing must-haves above (sequence models, Bayesian modeling) are gaps in the bank,
  already listed as known gaps in `CHANGELOG.md` (LSTM work, Meridian/Bayesian MMM).
- **No alternative framings used:** neither resume used a bullet variant, because the bank currently has no
  `variants`. Per-bullet framing choice will only show once variants are added to `resume_bank.yaml`.
- **CLI file size:** `src/jobhunt/cli.py` reached 319 lines, just over the spec's ~300-line guideline. Not
  refactored here.

### Files

New: [stages/tailor.py](../src/jobhunt/stages/tailor.py), [tests/test_tailor.py](../tests/test_tailor.py).
Changed: `cli.py`, `runtime.py`, `plugins.py`, `storage/models.py`, `storage/db.py`, `storage/repos.py`,
`config/profile.yaml`, `tests/test_runtime.py`, `DECISIONS.md`, `CHANGELOG.md`.

## 2026-11-30 — Prompt 3: Filter, rank and score stages

The three stages and their CLI commands are built and tested. All 206 tests passed (82 new) and ruff was clean at
the time. The golden files were unchanged. `make` isn't installed on the Windows dev machine, so ruff and pytest
were run directly from `.venv`. Nothing was committed as part of this step.

### Delivered

- **`filter` stage** ([stages/filter.py](../src/jobhunt/stages/filter.py)):
  - Every rule is a small pure function `(job, filters) -> reason | None` in a `RULES` list, so a new rule is one
    function. The first rule that objects moves the job to FILTERED_OUT with its reason in `filter_reason` and the
    StatusEvent note.
  - Rules: title keywords, company names, description regexes, years of experience, and an INR pay floor.
  - The years parser reads "5+ years", "3-5 years" (the floor, 3), "minimum of 4 years", "at least seven years",
    "Experience: 2.5+ years". It only counts a mention when its own sentence asks for experience, and it uses the
    largest floor ("8+ years overall, 3+ with PyTorch" → 8). A job is dropped only when that floor is above
    `min_years_cap`.
- **`rank` stage** ([stages/rank.py](../src/jobhunt/stages/rank.py)):
  - The profile text is the bank's summary, every bullet's text and the skill items, loaded with
    `jobhunt.resume.bank`. The JD text is the title plus description, first 2,000 chars.
  - Cosine similarity is stored as a Score row with only `embed_sim` set; that row is what "ranked in" means.
  - Each run re-cuts all NEW jobs (including ranked-in jobs not yet scored), keeps the top `keep_top_n_for_llm`,
    and moves the rest to RANKED_OUT. If the budget guard stops an embedding, nothing is ranked out that run.
- **`score` stage** ([stages/score.py](../src/jobhunt/stages/score.py),
  [stages/score_prompt.py](../src/jobhunt/stages/score_prompt.py),
  [llm/prompts/score.j2](../src/jobhunt/llm/prompts/score.j2), loaded by
  [llm/templates.py](../src/jobhunt/llm/templates.py)):
  - One Haiku call per ranked-in job, best `embed_sim` first. Output is validated as `ScoreResult` from
    `jobhunt.core.contracts`.
  - The static, cached prefix holds the rubric weights and threshold from config, the candidate profile and the
    output rules (remote eligibility judged from the JD text, `archetype_mix` as weights, at most 6 must-haves).
    The posting is the dynamic suffix.
  - An invalid answer is retried once with its validation error appended. A second failure is logged as a stage
    error and the job stays NEW with no Score row, so a 0 is never written.
  - `bank_coverage` is computed in code with `Vocabulary` over the bank. A job is SHORTLISTED when llm_score ≥
    threshold, decision is APPLY, remote_eligible_from_india isn't "no" and bank_coverage ≥ 0.6; otherwise SCORED.
  - The LLM client's budget guard runs before every call, retries included. When it refuses, the stage stops
    with a note and keeps what it already scored. Three provider errors in a row also stop the stage.
- **CLI:** new commands `jobhunt filter`, `jobhunt rank`, `jobhunt score`, and `jobhunt list --min-score N` (best
  score first). `jobhunt show` now prints the score, archetype mix, must-haves, coverage and reasons.
- **Storage:** `ScoreRepo` gains `for_job` and `scored` (each job's newest LLM score, filtered and sorted).
- **Config:** `pipeline.stages` is now `[scrape, filter, rank, score]`, and "internship" is added to the title
  excludes.

### Verified

- **Tests** ([tests/test_filter.py](../tests/test_filter.py), [tests/test_rank.py](../tests/test_rank.py),
  [tests/test_score.py](../tests/test_score.py)), all offline with `FakeClient`:
  - Every filter rule table-driven, and the years parser.
  - The rank cut, re-cutting on later runs with the profile embedding served from cache.
  - `bank_coverage`, including a check that it agrees with the gap lists in the three golden `report.json` files.
  - The shortlist rule at every boundary, the retry path, and budget stops before the first call and midway.
- **Real run (`jobhunt run`) of scrape and filter:**
  - Scrape stored 444 new jobs (jobspy 435, Himalayas 9).
  - Filter dropped 79 and kept 365.

### Not verified

- **Rank and score on real data:** rank stopped at its first Bedrock call with `NoRegionError`. There is no `.env`,
  so boto3 had no AWS region and presumably no credentials. Score then correctly skipped the 365 unranked jobs,
  and nothing was spent.
- **So the "done when" isn't met yet:** ≤40 jobs scored, about $0.20 or less in `jobhunt cost`, and a sensible top
  10.
- **To finish it:**
  1. Copy `.env.example` to `.env` and fill in `AWS_REGION` plus an AWS profile or keys.
  2. Run `jobhunt rank`, then `jobhunt score`. Scrape and filter don't need to run again.
  3. Check with `jobhunt cost --days 1` and `jobhunt list --min-score 0 --limit 10`, and use `jobhunt show <id>`
     for each job's reasons.

### Cost estimate

About **$0.15–0.20** for scoring 40 jobs. This comes from token arithmetic on the real prompt sizes, not a
measured spend. After a real run, the ledger's cache-read column shows whether prompt caching took effect.

### Decisions worth checking

- **Bigger prompt prefix than the spec describes.** Haiku 4.5 only caches a prefix of at least 4,096 tokens, on
  Bedrock too, and rubric plus summary is well under that. So the prefix also holds the full experience bullets
  and the alias vocabulary, about 4,500 tokens with the tool schema. The bullets help the model judge stack fit
  and missing must-haves. The vocabulary makes it spell keywords the way the coverage check and tailor recognise
  them.
- **Profile embedding cache.** It uses the LLM client's prompt-hash cache in the database instead of a separate
  file keyed on the bank's hash. The profile is still re-embedded only when its text changes.
- **Coverage matches the tailor.** `bank_coverage` uses the same evidence rules as the tailor's gap list. A must-have
  outside the vocabulary counts as unevidenced, and a posting with no must-haves gets 1.0.
- **Whole-word title matching.** "sales" no longer excludes "Salesforce", and "intern" no longer excludes
  "Internal", which is why "internship" was added to the config.
- **Pay floor checks INR only.** Sources store annual amounts and there's no currency conversion.

All of this is recorded in ADR-014 in `DECISIONS.md`.

### Findings and open items

- **Parser bugs found on real postings, fixed:** reading the filter's real drops turned up three bugs in the years
  parser, each now covered by a test:
  - Company self-descriptions were read as requirements: "With 15+ years of experience in technology services
    and consulting, **we** work…".
  - So was company age: "a business school with more than 30 years of… **legacy**". A mention is now skipped
    when its sentence goes on to describe the company ("we", "our", "legacy", "history", "heritage").
  - "4+ to 7 years" was read as 7 instead of 4.
- **Six jobs still wrongly filtered (open):** the buggy parser dropped six jobs in the real database before the
  fix, including two "Senior AI/ML Engineer – GenAI" postings. The filter only re-judges NEW jobs, so they are
  still FILTERED_OUT: `36da022e3e`, `f4aec1ec07` (Senior AI/ML Engineer – GenAI), `44a3738518`, `6b1c16ee99`
  (Software Engineer II), and `4f3c1f6eec`, `7441be573d` (Assistant Professor in FinTech). To restore them, run
  `jobhunt status <id> NEW` for each, then `jobhunt filter`.
- **Scrape health (outside this step):** LinkedIn returned 429s, Naukri returned 406s (rate limited, recaptcha),
  Google Jobs returned nothing, and Remotive and Remote OK found no matches. The scrape code wasn't changed here.
- **Known parser limit:** postings that give alternatives ("Master's and 8 years; Bachelor's and 10 years") are
  read as the largest floor, not the easiest path.

### Files

New: [stages/filter.py](../src/jobhunt/stages/filter.py), [stages/rank.py](../src/jobhunt/stages/rank.py),
[stages/score.py](../src/jobhunt/stages/score.py), [stages/score_prompt.py](../src/jobhunt/stages/score_prompt.py),
[llm/templates.py](../src/jobhunt/llm/templates.py), [llm/prompts/score.j2](../src/jobhunt/llm/prompts/score.j2),
[tests/test_filter.py](../tests/test_filter.py), [tests/test_rank.py](../tests/test_rank.py),
[tests/test_score.py](../tests/test_score.py).
Changed: `cli.py`, `plugins.py`, `storage/repos.py`, `config/profile.yaml`, `DECISIONS.md`, `CHANGELOG.md`.

## 2026-11-30 — Prompt 2: Sources and scrape stage

The source plugins, the `scrape` stage and three CLI commands are built and tested, and all three "done when"
checks passed on live data. All 124 tests passed (50 new) and ruff was clean. Nothing in `src/jobhunt/core/` or
`src/jobhunt/resume/` was edited. `make` isn't installed on the Windows dev machine, so ruff and pytest were run
directly from `.venv`.

### Delivered

- **Source contract** ([sources/base.py](../src/jobhunt/sources/base.py)):
  - A source is built as `cls(SourceDeps(http, clock, throttle))` and implements
    `fetch(query, location, hours_old, limit) -> list[RawJob]`.
  - Optional attributes: `remote_only` (each query runs once with no location), `min_interval_s` (gap between
    requests), and a `warnings` list for board-level problems that didn't fail the call.
  - The file also holds `normalize_to_job()`, the `Job.id` hash, and helpers: `get_json` (throttled; a 429 raises
    `RateLimited`), `html_to_text`, `matches_query`, and `FeedSource` for boards that serve one whole feed.
- **Sources**, each with a comment giving the API and terms URL checked on 2026-11-30:
  - `jobspy` ([sources/jobspy.py](../src/jobhunt/sources/jobspy.py)): LinkedIn, Indeed, Glassdoor, Google Jobs
    and Naukri, with `country_indeed="India"`. Naukri is included because jobspy 1.5 supports it. One call per
    query × India location, with all boards searched at once. `RawJob.source` is the board name.
  - `remotive` and `remoteok` ([sources/remotive.py](../src/jobhunt/sources/remotive.py),
    [sources/remoteok.py](../src/jobhunt/sources/remoteok.py)): the whole feed is downloaded once per run and each
    query matched locally. Remotive's terms advise at most 4 calls a day.
  - `himalayas` ([sources/himalayas.py](../src/jobhunt/sources/himalayas.py)): pages through
    `search?country=India&sort=recent`, which returns jobs open to India, including worldwide ones. `Job.url` is
    the board's `applicationLink`, as its terms require.
- **`scrape` stage** ([stages/scrape.py](../src/jobhunt/stages/scrape.py)):
  - Runs every source in `search_sources` in order. Postings are normalised and stored with `JobRepo.upsert`.
  - Requests to each board are spaced by its `min_interval_s` plus jitter.
  - On a 429 it retries up to 3 times, waiting 10 s × 2ⁿ (or the board's Retry-After) plus jitter. If the board
    is still refusing, that source's remaining queries are skipped.
  - A failing query only adds a note. A source fails the stage only if it can't start or every one of its
    queries fails. Error text in notes is capped at 300 characters; the full error goes to the log.
  - The notes give fetched/new/duplicate counts per source (plus enriched and invalid when non-zero), a
    per-board breakdown, and a de-duplicated summary of each source's warnings.
- **Storage:**
  - `JobRepo.upsert` inserts a new job. For a job already stored, it only fills field groups that are empty
    (description; posted date; salary min/max/currency together). Identity, source and status never change.
  - `JobRepo.search` lists jobs by status and/or id prefix.
- **CLI:**
  - New commands: `jobhunt scrape`, `jobhunt list [--status] [--limit]`, and `jobhunt show JOB_ID` (a unique id
    prefix is enough). `list` and `show` print local dates.
  - When output is redirected (a pipe, a file, a cron log) it is written as UTF-8. Before this,
    `jobhunt list > file` crashed on Windows, which writes redirected output as cp1252, as soon as it reached a
    location like "Hyderābād".
- **Config:** `profile.yaml` enables `[jobspy, remotive, remoteok, himalayas]` and `pipeline.stages: [scrape]`.
  `python-jobspy>=1.5` is added to `pyproject.toml`.

### Verified

- **Tests** ([tests/test_sources.py](../tests/test_sources.py), [tests/test_scrape.py](../tests/test_scrape.py),
  plus an `upsert` test in `test_storage.py`), all offline:
  - Id normalisation and each board adapter on canned responses (httpx `MockTransport`; a stub in place of
    jobspy's search call).
  - Dedupe within one run and across runs; status never overwritten; missing fields filled from a later sighting.
  - One failing source doesn't stop the others, and one failing query doesn't stop its source.
  - 429 handling: exponential backoff, honouring Retry-After, and giving up on a board that keeps refusing.
  - A new source picked up purely by registration plus a config entry, using a dummy source in the test.
  - The CLI commands, and `list` writing to a cp1252 pipe.
- **Live runs** into a scratch data folder, so the real `data/jobhunt.db` was untouched:

  | Check | Result |
  |---|---|
  | 100+ jobs | Run 1 stored **480 new jobs** in about 27 minutes, exit 0 |
  | Second run mostly duplicates | Run 2: jobspy reported **749 duplicates vs 24 new** (about 97%) |
  | One broken source doesn't stop the others | Google Jobs failed on all 12 calls while the other boards and sources carried on. A DNS outage in run 2 also killed one jobspy query and two Remotive fetches; each became a note and the run finished |

- **Run 1 breakdown:** jobspy fetched 933 postings (Naukri 374, LinkedIn 250, Indeed 155, Glassdoor 154) and stored
  470 new ones. Upsert filled 20 missing LinkedIn descriptions from later sightings. Himalayas added 10.

### Decisions worth checking

- **What "normalized" means in the job id:**
  - Company, title and location are accent-folded and case-folded, and punctuation becomes spaces.
  - Legal suffixes are dropped from company names (Inc, Ltd, Pvt, Private Limited, …), and a trailing
    "remote"/"hybrid" from titles.
  - A location is its first comma-separated part through a small city-alias table (Bangalore → bengaluru,
    Gurgaon → gurugram, …), and every remote job's location counts as "remote".
- **A job seen again can still change.** It isn't purely insert-only: empty field groups can be filled. Status is
  never touched, so a seen job is still never reprocessed.
- **Rate limits never fail the run outright.** A board that keeps refusing has its remaining queries skipped and
  noted; only a source whose every query fails is a stage error.
- **One prompt-1 test changed.** `test_run_with_no_stages_configured_still_writes_a_manifest` now uses its own copy
  of the config with no stages. Otherwise it would scrape the live internet now that `scrape` is enabled.

All of this is recorded in ADR-013 in `DECISIONS.md`.

### Findings and open items

- **Remotive yields almost nothing.** Its free API returns the same 16 jobs whatever the parameters, and they are
  days old because of its stated 24-hour delay. Real volume is on its paid API ($5k/mo). It costs one request a
  day, so it was left on; remove it from `search_sources` to drop it.
- **Remote OK is low volume.** The feed is only the latest 100 postings across all fields, and only one was a
  data-science job.
- **jobspy boards get blocked:**
  - LinkedIn returns 429 on job detail pages, so about a third of its jobs arrived without a description.
  - Naukri returns 406 ("rate limited") after the first few calls.
  - Google Jobs returns no data from this network, even with an explicit search phrase.
- **Runs are slow.** About 27 minutes per run, mostly LinkedIn detail pages. That's fine for a daily schedule;
  lowering `search.results_per_query` would shorten it.
- **Some duplicates across boards won't merge.** Indeed sometimes gives only a state ("TS, India"), so its copy of a
  job doesn't match the city version from other boards. Two openings with the same title at the same company in
  the same city also share an id.

### Files

New: [sources/](../src/jobhunt/sources/) (`base.py`, `jobspy.py`, `remotive.py`, `remoteok.py`, `himalayas.py`),
[stages/scrape.py](../src/jobhunt/stages/scrape.py), [tests/test_sources.py](../tests/test_sources.py),
[tests/test_scrape.py](../tests/test_scrape.py).
Changed: `cli.py`, `plugins.py`, `storage/repos.py`, `config/profile.yaml`, `pyproject.toml`,
`tests/test_runtime.py`, `tests/test_storage.py`, `docs/EXTENDING.md`, `README.md`, `DECISIONS.md`,
`CHANGELOG.md`.

## 2026-11-30 — Prompt 1: Foundation (config, storage, LLM client, run context)

The config loader, storage layer, LLM client and run wiring are built around the existing core. Two of the three
"done when" checks passed. All 74 tests passed (the 33 original plus 41 new) and ruff was clean. Nothing in
`src/jobhunt/core/`, `src/jobhunt/resume/` or `tests/golden/` was edited. `make` isn't installed on the Windows dev
machine, so ruff and pytest were run directly from `.venv`.

### Delivered

- **Config** ([config.py](../src/jobhunt/config.py)):
  - Pydantic models with `extra="forbid"` for `profile.yaml` and `models.yaml`, as in SPEC §6. Description regexes
    must compile, and the rubric weights must sum to 1.
  - `load_all()` loads all five config files, checks the bank's tags against `aliases.yaml`, and stores a sha256
    of each file for the run manifest.
  - It checks every plugin name in config against the registry and reports every unknown name in a single
    `ConfigError` that names the file and the list.
  - Example `config/profile.yaml` and `config/models.yaml` are included.
- **Storage** ([storage/](../src/jobhunt/storage/)):
  - All SPEC §5 tables: `Job`, `Score`, `Draft`, `LLMCall`, `PromptCache` and `StatusEvent`.
  - `JobRepo`, `ScoreRepo`, `DraftRepo` and `LedgerRepo` are the only code that issues queries, and each write
    commits immediately.
  - `set_status(job, new, note)` validates the new status and writes a `StatusEvent`. A no-op change writes
    nothing.
- **LLM** ([llm/](../src/jobhunt/llm/)):
  - `LedgeredClient` holds the logic every provider shares: the prompt-hash cache, the budget guard, output
    validation, and a ledger row for every call.
  - `BedrockClient` uses the Converse API. The Pydantic model becomes a forced tool schema, with `$ref`s inlined.
    A `cachePoint` follows the static prompt prefix. Titan v2 embeddings use 512 dimensions and are normalized.
    Throttling gets exponential backoff with jitter.
  - `FakeClient` returns deterministic canned outputs and hash-derived unit vectors. It estimates token counts, so
    its costs are non-zero.
  - `make_llm()` picks the client by `models.yaml` `provider`, and `--dry-run` forces the fake.
  - `budget.py` provides `today_spend()`, `can_spend()`, `cost_usd()` and `daily_totals()`.
- **Run wiring** ([runtime.py](../src/jobhunt/runtime.py)) builds a `RunContext` with services `{"db", "llm",
  "clock", "notifier"}` and writes `data/runs/<run_id>/manifest.json`. The manifest records the git commit and
  dirty flag, package and contract versions, LLM provider, config hashes and stage results.
- **CLI** ([cli.py](../src/jobhunt/cli.py)):
  - `jobhunt init` prints a summary of config, models, bank size, and configured and registered plugins.
  - `jobhunt cost [--days]` totals spend per day and purpose.
  - `jobhunt run [--dry-run]` is a minimal version so the Makefile targets work.
- **Project files:**
  - Dependencies in `pyproject.toml`, and the `jobhunt` entry point.
  - Makefile targets `run` and `dry-run`, and `scripts/` added to lint.
  - `.env.example`. `.gitignore` already covered `data/` and `.env`.
  - [scripts/bedrock_smoke.py](../scripts/bedrock_smoke.py) for one real Haiku call.

### Verified

- **Tests** ([tests/test_config.py](../tests/test_config.py), [tests/test_storage.py](../tests/test_storage.py),
  [tests/test_llm.py](../tests/test_llm.py), [tests/test_runtime.py](../tests/test_runtime.py)), all offline with
  `FakeClient` or a stub Bedrock runtime and a temp SQLite file:
  - SPEC §6 examples validate; key typos, unknown plugin names (stage, source, notifier, renderer), bad regexes and
    bad weights fail loudly.
  - Status events, no-op status changes, `add_if_new` never overwriting, JSON columns, naive timestamps refused.
  - Cost math, a ledger row per call, cache hits at cost 0 that skip the provider, invalid output ledgered but not
    cached, the budget refusing before the call, cache hits allowed once the budget is spent, "today" as the local
    day.
  - Bedrock request shape (tool choice, `cachePoint`, system prompt), usage priced from Converse fields, throttling
    backoff and giving up, non-retryable errors raised at once, Titan request body.
  - Manifest contents, run-context services, `init` (including failing on an unknown plugin), `cost`, and `run`
    with no stages.
- **Manual:** `jobhunt init`, `jobhunt run --dry-run` and `jobhunt cost` all exited 0 against the real `config/`.

### Not verified

- **Real Haiku call:** the dev machine had no AWS credentials. `scripts/bedrock_smoke.py` stops at "Unable to
  locate credentials" before sending anything, so nothing was spent and no ledger row was written. To check: set
  `AWS_PROFILE`/`AWS_REGION` in `.env`, run the script (a second run should be a $0 cache hit), then
  `jobhunt cost --days 1`.
- **Bedrock ids:** `global.anthropic.claude-haiku-4-5-20251001-v1:0` is used for scoring. The drafting id is the
  Sonnet 4.5 global profile, standing in because the newest Sonnet's Bedrock id couldn't be confirmed. Check both
  in the console. Sonnet 5.x rejects forced tool use, so set `tool_choice: auto` for it.

### Decisions worth checking

- **Plugin lists in `profile.yaml` started empty.** `load_all()` refuses unregistered names, so the spec's full
  lists would have failed `jobhunt init` before the plugins existed. Prompts 2–5 have since filled them in.
- **`models.yaml` has optional keys beyond SPEC §6:** `provider`, `region`, `cache_write_per_m` (default 1.25 ×
  input), `max_output_tokens` and `tool_choice`. All have defaults, so the spec example still validates.
  `LLMCall` also gained `cache_write_tokens`.
- **The budget guard lives inside the client.** Before any uncached call whose worst-case estimate would pass the
  daily cap, it raises `BudgetExceeded`, so no stage can bypass it.
- **Timestamps are timezone-aware and stored as UTC.** SQLModel 0.0.50 rejects naive datetimes, and the repos also
  refuse them rather than guess.
- **`runtime.py` isn't in the SPEC §4 layout.** It keeps `cli.py` thin and the wiring testable. `open_run` yields
  a `Run` handle (context, data dir, start time) instead of adding attributes to core's `RunContext`.

All of this is recorded in ADR-012 in `DECISIONS.md`.

### Findings and open items

- **boto3 ignores `AWS_REGION`.** It reads only `AWS_DEFAULT_REGION`, while `.env.example` and Docker use
  `AWS_REGION`. `BedrockClient` now falls back to `AWS_REGION`, with a regression test.
- **CLI output is ASCII** so it doesn't crash on Windows cp1252 consoles. Prompt 2 later made redirected output
  UTF-8.

### Files

New: [config.py](../src/jobhunt/config.py), [plugins.py](../src/jobhunt/plugins.py),
[runtime.py](../src/jobhunt/runtime.py), [cli.py](../src/jobhunt/cli.py), [storage/](../src/jobhunt/storage/)
(`db.py`, `models.py`, `repos.py`), [llm/](../src/jobhunt/llm/) (`base.py`, `budget.py`, `bedrock.py`, `fake.py`,
`client.py`), `config/profile.yaml`, `config/models.yaml`, `.env.example`,
[scripts/bedrock_smoke.py](../scripts/bedrock_smoke.py), [tests/test_config.py](../tests/test_config.py),
[tests/test_storage.py](../tests/test_storage.py), [tests/test_llm.py](../tests/test_llm.py),
[tests/test_runtime.py](../tests/test_runtime.py).
Changed: `pyproject.toml`, `Makefile`, `tests/conftest.py`, `README.md`, `DECISIONS.md`, `CHANGELOG.md`.

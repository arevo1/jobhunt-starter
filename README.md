# jobhunt

Personal job-search pipeline that runs once a day: **scrape → filter → rank → score → tailor → draft → digest**.
It emails you a short list of well-fitting roles, each with a truthful tailored resume, a cover note and a referral DM.
It never auto-applies and never logs into job boards.

## Status

| Part | State |
|---|---|
| `core/` (plugin registry, stage runner, contracts), `resume/` (deterministic tailoring) | ✅ built, tested (golden files) |
| config, storage, LLM client (Bedrock + fake), budget guard, run manifests | ✅ |
| sources (jobspy, remotive, remoteok, himalayas) and all seven stages | ✅ |
| notifiers (email, file), `jobhunt label` / `jobhunt eval` | ✅ |
| Docker image, daily schedule, CI (`make check` on every push) | ✅ |

## Setup

You need an AWS account with Bedrock access to Claude Haiku 4.5, Claude Sonnet and Titan Embeddings v2 through the
**global** inference profiles (see `config/models.yaml`), and a Gmail app password for the digest.

1. **Config.** Copy `.env.example` to `.env` and fill in the AWS profile/region and `SMTP_*`. Set `digest.to` in
   `config/profile.yaml` (the email notifier refuses the placeholder). Check the model ids in `config/models.yaml`
   against your Bedrock console.
2. **Docker (recommended for the daily run).**
   ```bash
   make build        # python:3.12-slim + uv + the typst wheel; fonts bundled, so rendering needs no network
   make dry-run      # whole pipeline with a fake LLM; writes data/outputs/digest_<date>.html, sends nothing
   make run          # the real thing: Bedrock calls (within budget.daily_usd_cap) and the email
   ```
   `config/` is mounted read-only and `data/` read-write. `.env` and `~/.aws` are mounted when they exist and are
   never copied into the image (`.dockerignore`). AWS credentials come from either place: static keys in `.env`, or
   a profile in `~/.aws`. For AWS SSO, run `aws sso login` on the host first. The container's clock is
   `Asia/Kolkata`, so "today" (budget, draft cap, digest) is the IST day. Use `make shell` for any other command
   inside the container.
3. **Local (for development, labelling and ad-hoc commands).**
   ```bash
   python -m venv .venv && source .venv/bin/activate    # or `uv venv && uv pip install -e ".[dev]"`
   make install && make check                           # ruff + tests, all offline
   jobhunt init                                         # create data/jobhunt.db, validate all config
   python scripts/bedrock_smoke.py                      # one real Haiku call; `jobhunt cost` shows it
   make local-dry-run                                   # same as `make dry-run`, from your venv
   ```
   The container and your venv share `data/jobhunt.db`, so you can run the schedule in Docker and do
   `jobhunt list`, `label` or `status` locally.

## Schedule: daily at 07:30 IST

Build the image once (`make build`). Docker must be running at 07:30. On a Mac, turn on Docker Desktop's
"Start when you sign in".

**Linux (cron).** `scripts/cron.example` has the entry. Replace `/home/you/jobhunt` with your clone, then
`crontab -e` and paste it. `CRON_TZ=Asia/Kolkata` pins the time to IST on cronie (Fedora, Arch, RHEL).
Debian/Ubuntu cron ignores `CRON_TZ`. On those, if `date` shows UTC, use the commented `0 2 * * *` line (07:30 IST
is always 02:00 UTC). Output goes to `data/cron.log`, and every run also writes `data/runs/<run_id>/manifest.json`.

**macOS (launchd).** Save this as `~/Library/LaunchAgents/com.jobhunt.daily.plist`, with your clone's path:
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.jobhunt.daily</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string><string>-c</string>
    <string>cd "$HOME/jobhunt" &amp;&amp; make run >> data/cron.log 2>&amp;1</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>7</integer><key>Minute</key><integer>30</integer></dict>
</dict>
</plist>
```
Then `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.jobhunt.daily.plist`. To test it now, run
`launchctl kickstart gui/$(id -u)/com.jobhunt.daily`. launchd uses the Mac's local time: if the Mac isn't set to
IST, convert 07:30 IST yourself. A run missed while the Mac slept starts when it wakes.

## Daily workflow

1. **07:30**: the schedule runs the pipeline and the digest arrives. It shows the day's counts and spend, then the
   top cards: score, decision, archetype mix, must-have coverage, honest gaps, reasons, cover note and DM. The
   tailored PDFs are attached.
2. **Review**: open each PDF and check the gaps. `jobhunt show <id>` prints the full posting and score details.
   Each `data/outputs/<job_id>/report.json` explains why every bullet was picked.
3. **Apply by hand**, then record it: `jobhunt status <id> APPLIED --note "via referral"`. Later moves are
   `INTERVIEW`, `REJECTED`, `OFFER` or `SKIPPED`. Each move is kept as a StatusEvent for funnel numbers.
4. **Weekly**: `jobhunt label --limit 15` (≈5 minutes), then `jobhunt eval` and `jobhunt cost --days 7`.
5. **When something's off** (a wrong shortlist, a weak resume), use the change-request template in `PROMPTS.md`.

### Is the shortlist trustworthy? `jobhunt label` + `jobhunt eval`

`jobhunt label` shows scored jobs you haven't labelled, best LLM score first. You answer *would you apply?*
(y/n) and give your own 0–100 fit score. Each answer is appended to `data/labels.csv` straight away, so `q` or
Ctrl-C loses nothing. The card is **blind**: it never shows the model's score, decision or reasons, so they can't
anchor your answer. You can also edit `labels.csv` by hand (`job_id,my_relevant,my_score`); if a job has two rows,
the last one counts.

`jobhunt eval` compares your labels with each job's newest LLM score:

| Metric | Meaning |
|---|---|
| precision@10 | Of the 10 labelled jobs the model scored highest, the share you'd apply to. Aim for **≥ 0.70** before trusting the shortlist blindly. |
| Spearman | Rank agreement between `llm_score` and your score (1 = same order). |
| decision agreement | How often the model's `APPLY` matches your "relevant" (WATCH and SKIP count as not relevant), with the full decision × relevance table. |
| biggest disagreements | The 5 largest score gaps, with the model's reasons, so you can see *why* it was wrong. |

Under 30 labels the numbers are noisy, and the report says so. If precision is low, the disagreements usually
point to the fix: a filter (`profile.yaml`), a synonym (`aliases.yaml`), missing work in `resume_bank.yaml`, or
the rubric in `llm/prompts/score.j2`.

## Cost

These are estimates at the prices in `config/models.yaml` (USD per million tokens). Input sizes were measured on
the real prompts in a dry run; output sizes are typical for the schema. Run `jobhunt cost` to see actual spend.

| Step | Model | Per item | Typical day | Day cost |
|---|---|---|---|---|
| rank (embeddings) | Titan v2 | ~210 tokens in | 100–400 new postings | < $0.01 |
| score | Haiku 4.5 | ~4.1k cached prefix ($0.10/M) + ~0.4k in + ~500 out ≈ $0.0035 | ≤ 40 (`keep_top_n_for_llm`) | ≈ $0.14 (≈ $0.28 if the cache misses) |
| draft | Sonnet | ~1.7k in + ~250 out ≈ $0.009 | ≤ 5 (`max_drafts_per_day`) | ≈ $0.05 |
| **Total** | | | | **≈ $0.20/day (≈ ₹17), ≈ $6/month** |

Hard cap: `budget.daily_usd_cap` ($0.50). Before each uncached call the client estimates its worst-case cost; if
it would cross the cap, the stage stops cleanly and the digest says so. Re-runs on the same day reuse the prompt
cache at $0.

## v2 roadmap

Each item goes in through an existing extension point (SPEC §10 table), so `core/` and the resume engine don't
change unless the item says so.

| Item | Extension point (SPEC §10) | Shape |
|---|---|---|
| **LangGraph human-in-the-loop drafting** | *a new pipeline step*: `stages/draft_hitl.py`, registered as `stage` `draft_hitl`, replaces `draft` in `profile.yaml` `pipeline.stages` | A graph of draft → number/word checks → **interrupt** for your edit or approval (a `jobhunt approve <id>` command resumes it) → revise. Checkpoints live in the DB. Calls go through the existing `LLMClient`, so cache, ledger and budget still apply. Approval sets `Draft.approved`. LangGraph is imported only by this module. |
| **LLM bullet-suggest with diff + validator** | *a new wording rule* (`transform` plugin in `resume.yaml` `transforms`) plus *a new truthfulness check* (`validator` plugin in `resume.yaml` `validators`). The suggestions themselves come from *a new pipeline step* (`stages/suggest.py`), because transforms stay pure. Gated by `features.llm_bullet_suggest`. | The stage asks the model for rewordings of the selected bullets and stores them with a word-level diff for your approval. The transform applies only approved ones. The validator rejects any suggestion that adds a number, a skill or a canonical term the bank can't evidence. Passing suggestions to the engine changes `TailorRequest`, a contract change: ADR + `CONTRACT_VERSION` bump first. Golden files are unchanged while the flag is off. |
| **Postgres** | No plugin: config only (`JOBHUNT_DB_URL`, read by `storage/db.py`). SPEC §3 keeps storage ORM-only so this is a URL change. | Add `psycopg[binary]`, set `JOBHUNT_DB_URL=postgresql+psycopg://…`, and run a Postgres service next to the container. The additive column migration in `storage/db.py` is written dialect-neutrally but has only been run on SQLite, so test it first. Adopt Alembic at the first non-additive schema change. |
| **Telegram notifier** | *a new alert channel*: `notify/telegram.py`, registered as `notifier` `telegram`, added to `profile.yaml` `digest.notifiers` | Sends the subject plus a short summary and uploads the PDFs. `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` come from `.env`, read at send time. Tested like `tests/test_notify.py`. A dry run never fires it. |

## Where things live

| File | What it holds | You edit it when… |
|---|---|---|
| `config/profile.yaml` | search, filters, thresholds, budget, which plugins run | you want different jobs or a different daily cap |
| `config/models.yaml` | model ids and prices | Bedrock ids or prices change |
| `config/resume_bank.yaml` | **content**: your verbatim resume (frozen fields + bullets) | you add or reword work |
| `config/aliases.yaml` | **vocabulary**: true synonyms vs match-only terms | a posting's wording isn't recognised |
| `config/resume.yaml` | **policy**: page budget, weights, style, plugin order | you want different resume behaviour, no code |
| `data/` (gitignored) | `jobhunt.db`, `outputs/<job_id>/`, `runs/<run_id>/manifest.json`, `labels.csv`, `cron.log` | never by hand, except `labels.csv` |

## Read next
- `SPEC.md`: what was built and the architecture rules (§10) every change follows.
- `docs/EXTENDING.md`: step-by-step recipes for every extension point.
- `PROMPTS.md`: the build prompts and the change-request template for after the MVP.
- `DECISIONS.md`: why things are the way they are. `CHANGELOG.md`: what changed.

# Job Search Pipeline

Personal job-search tool. `README.md` is the original loose plan; this file is the working reference.

## Current state

| Stage | Status |
|---|---|
| 1. Scrape | **Done.** Greenhouse + Lever + Ashby + Workday + USAJOBS JSON APIs. |
| 2. SQLite archive | **Done.** UPSERT pipeline with first/last-seen tracking. |
| 3. LLM ranking | **Done.** `messages.parse` against profile/, prompt-cached prefix, recency blended at query time. |

## Stack

- Python 3.12 in `.venv/` (`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`)
- Deps: `requests`, `PyYAML`, `openpyxl` (seed script only), `anthropic`, `openai`, `google-genai`, `python-dotenv` (step 3)
- SQLite via stdlib `sqlite3`, WAL mode
- No formal migrations — `CREATE TABLE IF NOT EXISTS` at connect time
- Step 3 needs API keys in `.env` (see `.env.example`): `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`
- USAJOBS scraping needs `USAJOBS_API_KEY` + `USAJOBS_USER_AGENT` (the email registered with the key). Free key at developer.usajobs.gov.

Run everything as `.venv/bin/python -m job_search ...`.

## Layout

```
README.md                       user's loose original plan (don't rewrite)
job_targets.xlsx                AI-generated industry target list (138 companies); gitignored, maintainer-local
labs_and_schools.md             curated list of lab + university targets; gitignored, maintainer-local
profile/                        resume .txt + goals.md (gitignored, input for step 3); goals.example.md is the shipped template
companies.example.yaml          starter config (one entry per ATS); copy to companies.yaml
companies.yaml                  curated scrape config (slug ↔ ATS mapping, optional params); gitignored, kept local
companies.yaml.draft            seed-script output; gitignored
requirements.txt
data/
  raw/<source>/<slug>/<run_id>.jsonl   per-scrape snapshots (gitignored)
  jobs.db                              SQLite (gitignored)
scripts/seed_companies_from_xlsx.py    one-shot xlsx → yaml draft + API probe (Greenhouse/Lever)
scripts/probe_workday.py               follow careers URL → detect Workday tenant/wd/board
job_search/
  __main__.py / cli.py          argparse entry; subcommands list-companies,
                                scrape, ingest, stats, rank, top
  models.py                     Listing dataclass (the wire format)
  http.py                       shared requests.Session + get_json + post_json
  storage.py                    JSONL writer + make_run_id()
  config.py                     companies.yaml loader → list[CompanyConfig] (with optional params dict)
  db.py                         schema + connect() + parse_run_id() + to_iso_utc()
  ingest.py                     discover() / ingest_file() / run_ingest()
  profile.py                    load_profile() → resume_text + goals_text + hash
  rank.py                       rank_pending_multi(scorers=[...]) orchestrator
  scoring.py                    recency_score() + combined_score() + consensus_score()
  scorers/
    __init__.py                 MODEL_ALIASES, CHEAP_TIER, build_scorer(), build_scorers(), resolve_model()
    base.py                     Scorer ABC, Score (Pydantic), ScoreResult, SYSTEM_PROMPT, PRICING, listing_text()
    anthropic_.py               AnthropicScorer (cache_control on goals block)
    openai_.py                  OpenAIScorer (Responses API, auto prefix-cache)
    gemini_.py                  GeminiScorer (thinking_budget=0 — critical)
  sources/
    base.py                     Source ABC: fetch(slug, company_name, params=None) -> Iterator[Listing]
    greenhouse.py / lever.py / ashby.py / workday.py / usajobs.py
```

## Common commands

```bash
.venv/bin/python -m job_search list-companies              # resolved YAML config
.venv/bin/python -m job_search scrape                      # all companies
.venv/bin/python -m job_search scrape --company Anthropic
.venv/bin/python -m job_search scrape --source lever       # also: greenhouse, ashby, workday, usajobs
.venv/bin/python -m job_search ingest                      # JSONL → SQLite (idempotent)
.venv/bin/python -m job_search ingest --file path.jsonl
.venv/bin/python -m job_search stats                       # totals + top companies
.venv/bin/python -m job_search rank                        # LLM-score open jobs (default: flash)
.venv/bin/python -m job_search rank --all                  # score with both cheap-tier models (flash + gpt)
.venv/bin/python -m job_search rank --limit 50 --model gpt
.venv/bin/python -m job_search rank --rerank               # force re-score everything
.venv/bin/python -m job_search top                         # consensus view (flash/gpt mean)
.venv/bin/python -m job_search top --n 25                  # top by combined fit × recency
.venv/bin/python -m job_search top --model flash           # single-model view
.venv/bin/python -m job_search top --company Anthropic --no-recency
.venv/bin/python scripts/seed_companies_from_xlsx.py       # regenerate yaml draft (Greenhouse/Lever)
.venv/bin/python scripts/probe_workday.py --url <URL>      # detect Workday tenant from careers URL
.venv/bin/python scripts/probe_workday.py                  # probe the built-in EXAMPLE_TARGETS list
```

`-v` on any subcommand enables DEBUG logging.

## Data flow

`Source.fetch()` yields `Listing` → `storage.write_jsonl` writes `data/raw/<source>/<slug>/<run_id>.jsonl` → `ingest.run_ingest` UPSERTs into SQLite → `stats` / direct SQL reads.

`run_id` format: `2026-04-28T12-27-27Z` — UTC, with `-` replacing `:` in the time portion (filesystem-safe). `db.parse_run_id()` reverses that. All timestamps in SQLite are ISO8601 UTC strings; they sort lexicographically the same as chronologically.

## Schema

Defined in `job_search/db.py`. Three tables:

- **`jobs`** — one row per `(source, slug, external_id)`. Carries `title, url, location, department, team, posted_at, updated_at_ats, description_html, raw_json, first_seen_at, last_seen_at, is_open`.
- **`ingested_runs`** — idempotency log. PK `(run_id, source, slug)`. One row per JSONL file ingested.
- **`rankings`** — LLM scoring results. UNIQUE `(job_id, profile_hash, model)` — history preserved across profile edits and model swaps. Carries `fit_score` (0-100), `reasoning`, `scored_at`, and per-call token counts (`input_tokens, output_tokens, cache_read_tokens, cache_write_tokens`).

Freshness signals (used by `top`'s combined score):
- `posted_at` — ATS-reported. Sometimes unreliable or missing.
- `first_seen_at` — earliest run that contained this job. Always reliable.
- `last_seen_at` — latest run.
- `is_open` — derived; `1` iff `last_seen_at == MAX(run_timestamp_utc)` for the scope. Recomputed at the end of every `ingest_file` call.

Recency is computed in `scoring.recency_score()` as exponential decay over `posted_at` (or `first_seen_at` fallback) with a 30-day half-life. `combined_score(fit, recency, recency_weight=0.5)` blends the LLM fit score with recency at query time — re-tuning the weight or half-life does **not** require re-scoring.

## Design choices to preserve

These were chosen on purpose; don't quietly undo them.

- **Scrape and ingest are separate CLI commands**, not chained. Old JSONL is replayable after a schema change; a flaky network during scrape never half-corrupts the DB.
- **`companies.yaml` is hand-curated and separate from `job_targets.xlsx`.** xlsx is AI-generated and regenerable; YAML is the machine-readable source of truth. It's gitignored to keep the target list private — `companies.example.yaml` is the shipped starter (copy it to `companies.yaml`).
- **`is_open` is recomputed per scope** rather than maintained incrementally during UPSERT (see `RECOMPUTE_OPEN_SQL` in `ingest.py`). Makes ingestion order-independent — backfilling old runs never corrupts open/closed state.
- **`description_html` and `raw_json` are stored in `jobs`.** ~25 MB at this scale, fine. Step 3 needs the full text; raw helps debug.
- **JSONL files are kept after ingest.** Audit trail / replay source. Not pruned.
- **Greenhouse + Lever + Ashby + Workday + USAJOBS.** The `Source` ABC is the seam for additional families (SelectMinds, iCIMS, SuccessFactors, Taleo, custom). `fetch(slug, company_name, params=None)` — `params` is the per-source extras dict from `companies.yaml` (Workday's `wd`/`board`, USAJOBS query filters). Existing JSON-only sources ignore it.
- **Workday termination is dedupe-based, not `total`-based.** The `total` field is only populated on page 1; later pages report 0. Past the end, Workday wraps and replays earlier postings rather than 404'ing. The adapter terminates when a page yields no new IDs.
- **Workday board names are not always sane.** One real tenant's board is literally `Externa` (a typo that was never fixed). Always verify by hitting the API, never assume "External".
- **USAJOBS auth headers are required.** `Host: data.usajobs.gov`, `User-Agent: <registered email>`, `Authorization-Key: <key>`. The session's default UA is *not* sufficient — UA must be the email registered with the key.
- **USAJOBS Organization codes are not intuitive.** DOE = `DN` (not `DE`), NIST = `CM57`, NOAA = `CM54`, NASA = `NN`, AFRL lives under `AF1M` (Air Force Materiel Command). Authoritative list: `data.usajobs.gov/api/codelist/agencysubelements`.
- **Profile hash drives re-rank, not a version string.** Edit `goals.md` → hash changes → next `rank` call re-scores under the new hash, leaving prior rows in place. No version bumps needed.
- **Recency lives in scoring, not in the prompt.** The LLM scores fit only; recency is multiplied in at query time. Re-tuning the half-life / weight is free.
- **Resume passed as plain text** (`profile/*.txt`) in a text block. User converts the PDF themselves; no `pypdf` dep. Smaller cached prefix than the base64 PDF.
- **Cache breakpoint at end of `goals.md` block** (system + resume + goals are stable; per-listing text is the variable suffix). Applies to Anthropic only — OpenAI/Gemini use automatic prefix caching (no explicit opt-in needed).
- **One listing per request, sequential.** Simpler than batched-multi-listing prompts; cache reads make the cost OK. Move to Batches API only if scoring thousands unattended.
- **Multi-model consensus at query time, not write time.** `top` computes the mean of available per-model scores from the `rankings` table. Re-tuning the combination (weights, normalization) is free — no re-scoring required.
- **`--all` iterates listings outer, scorers inner.** A per-listing error on one scorer doesn't block others; `PENDING_SQL` (per model) naturally picks up failed rows on re-run.
- **Gemini `thinking_budget=0` is mandatory.** Gemini 2.5 Flash has thinking ON by default; disabling it prevents ~5× output cost overrun. Set in `scorers/gemini_.py:GenerateContentConfig`. Do not remove.
- **Pricing in `scorers/base.py:PRICING` is a 4-tuple** `(in, out, cache_read_mult, cache_write_mult)`. Anthropic: read=0.10×, write=1.25×. OpenAI/Gemini: write=0 (auto cache, no explicit write cost). TODO entries for GPT-5-mini and Gemini 2.5 Flash need price confirmation.

## Known gaps

- **Unresolved TODO slugs in `companies.yaml`.** The seed script's `ATS_Hint` column is AI-guessed, so some entries point at an ATS the company doesn't actually expose publicly — resolve by verifying the board and filling in or removing.
- **Roadmap families not yet adapted:** Oracle SelectMinds, iCIMS, SAP SuccessFactors, Oracle Taleo Enterprise. Each is a single family adapter that unlocks several employers at once (national labs, universities, F500, defense primes).
- **No `custom` ATS dispatch yet.** Sites that don't fit any family adapter (e.g. an Oracle EBS iRecruitment portal, or a heavy-JS careers site with no JSON API) need a `sources/custom/` package with per-slug handlers — sketched in conversation, not yet built.
- **DOD lab coverage via USAJOBS is partial.** A couple of agency Organization codes are wired (e.g. AFRL = `AF1M`, ONR = `NV14`); many more DOD R&D orgs need their sub-codes looked up and added.
- **University coverage not yet probed.** Many universities run Workday or PeopleSoft; the PeopleSoft family isn't adapted yet.
- **No tests.** Smoke tests are manual via the recipes below.
- **`profile/goals.md` template is empty by default** — the user must hand-edit before `rank` produces useful scores. Resume alone gets you a coarse signal; goals are what separate fit from misfit at the top of the list.
- **No Batches API.** Sequential ranking only. Add when overnight bulk runs at 50% cost are worth the polling-loop complexity.
- **No tag/flag extraction** (`requires_clearance`, `remote_friendly`, etc.). Reasoning string carries the rationale.

## Verification recipes

Schema invariants (all three should print `0`):

```bash
.venv/bin/python -c "
import sqlite3
c = sqlite3.connect('data/jobs.db')
print('null first_seen:',
      c.execute('SELECT COUNT(*) FROM jobs WHERE first_seen_at IS NULL').fetchone()[0])
print('first_seen > last_seen violations:',
      c.execute('SELECT COUNT(*) FROM jobs WHERE first_seen_at > last_seen_at').fetchone()[0])
print('is_open=1 mismatches:',
      c.execute('''SELECT COUNT(*) FROM jobs j
                    WHERE j.is_open = 1 AND j.last_seen_at <> (
                        SELECT MAX(run_timestamp_utc) FROM ingested_runs r
                         WHERE r.source = j.source AND r.slug = j.slug)''').fetchone()[0])
"
```

Inspect a sample row:

```bash
.venv/bin/python -c "
import sqlite3
c = sqlite3.connect('data/jobs.db'); c.row_factory = sqlite3.Row
r = c.execute('SELECT * FROM jobs WHERE is_open=1 LIMIT 1').fetchone()
for k in r.keys(): print(f'{k:18} {str(r[k])[:100]!r}')
"
```

End-to-end smoke test for a fresh checkout:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m job_search scrape --company Anthropic    # ~454 listings
.venv/bin/python -m job_search ingest
.venv/bin/python -m job_search stats
```

Step-3 smoke test (requires `ANTHROPIC_API_KEY` and a filled-in `profile/goals.md`):

```bash
.venv/bin/python -m job_search rank --limit 5 -v --model haiku    # ~$0.014
.venv/bin/python -m job_search top --n 5
.venv/bin/python -m job_search rank --limit 5 --model haiku --dry-run  # confirms idempotency
```

Rankings invariants (all should be `0`):

```bash
.venv/bin/python -c "
import sqlite3
c = sqlite3.connect('data/jobs.db')
print('out-of-range scores:',
      c.execute('SELECT COUNT(*) FROM rankings WHERE fit_score<0 OR fit_score>100').fetchone()[0])
print('orphan rankings:',
      c.execute('''SELECT COUNT(*) FROM rankings r
                    WHERE NOT EXISTS (SELECT 1 FROM jobs j WHERE j.id=r.job_id)''').fetchone()[0])
print('null reasoning:',
      c.execute('SELECT COUNT(*) FROM rankings WHERE reasoning IS NULL OR reasoning=\"\"').fetchone()[0])
"
```

# Job Search Pipeline

Personal tool for surfacing relevant job listings. Three stages, run as separate CLI commands:

1. **Scrape** — pull listings from public ATS APIs (Greenhouse, Lever, Ashby, Workday, USAJOBS) into per-run JSONL files.
2. **Archive** — UPSERT JSONL into a local SQLite DB with first/last-seen tracking.
3. **Rank** — LLM-score open listings against a personal profile (resume + goals), then list the top matches blended with recency.

`CLAUDE.md` is the working reference for design choices and invariants. This file is the user-facing how-to.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env                   # then fill in API keys (rank/top stages only)
cp companies.example.yaml companies.yaml   # then curate your target companies
```

The `.env` file holds `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, and `GEMINI_API_KEY` (consumed by `rank` and `top`), plus `USAJOBS_API_KEY` and `USAJOBS_USER_AGENT` (consumed by the `usajobs` scraper — free key from [developer.usajobs.gov](https://developer.usajobs.gov), and the user-agent must be the email registered with the key). Optionally set `CONTACT_EMAIL` so the scraper's User-Agent carries a contact address (otherwise it ships contact-less). It's loaded automatically via `python-dotenv` at CLI startup.

`companies.yaml` is your curated scrape list and is gitignored; `companies.example.yaml` is a ready-to-run starter covering each ATS. Drop your resume into `profile/` as a single `.txt` file and copy `profile/goals.example.md` to `profile/goals.md`, then edit it. The hash of the resume + goals keys ranking results, so editing `goals.md` cleanly invalidates old scores without losing them.

All commands run as `.venv/bin/python -m job_search <subcommand>`. Add `-v` for DEBUG logs.

## Commands

### Inspect config

```bash
.venv/bin/python -m job_search list-companies
```

Resolved view of `companies.yaml` (priority, ATS, slug, name).

### Scrape

```bash
.venv/bin/python -m job_search scrape                       # all configured companies
.venv/bin/python -m job_search scrape --company Anthropic   # one company
.venv/bin/python -m job_search scrape --source lever        # one ATS
```

Writes `data/raw/<source>/<slug>/<run_id>.jsonl`. `run_id` is a UTC timestamp like `2026-04-29T14-03-12Z`. JSONL files are kept after ingest as an audit trail.

### Ingest

```bash
.venv/bin/python -m job_search ingest                       # walks data/raw and skips already-ingested runs
.venv/bin/python -m job_search ingest --file path/to/run.jsonl
```

Idempotent — re-running over the same JSONL is a no-op. UPSERTs into `jobs`, logs the run in `ingested_runs`, and recomputes `is_open` for each scrape scope.

### Stats

```bash
.venv/bin/python -m job_search stats             # totals + top companies by open count
.venv/bin/python -m job_search stats --top 25
```

### Rank

```bash
.venv/bin/python -m job_search rank                          # default model: flash
.venv/bin/python -m job_search rank --limit 50 --model haiku # cheap smoke test
.venv/bin/python -m job_search rank --rerank                 # re-score everything under current profile/model
.venv/bin/python -m job_search rank --dry-run                # count what would be scored
```

Scores every open listing not yet scored under the current `(profile_hash, model)` pair. Each call sends the resume + goals + listing to the model with structured output; the resume/goals prefix is prompt-cached, so steady-state cost is dominated by listing length.

`--model` accepts aliases (`opus`, `sonnet`, `haiku`) or a full model id. Results land in the `rankings` table with token-usage columns for cost auditing.

### Top

```bash
.venv/bin/python -m job_search top                                  # top 25 by fit × recency
.venv/bin/python -m job_search top --n 50 --min-score 70
.venv/bin/python -m job_search top --company Anthropic --no-recency
.venv/bin/python -m job_search top --source greenhouse
```

Reads from `rankings` keyed on the current `profile_hash` + model. Recency decays with a 30-day half-life over `posted_at` (falling back to `first_seen_at`); `combined_score` blends 50/50 by default. Both knobs live in `scoring.py` and don't require re-scoring to retune.

## Typical loop

```bash
.venv/bin/python -m job_search scrape
.venv/bin/python -m job_search ingest
.venv/bin/python -m job_search rank --limit 100 --model haiku   # cheap first pass
.venv/bin/python -m job_search top --n 25
.venv/bin/python -m job_search rank --model opus --limit 25     # re-score the most promising under a stronger model
```

Re-running scrape on a later day re-UPSERTS existing jobs (refreshing `last_seen_at`), and listings missing from the latest run flip to `is_open = 0` for that scope.

## Adding a company

Find which ATS the company uses and add an entry to `companies.yaml`. Examples by ATS:

```yaml
# Greenhouse / Lever / Ashby — single slug
- name: Acme
  ats: greenhouse                  # or lever, ashby
  slug: acme
  priority: 2                      # optional, lower = more important

# Workday — needs tenant subdomain + cluster + board
- name: Salesforce
  ats: workday
  slug: salesforce                 # tenant subdomain
  careers_url: https://salesforce.wd12.myworkdayjobs.com/External_Career_Site
  priority: 1
  params:
    wd: 12                         # cluster number from the URL
    board: External_Career_Site    # board path from the URL
    fetch_descriptions: true       # default; set false to skip per-listing GETs

# USAJOBS — slug = agency Organization code
- name: NIST
  ats: usajobs
  slug: CM57                       # see data.usajobs.gov/api/codelist/agencysubelements
  priority: 1
```

After editing, run `list-companies` to verify, then `scrape --company "Acme"`.

`scripts/seed_companies_from_xlsx.py` builds a `companies.yaml.draft` from a spreadsheet of target companies (point it at your own with `--xlsx`) with API-probe results (Greenhouse + Lever only).
`scripts/probe_workday.py` follows redirects from a careers URL and detects Workday tenant/cluster/board — useful when adding a Workday entry from scratch:

```bash
.venv/bin/python scripts/probe_workday.py --url https://example.com/careers
.venv/bin/python scripts/probe_workday.py              # probe the built-in EXAMPLE_TARGETS list
```

The curated `companies.yaml` is the source of truth.

## Sources

Implemented: Greenhouse, Lever, Ashby, Workday, USAJOBS.

Roadmap (in rough priority order):

- Oracle SelectMinds, iCIMS, SAP SuccessFactors, Oracle Taleo Enterprise — each is a "family adapter" that unlocks several employers at once (national labs, universities, F500, defense primes).
- A `custom` ATS dispatch for genuinely one-off sites (e.g. an Oracle EBS portal, or a heavy-JS site with no JSON API).
- Niche: IEEE Job Site, workatastartup.com, Wellfound, HN "Who is hiring".
- Aggregators (last, if at all): HigherEdJobs, Google Jobs, Adzuna, Indeed. LinkedIn skipped.

The `Source` ABC in `job_search/sources/base.py` is the seam — each new ATS is one subclass yielding `Listing`s.

## Layout

See `CLAUDE.md` for the directory map, schema details, and design choices that shouldn't be quietly undone (split scrape/ingest, hand-curated YAML, recompute-not-incremental `is_open`, profile-hash-driven re-rank, etc.).

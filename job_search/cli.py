from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import requests

from . import db, ingest, rank as rank_mod, scoring
from .config import load_companies
from .profile import DEFAULT_PROFILE_DIR, load_profile
from .scorers import (
    CHEAP_TIER,
    CHEAP_TIER_DISPLAYS,
    CHEAP_TIER_IDS,
    build_scorer,
    build_scorers,
    resolve_model,
)
from .sources import REGISTRY
from .storage import make_run_id, write_jsonl

log = logging.getLogger("job_search")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("anthropic", "openai", "httpx", "httpcore", "urllib3", "google", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _scrape(args: argparse.Namespace) -> int:
    companies = load_companies(args.config)
    if args.source:
        companies = [c for c in companies if c.ats == args.source]
    if args.company:
        wanted = args.company.casefold()
        companies = [c for c in companies if c.name.casefold() == wanted]
    if not companies:
        log.error("no companies match the given filters")
        return 2

    run_id = make_run_id()
    base_dir = Path(args.data_dir)
    log.info("run %s — %d companies", run_id, len(companies))

    failures = 0
    total = 0
    for company in companies:
        source = REGISTRY.get(company.ats)
        if source is None:
            log.warning("no source registered for ats=%r (%s)", company.ats, company.name)
            failures += 1
            continue
        try:
            listings = list(source.fetch(company.slug, company.name, company.params))
            _, count = write_jsonl(
                listings,
                source=company.ats,
                slug=company.slug,
                run_id=run_id,
                base_dir=base_dir,
            )
            total += count
            log.info("%s [%s/%s]: %d", company.name, company.ats, company.slug, count)
        except (requests.RequestException, ValueError, KeyError) as e:
            log.error("%s [%s/%s] failed: %s", company.name, company.ats, company.slug, e)
            failures += 1

    log.info(
        "run %s done — %d listings across %d companies (%d failures)",
        run_id,
        total,
        len(companies) - failures,
        failures,
    )
    return 0 if failures == 0 else 1


def _ingest(args: argparse.Namespace) -> int:
    conn = db.connect(args.db)
    try:
        if args.file:
            path = Path(args.file)
            if not path.exists():
                log.error("file not found: %s", path)
                return 2
            run_id = path.stem
            slug = path.parent.name
            source = path.parent.parent.name
            try:
                ts = db.parse_run_id(run_id)
            except ValueError as e:
                log.error("bad run_id in %s: %s", path, e)
                return 2
            count = ingest.ingest_file(
                conn, run_id=run_id, source=source, slug=slug, run_ts=ts, path=path
            )
            log.info("ingested %d listings from %s", count, path)
            return 0
        files, listings, failures = ingest.run_ingest(conn, base_dir=args.data_dir)
        log.info("done: %d files, %d listings, %d failures", files, listings, failures)
        return 0 if failures == 0 else 1
    finally:
        conn.close()


def _stats(args: argparse.Namespace) -> int:
    conn = db.connect(args.db)
    try:
        total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        open_n = conn.execute("SELECT COUNT(*) FROM jobs WHERE is_open=1").fetchone()[0]
        scopes = conn.execute(
            "SELECT COUNT(*) FROM (SELECT DISTINCT source, slug FROM jobs)"
        ).fetchone()[0]
        runs = conn.execute("SELECT COUNT(*) FROM ingested_runs").fetchone()[0]
        print(f"Database: {args.db}")
        print(f"  jobs total:    {total}")
        print(f"  jobs open:     {open_n}     (still listed in latest scrape)")
        print(f"  scopes:        {scopes}     (distinct source/slug)")
        print(f"  ingested runs: {runs}")
        rows = conn.execute(
            "SELECT company, COUNT(*) c FROM jobs WHERE is_open=1 "
            "GROUP BY company ORDER BY c DESC LIMIT ?",
            (args.top,),
        ).fetchall()
        if rows:
            print()
            print(f"Top {len(rows)} open by company:")
            width = max(len(r["company"]) for r in rows)
            for r in rows:
                print(f"  {r['company']:<{width}}  {r['c']}")
        return 0
    finally:
        conn.close()


def _rank(args: argparse.Namespace) -> int:
    try:
        profile = load_profile(args.profile_dir)
    except (FileNotFoundError, ValueError) as e:
        log.error("%s", e)
        return 2

    try:
        if getattr(args, "all", False):
            scorers = build_scorers(CHEAP_TIER)
        else:
            scorers = [build_scorer(args.model or "flash")]
    except (ValueError, RuntimeError) as e:
        log.error("%s", e)
        return 2

    log.info("profile=%s scorers=%s", profile.hash, [s.display for s in scorers])

    conn = db.connect(args.db)
    try:
        scored, failed = rank_mod.rank_pending_multi(
            conn,
            profile,
            scorers=scorers,
            limit=args.limit,
            rerank=args.rerank,
            dry_run=args.dry_run,
        )
    except RuntimeError as e:
        log.error("%s", e)
        return 2
    finally:
        conn.close()
    return 0 if failed == 0 else 1


def _top_single_model(args: argparse.Namespace, profile, model: str) -> int:
    """Single-model view (--model X was specified)."""
    conn = db.connect(args.db)
    try:
        sql = """
        SELECT j.company, j.title, j.location, j.url,
               j.first_seen_at, j.posted_at,
               r.fit_score, r.reasoning
          FROM rankings r
          JOIN jobs j ON j.id = r.job_id
         WHERE r.profile_hash = ?
           AND r.model = ?
           AND j.is_open = 1
        """
        params: list = [profile.hash, model]
        if args.company:
            sql += " AND lower(j.company) = ?"
            params.append(args.company.casefold())
        if args.source:
            sql += " AND j.source = ?"
            params.append(args.source)
        if args.min_score is not None:
            sql += " AND r.fit_score >= ?"
            params.append(args.min_score)

        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    if not rows:
        print(f"No rankings found for profile={profile.hash} model={model}.")
        print("Run `job_search rank` first.")
        return 0

    scored = []
    for r in rows:
        recency = scoring.recency_score(r["first_seen_at"], r["posted_at"])
        if args.no_recency:
            combined = float(r["fit_score"])
        else:
            combined = scoring.combined_score(r["fit_score"], recency)
        scored.append((combined, recency, r))

    scored.sort(key=lambda x: x[0], reverse=True)
    scored = scored[: args.n]

    print(f"Profile hash: {profile.hash}  Model: {model}")
    print(f"Showing top {len(scored)} of {len(rows)} ranked open listings.\n")
    header = ("Score", "Recency", "Combined", "Company", "Title", "Location")
    widths = [
        max(len(header[0]), 5),
        max(len(header[1]), 7),
        max(len(header[2]), 8),
        max(len(header[3]), max(len(r["company"]) for _, _, r in scored)),
        max(len(header[4]), max(len(r["title"]) for _, _, r in scored)),
        max(len(header[5]), max(len(r["location"] or "") for _, _, r in scored)),
    ]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*header))
    print("  ".join("-" * w for w in widths))
    for combined, recency, r in scored:
        print(
            fmt.format(
                str(r["fit_score"]),
                f"{recency:.2f}",
                f"{combined:.1f}",
                r["company"],
                r["title"],
                r["location"] or "",
            )
        )
    return 0


def _top_consensus(args: argparse.Namespace, profile) -> int:
    """Consensus view across CHEAP_TIER models (default when --model is omitted)."""
    m0, m1 = CHEAP_TIER_IDS

    where_extra = ""
    params_extra: list = []
    if args.company:
        where_extra += " AND lower(j.company) = ?"
        params_extra.append(args.company.casefold())
    if args.source:
        where_extra += " AND j.source = ?"
        params_extra.append(args.source)

    sql = f"""
    SELECT j.id, j.company, j.title, j.location, j.url,
           j.first_seen_at, j.posted_at,
           SUM(CASE WHEN r.model = ? THEN r.fit_score END) AS s0,
           SUM(CASE WHEN r.model = ? THEN r.fit_score END) AS s1,
           COUNT(DISTINCT r.model) AS n_models
      FROM jobs j
      JOIN rankings r ON r.job_id = j.id
     WHERE j.is_open = 1
       AND r.profile_hash = ?
       AND r.model IN (?, ?)
       {where_extra}
     GROUP BY j.id
    """
    params = [m0, m1, profile.hash, m0, m1] + params_extra

    conn = db.connect(args.db)
    try:
        raw_rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    if not raw_rows:
        tier = "/".join(CHEAP_TIER_DISPLAYS)
        print(f"No consensus rankings found for profile={profile.hash} ({tier}).")
        print("Run `job_search rank --all` first.")
        return 0

    scored = []
    for r in raw_rows:
        per_model = {"s0": r["s0"], "s1": r["s1"]}
        mean_fit = scoring.consensus_score(per_model)
        if mean_fit is None:
            continue
        if args.min_score is not None and mean_fit < args.min_score:
            continue
        recency = scoring.recency_score(r["first_seen_at"], r["posted_at"])
        combined = mean_fit if args.no_recency else scoring.combined_score(mean_fit, recency)
        breakdown = "/".join(
            str(r[f"s{i}"]) if r[f"s{i}"] is not None else "--"
            for i in range(2)
        )
        scored.append((combined, mean_fit, recency, r["n_models"], breakdown, r))

    scored.sort(key=lambda x: x[0], reverse=True)
    scored = scored[: args.n]

    tier = "/".join(CHEAP_TIER_DISPLAYS)
    print(f"Profile hash: {profile.hash}  Consensus: {tier}")
    print(f"Showing top {len(scored)} of {len(raw_rows)} open listings with ≥1 vote.\n")

    header = ("Combined", "Mean", tier, "Votes", "Company", "Title", "Location")
    widths = [
        max(len(header[0]), 8),
        max(len(header[1]), 4),
        max(len(header[2]), len(tier)),
        max(len(header[3]), 5),
        max(len(header[4]), max(r["company"] and len(r["company"]) or 0 for _, _, _, _, _, r in scored) if scored else 7),
        max(len(header[5]), max(r["title"] and len(r["title"]) or 0 for _, _, _, _, _, r in scored) if scored else 5),
        max(len(header[6]), max(len(r["location"] or "") for _, _, _, _, _, r in scored) if scored else 8),
    ]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*header))
    print("  ".join("-" * w for w in widths))
    for combined, mean_fit, recency, n_models, breakdown, r in scored:
        print(
            fmt.format(
                f"{combined:.1f}",
                f"{mean_fit:.1f}",
                breakdown,
                f"{n_models}/{len(CHEAP_TIER)}",
                r["company"] or "",
                r["title"] or "",
                r["location"] or "",
            )
        )
    return 0


def _top(args: argparse.Namespace) -> int:
    try:
        profile = load_profile(args.profile_dir)
    except (FileNotFoundError, ValueError) as e:
        log.error("%s", e)
        return 2

    if args.model:
        model = resolve_model(args.model)
        return _top_single_model(args, profile, model)
    else:
        return _top_consensus(args, profile)


def _list_companies(args: argparse.Namespace) -> int:
    companies = load_companies(args.config)
    if not companies:
        print("(no companies loaded)")
        return 0
    rows = [("Priority", "ATS", "Slug", "Company")]
    for c in sorted(companies, key=lambda c: (c.priority or 99, c.ats, c.name)):
        rows.append((str(c.priority or "-"), c.ats, c.slug, c.name))
    widths = [max(len(r[i]) for r in rows) for i in range(4)]
    for i, row in enumerate(rows):
        print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)))
        if i == 0:
            print("  ".join("-" * w for w in widths))
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    p = argparse.ArgumentParser(prog="job_search")
    p.add_argument("--config", default="companies.yaml", help="path to companies.yaml")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("scrape", help="fetch listings from configured sources")
    sp.add_argument("--source", choices=sorted(REGISTRY.keys()), help="restrict to one ATS")
    sp.add_argument("--company", help="restrict to one company (exact name, case-insensitive)")
    sp.add_argument("--data-dir", default="data/raw", help="output directory")
    sp.set_defaults(func=_scrape)

    lp = sub.add_parser("list-companies", help="show loaded companies.yaml")
    lp.set_defaults(func=_list_companies)

    ip = sub.add_parser("ingest", help="ingest unprocessed JSONL runs into SQLite")
    ip.add_argument("--data-dir", default="data/raw", help="root of JSONL run files")
    ip.add_argument("--db", default=str(db.DEFAULT_DB_PATH), help="sqlite db path")
    ip.add_argument("--file", help="ingest a single JSONL file (skips the walk)")
    ip.set_defaults(func=_ingest)

    stp = sub.add_parser("stats", help="show counts from the SQLite database")
    stp.add_argument("--db", default=str(db.DEFAULT_DB_PATH), help="sqlite db path")
    stp.add_argument("--top", type=int, default=10, help="top-N companies by open count")
    stp.set_defaults(func=_stats)

    rp = sub.add_parser("rank", help="LLM-score open jobs against profile/")
    rp.add_argument("--db", default=str(db.DEFAULT_DB_PATH), help="sqlite db path")
    rp.add_argument(
        "--profile-dir", default=str(DEFAULT_PROFILE_DIR),
        help="directory containing resume .txt + goals.md",
    )
    model_group = rp.add_mutually_exclusive_group()
    model_group.add_argument(
        "--model", default=None,
        help="model alias (flash|gpt|sonnet|haiku|opus) or full id; default flash",
    )
    model_group.add_argument(
        "--all", action="store_true",
        help="score with all cheap-tier models (flash + gpt)",
    )
    rp.add_argument("--limit", type=int, help="cap number of listings to score (per run)")
    rp.add_argument(
        "--rerank", action="store_true",
        help="re-score every open listing, even if already scored",
    )
    rp.add_argument(
        "--dry-run", action="store_true",
        help="show how many listings would be scored without calling the API",
    )
    rp.set_defaults(func=_rank)

    tp = sub.add_parser("top", help="show top open jobs by consensus fit (with recency)")
    tp.add_argument("--db", default=str(db.DEFAULT_DB_PATH), help="sqlite db path")
    tp.add_argument(
        "--profile-dir", default=str(DEFAULT_PROFILE_DIR),
        help="profile dir (used for profile_hash lookup)",
    )
    tp.add_argument(
        "--model", default=None,
        help="model alias or full id for single-model view; default = consensus",
    )
    tp.add_argument("-n", "--n", type=int, default=25, help="how many to show")
    tp.add_argument("--company", help="filter to one company (case-insensitive)")
    tp.add_argument("--source", choices=sorted(REGISTRY.keys()), help="filter by ATS")
    tp.add_argument("--min-score", type=int, help="hide listings below this fit score")
    tp.add_argument(
        "--no-recency", action="store_true",
        help="rank by raw fit_score, ignoring recency",
    )
    tp.set_defaults(func=_top)

    args = p.parse_args(argv)
    _setup_logging(args.verbose)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Seed companies.yaml from job_targets.xlsx.

One-shot helper. Reads the xlsx, keeps rows whose ATS_Hint is Greenhouse or Lever,
derives a candidate slug (from the careers URL when possible, otherwise the company
name), probes the ATS API to verify it works, and writes companies.yaml.draft.

Usage:
    python scripts/seed_companies_from_xlsx.py
    python scripts/seed_companies_from_xlsx.py --no-probe   # skip live probe
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

# Make the job_search package importable when running as a script.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import openpyxl  # noqa: E402
import requests  # noqa: E402
import yaml  # noqa: E402

from job_search.http import get_session  # noqa: E402

XLSX = ROOT / "job_targets.xlsx"
OUT = ROOT / "companies.yaml.draft"

GH_URL = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
LEVER_URL = "https://api.lever.co/v0/postings/{slug}?mode=json"

GH_HOST_RE = re.compile(
    r"https?://(?:boards|jobs|job-boards)\.greenhouse\.io/([^/?#]+)", re.I
)
LEVER_HOST_RE = re.compile(r"https?://(?:jobs|api)\.lever\.co/([^/?#]+)", re.I)


def slug_candidates(name: str, careers_url: str | None, ats: str) -> list[str]:
    cands: list[str] = []
    if careers_url:
        m = (GH_HOST_RE if ats == "greenhouse" else LEVER_HOST_RE).search(careers_url)
        if m:
            cands.append(m.group(1).lower())
        # Try the host's primary label (e.g. anthropic.com -> "anthropic").
        host = urlparse(careers_url).hostname or ""
        host = host.removeprefix("www.").removeprefix("careers.").removeprefix("jobs.")
        label = host.split(".", 1)[0]
        if label:
            cands.append(label.lower())
    # Aggressive fallback: alphanumerics from the name, lowercased.
    name_alnum = re.sub(r"[^A-Za-z0-9]+", "", name).lower()
    if name_alnum:
        cands.append(name_alnum)
    # Hyphenated form (Greenhouse occasionally uses these, e.g. "shield-ai").
    name_hyph = re.sub(r"[^A-Za-z0-9]+", "-", name.strip()).strip("-").lower()
    if name_hyph and name_hyph != name_alnum:
        cands.append(name_hyph)
    # De-dupe, preserve order.
    seen: set[str] = set()
    out: list[str] = []
    for c in cands:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _name_tokens(name: str) -> set[str]:
    return {t for t in re.split(r"[^A-Za-z0-9]+", name.lower()) if len(t) >= 3}


def probe(ats: str, slug: str, company_name: str) -> bool:
    url = (GH_URL if ats == "greenhouse" else LEVER_URL).format(slug=slug)
    try:
        r = get_session().get(url, timeout=10)
    except requests.RequestException:
        return False
    if r.status_code != 200:
        return False
    body = r.json()
    if ats == "lever":
        if isinstance(body, dict) and body.get("ok") is False:
            return False
        return isinstance(body, list)
    # Greenhouse: verify the board's company_name matches, to avoid demo boards.
    if not isinstance(body, dict):
        return False
    jobs = body.get("jobs") or []
    if not jobs:
        return False
    company_names = {str(j.get("company_name") or "").lower() for j in jobs[:5]}
    name_toks = _name_tokens(company_name)
    if not name_toks:
        return True
    for cn in company_names:
        cn_toks = _name_tokens(cn)
        if name_toks & cn_toks:
            return True
    return False


def find_slug(ats: str, name: str, careers_url: str | None, do_probe: bool) -> str | None:
    cands = slug_candidates(name, careers_url, ats)
    if not do_probe:
        return cands[0] if cands else None
    for c in cands:
        if probe(ats, c, name):
            return c
    return None


def read_xlsx_rows(path: Path) -> list[dict[str, str]]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    headers = [str(h) if h is not None else "" for h in next(rows)]
    out = []
    for r in rows:
        rec = {h: ("" if v is None else str(v)) for h, v in zip(headers, r)}
        if rec.get("Company"):
            out.append(rec)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-probe", action="store_true", help="skip live API probe")
    ap.add_argument("--xlsx", default=str(XLSX))
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    rows = read_xlsx_rows(Path(args.xlsx))
    targets = [r for r in rows if r.get("ATS_Hint") in {"Greenhouse", "Lever"}]
    print(f"found {len(targets)} Greenhouse/Lever entries in {args.xlsx}")

    entries = []
    for r in targets:
        ats = r["ATS_Hint"].lower()
        name = r["Company"]
        careers_url = r.get("Careers_URL") or None
        priority = None
        try:
            priority = int(r["Priority"]) if r.get("Priority") else None
        except ValueError:
            pass

        slug = find_slug(ats, name, careers_url, do_probe=not args.no_probe)
        if slug is None:
            cands = slug_candidates(name, careers_url, ats)
            slug_str = "TODO  # candidates: " + ", ".join(cands) if cands else "TODO"
            status = "TODO"
        else:
            slug_str = slug
            status = "ok"
        print(f"  [{status:4}] {ats:10} {name!r:<48} -> {slug_str}")

        entries.append(
            {
                "name": name,
                "ats": ats,
                "slug": slug or "TODO",
                "careers_url": careers_url,
                "priority": priority,
                "_candidates": slug_candidates(name, careers_url, ats),
            }
        )

    # Custom YAML output: preserve readable order; emit candidate hints as comments
    # for any TODO row so the user can pick by hand.
    out_lines: list[str] = []
    out_lines.append("# Auto-generated by scripts/seed_companies_from_xlsx.py")
    out_lines.append("# Review, fill any TODO slugs, then rename to companies.yaml.")
    out_lines.append("")
    for e in entries:
        cands = e.pop("_candidates")
        if e["slug"] == "TODO" and cands:
            out_lines.append(f"# candidates for {e['name']!r}: {', '.join(cands)}")
        block = yaml.safe_dump([e], sort_keys=False, allow_unicode=True).rstrip()
        out_lines.append(block)
        out_lines.append("")
    Path(args.out).write_text("\n".join(out_lines), encoding="utf-8")
    print(f"\nwrote {args.out}")
    todo_count = sum(1 for e in entries if e["slug"] == "TODO")
    if todo_count:
        print(f"  {todo_count} entries need manual TODO resolution")
    print("next: review, fix any TODOs, then `mv companies.yaml.draft companies.yaml`")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

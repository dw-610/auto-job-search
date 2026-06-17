#!/usr/bin/env python3
"""Probe a list of careers URLs for Workday tenant/wd/board.

Follows redirects, scrapes the landing HTML for `/wday/cxs/{tenant}/{board}/` or
`{tenant}.wd{N}.myworkdayjobs.com/{board}`, then verifies via the JSON API.

Usage:
    .venv/bin/python scripts/probe_workday.py
        # probes the built-in EXAMPLE_TARGETS list

    .venv/bin/python scripts/probe_workday.py --url https://example.com/careers
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

WD_URL_RE = re.compile(
    r"https?://([a-zA-Z0-9_-]+)\.wd(\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)"
)
CXS_RE = re.compile(r"/wday/cxs/([a-zA-Z0-9_-]+)/([A-Za-z0-9_-]+)")

# (label, careers_url, suggested_priority)
# Example batch for demonstrating the probe — replace with your own targets.
# A deliberate mix: some of these resolve to Workday, some don't.
EXAMPLE_TARGETS = [
    ("NVIDIA",     "https://www.nvidia.com/en-us/about-nvidia/careers/",  1),
    ("Salesforce", "https://www.salesforce.com/company/careers/",         1),
    ("Workday",    "https://www.workday.com/en-us/company/careers.html",  2),
    ("Anthropic",  "https://www.anthropic.com/careers",                   2),
]


def _follow(url: str, *, timeout: float = 12.0) -> requests.Response | None:
    try:
        return requests.get(
            url,
            allow_redirects=True,
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 (job-search probe)"},
        )
    except requests.RequestException:
        return None


def detect(careers_url: str) -> tuple[str, int, str] | None:
    """Return (tenant, wd, board) or None."""
    r = _follow(careers_url)
    if r is None:
        return None
    # 1. Final URL after redirects
    m = WD_URL_RE.search(r.url)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3))
    # 2. Hyperlinks / iframes / scripts in body
    body = r.text or ""
    m = WD_URL_RE.search(body)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3))
    # 3. CXS path in body — needs separate wd-host context
    m_path = CXS_RE.search(body)
    if m_path:
        # tenant + board found, but we still need wd cluster — look around.
        host_re = re.compile(rf"https?://{re.escape(m_path.group(1))}\.wd(\d+)")
        m_host = host_re.search(body)
        if m_host:
            return (m_path.group(1), int(m_host.group(1)), m_path.group(2))
    return None


def verify(tenant: str, wd: int, board: str) -> int | None:
    """Return total job count or None if API unreachable."""
    url = f"https://{tenant}.wd{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{board}/jobs"
    try:
        r = requests.post(
            url,
            json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""},
            timeout=12,
            headers={"Accept": "application/json"},
        )
    except requests.RequestException:
        return None
    if r.status_code != 200:
        return None
    try:
        return int(r.json().get("total") or 0)
    except (ValueError, AttributeError):
        return None


def probe_all(rows: list[tuple[str, str, int]]) -> None:
    print(f"{'Status':6}  {'Total':>6}  {'Tenant':<22}  {'wd':>3}  {'Board':<28}  Name")
    print("-" * 110)
    for name, careers_url, _ in rows:
        det = detect(careers_url)
        if det is None:
            print(f"{'NONE':6}  {'-':>6}  {'-':<22}  {'-':>3}  {'-':<28}  {name}  ({careers_url})")
            continue
        tenant, wd, board = det
        total = verify(tenant, wd, board)
        if total is None:
            status = "FAIL"
        else:
            status = "OK"
        total_str = "-" if total is None else str(total)
        print(f"{status:6}  {total_str:>6}  {tenant:<22}  {wd:>3}  {board:<28}  {name}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", help="probe a single careers URL")
    args = ap.parse_args()

    if args.url:
        det = detect(args.url)
        print("detected:", det)
        if det:
            print("verified total:", verify(*det))
        return 0

    print("\n=== Example targets (edit EXAMPLE_TARGETS for your own) ===")
    probe_all(EXAMPLE_TARGETS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

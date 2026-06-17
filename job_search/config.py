from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

KNOWN_ATS = {"ashby", "greenhouse", "lever", "usajobs", "workday"}


@dataclass
class CompanyConfig:
    name: str
    ats: str
    slug: str
    careers_url: str | None = None
    priority: int | None = None
    params: dict[str, Any] = field(default_factory=dict)


def load_companies(path: Path | str = "companies.yaml") -> list[CompanyConfig]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(
            f"{p} not found. Run scripts/seed_companies_from_xlsx.py to generate a draft."
        )
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or []
    if not isinstance(raw, list):
        raise ValueError(f"{p}: top-level must be a list, got {type(raw).__name__}")
    out: list[CompanyConfig] = []
    todo: list[str] = []
    unknown_ats: list[tuple[str, str]] = []
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValueError(f"{p}: entry #{i} is not a mapping: {entry!r}")
        try:
            name = entry["name"]
            ats = str(entry["ats"]).lower()
            slug = entry["slug"]
        except KeyError as e:
            raise ValueError(f"{p}: entry #{i} missing required key {e}") from None
        if ats not in KNOWN_ATS:
            unknown_ats.append((name, ats))
            continue
        if not slug or str(slug).strip().upper() == "TODO":
            todo.append(name)
            continue
        params = entry.get("params") or {}
        if not isinstance(params, dict):
            raise ValueError(
                f"{p}: entry #{i} ({name}): 'params' must be a mapping, got "
                f"{type(params).__name__}"
            )
        out.append(
            CompanyConfig(
                name=name,
                ats=ats,
                slug=str(slug).strip(),
                careers_url=entry.get("careers_url"),
                priority=entry.get("priority"),
                params=params,
            )
        )
    if todo:
        log.info("skipped %d entries with TODO slug (run with -v to list)", len(todo))
        log.debug("TODO entries: %s", ", ".join(todo))
    if unknown_ats:
        log.info("skipped %d entries with unknown ats", len(unknown_ats))
        log.debug("unknown ats: %s", unknown_ats)
    return out

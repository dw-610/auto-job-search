from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .models import Listing

log = logging.getLogger(__name__)


def make_run_id(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H-%M-%SZ")


def write_jsonl(
    listings: Iterable[Listing],
    *,
    source: str,
    slug: str,
    run_id: str,
    base_dir: Path | str = "data/raw",
) -> tuple[Path, int]:
    out_dir = Path(base_dir) / source / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{run_id}.jsonl"
    tmp_path = out_path.with_suffix(".jsonl.tmp")
    count = 0
    with tmp_path.open("w", encoding="utf-8") as f:
        for listing in listings:
            f.write(json.dumps(listing.to_dict(), ensure_ascii=False))
            f.write("\n")
            count += 1
    tmp_path.replace(out_path)
    log.info("wrote %d listings -> %s", count, out_path)
    return out_path, count

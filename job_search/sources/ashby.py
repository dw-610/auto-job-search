from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Iterator

from ..http import get_json
from ..models import Listing
from .base import Source

log = logging.getLogger(__name__)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        log.warning("ashby: could not parse datetime %r", value)
        return None


class AshbySource(Source):
    name = "ashby"
    URL = "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"

    def fetch(
        self,
        slug: str,
        company_name: str,
        params: dict[str, Any] | None = None,
    ) -> Iterator[Listing]:
        data = get_json(self.URL.format(slug=slug))
        if not isinstance(data, dict) or "jobs" not in data:
            raise ValueError(f"ashby {slug}: unexpected response shape")
        jobs = data["jobs"]
        if not isinstance(jobs, list):
            raise ValueError(f"ashby {slug}: 'jobs' is not a list")
        fetched_at = datetime.now().astimezone()
        for job in jobs:
            yield Listing(
                source=self.name,
                company=company_name,
                company_slug=slug,
                external_id=str(job["id"]),
                title=job.get("title") or "",
                url=job.get("jobUrl") or "",
                location=job.get("location"),
                department=job.get("department"),
                team=job.get("team"),
                posted_at=_parse_iso(job.get("publishedAt")),
                updated_at=_parse_iso(job.get("updatedAt")),
                description_html=job.get("descriptionHtml"),
                raw=job,
                fetched_at=fetched_at,
            )

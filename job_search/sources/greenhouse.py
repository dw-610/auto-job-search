from __future__ import annotations

import html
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
        return datetime.fromisoformat(value)
    except ValueError:
        log.warning("greenhouse: could not parse datetime %r", value)
        return None


class GreenhouseSource(Source):
    name = "greenhouse"
    URL = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"

    def fetch(
        self,
        slug: str,
        company_name: str,
        params: dict[str, Any] | None = None,
    ) -> Iterator[Listing]:
        data = get_json(self.URL.format(slug=slug))
        if not isinstance(data, dict) or "jobs" not in data:
            raise ValueError(f"greenhouse {slug}: unexpected response shape")
        fetched_at = datetime.now().astimezone()
        for job in data["jobs"]:
            location = (job.get("location") or {}).get("name") or None
            departments = ", ".join(d["name"] for d in (job.get("departments") or [])) or None
            content = job.get("content")
            description_html = html.unescape(content) if content else None
            yield Listing(
                source=self.name,
                company=company_name,
                company_slug=slug,
                external_id=str(job["id"]),
                title=job.get("title") or "",
                url=job.get("absolute_url") or "",
                location=location,
                department=departments,
                team=None,
                posted_at=_parse_iso(job.get("first_published")),
                updated_at=_parse_iso(job.get("updated_at")),
                description_html=description_html,
                raw=job,
                fetched_at=fetched_at,
            )

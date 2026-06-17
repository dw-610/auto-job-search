from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Iterator

from ..http import get_json
from ..models import Listing
from .base import Source

log = logging.getLogger(__name__)


def _from_epoch_ms(ms: int | None) -> datetime | None:
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


class LeverSource(Source):
    name = "lever"
    URL = "https://api.lever.co/v0/postings/{slug}?mode=json"

    def fetch(
        self,
        slug: str,
        company_name: str,
        params: dict[str, Any] | None = None,
    ) -> Iterator[Listing]:
        data = get_json(self.URL.format(slug=slug))
        if isinstance(data, dict) and data.get("ok") is False:
            raise ValueError(f"lever {slug}: api error: {data.get('error')!r}")
        if not isinstance(data, list):
            raise ValueError(f"lever {slug}: expected list, got {type(data).__name__}")
        fetched_at = datetime.now().astimezone()
        for posting in data:
            categories = posting.get("categories") or {}
            yield Listing(
                source=self.name,
                company=company_name,
                company_slug=slug,
                external_id=str(posting["id"]),
                title=posting.get("text") or "",
                url=posting.get("hostedUrl") or "",
                location=categories.get("location"),
                department=categories.get("department"),
                team=categories.get("team"),
                posted_at=_from_epoch_ms(posting.get("createdAt")),
                updated_at=None,
                description_html=posting.get("description"),
                raw=posting,
                fetched_at=fetched_at,
            )

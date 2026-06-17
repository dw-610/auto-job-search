from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Iterator

from ..http import get_json
from ..models import Listing
from .base import Source

log = logging.getLogger(__name__)

API_URL = "https://data.usajobs.gov/api/Search"
HOST = "data.usajobs.gov"
PAGE_SIZE = 500  # API max
MAX_PAGES = 50   # safety cap; 25k listings


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        log.warning("usajobs: could not parse datetime %r", value)
        return None


class UsajobsSource(Source):
    """USAJOBS public Search API (data.usajobs.gov).

    Slug: agency Organization code (e.g. ``DE`` = Department of Energy,
    ``CM`` = Department of Commerce, ``DD`` = Department of Defense).
    See https://developer.usajobs.gov/api-reference/get-api-codelist-agencysubelements

    Optional params (any USAJOBS Search query parameter):
      - ``Keyword``: free-text keyword filter
      - ``LocationName``: e.g. ``Los Alamos, New Mexico``
      - ``JobCategoryCode``: occupational series code, e.g. ``1310,1550``
      - ``WhoMayApply``: ``public`` | ``all``
      Any other Search-API field is forwarded as-is.

    Auth: requires ``USAJOBS_API_KEY`` (free at developer.usajobs.gov) and
    ``USAJOBS_USER_AGENT`` (the email registered for the key).
    """

    name = "usajobs"

    def fetch(
        self,
        slug: str,
        company_name: str,
        params: dict[str, Any] | None = None,
    ) -> Iterator[Listing]:
        api_key = os.environ.get("USAJOBS_API_KEY")
        user_agent = os.environ.get("USAJOBS_USER_AGENT")
        if not api_key:
            raise RuntimeError(
                "usajobs: USAJOBS_API_KEY not set (free key at developer.usajobs.gov)"
            )
        if not user_agent:
            raise RuntimeError(
                "usajobs: USAJOBS_USER_AGENT not set (must be the email registered "
                "for the API key)"
            )

        headers = {
            "Host": HOST,
            "User-Agent": user_agent,
            "Authorization-Key": api_key,
        }

        extra = {k: v for k, v in (params or {}).items() if v is not None}
        fetched_at = datetime.now().astimezone()
        seen_ids: set[str] = set()

        for page in range(1, MAX_PAGES + 1):
            query = {
                "Organization": slug,
                "ResultsPerPage": PAGE_SIZE,
                "Page": page,
                **extra,
            }
            qs = "&".join(f"{k}={v}" for k, v in query.items())
            url = f"{API_URL}?{qs}"
            body = get_json(url, headers=headers)
            result = (body or {}).get("SearchResult") or {}
            items = result.get("SearchResultItems") or []
            if not items:
                break

            for item in items:
                desc = item.get("MatchedObjectDescriptor") or {}
                external_id = str(item.get("MatchedObjectId") or desc.get("PositionID") or "")
                if not external_id or external_id in seen_ids:
                    continue
                seen_ids.add(external_id)

                user_area = (desc.get("UserArea") or {}).get("Details") or {}
                summary = (
                    user_area.get("JobSummary")
                    or desc.get("QualificationSummary")
                    or ""
                )
                duties = user_area.get("MajorDuties") or []
                if isinstance(duties, list) and duties:
                    summary = (summary + "\n\n" + "\n".join(str(d) for d in duties)).strip()

                location = desc.get("PositionLocationDisplay")
                if not location:
                    locs = desc.get("PositionLocation") or []
                    if isinstance(locs, list) and locs:
                        location = ", ".join(
                            l.get("LocationName") for l in locs if l.get("LocationName")
                        ) or None

                yield Listing(
                    source=self.name,
                    company=company_name,
                    company_slug=slug,
                    external_id=external_id,
                    title=desc.get("PositionTitle") or "",
                    url=desc.get("PositionURI") or "",
                    location=location,
                    department=desc.get("DepartmentName"),
                    team=desc.get("OrganizationName"),
                    posted_at=_parse_iso(desc.get("PublicationStartDate")),
                    updated_at=None,
                    description_html=summary or None,
                    raw=item,
                    fetched_at=fetched_at,
                )

            total = result.get("SearchResultCountAll")
            if isinstance(total, int) and page * PAGE_SIZE >= total:
                break
        else:
            log.warning("usajobs %s: hit MAX_PAGES safety cap", slug)

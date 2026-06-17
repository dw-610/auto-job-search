from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Iterator

import requests

from ..http import get_json, post_json
from ..models import Listing
from .base import Source

log = logging.getLogger(__name__)

PAGE_SIZE = 20
MAX_PAGES = 200  # safety cap; ~4000 listings


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        log.warning("workday: could not parse datetime %r", value)
        return None


class WorkdaySource(Source):
    """Workday public job board (myworkdayjobs.com).

    Slug: tenant subdomain (e.g. ``lbl``, ``llnl``).
    Required params:
      - ``wd``: Workday cluster number (integer; e.g. 1, 5).
      - ``board``: external board name (e.g. ``External``, ``External_Career_Site``).
    Optional params:
      - ``fetch_descriptions`` (default True): per-listing GET for full HTML.
    """

    name = "workday"

    def fetch(
        self,
        slug: str,
        company_name: str,
        params: dict[str, Any] | None = None,
    ) -> Iterator[Listing]:
        params = params or {}
        try:
            wd = int(params["wd"])
            board = str(params["board"])
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(
                f"workday {slug}: requires params.wd (int) and params.board (str): {e}"
            ) from None
        fetch_desc = bool(params.get("fetch_descriptions", True))

        host = f"https://{slug}.wd{wd}.myworkdayjobs.com"
        list_url = f"{host}/wday/cxs/{slug}/{board}/jobs"
        fetched_at = datetime.now().astimezone()

        offset = 0
        seen_ids: set[str] = set()
        for _ in range(MAX_PAGES):
            body = post_json(
                list_url,
                {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": offset, "searchText": ""},
            )
            if not isinstance(body, dict):
                raise ValueError(f"workday {slug}: unexpected response type")
            postings = body.get("jobPostings") or []
            if not postings:
                break

            new_in_page = 0
            for p in postings:
                external_path = p.get("externalPath") or ""
                external_id = (
                    p.get("jobReqId")
                    or (external_path.rsplit("_", 1)[-1] if external_path else "")
                    or external_path
                )
                if not external_id or external_id in seen_ids:
                    continue
                seen_ids.add(external_id)
                new_in_page += 1

                detail_url = f"{host}/wday/cxs/{slug}/{board}{external_path}"
                public_url = f"{host}/en-US/{board}{external_path}"
                description_html: str | None = None
                posted_at = None
                location = p.get("locationsText") or None
                detail: dict[str, Any] = {}
                if fetch_desc and external_path:
                    try:
                        detail_body = get_json(detail_url)
                        info = (detail_body or {}).get("jobPostingInfo") or {}
                        description_html = info.get("jobDescription")
                        posted_at = _parse_iso(info.get("startDate"))
                        location = info.get("location") or location
                        detail = info
                    except (requests.RequestException, ValueError) as e:
                        log.debug("workday %s: detail fetch failed for %s: %s",
                                  slug, external_path, e)

                yield Listing(
                    source=self.name,
                    company=company_name,
                    company_slug=slug,
                    external_id=str(external_id),
                    title=p.get("title") or "",
                    url=public_url,
                    location=location,
                    department=None,
                    team=None,
                    posted_at=posted_at,
                    updated_at=None,
                    description_html=description_html,
                    raw={"list": p, "detail": detail},
                    fetched_at=fetched_at,
                )

            offset += PAGE_SIZE
            # Workday quirk: 'total' is only populated on the first page; later pages
            # report 0. Terminate when a page yields no new IDs — past the end the
            # server tends to wrap and replay earlier postings rather than 404.
            if new_in_page == 0:
                break
        else:
            log.warning("workday %s: hit MAX_PAGES safety cap", slug)

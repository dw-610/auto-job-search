from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any


@dataclass
class Listing:
    source: str
    company: str
    company_slug: str
    external_id: str
    title: str
    url: str
    fetched_at: datetime
    location: str | None = None
    department: str | None = None
    team: str | None = None
    posted_at: datetime | None = None
    updated_at: datetime | None = None
    description_html: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("fetched_at", "posted_at", "updated_at"):
            v = d.get(k)
            if isinstance(v, datetime):
                d[k] = v.isoformat()
        return d

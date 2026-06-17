from __future__ import annotations

import logging
import os
from typing import Any

from requests import Session
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_TIMEOUT = 15.0

log = logging.getLogger(__name__)


def _user_agent() -> str:
    """Build the scraper User-Agent.

    Reads CONTACT_EMAIL from the environment lazily, so it picks up values
    loaded from .env at CLI startup. Falls back to a contact-less UA when
    unset, so the repo ships without anyone's personal email baked in.
    """
    contact = os.environ.get("CONTACT_EMAIL", "").strip()
    if contact:
        return f"job-search/0.1 (personal; contact: {contact})"
    return "job-search/0.1 (personal use)"

_session: Session | None = None


def get_session() -> Session:
    global _session
    if _session is not None:
        return _session
    s = Session()
    s.headers.update({"User-Agent": _user_agent(), "Accept": "application/json"})
    retry = Retry(
        total=4,
        backoff_factor=1.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "HEAD", "POST"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    _session = s
    return s


def get_json(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    headers: dict[str, str] | None = None,
) -> Any:
    log.debug("GET %s", url)
    r = get_session().get(url, timeout=timeout, headers=headers)
    r.raise_for_status()
    return r.json()


def post_json(
    url: str,
    json_body: Any,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    headers: dict[str, str] | None = None,
) -> Any:
    log.debug("POST %s", url)
    merged = {"Content-Type": "application/json"}
    if headers:
        merged.update(headers)
    r = get_session().post(url, json=json_body, timeout=timeout, headers=merged)
    r.raise_for_status()
    return r.json()

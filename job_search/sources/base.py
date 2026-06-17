from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Iterator

from ..models import Listing


class Source(ABC):
    name: ClassVar[str]

    @abstractmethod
    def fetch(
        self,
        slug: str,
        company_name: str,
        params: dict[str, Any] | None = None,
    ) -> Iterator[Listing]:
        """Yield Listing objects for one company. Raises on transport errors.

        ``params`` carries source-specific config from companies.yaml (e.g. Workday
        tenant/board, USAJOBS filters). Sources that don't need extra config may
        ignore it.
        """

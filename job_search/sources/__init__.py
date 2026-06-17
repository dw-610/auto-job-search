from .base import Source
from .ashby import AshbySource
from .greenhouse import GreenhouseSource
from .lever import LeverSource
from .usajobs import UsajobsSource
from .workday import WorkdaySource

REGISTRY: dict[str, Source] = {
    AshbySource.name: AshbySource(),
    GreenhouseSource.name: GreenhouseSource(),
    LeverSource.name: LeverSource(),
    UsajobsSource.name: UsajobsSource(),
    WorkdaySource.name: WorkdaySource(),
}

__all__ = [
    "Source",
    "AshbySource",
    "GreenhouseSource",
    "LeverSource",
    "UsajobsSource",
    "WorkdaySource",
    "REGISTRY",
]

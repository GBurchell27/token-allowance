from dataclasses import dataclass


WINDOWS = (300, 7 * 24 * 60)


@dataclass(frozen=True)
class Limit:
    used_percent: float | None
    resets_at: int | None


@dataclass(frozen=True)
class Snapshot:
    limits: dict[int, Limit]
    timestamp: float
    source: str

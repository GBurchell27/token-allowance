from dataclasses import dataclass


WINDOWS = (300, 7 * 24 * 60)


@dataclass(frozen=True)
class Limit:
    used_percent: float | None
    resets_at: int | None


@dataclass(frozen=True)
class ResetCredit:
    title: str
    expires_at: float | None
    description: str = ""


@dataclass(frozen=True)
class CodexExtras:
    plan_type: str | None = None
    has_credits: bool = False
    unlimited_credits: bool = False
    credit_balance: str | None = None
    reset_credits: tuple[ResetCredit, ...] = ()


@dataclass(frozen=True)
class Snapshot:
    limits: dict[int, Limit]
    timestamp: float
    source: str
    extras: CodexExtras | None = None

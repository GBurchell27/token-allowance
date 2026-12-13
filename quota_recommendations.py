from dataclasses import dataclass

from quota_format import countdown, format_percent
from quota_pacing import calculate_pace


@dataclass(frozen=True)
class QuotaCandidate:
    name: str
    used_percent: float | None
    starts_at: float | None
    resets_at: float | None
    provider: str


@dataclass(frozen=True)
class Recommendation:
    name: str
    provider: str
    reason: str
    spare_percent: float
    seconds_left: float


def score_candidate(candidate, now):
    if candidate.used_percent is None or candidate.resets_at is None:
        return None
    seconds_left = candidate.resets_at - now
    if seconds_left <= 60 or candidate.used_percent >= 95:
        return None
    spare = max(0.0, 100.0 - candidate.used_percent)
    if spare < 10:
        return None
    hours_left = seconds_left / 3600.0
    urgency = spare / max(3.0, hours_left ** 0.72)
    pace = calculate_pace(candidate.used_percent, candidate.starts_at, candidate.resets_at, now)
    pace_tag = ""
    if pace is not None:
        gap = pace.elapsed_percent - candidate.used_percent
        if gap > 5:
            urgency *= 1.0 + min(0.6, gap / 100.0)
            pace_tag = "under pace"
        elif gap < -10:
            urgency *= 0.75
    reason_parts = [f"{format_percent(spare)} left", f"resets in {countdown(seconds_left)}"]
    if pace_tag:
        reason_parts.append(pace_tag)
    return urgency, Recommendation(
        name=candidate.name,
        provider=candidate.provider,
        reason=" · ".join(reason_parts),
        spare_percent=spare,
        seconds_left=seconds_left,
    )


def recommend_use_next(candidates, now):
    scored = []
    for candidate in candidates:
        result = score_candidate(candidate, now)
        if result is not None:
            scored.append(result)
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]

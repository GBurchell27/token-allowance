from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class PaceInfo:
    elapsed_percent: float
    projected_percent: float | None
    status: str


def calculate_pace(used_percent, starts_at, resets_at, now):
    if starts_at is None or resets_at is None or resets_at <= starts_at:
        return None
    if now < starts_at or now >= resets_at:
        return None
    elapsed = min(100.0, max(0.0, 100.0 * (now - starts_at) / (resets_at - starts_at)))
    if used_percent is None:
        return PaceInfo(elapsed, None, "")
    projected = used_percent / (elapsed / 100.0) if elapsed >= 5.0 else None
    if used_percent >= 100:
        status = "Limit reached"
    elif abs(used_percent - elapsed) <= 5:
        status = "On pace"
    elif used_percent > elapsed:
        status = "Ahead of pace"
    else:
        status = "Under pace"
    return PaceInfo(elapsed, projected, status)


def format_percent_compact(value):
    return f"{value:.1f}".rstrip("0").rstrip(".") + "%"


def format_cents(cents):
    if type(cents) is not int:
        return None
    dollars = cents / 100
    if cents % 100 == 0:
        return f"${dollars:,.0f}"
    return f"${dollars:,.2f}"


def format_plan_name(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    return text.title() if text.islower() else text


def format_pace_summary(used_percent, pace):
    if pace is None:
        return ""
    parts = []
    if used_percent is not None:
        parts.append(f"{format_percent_compact(used_percent)} used")
    parts.append(f"{format_percent_compact(pace.elapsed_percent)} of cycle elapsed")
    if pace.status:
        if pace.projected_percent is not None and pace.status != "Limit reached":
            parts.append(f"{pace.status} (proj. {pace.projected_percent:.0f}%)")
        else:
            parts.append(pace.status)
    return " · ".join(parts)


def safe_dashboard_url(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlparse(value.strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").casefold()
    allowed = host in ("cursor.com", "grok.com") or host.endswith((".cursor.com", ".grok.com"))
    if parsed.scheme != "https" or not allowed:
        return None
    return value.strip()


def active_reset_credits(snapshot, now):
    extras = snapshot.extras if snapshot else None
    if not extras or not extras.reset_credits:
        return ()
    return tuple(c for c in extras.reset_credits if c.expires_at is None or c.expires_at > now)


def codex_source_label(snapshot):
    if not snapshot:
        return "Offline"
    base = {"Live": "Live", "Local": "Codex activity"}[snapshot.source]
    plan = format_plan_name(snapshot.extras.plan_type) if snapshot.extras else None
    return f"{plan} · {base}" if plan and snapshot.source == "Live" else base


def quota_starts_at(window, *, duration_minutes=None):
    if window is None or window.resets_at is None:
        return None
    starts_at = getattr(window, "starts_at", None)
    if starts_at is not None:
        return starts_at
    if duration_minutes is not None:
        return window.resets_at - duration_minutes * 60
    if getattr(window, "period", None) == "Weekly":
        return window.resets_at - 7 * 86400
    return None

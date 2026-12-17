import tkinter as tk
from datetime import datetime
from typing import NamedTuple

from elevenlabs_limits import forecast_rollover, format_credit_compact, remaining_credits
from quota_details_dialog import HoverTooltip, draw_quota_bar, format_cycle_date
from quota_format import countdown, date_label, format_percent, reset_label
from quota_pacing import (
    active_reset_credits,
    calculate_pace,
    format_pace_summary,
    format_plan_name,
    quota_starts_at,
)


BACKGROUND = "#11141a"
SURFACE = "#1b2029"
TEXT = "#f4f6fb"
MUTED = "#aab5c5"
TEAL = "#78dfbe"
PURPLE = "#c5b4fc"
BLUE = "#9dcaff"
AMBER = "#f4bd82"
CLAUDE_ACCENT = "#f3a790"
ELEVENLABS_ACCENT = "#a6e3a1"
TRACK = "#303946"


class QuotaRow(NamedTuple):
    caption: tk.Label
    remaining: tk.Label
    detail: tk.Frame
    usage: tk.Label
    reset: tk.Label
    bar: tk.Canvas
    badge: tk.Label
    tooltip: HoverTooltip


def hide_quota_row(widgets):
    for part in (widgets.caption.master, widgets.bar, widgets.detail):
        if part.winfo_manager():
            part.pack_forget()


def show_quota_row(widgets, *, compact=False):
    widgets.caption.master.pack(fill="x", pady=(6, 0))
    widgets.bar.pack(fill="x", pady=(3, 0))
    if not compact:
        widgets.detail.pack(fill="x", after=widgets.bar)


def claude_source_text(status, reading, checking, now):
    if reading is None or not reading.windows:
        return "Connecting…" if checking else status
    if status == "Saved" and reading.captured_at:
        checked = datetime.fromtimestamp(reading.captured_at)
        when = f"{checked:%H:%M}" if checked.date() == now.date() else date_label(checked)
        return f"Updated {when}"
    return "Live" if status == "Live" else (status or "Live")


def elevenlabs_source_text(status, reading, checking):
    if reading is None or reading.quota is None:
        return "Connecting…" if checking else status
    base = "Live" if status == "Live" else (status or "Live")
    plan = format_plan_name(reading.quota.tier)
    return f"{plan} · {base}" if plan and base == "Live" else base


def elevenlabs_caption_text(quota):
    if quota is None:
        return "Monthly"
    if quota.character_limit:
        return f"{quota.period} · {format_credit_compact(quota.character_limit)}"
    return quota.period


def elevenlabs_usage_text(quota, percent):
    left = remaining_credits(quota)
    if percent is not None and left is not None:
        return f"{format_percent(percent)} · {format_credit_compact(left)} left"
    if percent is not None:
        return f"{format_percent(percent)} used"
    if left is not None:
        return f"{format_credit_compact(left)} left"
    return ""


def elevenlabs_tooltip_prefix(quota):
    if quota is None or quota.character_count is None or quota.character_limit is None:
        return ""
    left = remaining_credits(quota)
    base = f"{quota.character_count:,} / {quota.character_limit:,} credits ({left:,} left)"
    forecast = forecast_rollover(quota)
    if forecast is None:
        return base
    if forecast.credits_at_risk > 0:
        return f"{base} · {forecast.credits_at_risk:,} will expire at reset ({forecast.reason})"
    if forecast.max_rollover is not None and left > 0:
        return f"{base} · All roll over (cap {forecast.max_rollover:,})"
    return base


def render_quota_window(
    widgets,
    window,
    timestamp,
    *,
    compact_mode=False,
    pending=False,
    live_bar_only=False,
    duration_minutes=None,
    usage_text=None,
    tooltip_prefix="",
):
    remaining, detail, bar = widgets.remaining, widgets.detail, widgets.bar
    expired = window is not None and window.resets_at is not None and window.resets_at <= timestamp
    percent = window.used_percent if window is not None and not expired else None
    if live_bar_only:
        sync_live_bar(bar, detail, percent)
    if window is None:
        render_empty_window(widgets, "" if pending else "No window reported")
        return
    if expired:
        render_empty_window(widgets, "Waiting for next window")
        return

    starts_at = quota_starts_at(window, duration_minutes=duration_minutes)
    pace = calculate_pace(percent, starts_at, window.resets_at, timestamp)
    draw_quota_bar(bar, percent, pace, track=TRACK, teal=TEAL, amber=AMBER, tick=TEXT)
    pace_summary = format_pace_summary(percent, pace)
    tooltip_parts = [part for part in (tooltip_prefix, pace_summary) if part]
    widgets.tooltip.set_text(" · ".join(tooltip_parts))

    reset = datetime.fromtimestamp(window.resets_at) if window.resets_at else None
    left_text = countdown(window.resets_at - timestamp) if reset else ""
    if compact_mode and percent is not None:
        remaining.configure(text=f"{format_percent(percent)} · {left_text}" if left_text else format_percent(percent))
    else:
        remaining.configure(text=f"{left_text} left" if left_text else "—")
    default_usage = f"{format_percent(percent)} used" if percent is not None else ""
    widgets.usage.configure(text=default_usage if usage_text is None else usage_text)
    widgets.reset.configure(
        text=reset_label(reset, datetime.fromtimestamp(timestamp)) if reset else "No reset time reported"
    )


def sync_live_bar(bar, detail, percent):
    if percent is None:
        bar.pack_forget()
    elif not bar.winfo_manager():
        kwargs = {"fill": "x", "pady": (3, 0)}
        if detail.winfo_manager():
            kwargs["before"] = detail
        bar.pack(**kwargs)


def render_empty_window(widgets, reset_text):
    draw_quota_bar(widgets.bar, None, None, track=TRACK, teal=TEAL, amber=AMBER, tick=TEXT)
    widgets.tooltip.set_text("")
    widgets.remaining.configure(text="—")
    widgets.usage.configure(text="")
    widgets.reset.configure(text=reset_text)


def render_schedule_window(widgets, rule, reset, reset_time, now, timestamp):
    caption, remaining, bar = widgets.caption, widgets.remaining, widgets.bar
    bar.delete("all")
    bar.pack_forget()
    widgets.tooltip.set_text("")
    caption.configure(text=rule)
    widgets.usage.configure(text="")
    if reset_time is None:
        days = (reset.date() - now.date()).days
        remaining.configure(text={0: "Today", 1: "Tomorrow"}.get(days, f"In {days} days"))
        widgets.reset.configure(text=f"{date_label(reset)} · Time unset")
    else:
        remaining.configure(text=f"{countdown(reset.timestamp() - timestamp)} left")
        widgets.reset.configure(text=reset_label(reset, now))


def sync_codex_reset_pill(widget, timestamp):
    credits = active_reset_credits(widget.snapshot, timestamp)
    if not credits:
        if widget.codex_reset_pill.winfo_manager():
            widget.codex_reset_pill.pack_forget()
        widget.codex_reset_tooltip.set_text("")
        return
    count = len(credits)
    widget.codex_reset_pill.configure(text=f"{count} reset" + ("" if count == 1 else "s"))
    expiry = f" · Expires {format_cycle_date(credits[0].expires_at)}" if credits[0].expires_at else ""
    widget.codex_reset_tooltip.set_text(f"{credits[0].title}{expiry} · Click for details")
    if not widget.codex_reset_pill.winfo_manager():
        widget.codex_reset_pill.pack(side="left", padx=(8, 0))

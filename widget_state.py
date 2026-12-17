import sqlite3

from elevenlabs_limits import forecast_rollover, format_credit_compact
from quota_data import WINDOWS
from quota_format import format_percent
from quota_history import record_sample
from quota_pacing import quota_starts_at
from quota_recommendations import QuotaCandidate, recommend_use_next
from windows_tray import clamp_window_position


def record_widget_history(widget, now):
    try:
        record_codex_history(widget.snapshot, now)
        record_grok_history(widget, now)
        record_claude_history(widget.claude_reading, now)
        record_elevenlabs_history(getattr(widget, "elevenlabs_reading", None), now)
    except (OSError, sqlite3.Error):
        pass


def record_codex_history(snapshot, now):
    if snapshot is None:
        return
    for duration, key in ((WINDOWS[0], "codex_5h"), (WINDOWS[1], "codex_weekly")):
        limit = snapshot.limits.get(duration)
        if limit and limit.used_percent is not None and limit.resets_at:
            record_sample(key, limit.resets_at, limit.used_percent, now)


def record_grok_history(widget, now):
    (bot, _), (build, _), build_other = widget.grok_readings()
    if bot and bot.used_percent is not None and bot.resets_at:
        record_sample("grok_bot", bot.resets_at, bot.used_percent, now)
    if build and build.used_percent is not None and build.resets_at:
        record_sample("grok_build", build.resets_at, build.used_percent, now)
    if build_other and build_other.used_percent is not None and build_other.resets_at:
        record_sample("grok_build_other", build_other.resets_at, build_other.used_percent, now)
    cursor = widget.cursor_quotas if widget.use_cursor_login else None
    details = cursor.build_details if cursor else None
    if build and build.resets_at and details and details.auto_percent is not None:
        record_sample("grok_build_auto", build.resets_at, details.auto_percent, now)


def record_claude_history(reading, now):
    if not reading or not reading.windows:
        return
    for window in reading.windows:
        limit = window.limit
        if limit and limit.used_percent is not None and limit.resets_at:
            key = "claude_" + window.caption.casefold().replace(" ", "_")
            record_sample(key, limit.resets_at, limit.used_percent, now)


def record_elevenlabs_history(reading, now):
    quota = reading.quota if reading else None
    if quota and quota.used_percent is not None and quota.resets_at:
        record_sample("elevenlabs_monthly", quota.resets_at, quota.used_percent, now)


def collect_candidates(widget):
    candidates = []
    if widget.snapshot:
        for duration, title in ((WINDOWS[0], "Codex 5-hour"), (WINDOWS[1], "Codex Weekly")):
            limit = widget.snapshot.limits.get(duration)
            if limit:
                candidates.append(QuotaCandidate(
                    title, limit.used_percent,
                    quota_starts_at(limit, duration_minutes=duration),
                    limit.resets_at, "Codex",
                ))
    (bot, _), (build, _), build_other = widget.grok_readings()
    if bot:
        candidates.append(QuotaCandidate(
            "Grok Bot", bot.used_percent, quota_starts_at(bot), bot.resets_at, "Grok Bot",
        ))
    if build and not widget.shared_grok_plan:
        candidates.append(QuotaCandidate(
            "Grok Build Monthly", build.used_percent, quota_starts_at(build), build.resets_at, "Grok Build",
        ))
    if build_other:
        candidates.append(QuotaCandidate(
            "Grok Build · Other AI models", build_other.used_percent,
            quota_starts_at(build_other), build_other.resets_at, "Grok Build",
        ))
    if widget.claude_reading and widget.claude_reading.windows:
        for window in widget.claude_reading.windows:
            dur = WINDOWS[0] if window.caption == "5-hour" else (
                WINDOWS[1] if "week" in window.caption.casefold() else None
            )
            candidates.append(QuotaCandidate(
                f"Claude {window.caption}", window.limit.used_percent,
                quota_starts_at(window.limit, duration_minutes=dur),
                window.limit.resets_at, "Claude",
            ))
    return candidates


def widget_recommendation(widget, now):
    return recommend_use_next(collect_candidates(widget), now)


def build_tray_tooltip(widget):
    parts = []
    if widget.snapshot:
        weekly = widget.snapshot.limits.get(WINDOWS[1])
        if weekly and weekly.used_percent is not None:
            parts.append(f"Codex {format_percent(weekly.used_percent)}")
    (bot, _), (build, _), build_other = widget.grok_readings()
    if bot and bot.used_percent is not None:
        parts.append(f"Bot {format_percent(bot.used_percent)}")
    if build and build.used_percent is not None:
        text = f"Build {format_percent(build.used_percent)}"
        if build_other and build_other.used_percent is not None:
            text += f" / Other {format_percent(build_other.used_percent)}"
        parts.append(text)
    elevenlabs = getattr(widget, "elevenlabs_reading", None)
    if elevenlabs and elevenlabs.quota and elevenlabs.quota.used_percent is not None:
        el_text = f"11Labs {format_percent(elevenlabs.quota.used_percent)}"
        forecast = forecast_rollover(elevenlabs.quota)
        if forecast and forecast.credits_at_risk > 0:
            el_text += f" ({format_credit_compact(forecast.credits_at_risk)} expiring)"
        parts.append(el_text)
    if not parts:
        return "AI Quota Meter"
    return "AI Quota Meter · " + " · ".join(parts)


def initial_window_position(settings, width, height, screen_w, screen_h):
    saved = settings.get("window_pos")
    if (isinstance(saved, list) and len(saved) == 2
            and all(type(v) in (int, float) for v in saved)):
        return clamp_window_position(saved[0], saved[1], width, height, screen_w, screen_h)
    return max(0, screen_w - width - 34), 54


def apply_compact_layout(widget):
    compact = widget.compact_mode
    widget.compact_button.configure(text="▾" if compact else "▴")
    if compact:
        widget.last_sync.pack_forget()
        widget.footer.pack_forget()
    else:
        if not widget.last_sync.winfo_manager():
            widget.last_sync.pack(anchor="w")
        if not widget.footer.winfo_manager():
            widget.footer.pack(fill="x")

    rows = list(widget.windows.values()) + [widget.grok_card, widget.build_card, widget.build_other_card]
    rows.extend(row for row in widget.claude_rows if row.caption.master.winfo_manager())
    elevenlabs_row = getattr(widget, "elevenlabs_row", None)
    if elevenlabs_row is not None and elevenlabs_row.caption.master.winfo_manager():
        rows.append(elevenlabs_row)
    for row in rows:
        if compact:
            row.detail.pack_forget()
        elif not row.detail.winfo_manager():
            anchor = row.bar if row.bar.winfo_manager() else row.caption.master
            row.detail.pack(fill="x", after=anchor)


def drain_tray_actions(widget):
    while True:
        try:
            action = widget.tray.actions.get_nowait()
        except Exception:
            break
        if action == "toggle":
            widget.toggle_window()
        elif action == "refresh":
            widget.refresh()
        elif action == "details":
            if widget.root.state() in ("withdrawn", "iconic"):
                widget.toggle_window()
            widget.open_details()
        elif action == "quit":
            widget.quit_app()
            return False
    return True

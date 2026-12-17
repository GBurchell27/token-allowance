import sqlite3
import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk

from quota_alerts import DAY, halfway_due, record_notice, reset_due
from quota_data import WINDOWS
from quota_format import countdown, format_percent
from quota_pacing import active_reset_credits


SURFACE = "#1b2029"
TEXT = "#f4f6fb"
MUTED = "#aab5c5"
AMBER = "#f4bd82"
TEAL = "#78dfbe"


@dataclass(frozen=True)
class AlertItem:
    name: str
    title: str
    detail: str
    is_codex: bool = False
    accent: str = AMBER


def notice_label(parent, text="", *, size=10, color=TEXT, bold=False):
    return tk.Label(parent, text=text, bg=SURFACE, fg=color,
                    font=("Segoe UI", size, "bold" if bold else "normal"))


def claude_alert_checks(widget):
    reading = widget.claude_reading
    if not reading or not reading.windows:
        return ()
    checks = []
    for row, window in zip(widget.claude_rows, reading.windows):
        is_five_hour = window.caption == "5-hour"
        lead = 2 * 60 * 60 if is_five_hour else DAY
        stage = "final two hours" if is_five_hour else "final day"
        title = "Final 2 hours" if is_five_hour else "Final 24 hours"
        label = f"Claude {window.caption}"
        checks.append((row, window.limit, label, label, lead, stage, title))
    return tuple(checks)


def elevenlabs_alert_checks(widget, timestamp, alert_max_age):
    reading = getattr(widget, "elevenlabs_reading", None)
    row = getattr(widget, "elevenlabs_row", None)
    if not reading or not reading.quota or row is None:
        return ()
    if reading.captured_at is None or timestamp - reading.captured_at > alert_max_age:
        return ()
    return ((
        row,
        reading.quota,
        "ElevenLabs",
        "ElevenLabs",
        2 * DAY,
        "final two days",
        "Final 48 hours",
    ),)


def evaluate_quota_alerts(widget, timestamp, alert_max_age):
    codex = widget.snapshot if widget.snapshot and timestamp - widget.snapshot.timestamp <= alert_max_age else None
    limits = codex.limits if codex else {}
    bot = build = build_other = None
    if timestamp - widget.grok_checked_at <= alert_max_age:
        (bot, _), (build, _), build_other = widget.grok_readings()

    bot_pool = "Grok shared pool" if widget.shared_grok_plan else "Grok Bot"
    build_pool = bot_pool if widget.shared_grok_plan else "Grok Build"
    checks = (
        (widget.windows[WINDOWS[0]], limits.get(WINDOWS[0]), "Codex 5-hour",
         "Codex 5-hour", 2 * 60 * 60, "final two hours", "Final 2 hours"),
        (widget.windows[WINDOWS[1]], limits.get(WINDOWS[1]), "Codex weekly",
         "Codex weekly", DAY, "final day", "Final 24 hours"),
        (widget.grok_card, bot, "Grok Bot", bot_pool, DAY, "final day", "Final 24 hours"),
        (widget.build_card, build, "Grok Build", build_pool, 2 * DAY, "final two days", "Final 48 hours"),
        (widget.build_other_card, build_other, "Grok Build · Other AI models",
         "Grok Build · Other AI models", 2 * DAY, "final two days", "Final 48 hours"),
    ) + claude_alert_checks(widget) + elevenlabs_alert_checks(widget, timestamp, alert_max_age)

    candidates, ending_pools = collect_candidates(widget, checks, timestamp)
    if widget.quota_alerts:
        pools = ((bot_pool, bot),) if widget.shared_grok_plan else ((bot_pool, bot), (build_pool, build))
        for pool, quota in pools:
            if pool not in ending_pools and halfway_due(quota, timestamp):
                candidates.append((pool, pool, quota, "halfway", "Past the weekly midpoint"))

    items = filter_quota_notices(widget, candidates, timestamp)
    if widget.quota_alerts and codex is not None:
        items.extend(collect_expiring_credit_notices(widget, codex, timestamp))
    if items:
        show_pacing_notice(widget, items)


def collect_candidates(widget, checks, timestamp):
    candidates = []
    ending_pools = set()
    for row, quota, name, pool, lead, stage, title in checks:
        due = widget.quota_alerts and reset_due(quota, timestamp, lead)
        if due:
            if not row.badge.winfo_manager():
                row.badge.pack(side="left", after=row.caption, padx=(8, 0))
            candidates.append((name, pool, quota, stage, title))
            ending_pools.add(pool)
        elif row.badge.winfo_manager():
            row.badge.pack_forget()
    return candidates, ending_pools


def claim_notice_once(widget, pool, marker_ts, stage, now):
    key = (pool, int(marker_ts // 60), stage)
    if key in widget.shown_notices:
        return False
    widget.shown_notices.add(key)
    try:
        return record_notice(pool, marker_ts, stage, now)
    except (OSError, sqlite3.Error):
        return True


def filter_quota_notices(widget, candidates, timestamp):
    items = []
    for name, pool, quota, stage, title in candidates:
        if not claim_notice_once(widget, pool, quota.resets_at, stage, timestamp):
            continue
        left = 100 - quota.used_percent
        remaining = countdown(quota.resets_at - timestamp)
        usage = f"{format_percent(quota.used_percent)} used · {format_percent(left)} left"
        items.append(AlertItem(
            name=name, title=title, detail=f"{usage} · Resets in {remaining}",
            is_codex=name.startswith("Codex"),
        ))
    return items


def collect_expiring_credit_notices(widget, snapshot, timestamp, *, lead=2 * DAY):
    items = []
    for credit in active_reset_credits(snapshot, timestamp):
        if credit.expires_at is None or credit.expires_at - timestamp > lead:
            continue
        pool = f"Codex reset credit · {credit.title}"
        if not claim_notice_once(widget, pool, credit.expires_at, "expiring", timestamp):
            continue
        remaining = countdown(credit.expires_at - timestamp)
        items.append(AlertItem(
            name="Codex free reset credit",
            title="Expiring soon",
            detail=f"{credit.title} · Expires in {remaining}",
            is_codex=True,
            accent=TEAL,
        ))
    return items


def show_pacing_notice(widget, items):
    if widget.pacing_notice and widget.pacing_notice.winfo_exists():
        widget.pacing_notice.destroy()
    popup = tk.Toplevel(widget.root)
    widget.pacing_notice = popup
    popup.title("Quota reminder")
    popup.configure(bg=SURFACE)
    popup.attributes("-topmost", True)
    popup.resizable(False, False)
    content = tk.Frame(popup, bg=SURFACE, padx=14, pady=10)
    content.pack(fill="both", expand=True)
    for item in items:
        notice_label(content, f"{item.name} · {item.title}", bold=True, color=item.accent).pack(anchor="w", pady=(5, 0))
        notice_label(content, item.detail).pack(anchor="w")
    status = notice_label(content, "Browse GitHub work or copy a project prompt.", size=9, color=MUTED)
    status.pack(anchor="w", pady=(8, 8))
    controls = tk.Frame(content, bg=SURFACE)
    controls.pack(fill="x")
    ttk.Button(controls, text="Dismiss", command=popup.destroy).pack(side="right")

    def find_work():
        popup.destroy()
        widget.open_work_picker()

    ttk.Button(controls, text="Find work", command=find_work).pack(side="left", padx=(0, 6))
    widget.make_prompt_menu(controls, status).pack(side="left")
    if any(item.is_codex for item in items):
        ttk.Button(controls, text="Review repo with Codex",
                   command=widget.start_repo_review).pack(side="left", padx=6)
    popup.bind("<Escape>", lambda _event: popup.destroy())
    popup.update_idletasks()
    x = max(0, popup.winfo_screenwidth() - popup.winfo_reqwidth() - 34)
    popup.geometry(f"+{x}+54")
    widget.root.bell()

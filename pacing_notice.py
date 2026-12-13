import sqlite3
import tkinter as tk
from tkinter import ttk

from quota_alerts import DAY, halfway_due, record_notice, reset_due
from quota_data import WINDOWS
from quota_format import countdown, format_percent


SURFACE = "#1b2029"
TEXT = "#f4f6fb"
MUTED = "#aab5c5"
AMBER = "#f4bd82"


def notice_label(parent, text="", *, size=10, color=TEXT, bold=False):
    return tk.Label(parent, text=text, bg=SURFACE, fg=color,
                    font=("Segoe UI", size, "bold" if bold else "normal"))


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
    )
    candidates, ending_pools = collect_candidates(widget, checks, timestamp)
    if widget.quota_alerts:
        pools = ((bot_pool, bot),) if widget.shared_grok_plan else ((bot_pool, bot), (build_pool, build))
        for pool, quota in pools:
            if pool not in ending_pools and halfway_due(quota, timestamp):
                candidates.append((pool, pool, quota, "halfway", "Past the weekly midpoint"))

    notices = filter_new_notices(widget, candidates, timestamp)
    if notices:
        show_pacing_notice(widget, notices, timestamp)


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


def filter_new_notices(widget, candidates, timestamp):
    notices = []
    for name, pool, quota, stage, title in candidates:
        key = (pool, int(quota.resets_at // 60), stage)
        if key in widget.shown_notices:
            continue
        widget.shown_notices.add(key)
        try:
            if not record_notice(pool, quota.resets_at, stage, timestamp):
                continue
        except (OSError, sqlite3.Error):
            pass
        notices.append((name, quota, title))
    return notices


def show_pacing_notice(widget, notices, timestamp):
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
    for name, quota, title in notices:
        notice_label(content, f"{name} · {title}", bold=True, color=AMBER).pack(anchor="w", pady=(5, 0))
        left = 100 - quota.used_percent
        remaining = countdown(quota.resets_at - timestamp)
        usage = f"{format_percent(quota.used_percent)} used · {format_percent(left)} left"
        notice_label(content, f"{usage} · Resets in {remaining}").pack(anchor="w")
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
    if any(name.startswith("Codex") for name, _, _ in notices):
        ttk.Button(controls, text="Review repo with Codex",
                   command=widget.start_repo_review).pack(side="left", padx=6)
    popup.bind("<Escape>", lambda _event: popup.destroy())
    popup.update_idletasks()
    x = max(0, popup.winfo_screenwidth() - popup.winfo_reqwidth() - 34)
    popup.geometry(f"+{x}+54")
    widget.root.bell()

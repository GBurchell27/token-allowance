import calendar
import json
import math
import queue
import sqlite3
import sys
import threading
import time
import tkinter as tk
from datetime import datetime, time as clock_time, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import NamedTuple

from claude_limits import read_claude_snapshot
from codex_limits import fetch_snapshot
from cursor_limits import CursorQuotas, fetch_cursor_quotas
from grok_limits import fetch_grok_quota
from quota_alerts import DAY, halfway_due, record_notice, reset_due
from quota_data import WINDOWS
from repo_review import repository_root, review_repository
from windows_instance import primary_window


BACKGROUND = "#11141a"
SURFACE = "#1b2029"
TEXT = "#f4f6fb"
MUTED = "#aab5c5"
TEAL = "#78dfbe"
PURPLE = "#c5b4fc"
BLUE = "#9dcaff"
AMBER = "#f4bd82"
CLAUDE_ACCENT = "#f3a790"
TRACK = "#303946"
SETTINGS_FILE = Path(__file__).with_name("reset-times.json")
REFRESH_MS = 5 * 60 * 1000
ALERT_MAX_AGE = 2 * REFRESH_MS / 1000
WINDOW_TITLE = "AI Quota Meter"


class QuotaRow(NamedTuple):
    caption: tk.Label
    remaining: tk.Label
    detail: tk.Label
    bar: tk.Canvas
    badge: tk.Label


def parse_time(value):
    value = value.strip()
    return datetime.strptime(value, "%H:%M").time() if value else None


def load_settings():
    try:
        settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(settings, dict):
        return {}, {}
    times = {}
    for service in ("grok", "cursor"):
        try:
            times[service] = parse_time(settings.get(service, ""))
        except (AttributeError, ValueError):
            continue
    return times, settings


def scheduled_reset(now, reset_time, *, weekday=None, monthday=None):
    today = now.date()
    if weekday is not None:
        day = today + timedelta(days=(weekday - today.weekday()) % 7)
        if day == today and reset_time is not None and now.time() >= reset_time:
            day += timedelta(days=7)
    else:
        year, month = today.year, today.month
        day = today.replace(day=min(monthday, calendar.monthrange(year, month)[1]))
        if day < today or (day == today and reset_time is not None and now.time() >= reset_time):
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
            day = today.replace(year=year, month=month,
                                day=min(monthday, calendar.monthrange(year, month)[1]))
    return datetime.combine(day, reset_time or clock_time())


def countdown(seconds):
    minutes = max(1, math.ceil(seconds / 60))
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if seconds < 60:
        return "<1m"
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {minutes:02}m" if hours else f"{minutes}m"


def date_label(value):
    return f"{value:%a} {value.day} {value:%b}"


def format_percent(value):
    return f"{value:.1f}".rstrip("0").rstrip(".") + "%"


def label(parent, text="", *, size=10, color=TEXT, bold=False, bg=SURFACE):
    return tk.Label(parent, text=text, bg=bg, fg=color,
                    font=("Segoe UI", size, "bold" if bold else "normal"))


class QuotaWidget:
    def __init__(self, root):
        self.root = root
        self.snapshot = None
        self.results = queue.Queue()
        self.refreshing = False
        self.next_refresh = None
        self.grok_quota = None
        self.cursor_quotas = None
        self.grok_results = queue.Queue()
        self.checking_grok = False
        self.next_grok_refresh = None
        self.grok_checked_at = 0
        self.claude_snapshot = None
        self.next_claude_read = 0
        self.settings_dialog = None
        self.pacing_notice = None
        self.shown_notices = set()
        self.review_results = queue.Queue()
        self.review_running = False
        self.review_dialog = None
        self.times, settings = load_settings()
        self.shared_grok_plan = settings.get("shared_grok_plan") is True
        self.use_cursor_login = settings.get("use_cursor_login") is True
        self.quota_alerts = settings.get("quota_alerts", settings.get("weekly_alerts", True)) is True
        default_repo = Path(__file__).resolve().parent
        saved_repo = settings.get("review_repo")
        self.review_repo = default_repo if (default_repo / ".git").exists() else None
        if isinstance(saved_repo, str):
            self.review_repo = Path(saved_repo) if saved_repo else None

        root.title(WINDOW_TITLE)
        root.configure(bg=BACKGROUND)
        root.resizable(False, False)
        root.minsize(360, 1)
        root.attributes("-topmost", True)

        body = tk.Frame(root, bg=BACKGROUND, padx=14, pady=12)
        body.pack(fill="both", expand=True)
        header = tk.Frame(body, bg=BACKGROUND)
        header.pack(fill="x", pady=(0, 10))
        label(header, "Quota resets", size=16, bold=True, bg=BACKGROUND).pack(side="left")
        ttk.Button(header, text="Settings", command=self.open_settings).pack(side="right")
        self.refresh_button = ttk.Button(header, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="right", padx=(12, 6))

        codex, self.codex_source = self.make_card(body, "Codex", TEAL)
        self.windows = {
            WINDOWS[0]: self.make_window(codex, "5-hour"),
            WINDOWS[1]: self.make_window(codex, "Weekly"),
        }
        grok, self.bot_source = self.make_card(body, "Grok Bot", PURPLE, "Schedule")
        build, self.build_source = self.make_card(body, "Grok Build", BLUE, "Schedule")
        self.grok_card = self.make_window(grok, "Every Tuesday", show_bar=False)
        self.build_card = self.make_window(build, "22nd of each month", show_bar=False)

        self.claude_card, self.claude_source = self.make_card(body, "Claude", CLAUDE_ACCENT)
        self.claude_windows = {
            WINDOWS[0]: self.make_window(self.claude_card, "5-hour"),
            WINDOWS[1]: self.make_window(self.claude_card, "Weekly"),
        }
        self.claude_card.pack_forget()

        self.footer = tk.Frame(body, bg=BACKGROUND)
        self.footer.pack(fill="x")
        self.last_sync = label(self.footer, size=9, color=MUTED, bg=BACKGROUND)
        self.last_sync.pack(side="left")
        pinned = tk.BooleanVar(value=True)
        tk.Checkbutton(self.footer, text="Always on top", variable=pinned,
                       command=lambda: root.attributes("-topmost", pinned.get()),
                       bg=BACKGROUND, fg=MUTED, selectcolor=SURFACE,
                       activebackground=BACKGROUND, activeforeground=TEXT,
                       highlightthickness=0, font=("Segoe UI", 9)).pack(side="right")
        self.review_button = ttk.Button(self.footer, text="Review repo" if self.review_repo else "Choose repo",
                                       command=self.start_repo_review)
        self.review_button.pack(side="right", padx=(8, 6))

        root.update_idletasks()
        width = max(360, root.winfo_reqwidth())
        root.geometry(f"+{max(0, root.winfo_screenwidth() - width - 34)}+54")
        self.refresh()
        self.tick()

    def make_card(self, parent, title, accent, source=""):
        card = tk.Frame(parent, bg=SURFACE, padx=12, pady=8)
        card.pack(fill="x", pady=(0, 8))
        heading = tk.Frame(card, bg=SURFACE)
        heading.pack(fill="x")
        label(heading, title, size=11, color=accent, bold=True).pack(side="left")
        source_label = label(heading, source, size=9, color=MUTED)
        source_label.pack(side="right")
        return card, source_label

    def make_window(self, parent, name, *, show_bar=True):
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", pady=(6, 0))
        caption = label(row, name, size=10)
        caption.pack(side="left")
        badge = label(row, "Use soon", size=8, bold=True, color=AMBER, bg="#382d23")
        badge.configure(padx=5)
        remaining = label(row, size=10, bold=True)
        remaining.pack(side="right")
        bar = tk.Canvas(parent, height=3, bg=TRACK, highlightthickness=0)
        if show_bar:
            bar.pack(fill="x", pady=(3, 0))
        detail = label(parent, size=9, color=MUTED)
        detail.pack(fill="x", anchor="w")
        detail.configure(anchor="w")
        return QuotaRow(caption, remaining, detail, bar, badge)

    def refresh(self):
        self.refresh_codex()
        self.refresh_grok()
        self.next_claude_read = 0

    def refresh_codex(self):
        if self.refreshing:
            return
        if self.next_refresh is not None:
            self.root.after_cancel(self.next_refresh)
            self.next_refresh = None
        self.refreshing = True
        self.refresh_button.state(["disabled"])
        threading.Thread(target=self.fetch, daemon=True).start()

    def refresh_grok(self):
        if self.checking_grok:
            return
        if self.next_grok_refresh is not None:
            self.root.after_cancel(self.next_grok_refresh)
            self.next_grok_refresh = None
        self.checking_grok = True
        threading.Thread(target=self.fetch_grok,
                         args=(self.use_cursor_login, self.shared_grok_plan), daemon=True).start()

    def fetch_grok(self, use_cursor, shared_plan):
        cursor = None
        if use_cursor:
            try:
                cursor = fetch_cursor_quotas()
            except (OSError, ValueError, TypeError, OverflowError):
                cursor = CursorQuotas(None, None, "Usage unavailable")
        dashboard_limit = (cursor.bot if shared_plan else cursor.build) if cursor else None
        quota = None
        try:
            if dashboard_limit is None or dashboard_limit.used_percent is None:
                quota = fetch_grok_quota()
        except (OSError, ValueError, TypeError, OverflowError):
            pass
        self.grok_results.put((use_cursor, shared_plan, cursor, quota))

    def fetch(self):
        try:
            snapshot = fetch_snapshot()
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            snapshot = None
        self.results.put(snapshot)

    def tick(self):
        try:
            snapshot = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            if snapshot and (
                self.snapshot is None or snapshot.source == "Live"
                or snapshot.timestamp >= self.snapshot.timestamp
            ):
                self.snapshot = snapshot
            else:
                snapshot = None
            self.refreshing = False
            self.refresh_button.state(["!disabled"])
            self.next_refresh = self.root.after(
                REFRESH_MS if snapshot and snapshot.source == "Live" else 30_000, self.refresh_codex)
            self.codex_source.configure(text=(
                {"Live": "Live", "Local": "Codex activity"}[snapshot.source]
                if snapshot else "Offline"
            ))

        try:
            use_cursor, shared_plan, cursor, quota = self.grok_results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.checking_grok = False
            if (use_cursor, shared_plan) == (self.use_cursor_login, self.shared_grok_plan):
                self.cursor_quotas, self.grok_quota = cursor, quota
                self.grok_checked_at = time.time()
                self.next_grok_refresh = self.root.after(REFRESH_MS, self.refresh_grok)
            else:
                self.refresh_grok()

        timestamp = time.time()
        now = datetime.fromtimestamp(timestamp)
        if self.refreshing and self.snapshot is None:
            self.codex_source.configure(text="Connecting…")
        if self.snapshot is None:
            self.last_sync.configure(text="Checking Codex…" if self.refreshing else "No Codex data")
        else:
            checked = datetime.fromtimestamp(self.snapshot.timestamp)
            when = f"{checked:%H:%M}" if checked.date() == now.date() else date_label(checked)
            self.last_sync.configure(text=f"Codex data · {when}")

        for duration, widgets in self.windows.items():
            window = self.snapshot.limits.get(duration) if self.snapshot else None
            self.render_window(widgets, window, timestamp, pending=self.refreshing and self.snapshot is None)

        self.render_grok_cards(now, timestamp)
        self.render_claude(now, timestamp)
        self.check_quota_alerts(timestamp)
        self.show_review_result()
        self.root.after(500, self.tick)

    def render_claude(self, now, timestamp):
        if time.monotonic() >= self.next_claude_read:
            self.next_claude_read = time.monotonic() + 2
            previous = self.claude_snapshot
            self.claude_snapshot = read_claude_snapshot()
            if self.claude_snapshot and previous is None:
                self.claude_card.pack(fill="x", pady=(0, 8), before=self.footer)
            elif self.claude_snapshot is None and previous:
                self.claude_card.pack_forget()
        if self.claude_snapshot is not None:
            checked = datetime.fromtimestamp(self.claude_snapshot.timestamp)
            when = f"{checked:%H:%M}" if checked.date() == now.date() else date_label(checked)
            self.claude_source.configure(text=f"Updated {when}")
            for duration, widgets in self.claude_windows.items():
                self.render_window(widgets, self.claude_snapshot.limits.get(duration), timestamp)

    def grok_readings(self):
        cursor = self.cursor_quotas if self.use_cursor_login else None
        bot = cursor.bot if cursor else None
        build = cursor.build if cursor else None
        cli = self.grok_quota
        if self.shared_grok_plan:
            if cli and cli.shared_weekly:
                return (cli, "Shared pool"), (cli, "CLI live")
            return (bot, "Shared pool"), (bot, "Dashboard live")
        if (build is None or build.used_percent is None) and cli and cli.period == "Monthly":
            return (bot, "Dashboard live"), (cli, "CLI live")
        return (bot, "Dashboard live"), (build, "Dashboard live")

    def check_quota_alerts(self, timestamp):
        codex = self.snapshot if self.snapshot and timestamp - self.snapshot.timestamp <= ALERT_MAX_AGE else None
        limits = codex.limits if codex else {}
        bot = build = None
        if timestamp - self.grok_checked_at <= ALERT_MAX_AGE:
            (bot, _), (build, _) = self.grok_readings()

        bot_pool = "Grok shared pool" if self.shared_grok_plan else "Grok Bot"
        build_pool = bot_pool if self.shared_grok_plan else "Grok Build"
        checks = (
            (self.windows[WINDOWS[0]], limits.get(WINDOWS[0]), "Codex 5-hour",
             "Codex 5-hour", 2 * 60 * 60, "final two hours", "Final 2 hours"),
            (self.windows[WINDOWS[1]], limits.get(WINDOWS[1]), "Codex weekly",
             "Codex weekly", DAY, "final day", "Final 24 hours"),
            (self.grok_card, bot, "Grok Bot", bot_pool, DAY, "final day", "Final 24 hours"),
            (self.build_card, build, "Grok Build", build_pool, 2 * DAY, "final two days", "Final 48 hours"),
        )
        candidates = []
        ending_pools = set()
        for row, quota, name, pool, lead, stage, title in checks:
            due = self.quota_alerts and reset_due(quota, timestamp, lead)
            if due:
                if not row.badge.winfo_manager():
                    row.badge.pack(side="left", after=row.caption, padx=(8, 0))
                candidates.append((name, pool, quota, stage, title))
                ending_pools.add(pool)
            elif row.badge.winfo_manager():
                row.badge.pack_forget()

        if self.quota_alerts:
            pools = ((bot_pool, bot),) if self.shared_grok_plan else ((bot_pool, bot), (build_pool, build))
            for pool, quota in pools:
                if pool not in ending_pools and halfway_due(quota, timestamp):
                    candidates.append((pool, pool, quota, "halfway", "Past the weekly midpoint"))

        notices = []
        for name, pool, quota, stage, title in candidates:
            key = (pool, int(quota.resets_at // 60), stage)
            if key in self.shown_notices:
                continue
            self.shown_notices.add(key)
            try:
                if not record_notice(pool, quota.resets_at, stage, timestamp):
                    continue
            except (OSError, sqlite3.Error):
                pass
            notices.append((name, quota, title))
        if notices:
            self.show_pacing_notice(notices, timestamp)

    def show_pacing_notice(self, notices, timestamp):
        if self.pacing_notice and self.pacing_notice.winfo_exists():
            self.pacing_notice.destroy()
        popup = tk.Toplevel(self.root)
        self.pacing_notice = popup
        popup.title("Quota reminder")
        popup.configure(bg=SURFACE)
        popup.attributes("-topmost", True)
        popup.resizable(False, False)
        content = tk.Frame(popup, bg=SURFACE, padx=14, pady=10)
        content.pack(fill="both", expand=True)
        for name, quota, title in notices:
            label(content, f"{name} · {title}", bold=True, color=AMBER).pack(anchor="w", pady=(5, 0))
            left = 100 - quota.used_percent
            remaining = countdown(quota.resets_at - timestamp)
            usage = f"{format_percent(quota.used_percent)} used · {format_percent(left)} left"
            label(content, f"{usage} · Resets in {remaining}").pack(anchor="w")
        suggestion = label(content, "Try checking docs against the code, drafting a cleanup list, "
                           "or proposing regression tests.", size=9, color=MUTED)
        suggestion.configure(wraplength=330, justify="left")
        suggestion.pack(anchor="w", pady=(8, 8))
        controls = tk.Frame(content, bg=SURFACE)
        controls.pack(fill="x")
        ttk.Button(controls, text="Dismiss", command=popup.destroy).pack(side="right")
        if any(name.startswith("Codex") for name, _, _ in notices):
            ttk.Button(controls, text="Review repo with Codex",
                       command=self.start_repo_review).pack(side="left")
        popup.bind("<Escape>", lambda event: popup.destroy())
        popup.update_idletasks()
        x = max(0, popup.winfo_screenwidth() - popup.winfo_reqwidth() - 34)
        popup.geometry(f"+{x}+54")
        self.root.bell()

    def start_repo_review(self):
        if self.review_running:
            return
        if self.review_repo is None:
            self.open_settings()
            return
        self.review_running = True
        self.review_button.state(["disabled"])
        self.review_button.configure(text="Reviewing…")
        repo = self.review_repo
        if self.pacing_notice and self.pacing_notice.winfo_exists():
            self.pacing_notice.destroy()
        self.open_review_report(repo, "Reviewing tracked documentation and project setup files…")
        threading.Thread(target=self.fetch_repo_review, args=(repo,), daemon=True).start()

    def fetch_repo_review(self, repo):
        try:
            text = review_repository(repo)
        except RuntimeError as error:
            text = str(error)
        except (OSError, ValueError):
            text = "Could not read the selected repository. Check the folder in Settings."
        self.review_results.put((repo, text))

    def open_review_report(self, repo, text):
        if self.review_dialog and self.review_dialog.winfo_exists():
            self.review_dialog.destroy()
        dialog = tk.Toplevel(self.root)
        self.review_dialog = dialog
        dialog.title(f"Codex repo review · {repo.name}")
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        self.review_text = scrolledtext.ScrolledText(frame, wrap="word", width=67, height=19,
                                                     font=("Segoe UI", 10))
        self.review_text.pack(fill="both", expand=True)
        self.set_review_text(text)
        ttk.Button(frame, text="Close", command=dialog.destroy).pack(anchor="e", pady=(8, 0))
        dialog.bind("<Escape>", lambda event: dialog.destroy())

    def set_review_text(self, text):
        self.review_text.configure(state="normal")
        self.review_text.delete("1.0", "end")
        self.review_text.insert("1.0", text)
        self.review_text.configure(state="disabled")

    def show_review_result(self):
        try:
            repo, text = self.review_results.get_nowait()
        except queue.Empty:
            return
        self.review_running = False
        self.review_button.state(["!disabled"])
        self.review_button.configure(text="Review repo" if self.review_repo else "Choose repo")
        if self.review_dialog and self.review_dialog.winfo_exists():
            self.set_review_text(text)
        else:
            self.open_review_report(repo, text)

    def render_grok_cards(self, now, timestamp):
        (bot, bot_source), (build, build_source) = self.grok_readings()
        status = self.cursor_quotas.status if self.use_cursor_login and self.cursor_quotas else "Schedule"

        bot_time = self.times.get("grok")
        bot_reset = scheduled_reset(now, bot_time, weekday=1)
        bot_rule = "Every Tuesday"
        self.bot_source.configure(text=bot_source if bot else status)
        self.build_source.configure(text=build_source if build else status)
        if bot:
            self.render_grok_quota(self.grok_card, bot, timestamp)
        else:
            self.render_schedule(self.grok_card, bot_rule, bot_reset, bot_time, now, timestamp)
        if build:
            self.render_grok_quota(self.build_card, build, timestamp)
        elif self.shared_grok_plan:
            self.render_schedule(self.build_card, bot_rule, bot_reset, bot_time, now, timestamp)
        else:
            build_time = self.times.get("cursor")
            build_reset = scheduled_reset(now, build_time, monthday=22)
            self.render_schedule(self.build_card, "22nd of each month",
                                 build_reset, build_time, now, timestamp)

    def render_grok_quota(self, widgets, quota, timestamp):
        widgets.caption.configure(text="Shared weekly" if self.shared_grok_plan else quota.period)
        self.render_window(widgets, quota, timestamp, live_bar_only=True,
                           show_remaining=quota.period == "Weekly")

    def render_window(self, widgets, window, timestamp, *, pending=False,
                      live_bar_only=False, show_remaining=False):
        remaining, detail, bar = widgets.remaining, widgets.detail, widgets.bar
        bar.delete("usage")
        expired = window is not None and window.resets_at is not None and window.resets_at <= timestamp
        percent = window.used_percent if window is not None and not expired else None
        if live_bar_only:
            if percent is None:
                bar.pack_forget()
            elif not bar.winfo_manager():
                bar.pack(fill="x", pady=(3, 0), before=detail)
        if window is None:
            remaining.configure(text="—")
            detail.configure(text=" " if pending else "No window reported")
            return
        if expired:
            remaining.configure(text="—")
            detail.configure(text="Waiting for next window")
            return

        if percent:
            color = TEAL if percent < 80 else AMBER
            bar.create_rectangle(0, 0, bar.winfo_width() * percent / 100, 3,
                                 width=0, fill=color, tags="usage")
        reset = datetime.fromtimestamp(window.resets_at) if window.resets_at else None
        remaining.configure(text=countdown(window.resets_at - timestamp) if reset else "—")
        parts = []
        if percent is not None:
            percent_text = format_percent(percent) if live_bar_only else f"{percent:g}%"
            parts.append(f"{percent_text} used")
            if show_remaining:
                parts.append(f"{format_percent(100 - percent)} left")
        parts.append(f"{date_label(reset)} · {reset:%H:%M}" if reset else "No reset time reported")
        detail.configure(text="   ·   ".join(parts))

    def render_schedule(self, widgets, rule, reset, reset_time, now, timestamp):
        caption, remaining, detail, bar = widgets.caption, widgets.remaining, widgets.detail, widgets.bar
        bar.delete("usage")
        bar.pack_forget()
        caption.configure(text=rule)
        if reset_time is None:
            days = (reset.date() - now.date()).days
            remaining.configure(text={0: "Today", 1: "Tomorrow"}.get(days, f"In {days} days"))
            detail.configure(text=f"{date_label(reset)} · Time unset")
        else:
            remaining.configure(text=countdown(reset.timestamp() - timestamp))
            detail.configure(text=f"{date_label(reset)} · {reset:%H:%M}")

    def open_settings(self):
        if self.settings_dialog and self.settings_dialog.winfo_exists():
            self.settings_dialog.lift()
            return
        dialog = tk.Toplevel(self.root)
        self.settings_dialog = dialog
        dialog.title("Quota Meter Settings")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        form = ttk.Frame(dialog, padding=16)
        form.pack()
        ttk.Label(form, text="Local time (24-hour HH:MM). Leave blank for dates only.").grid(
            row=0, columnspan=2, sticky="w", pady=(0, 12))
        fields = {}
        for row, (service, name) in enumerate(
            (("grok", "Grok Bot · Tuesday"), ("cursor", "Grok Build · 22nd")), start=1
        ):
            ttk.Label(form, text=name).grid(row=row, column=0, sticky="w", pady=4)
            value = self.times.get(service)
            entry = ttk.Entry(form, width=9)
            entry.grid(row=row, column=1, sticky="e", padx=(12, 0), pady=4)
            entry.insert(0, value.strftime("%H:%M") if value else "")
            fields[service] = entry

        shared_plan = tk.BooleanVar(value=self.shared_grok_plan)
        ttk.Checkbutton(form, text="Grok Bot and Grok Build share a weekly plan",
                        variable=shared_plan).grid(row=3, columnspan=2, sticky="w", pady=(8, 0))
        use_cursor_login = tk.BooleanVar(value=self.use_cursor_login)
        ttk.Checkbutton(form, text="Read usage with my Grok Build sign-in",
                        variable=use_cursor_login).grid(row=4, columnspan=2, sticky="w")
        quota_alerts = tk.BooleanVar(value=self.quota_alerts)
        ttk.Checkbutton(form, text="Show quota reminders",
                        variable=quota_alerts).grid(row=5, columnspan=2, sticky="w")

        ttk.Label(form, text="Maintenance repo").grid(row=6, column=0, sticky="w", pady=(12, 4))
        repo_field = ttk.Frame(form)
        repo_field.grid(row=7, columnspan=2, sticky="ew")
        repo_path = tk.StringVar(value=str(self.review_repo) if self.review_repo else "")
        ttk.Entry(repo_field, textvariable=repo_path).pack(side="left", fill="x", expand=True)

        def browse_repo():
            folder = filedialog.askdirectory(parent=dialog, title="Choose a local Git repository")
            if folder:
                repo_path.set(folder)

        ttk.Button(repo_field, text="Browse…", command=browse_repo).pack(side="right", padx=(6, 0))

        def save():
            try:
                times = {service: parse_time(entry.get()) for service, entry in fields.items()}
            except ValueError:
                messagebox.showerror("Invalid reset time", "Enter a local time such as 18:30.",
                                     parent=dialog)
                return
            repo = None
            if repo_path.get().strip():
                try:
                    repo = repository_root(Path(repo_path.get().strip()).expanduser())
                except (RuntimeError, OSError, ValueError):
                    messagebox.showerror("Repository unavailable", "Choose a readable local Git repository.",
                                         parent=dialog)
                    return
            payload = {service: value.strftime("%H:%M") if value else ""
                       for service, value in times.items()}
            payload["shared_grok_plan"] = shared_plan.get()
            payload["use_cursor_login"] = use_cursor_login.get()
            payload["quota_alerts"] = quota_alerts.get()
            payload["review_repo"] = str(repo) if repo else ""
            try:
                SETTINGS_FILE.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            except OSError:
                messagebox.showerror("Settings unavailable", "Could not save your settings.",
                                     parent=dialog)
                return
            self.times = times
            self.shared_grok_plan = shared_plan.get()
            self.use_cursor_login = use_cursor_login.get()
            self.quota_alerts = quota_alerts.get()
            self.review_repo = repo
            if not self.review_running:
                self.review_button.configure(text="Review repo" if repo else "Choose repo")
            self.cursor_quotas = None
            self.grok_quota = None
            if not self.quota_alerts and self.pacing_notice and self.pacing_notice.winfo_exists():
                self.pacing_notice.destroy()
                self.pacing_notice = None
            self.refresh_grok()
            dialog.destroy()

        ttk.Button(form, text="Save", command=save).grid(row=8, column=1, sticky="e", pady=(12, 0))
        dialog.bind("<Return>", lambda event: save())
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.grab_set()
        fields["grok"].focus_set()


if __name__ == "__main__":
    start_minimized = "--minimized" in sys.argv[1:]
    with primary_window(WINDOW_TITLE, restore_existing=not start_minimized) as should_open:
        if should_open:
            root = tk.Tk()
            if start_minimized:
                root.iconify()
            QuotaWidget(root)
            root.mainloop()

import os
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from typing import NamedTuple

from claude_limits import fetch_claude_reading, read_claude_snapshot, reading_from_snapshot
from codex_limits import fetch_snapshot
from grok_limits import fetch_grok_quota
from maintenance_prompts import MAINTENANCE_PROMPTS
from pacing_notice import evaluate_quota_alerts
from quota_data import WINDOWS
from quota_details_dialog import HoverTooltip, QuotaDetailsDialog, draw_quota_bar, format_cycle_date
from quota_format import countdown, date_label, format_percent, reset_label, scheduled_reset
from quota_pacing import (
    active_reset_credits, calculate_pace, codex_source_label,
    format_pace_summary, format_plan_name, quota_starts_at,
)
from quota_settings import load_settings, save_settings
from review_dialog import ReviewCoordinator
from widget_state import (
    apply_compact_layout, build_tray_tooltip, drain_tray_actions,
    initial_window_position, record_widget_history, widget_recommendation,
)
from windows_instance import primary_window
from windows_tray import WindowsTray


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
REFRESH_MS = 5 * 60 * 1000
CLAUDE_RETRY_MS = 60 * 1000
ALERT_MAX_AGE = 2 * REFRESH_MS / 1000
WINDOW_TITLE = "AI Quota Meter"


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
        self.last_checked_at = None
        self.claude_installed = shutil.which("claude") is not None
        self.claude_reading = None
        self.claude_status = "Connecting…" if self.claude_installed else ""
        self.claude_results = queue.Queue()
        self.checking_claude = False
        self.next_claude_refresh = None
        self.next_claude_read = 0
        self.claude_signature = None
        self.settings_dialog = None
        self.pacing_notice = None
        self.shown_notices = set()
        self.reviewer = ReviewCoordinator(self)
        self.work_dialog = None
        self.details_dialog = None
        self.times, settings = load_settings()
        self.github_token = ""
        pins = settings.get("github_pins")
        self.github_pins = {name.casefold() for name in pins if isinstance(name, str)} if isinstance(pins, list) else set()
        self.shared_grok_plan = settings.get("shared_grok_plan") is True
        self.use_cursor_login = settings.get("use_cursor_login") is True
        self.quota_alerts = settings.get("quota_alerts", settings.get("weekly_alerts", True)) is True
        self.always_on_top = settings.get("always_on_top", True) is True
        self.minimize_to_tray = settings.get("minimize_to_tray", os.name == "nt") is True
        self.compact_mode = settings.get("compact_mode") is True
        self.save_pos_job = None
        saved_pos = settings.get("window_pos")
        self.last_saved_pos = tuple(saved_pos) if isinstance(saved_pos, list) and len(saved_pos) == 2 else None
        self.tray = WindowsTray(WINDOW_TITLE)
        default_repo = Path(__file__).resolve().parent
        saved_repo = settings.get("review_repo")
        self.review_repo = default_repo if (default_repo / ".git").exists() else None
        if isinstance(saved_repo, str):
            self.review_repo = Path(saved_repo) if saved_repo else None

        root.title(WINDOW_TITLE)
        root.configure(bg=BACKGROUND)
        root.resizable(False, False)
        root.minsize(360, 1)
        root.attributes("-topmost", self.always_on_top)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<Control-q>", lambda _event: self.quit_app())

        body = tk.Frame(root, bg=BACKGROUND, padx=14, pady=12)
        body.pack(fill="both", expand=True)
        header = tk.Frame(body, bg=BACKGROUND)
        header.pack(fill="x", pady=(0, 10))
        heading = tk.Frame(header, bg=BACKGROUND)
        heading.pack(side="left")
        title_lbl = label(heading, "Quota resets", size=16, bold=True, bg=BACKGROUND)
        title_lbl.configure(cursor="hand2")
        title_lbl.bind("<Double-Button-1>", lambda _event: self.toggle_compact_mode())
        title_lbl.pack(anchor="w")
        self.header_tooltip = HoverTooltip(title_lbl)
        self.last_sync = label(heading, "Checking usage…", size=9, color=MUTED, bg=BACKGROUND)
        self.last_sync.pack(anchor="w")
        ttk.Style(root).configure("Settings.TButton", font=("Segoe UI Symbol", 12), padding=(6, 1))
        ttk.Button(header, text="⚙", width=3, style="Settings.TButton",
                   command=self.open_settings).pack(side="right", anchor="n")
        self.compact_button = ttk.Button(header, text="▴", width=3, style="Settings.TButton",
                                         command=self.toggle_compact_mode)
        self.compact_button.pack(side="right", anchor="n", padx=(0, 4))
        HoverTooltip(self.compact_button, "Toggle compact mode (or double-click header)")
        self.refresh_button = ttk.Button(header, text="Refresh", width=10, command=self.refresh)
        self.refresh_button.pack(side="right", anchor="n", padx=(8, 6))

        codex, self.codex_source = self.make_card(body, "Codex", TEAL)
        self.codex_reset_pill = label(codex.winfo_children()[0], "", size=8, bold=True, color=TEAL, bg="#1f3130")
        self.codex_reset_pill.configure(padx=5, cursor="hand2")
        self.codex_reset_pill.bind("<Button-1>", lambda _event: self.open_details())
        self.codex_reset_tooltip = HoverTooltip(self.codex_reset_pill)
        self.windows = {
            WINDOWS[0]: self.make_window(codex, "5-hour"),
            WINDOWS[1]: self.make_window(codex, "Weekly"),
        }
        grok, self.bot_source = self.make_card(body, "Grok Bot", PURPLE, "Schedule")
        build, self.build_source = self.make_card(body, "Grok Build", BLUE, "Schedule")
        self.grok_card = self.make_window(grok, "Every Tuesday", show_bar=False)
        self.build_card = self.make_window(build, "22nd of each month", show_bar=False)
        self.build_other_section = tk.Frame(build, bg=SURFACE)
        self.build_other_card = self.make_window(self.build_other_section, "Other AI models", show_bar=False)

        source = "Connecting…" if self.claude_installed else ""
        self.claude_card, self.claude_source = self.make_card(body, "Claude", CLAUDE_ACCENT, source)
        self.claude_rows = [self.make_window(self.claude_card, "") for _ in range(4)]
        for row in self.claude_rows:
            hide_quota_row(row)
        if not self.claude_installed:
            self.claude_card.pack_forget()

        self.footer = tk.Frame(body, bg=BACKGROUND)
        self.footer.pack(fill="x")
        status = label(self.footer, size=9, color=MUTED, bg=BACKGROUND)
        ttk.Button(self.footer, text="Find work", command=self.open_work_picker).pack(side="left", padx=(0, 6))
        self.make_prompt_menu(self.footer, status).pack(side="left")
        ttk.Button(self.footer, text="Details", command=self.open_details).pack(side="right")
        status.pack(side="left", padx=(8, 0))

        if self.compact_mode:
            apply_compact_layout(self)
        root.update_idletasks()
        width = max(360, root.winfo_reqwidth())
        height = root.winfo_reqheight()
        x, y = initial_window_position(settings, width, height, root.winfo_screenwidth(), root.winfo_screenheight())
        root.geometry(f"+{x}+{y}")
        root.bind("<Configure>", self.on_configure)
        self.refresh()
        self.tick()

    def make_prompt_menu(self, parent, status):
        button = ttk.Menubutton(parent, text="Maintenance prompts")
        menu = tk.Menu(button, tearoff=False)
        for title, prompt in MAINTENANCE_PROMPTS:
            menu.add_command(label=title, command=lambda prompt=prompt: self.copy_prompt(prompt, status))
        button.configure(menu=menu)
        return button

    def copy_prompt(self, prompt, status):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
        except tk.TclError:
            status.configure(text="Clipboard unavailable")
        else:
            status.configure(text="Prompt copied")

    def make_card(self, parent, title, accent, source=""):
        card = tk.Frame(parent, bg=SURFACE, padx=12, pady=8)
        card.pack(fill="x", pady=(0, 8))
        heading = tk.Frame(card, bg=SURFACE)
        heading.pack(fill="x")
        title_label = label(heading, title, size=11, color=accent, bold=True)
        title_label.configure(cursor="hand2")
        title_label.bind("<Button-1>", lambda _event: self.open_details())
        title_label.pack(side="left")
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
        bar = tk.Canvas(parent, height=5, bg=SURFACE, highlightthickness=0)
        if show_bar:
            bar.pack(fill="x", pady=(3, 0))
        detail = tk.Frame(parent, bg=SURFACE)
        detail.pack(fill="x")
        usage = label(detail, size=9, color=MUTED)
        usage.pack(side="left")
        reset = label(detail, size=9, color=MUTED)
        reset.pack(side="right")
        return QuotaRow(caption, remaining, detail, usage, reset, bar, badge, HoverTooltip(bar))

    def refresh(self):
        self.refresh_codex()
        self.refresh_grok()
        self.refresh_claude()
        self.next_claude_read = 0

    def refresh_codex(self):
        if self.refreshing:
            return
        if self.next_refresh is not None:
            self.root.after_cancel(self.next_refresh)
            self.next_refresh = None
        self.refreshing = True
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
            from cursor_limits import CursorQuotas, fetch_cursor_quotas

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

    def refresh_claude(self):
        if self.checking_claude or not self.claude_installed:
            return
        if self.next_claude_refresh is not None:
            self.root.after_cancel(self.next_claude_refresh)
            self.next_claude_refresh = None
        self.checking_claude = True
        threading.Thread(target=self.fetch_claude, daemon=True).start()

    def fetch_claude(self):
        try:
            reading = fetch_claude_reading()
        except (OSError, ValueError):
            from claude_limits import ClaudeReading

            reading = ClaudeReading((), None, "Usage unavailable")
        self.claude_results.put(reading)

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
            self.last_checked_at = time.time()
            self.next_refresh = self.root.after(
                REFRESH_MS if snapshot and snapshot.source == "Live" else 30_000, self.refresh_codex)
            self.codex_source.configure(text=codex_source_label(snapshot))
            record_widget_history(self, self.last_checked_at)
            self.refresh_details_dialog()

        try:
            use_cursor, shared_plan, cursor, quota = self.grok_results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.checking_grok = False
            if (use_cursor, shared_plan) == (self.use_cursor_login, self.shared_grok_plan):
                self.cursor_quotas, self.grok_quota = cursor, quota
                self.grok_checked_at = time.time()
                self.last_checked_at = self.grok_checked_at
                self.next_grok_refresh = self.root.after(REFRESH_MS, self.refresh_grok)
                record_widget_history(self, self.grok_checked_at)
                self.refresh_details_dialog()
            else:
                self.refresh_grok()

        self.take_claude_result()
        if not drain_tray_actions(self):
            return
        timestamp = time.time()
        now = datetime.fromtimestamp(timestamp)
        if self.refreshing and self.snapshot is None:
            self.codex_source.configure(text="Connecting…")
        self.sync_codex_reset_pill(timestamp)
        self.render_refresh_status(now)

        self.render_all_cards(now, timestamp)
        self.update_ambient_summaries(timestamp)
        self.check_quota_alerts(timestamp)
        self.show_review_result()
        self.root.after(500, self.tick)

    def render_all_cards(self, now, timestamp):
        for duration, widgets in self.windows.items():
            window = self.snapshot.limits.get(duration) if self.snapshot else None
            self.render_window(widgets, window, timestamp, pending=self.refreshing and self.snapshot is None,
                               duration_minutes=duration)
        self.render_grok_cards(now, timestamp)
        self.render_claude(now, timestamp)

    def take_claude_result(self):
        try:
            reading = self.claude_results.get_nowait()
        except queue.Empty:
            return
        self.checking_claude = False
        if reading.windows or not (self.claude_reading and self.claude_reading.windows):
            self.claude_reading = reading
        self.claude_status = reading.status
        self.last_checked_at = time.time()
        record_widget_history(self, self.last_checked_at)
        self.refresh_details_dialog()
        delay = REFRESH_MS if reading.windows else CLAUDE_RETRY_MS
        self.next_claude_refresh = self.root.after(delay, self.refresh_claude)

    def render_refresh_status(self, now):
        busy = self.refreshing or self.checking_grok or self.checking_claude
        self.refresh_button.state(["disabled" if busy else "!disabled"])
        self.refresh_button.configure(text="Checking…" if busy else "Refresh")
        if self.last_checked_at is not None:
            checked = datetime.fromtimestamp(self.last_checked_at)
            day = "" if checked.date() == now.date() else f" {date_label(checked)}"
            self.last_sync.configure(text=f"Last checked{day} at {checked:%H:%M}")

    def render_claude(self, now, timestamp):
        reading = self.current_claude_reading()
        has_windows = reading is not None and bool(reading.windows)
        if not self.claude_installed and not has_windows:
            if self.claude_card.winfo_manager():
                self.claude_card.pack_forget()
            return
        if not self.claude_card.winfo_manager():
            kwargs = {"fill": "x", "pady": (0, 8)}
            if self.footer.winfo_manager():
                kwargs["before"] = self.footer
            self.claude_card.pack(**kwargs)
        self.claude_source.configure(text=claude_source_text(
            self.claude_status, reading, self.checking_claude, now))
        windows = reading.windows if has_windows else ()
        self.render_claude_rows(windows, timestamp)

    def current_claude_reading(self):
        if time.monotonic() < self.next_claude_read:
            return self.claude_reading
        self.next_claude_read = time.monotonic() + 2
        snapshot = read_claude_snapshot()
        if snapshot is None:
            return self.claude_reading
        saved = reading_from_snapshot(snapshot)
        current = self.claude_reading
        if current is None or not current.captured_at or saved.captured_at >= current.captured_at:
            self.claude_reading = saved
            self.claude_status = "Saved"
        return self.claude_reading

    def render_claude_rows(self, windows, timestamp):
        signature = tuple(window.caption for window in windows)
        if signature != self.claude_signature:
            self.claude_signature = signature
            for row in self.claude_rows:
                hide_quota_row(row)
            for row, window in zip(self.claude_rows, windows):
                row.caption.configure(text=window.caption)
                show_quota_row(row, compact=self.compact_mode)
        for row, window in zip(self.claude_rows, windows):
            duration = WINDOWS[0] if window.caption == "5-hour" else (
                WINDOWS[1] if "week" in window.caption.casefold() else None
            )
            self.render_window(row, window.limit, timestamp, duration_minutes=duration)

    def grok_readings(self):
        cursor = self.cursor_quotas if self.use_cursor_login else None
        bot = cursor.bot if cursor else None
        build = cursor.build if cursor else None
        build_other = cursor.build_other if cursor else None
        cli = self.grok_quota
        if self.shared_grok_plan:
            if cli and cli.shared_weekly:
                return (cli, "Shared pool"), (cli, "CLI live"), None
            return (bot, "Shared pool"), (bot, "Dashboard live"), None
        if (build is None or build.used_percent is None) and cli and cli.period == "Monthly":
            return (bot, "Dashboard live"), (cli, "CLI live"), None
        return (bot, "Dashboard live"), (build, "Dashboard live"), build_other

    def check_quota_alerts(self, timestamp):
        evaluate_quota_alerts(self, timestamp, ALERT_MAX_AGE)

    def open_work_picker(self):
        if self.work_dialog and self.work_dialog.winfo_exists():
            self.work_dialog.deiconify()
            self.work_dialog.lift()
            return

        from github_work_dialog import GitHubWorkDialog

        self.work_dialog = GitHubWorkDialog(self)

    def save_github_pins(self, pins):
        save_settings({"github_pins": sorted(pins)})
        self.github_pins = pins

    def start_repo_review(self):
        self.reviewer.start_repo_review()

    def start_review(self, title, loading, review, *args):
        self.reviewer.start(title, loading, review, *args)

    def show_review_result(self):
        self.reviewer.poll_result()

    def render_grok_cards(self, now, timestamp):
        (bot, bot_source), (build, build_source), build_other = self.grok_readings()
        status = self.cursor_quotas.status if self.use_cursor_login and self.cursor_quotas else "Schedule"

        bot_time = self.times.get("grok")
        bot_reset = scheduled_reset(now, bot_time, weekday=1)
        bot_rule = "Every Tuesday"
        details = self.cursor_quotas.bot_details if self.use_cursor_login and self.cursor_quotas else None
        plan = format_plan_name(details.plan_name) if details else None
        build_label = f"{plan} · {build_source}" if build and plan and build_source == "Dashboard live" else (
            build_source if build else status
        )
        self.bot_source.configure(text=bot_source if bot else status)
        self.build_source.configure(text=build_label)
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
        if build_other:
            if not self.build_other_section.winfo_manager():
                self.build_other_section.pack(fill="x")
            self.render_grok_quota(self.build_other_card, build_other, timestamp, caption="Other AI models")
        elif self.build_other_section.winfo_manager():
            self.build_other_section.pack_forget()

    def render_grok_quota(self, widgets, quota, timestamp, *, caption=None):
        text = caption or ("Shared weekly" if self.shared_grok_plan else quota.period)
        widgets.caption.configure(text=text)
        self.render_window(widgets, quota, timestamp, live_bar_only=True)

    def render_window(self, widgets, window, timestamp, *, pending=False, live_bar_only=False,
                      duration_minutes=None):
        remaining, detail, bar = widgets.remaining, widgets.detail, widgets.bar
        expired = window is not None and window.resets_at is not None and window.resets_at <= timestamp
        percent = window.used_percent if window is not None and not expired else None
        if live_bar_only:
            if percent is None:
                bar.pack_forget()
            elif not bar.winfo_manager():
                kwargs = {"fill": "x", "pady": (3, 0)}
                if detail.winfo_manager():
                    kwargs["before"] = detail
                bar.pack(**kwargs)
        if window is None:
            draw_quota_bar(bar, None, None, track=TRACK, teal=TEAL, amber=AMBER, tick=TEXT)
            widgets.tooltip.set_text("")
            remaining.configure(text="—")
            widgets.usage.configure(text="")
            widgets.reset.configure(text="" if pending else "No window reported")
            return
        if expired:
            draw_quota_bar(bar, None, None, track=TRACK, teal=TEAL, amber=AMBER, tick=TEXT)
            widgets.tooltip.set_text("")
            remaining.configure(text="—")
            widgets.usage.configure(text="")
            widgets.reset.configure(text="Waiting for next window")
            return

        starts_at = quota_starts_at(window, duration_minutes=duration_minutes)
        pace = calculate_pace(percent, starts_at, window.resets_at, timestamp)
        draw_quota_bar(bar, percent, pace, track=TRACK, teal=TEAL, amber=AMBER, tick=TEXT)
        widgets.tooltip.set_text(format_pace_summary(percent, pace))
        reset = datetime.fromtimestamp(window.resets_at) if window.resets_at else None
        left_text = countdown(window.resets_at - timestamp) if reset else ""
        if self.compact_mode and percent is not None:
            remaining.configure(text=f"{format_percent(percent)} · {left_text}" if left_text else format_percent(percent))
        else:
            remaining.configure(text=f"{left_text} left" if left_text else "—")
        widgets.usage.configure(text=f"{format_percent(percent)} used" if percent is not None else "")
        widgets.reset.configure(text=reset_label(reset, datetime.fromtimestamp(timestamp))
                                if reset else "No reset time reported")

    def render_schedule(self, widgets, rule, reset, reset_time, now, timestamp):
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

    def sync_codex_reset_pill(self, timestamp):
        credits = active_reset_credits(self.snapshot, timestamp)
        if not credits:
            if self.codex_reset_pill.winfo_manager():
                self.codex_reset_pill.pack_forget()
            self.codex_reset_tooltip.set_text("")
            return
        count = len(credits)
        self.codex_reset_pill.configure(text=f"{count} reset" + ("" if count == 1 else "s"))
        expiry = f" · Expires {format_cycle_date(credits[0].expires_at)}" if credits[0].expires_at else ""
        self.codex_reset_tooltip.set_text(f"{credits[0].title}{expiry} · Click for details")
        if not self.codex_reset_pill.winfo_manager():
            self.codex_reset_pill.pack(side="left", padx=(8, 0))

    def open_details(self):
        if self.details_dialog and self.details_dialog.winfo_exists():
            self.details_dialog.refresh_content()
            self.details_dialog.deiconify()
            self.details_dialog.lift()
            return
        self.details_dialog = QuotaDetailsDialog(self)

    def refresh_details_dialog(self):
        if self.details_dialog and self.details_dialog.winfo_exists():
            self.details_dialog.refresh_content()

    def current_recommendation(self, timestamp):
        return widget_recommendation(self, timestamp)

    def update_ambient_summaries(self, timestamp):
        rec = self.current_recommendation(timestamp)
        tip = f"Use next: {rec.name} ({rec.reason})" if rec else "Double-click to toggle compact mode"
        self.header_tooltip.set_text(tip)
        self.tray.update_tooltip(build_tray_tooltip(self))

    def toggle_compact_mode(self):
        self.compact_mode = not self.compact_mode
        apply_compact_layout(self)
        ts = time.time()
        self.render_all_cards(datetime.fromtimestamp(ts), ts)
        try:
            save_settings({"compact_mode": self.compact_mode})
        except OSError:
            pass

    def on_configure(self, event):
        if event.widget is not self.root or self.root.state() != "normal":
            return
        if self.save_pos_job is not None:
            self.root.after_cancel(self.save_pos_job)
        self.save_pos_job = self.root.after(600, self.save_window_position)

    def save_window_position(self):
        self.save_pos_job = None
        if self.root.state() != "normal":
            return
        pos = (self.root.winfo_x(), self.root.winfo_y())
        if pos == self.last_saved_pos:
            return
        self.last_saved_pos = pos
        try:
            save_settings({"window_pos": [pos[0], pos[1]]})
        except OSError:
            pass

    def toggle_window(self):
        if self.root.state() in ("withdrawn", "iconic"):
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        else:
            self.save_window_position()
            self.root.withdraw()

    def on_close(self):
        self.save_window_position()
        if self.minimize_to_tray and self.tray.started:
            self.root.withdraw()
            return
        self.quit_app()

    def quit_app(self):
        self.save_window_position()
        self.tray.stop()
        self.root.destroy()

    def open_settings(self):
        from settings_dialog import open_quota_settings

        open_quota_settings(self)


if __name__ == "__main__":
    start_minimized = "--minimized" in sys.argv[1:]
    with primary_window(WINDOW_TITLE, restore_existing=not start_minimized) as should_open:
        if should_open:
            root = tk.Tk()
            if start_minimized:
                root.iconify()
            QuotaWidget(root)
            root.mainloop()

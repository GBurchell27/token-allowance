import os
import shutil
import sys
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk

from claude_limits import read_claude_snapshot, reading_from_snapshot
from elevenlabs_limits import read_elevenlabs_api_key
from maintenance_prompts import MAINTENANCE_PROMPTS
from pacing_notice import evaluate_quota_alerts
from quota_data import WINDOWS
from quota_details_dialog import HoverTooltip, QuotaDetailsDialog
from quota_format import date_label, scheduled_reset
from quota_pacing import format_plan_name
from quota_refresh_manager import QuotaRefreshManager
from quota_settings import load_settings, save_settings
from review_dialog import ReviewCoordinator
from widget_rendering import (
    AMBER,
    BACKGROUND,
    BLUE,
    CLAUDE_ACCENT,
    ELEVENLABS_ACCENT,
    MUTED,
    PURPLE,
    QuotaRow,
    SURFACE,
    TEAL,
    TEXT,
    claude_source_text,
    elevenlabs_caption_text,
    elevenlabs_source_text,
    elevenlabs_tooltip_prefix,
    elevenlabs_usage_text,
    hide_quota_row,
    render_quota_window,
    render_schedule_window,
    show_quota_row,
    sync_codex_reset_pill,
)
from widget_state import (
    apply_compact_layout,
    build_tray_tooltip,
    drain_tray_actions,
    initial_window_position,
    widget_recommendation,
)
from windows_instance import primary_window
from windows_tray import WindowsTray


REFRESH_MS = 5 * 60 * 1000
RETRY_MS = 60 * 1000
ALERT_MAX_AGE = 2 * REFRESH_MS / 1000
WINDOW_TITLE = "AI Quota Meter"


def label(parent, text="", *, size=10, color=TEXT, bold=False, bg=SURFACE):
    return tk.Label(parent, text=text, bg=bg, fg=color,
                    font=("Segoe UI", size, "bold" if bold else "normal"))


class QuotaWidget:
    def __init__(self, root):
        self.root = root
        self.snapshot = None
        self.grok_quota = None
        self.cursor_quotas = None
        self.grok_checked_at = 0
        self.last_checked_at = None
        self.claude_installed = shutil.which("claude") is not None
        self.claude_reading = None
        self.claude_status = "Connecting…" if self.claude_installed else ""
        self.next_claude_read = 0
        self.claude_signature = None
        self.elevenlabs_configured = read_elevenlabs_api_key() is not None
        self.elevenlabs_reading = None
        self.elevenlabs_status = "Connecting…" if self.elevenlabs_configured else ""
        self.settings_dialog = None
        self.pacing_notice = None
        self.shown_notices = set()
        self.reviewer = ReviewCoordinator(self)
        self.poller = QuotaRefreshManager(self, refresh_ms=REFRESH_MS, retry_ms=RETRY_MS)
        self.work_dialog = None
        self.details_dialog = None
        self.times, settings = load_settings()
        self.load_widget_settings(settings)

        self.configure_root(root)
        body = tk.Frame(root, bg=BACKGROUND, padx=14, pady=12)
        body.pack(fill="both", expand=True)
        self.build_header(root, body)
        self.build_provider_cards(body)
        self.build_footer(body)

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

    def load_widget_settings(self, settings):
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

    def configure_root(self, root):
        root.title(WINDOW_TITLE)
        root.configure(bg=BACKGROUND)
        root.resizable(False, False)
        root.minsize(360, 1)
        root.attributes("-topmost", self.always_on_top)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<Control-q>", lambda _event: self.quit_app())

    def build_header(self, root, body):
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

    def build_provider_cards(self, body):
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

        claude_source = "Connecting…" if self.claude_installed else ""
        self.claude_card, self.claude_source = self.make_card(body, "Claude", CLAUDE_ACCENT, claude_source)
        self.claude_rows = [self.make_window(self.claude_card, "") for _ in range(4)]
        for row in self.claude_rows:
            hide_quota_row(row)
        if not self.claude_installed:
            self.claude_card.pack_forget()

        el_source = "Connecting…" if self.elevenlabs_configured else ""
        self.elevenlabs_card, self.elevenlabs_source = self.make_card(body, "ElevenLabs", ELEVENLABS_ACCENT, el_source)
        self.elevenlabs_row = self.make_window(self.elevenlabs_card, "Monthly")
        if not self.elevenlabs_configured:
            self.elevenlabs_card.pack_forget()

    def build_footer(self, body):
        self.footer = tk.Frame(body, bg=BACKGROUND)
        self.footer.pack(fill="x")
        status = label(self.footer, size=9, color=MUTED, bg=BACKGROUND)
        ttk.Button(self.footer, text="Find work", command=self.open_work_picker).pack(side="left", padx=(0, 6))
        self.make_prompt_menu(self.footer, status).pack(side="left")
        ttk.Button(self.footer, text="Details", command=self.open_details).pack(side="right")
        status.pack(side="left", padx=(8, 0))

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
        self.poller.refresh_all()

    def refresh_grok(self):
        self.poller.refresh_grok()

    def tick(self):
        self.poller.poll_results()
        if not drain_tray_actions(self):
            return
        timestamp = time.time()
        now = datetime.fromtimestamp(timestamp)
        if self.poller.checking_codex and self.snapshot is None:
            self.codex_source.configure(text="Connecting…")
        sync_codex_reset_pill(self, timestamp)
        self.render_refresh_status(now)

        self.render_all_cards(now, timestamp)
        self.update_ambient_summaries(timestamp)
        self.check_quota_alerts(timestamp)
        self.show_review_result()
        self.root.after(500, self.tick)

    def render_all_cards(self, now, timestamp):
        for duration, widgets in self.windows.items():
            window = self.snapshot.limits.get(duration) if self.snapshot else None
            self.render_window(
                widgets,
                window,
                timestamp,
                pending=self.poller.checking_codex and self.snapshot is None,
                duration_minutes=duration,
            )
        self.render_grok_cards(now, timestamp)
        self.render_claude(now, timestamp)
        self.render_elevenlabs(timestamp)

    def render_refresh_status(self, now):
        busy = self.poller.is_busy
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
            if self.elevenlabs_card.winfo_manager():
                kwargs["before"] = self.elevenlabs_card
            elif self.footer.winfo_manager():
                kwargs["before"] = self.footer
            self.claude_card.pack(**kwargs)
        self.claude_source.configure(text=claude_source_text(
            self.claude_status, reading, self.poller.checking_claude, now))
        windows = reading.windows if has_windows else ()
        self.render_claude_rows(windows, timestamp)

    def render_elevenlabs(self, timestamp):
        reading = self.elevenlabs_reading
        quota = reading.quota if reading else None
        if not self.elevenlabs_configured and quota is None:
            if self.elevenlabs_card.winfo_manager():
                self.elevenlabs_card.pack_forget()
            return
        if not self.elevenlabs_card.winfo_manager():
            kwargs = {"fill": "x", "pady": (0, 8)}
            if self.footer.winfo_manager():
                kwargs["before"] = self.footer
            self.elevenlabs_card.pack(**kwargs)
        self.elevenlabs_source.configure(text=elevenlabs_source_text(
            self.elevenlabs_status, reading, self.poller.checking_elevenlabs))
        self.elevenlabs_row.caption.configure(text=elevenlabs_caption_text(quota))
        expired = quota is not None and quota.resets_at is not None and quota.resets_at <= timestamp
        percent = quota.used_percent if quota is not None and not expired else None
        usage_text = elevenlabs_usage_text(quota, percent) if quota is not None and not expired else None
        tooltip_prefix = elevenlabs_tooltip_prefix(quota) if quota is not None and not expired else ""
        self.render_window(
            self.elevenlabs_row,
            quota,
            timestamp,
            pending=self.poller.checking_elevenlabs and quota is None,
            usage_text=usage_text,
            tooltip_prefix=tooltip_prefix,
        )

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
            render_schedule_window(self.grok_card, bot_rule, bot_reset, bot_time, now, timestamp)
        if build:
            self.render_grok_quota(self.build_card, build, timestamp)
        elif self.shared_grok_plan:
            render_schedule_window(self.build_card, bot_rule, bot_reset, bot_time, now, timestamp)
        else:
            build_time = self.times.get("cursor")
            build_reset = scheduled_reset(now, build_time, monthday=22)
            render_schedule_window(self.build_card, "22nd of each month",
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
                      duration_minutes=None, usage_text=None, tooltip_prefix=""):
        render_quota_window(
            widgets,
            window,
            timestamp,
            compact_mode=self.compact_mode,
            pending=pending,
            live_bar_only=live_bar_only,
            duration_minutes=duration_minutes,
            usage_text=usage_text,
            tooltip_prefix=tooltip_prefix,
        )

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

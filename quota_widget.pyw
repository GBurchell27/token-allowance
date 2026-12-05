import calendar
import json
import math
import queue
import threading
import time
import tkinter as tk
from datetime import datetime, time as clock_time, timedelta
from pathlib import Path
from tkinter import messagebox, ttk

from claude_limits import read_claude_snapshot
from codex_limits import fetch_snapshot
from grok_limits import fetch_grok_quota
from quota_data import WINDOWS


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


def parse_time(value):
    value = value.strip()
    return datetime.strptime(value, "%H:%M").time() if value else None


def load_settings():
    try:
        settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, False
    if not isinstance(settings, dict):
        return {}, False
    times = {}
    for service in ("grok", "cursor"):
        try:
            times[service] = parse_time(settings.get(service, ""))
        except (AttributeError, ValueError):
            continue
    return times, settings.get("shared_grok_plan") is True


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
        self.grok_results = queue.Queue()
        self.checking_grok = False
        self.next_grok_refresh = None
        self.claude_snapshot = None
        self.next_claude_read = 0
        self.settings_dialog = None
        self.times, self.shared_grok_plan = load_settings()

        root.title("AI Quota Meter")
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
        self.grok_card = self.make_schedule(grok, "Every Tuesday")
        self.build_card = self.make_schedule(build, "22nd of each month")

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

    def make_window(self, parent, name):
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", pady=(6, 0))
        label(row, name, size=10).pack(side="left")
        remaining = label(row, size=10, bold=True)
        remaining.pack(side="right")
        bar = tk.Canvas(parent, height=3, bg=TRACK, highlightthickness=0)
        bar.pack(fill="x", pady=(3, 0))
        detail = label(parent, size=9, color=MUTED)
        detail.pack(fill="x", anchor="w")
        detail.configure(anchor="w")
        return remaining, detail, bar

    def make_schedule(self, parent, rule):
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", pady=(4, 0))
        caption = label(row, rule, size=9, color=MUTED)
        caption.pack(side="left")
        remaining = label(row, size=10, bold=True)
        remaining.pack(side="right")
        detail = label(parent, size=9, color=MUTED)
        detail.pack(anchor="e")
        return caption, remaining, detail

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
        threading.Thread(target=self.fetch_grok, daemon=True).start()

    def fetch_grok(self):
        try:
            quota = fetch_grok_quota()
        except (OSError, ValueError, TypeError, OverflowError):
            quota = None
        self.grok_results.put(quota)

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
            self.grok_quota = self.grok_results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.checking_grok = False
            self.next_grok_refresh = self.root.after(REFRESH_MS, self.refresh_grok)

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

    def render_grok_cards(self, now, timestamp):
        quota = self.grok_quota
        shared = self.shared_grok_plan and quota and quota.shared_weekly
        monthly = not self.shared_grok_plan and quota and quota.period == "Monthly"
        if shared:
            self.bot_source.configure(text="Shared pool")
            self.build_source.configure(text="CLI live")
            self.render_grok_quota(self.grok_card, quota, timestamp)
            self.render_grok_quota(self.build_card, quota, timestamp)
            return

        bot_time = self.times.get("grok")
        bot_reset = scheduled_reset(now, bot_time, weekday=1)
        bot_rule = "Every Tuesday"
        self.bot_source.configure(text="Schedule")
        self.render_schedule(self.grok_card, bot_rule, bot_reset, bot_time, now, timestamp)

        if monthly:
            self.build_source.configure(text="CLI live")
            self.render_grok_quota(self.build_card, quota, timestamp)
        elif self.shared_grok_plan:
            self.build_source.configure(text="Schedule")
            self.render_schedule(self.build_card, bot_rule, bot_reset, bot_time, now, timestamp)
        else:
            self.build_source.configure(text="Schedule")
            build_time = self.times.get("cursor")
            build_reset = scheduled_reset(now, build_time, monthday=22)
            self.render_schedule(self.build_card, "22nd of each month",
                                 build_reset, build_time, now, timestamp)

    def render_grok_quota(self, widgets, quota, timestamp):
        caption, remaining, detail = widgets
        parts = ["Shared weekly" if quota.shared_weekly else quota.period]
        if quota.resets_at and quota.resets_at <= timestamp:
            remaining.configure(text="—")
            detail.configure(text="Waiting for next window")
        else:
            if quota.used_percent is not None:
                parts.append(f"{quota.used_percent:.1f}".rstrip("0").rstrip(".") + "% used")
            if quota.resets_at:
                reset = datetime.fromtimestamp(quota.resets_at)
                remaining.configure(text=countdown(quota.resets_at - timestamp))
                detail.configure(text=f"{date_label(reset)} · {reset:%H:%M}")
            else:
                remaining.configure(text="—")
                detail.configure(text="No reset time reported")
        caption.configure(text=" · ".join(parts))

    def render_window(self, widgets, window, timestamp, *, pending=False):
        remaining, detail, bar = widgets
        bar.delete("usage")
        if window is None:
            remaining.configure(text="—")
            detail.configure(text=" " if pending else "No window reported")
            return
        if window.resets_at and window.resets_at <= timestamp:
            remaining.configure(text="—")
            detail.configure(text="Waiting for next window")
            return

        percent = window.used_percent
        if percent is not None:
            color = TEAL if percent < 80 else AMBER
            bar.create_rectangle(0, 0, bar.winfo_width() * percent / 100, 3,
                                 width=0, fill=color, tags="usage")
        reset = datetime.fromtimestamp(window.resets_at) if window.resets_at else None
        remaining.configure(text=countdown(window.resets_at - timestamp) if reset else "—")
        parts = [f"{percent:g}% used"] if percent is not None else []
        parts.append(f"{date_label(reset)} · {reset:%H:%M}" if reset else "No reset time reported")
        detail.configure(text="   ·   ".join(parts))

    def render_schedule(self, widgets, rule, reset, reset_time, now, timestamp):
        caption, remaining, detail = widgets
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
        dialog.title("Reset times")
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

        def save():
            try:
                times = {service: parse_time(entry.get()) for service, entry in fields.items()}
            except ValueError:
                messagebox.showerror("Invalid reset time", "Enter a local time such as 18:30.",
                                     parent=dialog)
                return
            payload = {service: value.strftime("%H:%M") if value else ""
                       for service, value in times.items()}
            payload["shared_grok_plan"] = shared_plan.get()
            try:
                SETTINGS_FILE.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            except OSError:
                messagebox.showerror("Settings unavailable", "Could not save your reset times.",
                                     parent=dialog)
                return
            self.times = times
            self.shared_grok_plan = shared_plan.get()
            self.refresh_grok()
            dialog.destroy()

        ttk.Button(form, text="Save", command=save).grid(row=4, column=1, sticky="e", pady=(12, 0))
        dialog.bind("<Return>", lambda event: save())
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.grab_set()
        fields["grok"].focus_set()


if __name__ == "__main__":
    root = tk.Tk()
    QuotaWidget(root)
    root.mainloop()

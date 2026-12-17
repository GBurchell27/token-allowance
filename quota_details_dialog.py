import time
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import ttk

from elevenlabs_limits import (
    DASHBOARD_URL as ELEVENLABS_DASHBOARD_URL,
    forecast_rollover,
    remaining_credits,
)
from quota_data import WINDOWS
from quota_history import calculate_burn_rate, format_burn_estimate, read_cycle_samples
from quota_pacing import (
    calculate_pace,
    format_cents,
    format_pace_summary,
    format_percent_compact,
    format_plan_name,
)


BACKGROUND = "#11141a"
SURFACE = "#1b2029"
SUBSURFACE = "#232a36"
BORDER = "#3a4556"
TEXT = "#f4f6fb"
MUTED = "#aab5c5"
TEAL = "#78dfbe"
PURPLE = "#c5b4fc"
BLUE = "#9dcaff"
AMBER = "#f4bd82"
ELEVENLABS_ACCENT = "#a6e3a1"


def format_cycle_date(timestamp):
    dt = datetime.fromtimestamp(timestamp)
    return f"{dt:%a} {dt.day} {dt:%b} {dt:%H:%M}"


def draw_quota_bar(bar, percent, pace, *, track, teal, amber, tick):
    bar.delete("all")
    width = bar.winfo_width()
    if width <= 1:
        return
    bar.create_rectangle(0, 1, width, 4, width=0, fill=track, tags="track")
    if percent:
        color = teal if percent < 80 else amber
        bar.create_rectangle(0, 1, width * percent / 100, 4, width=0, fill=color, tags="usage")
    if pace is not None:
        tick_x = min(width - 2, max(1, width * pace.elapsed_percent / 100))
        bar.create_rectangle(tick_x - 1, 0, tick_x + 1, 5, width=0, fill=tick, tags="pace")


def draw_sparkline(parent, samples, *, color=TEAL):
    canvas = tk.Canvas(parent, width=56, height=16, bg=SUBSURFACE, highlightthickness=0)
    if len(samples) < 2:
        return canvas
    t0, t1 = samples[0][0], samples[-1][0]
    span = max(1, t1 - t0)
    points = []
    for ts, pct in samples:
        x = 2 + 52 * (ts - t0) / span
        y = 14 - 12 * min(100.0, max(0.0, pct)) / 100.0
        points.extend((x, y))
    canvas.create_line(*points, fill=color, width=1.5, smooth=False)
    canvas.create_oval(points[-2] - 1.5, points[-1] - 1.5, points[-2] + 1.5, points[-1] + 1.5,
                       fill=color, outline="")
    return canvas


def styled_label(parent, text="", *, size=9, color=TEXT, bold=False, bg=SURFACE, wrap=0):
    kwargs = {"text": text, "bg": bg, "fg": color,
              "font": ("Segoe UI", size, "bold" if bold else "normal")}
    if wrap:
        kwargs["wraplength"] = wrap
        kwargs["justify"] = "left"
    return tk.Label(parent, **kwargs)


class HoverTooltip:
    def __init__(self, widget, text=""):
        self.widget = widget
        self.text = text
        self.popup = None
        self.after_id = None
        widget.bind("<Enter>", self.schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")
        widget.bind("<Destroy>", self.hide, add="+")

    def set_text(self, text):
        self.text = text or ""
        if not self.text:
            self.hide()

    def schedule(self, _event=None):
        self.cancel()
        if self.text:
            self.after_id = self.widget.after(240, self.show)

    def cancel(self):
        if self.after_id is not None:
            try:
                self.widget.after_cancel(self.after_id)
            except tk.TclError:
                pass
            self.after_id = None

    def show(self):
        self.after_id = None
        if not self.text or self.popup is not None:
            return
        try:
            x = self.widget.winfo_pointerx() + 12
            y = self.widget.winfo_pointery() + 18
        except tk.TclError:
            return
        popup = tk.Toplevel(self.widget)
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        popup.configure(bg=BORDER)
        inner = tk.Frame(popup, bg=SUBSURFACE, padx=8, pady=4)
        inner.pack(padx=1, pady=1)
        styled_label(inner, self.text, size=8, color=TEXT, bg=SUBSURFACE).pack()
        popup.update_idletasks()
        max_x = max(0, popup.winfo_screenwidth() - popup.winfo_reqwidth() - 8)
        max_y = max(0, popup.winfo_screenheight() - popup.winfo_reqheight() - 8)
        popup.geometry(f"+{min(x, max_x)}+{min(y, max_y)}")
        self.popup = popup

    def hide(self, _event=None):
        self.cancel()
        if self.popup is not None:
            try:
                self.popup.destroy()
            except tk.TclError:
                pass
            self.popup = None


class QuotaDetailsDialog(tk.Toplevel):
    def __init__(self, meter):
        super().__init__(meter.root)
        self.meter = meter
        self.models_expanded = False
        self.title("Quota details")
        self.configure(bg=BACKGROUND)
        self.transient(meter.root)
        self.resizable(False, False)
        self.attributes("-topmost", meter.always_on_top)
        self.bind("<Escape>", lambda _event: self.destroy())

        self.body = tk.Frame(self, bg=BACKGROUND, padx=14, pady=12)
        self.body.pack(fill="both", expand=True)
        self.content = tk.Frame(self.body, bg=BACKGROUND)
        self.content.pack(fill="both", expand=True)
        self.build_footer()
        self.refresh_content()
        self.position_near_meter()

    def build_footer(self):
        footer = tk.Frame(self.body, bg=BACKGROUND)
        footer.pack(fill="x", pady=(4, 0))
        ttk.Button(footer, text="Refresh", command=self.meter.refresh).pack(side="left")
        ttk.Button(footer, text="Close", command=self.destroy).pack(side="right")

    def position_near_meter(self):
        self.update_idletasks()
        width = max(430, self.winfo_reqwidth())
        height = self.winfo_reqheight()
        meter_x = self.meter.root.winfo_rootx()
        meter_y = self.meter.root.winfo_rooty()
        x = meter_x - width - 12
        if x < 16:
            x = min(self.winfo_screenwidth() - width - 16, meter_x + self.meter.root.winfo_width() + 12)
        y = max(16, min(meter_y, self.winfo_screenheight() - height - 48))
        self.geometry(f"+{max(16, x)}+{y}")

    def refresh_content(self):
        for child in self.content.winfo_children():
            child.destroy()
        now = time.time()
        self.render_recommendation_banner(now)
        self.render_build_section(now)
        self.render_bot_section(now)
        self.render_codex_section(now)
        self.render_elevenlabs_section(now)

    def render_recommendation_banner(self, now):
        rec = self.meter.current_recommendation(now)
        if rec is None:
            return
        accent = {"Codex": TEAL, "Grok Bot": PURPLE, "Grok Build": BLUE}.get(rec.provider, AMBER)
        banner = tk.Frame(self.content, bg=SUBSURFACE, padx=12, pady=7)
        banner.pack(fill="x", pady=(0, 8))
        top = tk.Frame(banner, bg=SUBSURFACE)
        top.pack(fill="x")
        styled_label(top, "USE NEXT", size=8, color=MUTED, bold=True, bg=SUBSURFACE).pack(side="left")
        styled_label(top, rec.name, size=9, color=accent, bold=True, bg=SUBSURFACE).pack(side="left", padx=(8, 0))
        styled_label(banner, rec.reason, size=8, color=TEXT, bg=SUBSURFACE).pack(anchor="w", pady=(2, 0))

    def add_burn_row(self, parent, bucket_key, used_percent, resets_at, now, *, accent=TEAL, lookback_hours=72):
        samples = read_cycle_samples(bucket_key, resets_at)
        if len(samples) < 2:
            return
        burn = calculate_burn_rate(samples, used_percent, resets_at, now, lookback_hours=lookback_hours)
        text = format_burn_estimate(burn) or f"{len(samples)} snapshots this cycle"
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", pady=(0, 3))
        styled_label(row, text, size=8, color=MUTED).pack(side="left")
        draw_sparkline(row, samples, color=accent).pack(side="right", padx=(10, 0))

    def make_section(self, title, accent, right_text=""):
        card = tk.Frame(self.content, bg=SURFACE, padx=12, pady=9)
        card.pack(fill="x", pady=(0, 8))
        heading = tk.Frame(card, bg=SURFACE)
        heading.pack(fill="x", pady=(0, 4))
        styled_label(heading, title, size=11, color=accent, bold=True).pack(side="left")
        if right_text:
            styled_label(heading, right_text, size=9, color=MUTED).pack(side="right")
        return card

    def add_metric_row(self, parent, label_text, value_text, *, value_color=TEXT):
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", pady=1)
        styled_label(row, label_text, size=9, color=MUTED).pack(side="left")
        styled_label(row, value_text, size=9, color=value_color).pack(side="right", padx=(14, 0))

    def render_build_section(self, now):
        cursor = self.meter.cursor_quotas if self.meter.use_cursor_login else None
        (_, _), (build, _), build_other = self.meter.grok_readings()
        details = cursor.build_details if cursor else None
        bot_details = cursor.bot_details if cursor else None
        plan = format_plan_name(bot_details.plan_name) if bot_details else None
        card = self.make_section("Grok Build", BLUE, plan or "")

        if build is None and details is None:
            styled_label(card, "Connect your Grok Build sign-in to inspect spend, buckets, and models.",
                         size=9, color=MUTED, wrap=390).pack(anchor="w")
            return

        if details:
            self.render_spend_grid(card, details)
        self.render_build_buckets(card, build, build_other, details, now)
        if details and details.auto_bucket_models:
            self.render_model_toggle(card, details.auto_bucket_models)
        if bot_details and bot_details.dashboard_url:
            self.render_dashboard_link(card, bot_details.dashboard_url)

    def render_spend_grid(self, card, details):
        total = format_cents(details.total_spend_cents)
        included = format_cents(details.included_spend_cents)
        limit = format_cents(details.limit_cents)
        bonus = format_cents(details.bonus_spend_cents)
        if not any((total, included, bonus)):
            return

        grid = tk.Frame(card, bg=SUBSURFACE, padx=8, pady=6)
        grid.pack(fill="x", pady=(2, 6))
        stats = []
        if total:
            stats.append(("Total value", total, TEXT))
        if included:
            inc_val = f"{included} / {limit}" if limit else included
            stats.append(("Included", inc_val, TEXT))
        if bonus:
            stats.append(("Free bonus", bonus, TEAL))
        for col, (caption, value, color) in enumerate(stats):
            grid.columnconfigure(col, weight=1)
            cell = tk.Frame(grid, bg=SUBSURFACE)
            cell.grid(row=0, column=col, sticky="w", padx=(0 if col == 0 else 10, 0))
            styled_label(cell, caption, size=8, color=MUTED, bg=SUBSURFACE).pack(anchor="w")
            styled_label(cell, value, size=10, color=color, bold=True, bg=SUBSURFACE).pack(anchor="w")

        notes = []
        if details.remaining_bonus is True:
            notes.append("Free bonus active")
        elif details.remaining_bonus is False and bonus:
            notes.append("Free bonus used up")
        if details.spend_limit_used_cents is not None or details.spend_limit_cap_cents is not None:
            used = format_cents(details.spend_limit_used_cents) or "$0"
            cap = format_cents(details.spend_limit_cap_cents)
            notes.append(f"On-demand: {used} / {cap}" if cap else f"On-demand: {used}")
        elif details.spend_limit_type:
            notes.append(f"Spend limit scope: {details.spend_limit_type}")
        if notes:
            styled_label(card, " · ".join(notes), size=8, color=MUTED).pack(anchor="w", pady=(0, 4))

    def render_build_buckets(self, card, build, build_other, details, now):
        starts_at = build.starts_at if build else None
        resets_at = build.resets_at if build else None
        buckets = []
        if build and build.used_percent is not None:
            buckets.append(("Monthly total", "grok_build", build.used_percent))
        if details and details.auto_percent is not None:
            buckets.append(("Auto & Grok", "grok_build_auto", details.auto_percent))
        if build_other and build_other.used_percent is not None:
            buckets.append(("Other AI models", "grok_build_other", build_other.used_percent))

        for name, key, percent in buckets:
            pace = calculate_pace(percent, starts_at, resets_at, now)
            summary = format_pace_summary(percent, pace) if pace else f"{format_percent_compact(percent)} used"
            color = AMBER if percent >= 80 else TEXT
            self.add_metric_row(card, name, summary, value_color=color)
            self.add_burn_row(card, key, percent, resets_at, now, accent=BLUE)

        if starts_at and resets_at:
            self.add_metric_row(card, "Billing cycle",
                                f"{format_cycle_date(starts_at)} → {format_cycle_date(resets_at)}",
                                value_color=MUTED)

    def render_model_toggle(self, card, models):
        arrow = "▾" if self.models_expanded else "▸"
        toggle = styled_label(
            card, f"{arrow} Auto & Grok bucket models ({len(models)})",
            size=9, color=BLUE, bg=SURFACE,
        )
        toggle.configure(cursor="hand2")
        toggle.pack(anchor="w", pady=(6, 0))
        toggle.bind("<Button-1>", self.toggle_models)

        if not self.models_expanded:
            return
        box_frame = tk.Frame(card, bg=SUBSURFACE, padx=6, pady=5)
        box_frame.pack(fill="x", pady=(4, 0))
        box = tk.Text(
            box_frame, height=5, width=50, wrap="word",
            bg=SUBSURFACE, fg=TEXT, relief="flat", highlightthickness=0,
            font=("Segoe UI", 8),
        )
        box.insert("1.0", ", ".join(models))
        box.configure(state="disabled")
        box.pack(fill="x")
        styled_label(
            box_frame, "Models outside this list draw from Other AI models.",
            size=8, color=MUTED, bg=SUBSURFACE,
        ).pack(anchor="w", pady=(3, 0))

    def toggle_models(self, _event=None):
        self.models_expanded = not self.models_expanded
        self.refresh_content()
        self.keep_on_screen()

    def keep_on_screen(self):
        self.update_idletasks()
        max_y = max(16, self.winfo_screenheight() - self.winfo_reqheight() - 48)
        if self.winfo_y() > max_y:
            self.geometry(f"+{max(16, self.winfo_x())}+{max_y}")

    def render_dashboard_link(self, card, url):
        link = styled_label(card, "Open spending dashboard ↗", size=9, color=TEAL, bg=SURFACE)
        link.configure(cursor="hand2")
        link.pack(anchor="w", pady=(6, 0))
        link.bind("<Button-1>", lambda _event: webbrowser.open(url))

    def render_bot_section(self, now):
        cursor = self.meter.cursor_quotas if self.meter.use_cursor_login else None
        (bot, _), (_, _), _ = self.meter.grok_readings()
        details = cursor.bot_details if cursor else None
        plan_label = details.bot_plan_label if details and details.bot_plan_label else ""
        card = self.make_section("Grok Bot", PURPLE, plan_label)

        if bot is None:
            styled_label(card, "No live Grok Bot reading available.", size=9, color=MUTED).pack(anchor="w")
            return
        starts_at = bot.starts_at
        if starts_at is None and bot.resets_at and bot.period == "Weekly":
            starts_at = bot.resets_at - 7 * 86400
        pace = calculate_pace(bot.used_percent, starts_at, bot.resets_at, now)
        if bot.used_percent is not None:
            summary = format_pace_summary(bot.used_percent, pace) if pace else f"{format_percent_compact(bot.used_percent)} used"
            self.add_metric_row(card, bot.period, summary, value_color=AMBER if bot.used_percent >= 80 else TEXT)
            self.add_burn_row(card, "grok_bot", bot.used_percent, bot.resets_at, now, accent=PURPLE)
        if details and details.has_available_usage is not None:
            state = "Usage available" if details.has_available_usage else "Allowance exhausted"
            self.add_metric_row(card, "Status", state, value_color=TEAL if details.has_available_usage else AMBER)
        if starts_at and bot.resets_at:
            self.add_metric_row(card, "Cycle",
                                f"{format_cycle_date(starts_at)} → {format_cycle_date(bot.resets_at)}",
                                value_color=MUTED)

    def render_codex_section(self, now):
        snapshot = self.meter.snapshot
        extras = snapshot.extras if snapshot else None
        plan = format_plan_name(extras.plan_type) if extras else None
        card = self.make_section("Codex", TEAL, plan or "")

        if snapshot is None:
            styled_label(card, "No Codex reading available yet.", size=9, color=MUTED).pack(anchor="w")
            return

        for duration, title, key, lookback in (
            (WINDOWS[0], "5-hour", "codex_5h", 2),
            (WINDOWS[1], "Weekly", "codex_weekly", 72),
        ):
            limit = snapshot.limits.get(duration)
            if not limit or limit.used_percent is None:
                continue
            starts_at = limit.resets_at - duration * 60 if limit.resets_at else None
            pace = calculate_pace(limit.used_percent, starts_at, limit.resets_at, now)
            summary = format_pace_summary(limit.used_percent, pace) if pace else f"{format_percent_compact(limit.used_percent)} used"
            self.add_metric_row(card, title, summary, value_color=AMBER if limit.used_percent >= 80 else TEXT)
            self.add_burn_row(card, key, limit.used_percent, limit.resets_at, now,
                              accent=TEAL, lookback_hours=lookback)

        if extras is None:
            return
        if extras.unlimited_credits:
            credit_text = "Unlimited"
        elif extras.has_credits and extras.credit_balance:
            credit_text = extras.credit_balance
        else:
            credit_text = "None"
        self.add_metric_row(card, "Extra credits", credit_text, value_color=MUTED)
        self.render_codex_reset_credits(card, extras.reset_credits, now)

    def render_codex_reset_credits(self, card, credits, now):
        active = [c for c in credits if c.expires_at is None or c.expires_at > now]
        if not active:
            self.add_metric_row(card, "Free reset credits", "None available", value_color=MUTED)
            return
        box = tk.Frame(card, bg=SUBSURFACE, padx=8, pady=6)
        box.pack(fill="x", pady=(5, 0))
        header = f"{len(active)} free reset credit" + ("s" if len(active) != 1 else "") + " available"
        styled_label(box, header, size=9, color=TEAL, bold=True, bg=SUBSURFACE).pack(anchor="w")
        for credit in active:
            expiry = f" · Expires {format_cycle_date(credit.expires_at)}" if credit.expires_at else ""
            styled_label(box, f"{credit.title}{expiry}", size=8, color=TEXT, bg=SUBSURFACE, wrap=370).pack(anchor="w")
            if credit.description:
                styled_label(box, credit.description, size=8, color=MUTED, bg=SUBSURFACE, wrap=370).pack(anchor="w")

    def render_elevenlabs_section(self, now):
        reading = getattr(self.meter, "elevenlabs_reading", None)
        configured = getattr(self.meter, "elevenlabs_configured", False)
        quota = reading.quota if reading else None
        if not configured and quota is None:
            return
        tier = format_plan_name(quota.tier) if quota else None
        card = self.make_section("ElevenLabs", ELEVENLABS_ACCENT, tier or "")
        if quota is None:
            status = getattr(self.meter, "elevenlabs_status", "") or "No ElevenLabs reading available yet."
            styled_label(card, status, size=9, color=MUTED, wrap=390).pack(anchor="w")
            return
        self.render_elevenlabs_credit_grid(card, quota)
        self.render_elevenlabs_rollover_status(card, quota)
        self.render_elevenlabs_metrics(card, quota, now)
        link = styled_label(card, "Open ElevenLabs subscription ↗", size=9, color=ELEVENLABS_ACCENT, bg=SURFACE)
        link.configure(cursor="hand2")
        link.pack(anchor="w", pady=(6, 0))
        link.bind("<Button-1>", lambda _event: webbrowser.open(ELEVENLABS_DASHBOARD_URL))

    def render_elevenlabs_rollover_status(self, card, quota):
        forecast = forecast_rollover(quota)
        if forecast is None:
            return
        if forecast.credits_at_risk > 0:
            box = tk.Frame(card, bg="#382d23", padx=8, pady=6)
            box.pack(fill="x", pady=(0, 6))
            headline = f"{forecast.credits_at_risk:,} credits will expire at reset"
            styled_label(box, headline, size=9, color=AMBER, bold=True, bg="#382d23").pack(anchor="w")
            if forecast.credits_rolling_over > 0:
                note = f"{forecast.reason} · {forecast.credits_rolling_over:,} will roll over"
            else:
                note = f"{forecast.reason} · No credits will roll over"
            styled_label(box, note, size=8, color=TEXT, bg="#382d23", wrap=370).pack(anchor="w", pady=(1, 0))
        elif forecast.max_rollover is not None and forecast.remaining > 0:
            self.add_metric_row(
                card,
                "At reset",
                f"All {forecast.remaining:,} roll over (cap {forecast.max_rollover:,})",
                value_color=ELEVENLABS_ACCENT,
            )

    def render_elevenlabs_credit_grid(self, card, quota):
        left = remaining_credits(quota)
        stats = []
        if left is not None:
            stats.append(("Remaining", f"{left:,}", ELEVENLABS_ACCENT if left > 0 else AMBER))
        if quota.character_count is not None:
            stats.append(("Used", f"{quota.character_count:,}", TEXT))
        if quota.character_limit is not None:
            stats.append((f"{quota.period} limit", f"{quota.character_limit:,}", TEXT))
        if not stats:
            return
        grid = tk.Frame(card, bg=SUBSURFACE, padx=8, pady=6)
        grid.pack(fill="x", pady=(2, 6))
        for col, (caption, value, color) in enumerate(stats):
            grid.columnconfigure(col, weight=1)
            cell = tk.Frame(grid, bg=SUBSURFACE)
            cell.grid(row=0, column=col, sticky="w", padx=(0 if col == 0 else 10, 0))
            styled_label(cell, caption, size=8, color=MUTED, bg=SUBSURFACE).pack(anchor="w")
            styled_label(cell, value, size=10, color=color, bold=True, bg=SUBSURFACE).pack(anchor="w")

    def render_elevenlabs_metrics(self, card, quota, now):
        if quota.used_percent is not None:
            pace = calculate_pace(quota.used_percent, quota.starts_at, quota.resets_at, now)
            summary = format_pace_summary(quota.used_percent, pace) if pace else f"{format_percent_compact(quota.used_percent)} used"
            color = AMBER if quota.used_percent >= 80 else TEXT
            self.add_metric_row(card, quota.period, summary, value_color=color)
            self.add_burn_row(card, "elevenlabs_monthly", quota.used_percent, quota.resets_at, now, accent=ELEVENLABS_ACCENT)
        if quota.starts_at and quota.resets_at:
            self.add_metric_row(card, "Billing cycle",
                                f"{format_cycle_date(quota.starts_at)} → {format_cycle_date(quota.resets_at)}",
                                value_color=MUTED)
        if quota.voice_slots_used is not None and quota.voice_limit is not None:
            self.add_metric_row(card, "Voice slots", f"{quota.voice_slots_used} / {quota.voice_limit}", value_color=MUTED)
        if quota.overage_amount and quota.overage_amount not in ("0", "0.0", "0.00"):
            currency = (quota.overage_currency or "").upper()
            overage = f"{quota.overage_amount} {currency}".strip()
            self.add_metric_row(card, "Current overage", overage, value_color=AMBER)
        if quota.subscription_status and quota.subscription_status.casefold() != "active":
            self.add_metric_row(card, "Status", format_plan_name(quota.subscription_status) or quota.subscription_status,
                                value_color=AMBER)

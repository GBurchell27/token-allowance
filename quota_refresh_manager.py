import queue
import threading
import time

from claude_limits import ClaudeReading, fetch_claude_reading
from codex_limits import fetch_snapshot
from elevenlabs_limits import (
    ElevenLabsReading,
    fetch_elevenlabs_reading,
    read_elevenlabs_api_key,
)
from grok_limits import fetch_grok_quota
from quota_pacing import codex_source_label
from widget_state import record_widget_history


def fetch_grok_bundle(use_cursor, shared_plan):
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
    return use_cursor, shared_plan, cursor, quota


class QuotaRefreshManager:
    def __init__(self, widget, *, refresh_ms, retry_ms):
        self.widget = widget
        self.refresh_ms = refresh_ms
        self.retry_ms = retry_ms
        self.codex_results = queue.Queue()
        self.grok_results = queue.Queue()
        self.claude_results = queue.Queue()
        self.elevenlabs_results = queue.Queue()
        self.checking_codex = False
        self.checking_grok = False
        self.checking_claude = False
        self.checking_elevenlabs = False
        self.next_codex = None
        self.next_grok = None
        self.next_claude = None
        self.next_elevenlabs = None

    @property
    def is_busy(self):
        return (
            self.checking_codex
            or self.checking_grok
            or self.checking_claude
            or self.checking_elevenlabs
        )

    def refresh_all(self):
        self.refresh_codex()
        self.refresh_grok()
        self.refresh_claude()
        self.refresh_elevenlabs()
        self.widget.next_claude_read = 0

    def cancel_timer(self, attr_name):
        timer_id = getattr(self, attr_name)
        if timer_id is not None:
            self.widget.root.after_cancel(timer_id)
            setattr(self, attr_name, None)

    def refresh_codex(self):
        if self.checking_codex:
            return
        self.cancel_timer("next_codex")
        self.checking_codex = True
        threading.Thread(target=self.run_codex_fetch, daemon=True).start()

    def run_codex_fetch(self):
        try:
            snapshot = fetch_snapshot()
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            snapshot = None
        self.codex_results.put(snapshot)

    def refresh_grok(self):
        if self.checking_grok:
            return
        self.cancel_timer("next_grok")
        self.checking_grok = True
        args = (self.widget.use_cursor_login, self.widget.shared_grok_plan)
        threading.Thread(target=self.run_grok_fetch, args=args, daemon=True).start()

    def run_grok_fetch(self, use_cursor, shared_plan):
        self.grok_results.put(fetch_grok_bundle(use_cursor, shared_plan))

    def refresh_claude(self):
        if self.checking_claude or not self.widget.claude_installed:
            return
        self.cancel_timer("next_claude")
        self.checking_claude = True
        threading.Thread(target=self.run_claude_fetch, daemon=True).start()

    def run_claude_fetch(self):
        try:
            reading = fetch_claude_reading()
        except (OSError, ValueError):
            reading = ClaudeReading((), None, "Usage unavailable")
        self.claude_results.put(reading)

    def refresh_elevenlabs(self):
        configured = read_elevenlabs_api_key() is not None
        self.widget.elevenlabs_configured = configured
        if self.checking_elevenlabs or not configured:
            if not configured:
                self.widget.elevenlabs_reading = None
                self.widget.elevenlabs_status = ""
            return
        self.cancel_timer("next_elevenlabs")
        self.checking_elevenlabs = True
        threading.Thread(target=self.run_elevenlabs_fetch, daemon=True).start()

    def run_elevenlabs_fetch(self):
        try:
            reading = fetch_elevenlabs_reading()
        except (OSError, ValueError, TypeError, OverflowError):
            reading = ElevenLabsReading(None, None, "Usage unavailable")
        self.elevenlabs_results.put(reading)

    def poll_results(self):
        self.take_codex_result()
        self.take_grok_result()
        self.take_claude_result()
        self.take_elevenlabs_result()

    def take_codex_result(self):
        try:
            snapshot = self.codex_results.get_nowait()
        except queue.Empty:
            return
        widget = self.widget
        if snapshot and (
            widget.snapshot is None
            or snapshot.source == "Live"
            or snapshot.timestamp >= widget.snapshot.timestamp
        ):
            widget.snapshot = snapshot
        else:
            snapshot = None
        self.checking_codex = False
        widget.last_checked_at = time.time()
        delay = self.refresh_ms if snapshot and snapshot.source == "Live" else 30_000
        self.next_codex = widget.root.after(delay, self.refresh_codex)
        widget.codex_source.configure(text=codex_source_label(snapshot))
        record_widget_history(widget, widget.last_checked_at)
        widget.refresh_details_dialog()

    def take_grok_result(self):
        try:
            use_cursor, shared_plan, cursor, quota = self.grok_results.get_nowait()
        except queue.Empty:
            return
        self.checking_grok = False
        widget = self.widget
        if (use_cursor, shared_plan) == (widget.use_cursor_login, widget.shared_grok_plan):
            widget.cursor_quotas, widget.grok_quota = cursor, quota
            widget.grok_checked_at = time.time()
            widget.last_checked_at = widget.grok_checked_at
            self.next_grok = widget.root.after(self.refresh_ms, self.refresh_grok)
            record_widget_history(widget, widget.grok_checked_at)
            widget.refresh_details_dialog()
        else:
            self.refresh_grok()

    def take_claude_result(self):
        try:
            reading = self.claude_results.get_nowait()
        except queue.Empty:
            return
        self.checking_claude = False
        widget = self.widget
        if reading.windows or not (widget.claude_reading and widget.claude_reading.windows):
            widget.claude_reading = reading
        widget.claude_status = reading.status
        widget.last_checked_at = time.time()
        record_widget_history(widget, widget.last_checked_at)
        widget.refresh_details_dialog()
        delay = self.refresh_ms if reading.windows else self.retry_ms
        self.next_claude = widget.root.after(delay, self.refresh_claude)

    def take_elevenlabs_result(self):
        try:
            reading = self.elevenlabs_results.get_nowait()
        except queue.Empty:
            return
        self.checking_elevenlabs = False
        widget = self.widget
        if reading.quota is not None or not (widget.elevenlabs_reading and widget.elevenlabs_reading.quota):
            widget.elevenlabs_reading = reading
        widget.elevenlabs_status = reading.status
        widget.last_checked_at = time.time()
        record_widget_history(widget, widget.last_checked_at)
        widget.refresh_details_dialog()
        delay = self.refresh_ms if reading.quota is not None else self.retry_ms
        self.next_elevenlabs = widget.root.after(delay, self.refresh_elevenlabs)

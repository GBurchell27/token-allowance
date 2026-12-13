import tempfile
import unittest
from datetime import datetime, time as clock_time
from pathlib import Path
from types import SimpleNamespace

import pacing_notice
import quota_alerts
import quota_format
from claude_limits import ClaudeReading, NamedLimit
from grok_limits import GrokQuota
from quota_data import CodexExtras, Limit, ResetCredit, Snapshot


class TestQuotaAlerts(unittest.TestCase):
    def test_reset_due_and_halfway_due(self):
        now = 1_700_000_000
        quota = GrokQuota(40.0, now + 3600, "Weekly", False, now - 6 * 86400)
        self.assertTrue(quota_alerts.reset_due(quota, now, quota_alerts.DAY))
        self.assertFalse(quota_alerts.reset_due(GrokQuota(100.0, now + 3600, "Weekly", False), now, quota_alerts.DAY))

        mid_quota = GrokQuota(30.0, now + 3 * 86400, "Weekly", False, now - 4 * 86400)
        self.assertTrue(quota_alerts.halfway_due(mid_quota, now))
        monthly = GrokQuota(30.0, now + 3 * 86400, "Monthly", False, now - 27 * 86400)
        self.assertFalse(quota_alerts.halfway_due(monthly, now))

    def test_record_notice_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "alerts.sqlite3"
            now = 1_700_000_000
            self.assertTrue(quota_alerts.record_notice("Grok Build", now + 3600, "final two days", now, db))
            self.assertFalse(quota_alerts.record_notice("Grok Build", now + 3600, "final two days", now, db))
            self.assertTrue(quota_alerts.record_notice("Grok Build · Other AI models", now + 3600, "final two days", now, db))


class TestExpiringCreditsAndClaudeChecks(unittest.TestCase):
    def test_expiring_reset_credit_notice(self):
        now = 1_700_000_000
        snap = Snapshot(
            limits={},
            timestamp=now,
            source="Live",
            extras=CodexExtras(
                reset_credits=(
                    ResetCredit("Full reset", now + 10 * 3600),
                    ResetCredit("Far reset", now + 10 * quota_alerts.DAY),
                )
            ),
        )
        widget = SimpleNamespace(shown_notices=set())
        orig_record = pacing_notice.record_notice
        pacing_notice.record_notice = lambda *args, **kwargs: True
        try:
            items = pacing_notice.collect_expiring_credit_notices(widget, snap, now)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].name, "Codex free reset credit")
            self.assertIn("Full reset", items[0].detail)
            # Second call is deduplicated by widget.shown_notices
            self.assertEqual(pacing_notice.collect_expiring_credit_notices(widget, snap, now), [])
        finally:
            pacing_notice.record_notice = orig_record

    def test_claude_alert_checks_lead_times(self):
        widget = SimpleNamespace(
            claude_reading=ClaudeReading(
                windows=(
                    NamedLimit("5-hour", Limit(20.0, 1000)),
                    NamedLimit("Weekly", Limit(40.0, 2000)),
                ),
                captured_at=500,
                status="Live",
            ),
            claude_rows=["row0", "row1"],
        )
        checks = pacing_notice.claude_alert_checks(widget)
        self.assertEqual(len(checks), 2)
        self.assertEqual(checks[0][2], "Claude 5-hour")
        self.assertEqual(checks[0][4], 2 * 60 * 60)
        self.assertEqual(checks[1][2], "Claude Weekly")
        self.assertEqual(checks[1][4], quota_alerts.DAY)


class TestQuotaFormat(unittest.TestCase):
    def test_countdown_and_percent(self):
        self.assertEqual(quota_format.countdown(30), "<1m")
        self.assertEqual(quota_format.countdown(90 * 60), "1h 30m")
        self.assertEqual(quota_format.countdown(26 * 3600), "1d 2h")
        self.assertEqual(quota_format.format_percent(71.20), "71.2%")
        self.assertEqual(quota_format.format_percent(40.0), "40%")

    def test_scheduled_reset_rolls_to_next_month(self):
        now = datetime(2026, 12, 22, 14, 0)
        nxt = quota_format.scheduled_reset(now, clock_time(12, 0), monthday=22)
        self.assertEqual((nxt.year, nxt.month, nxt.day), (2027, 1, 22))


if __name__ == "__main__":
    unittest.main()

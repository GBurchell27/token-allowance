import tempfile
import unittest
from pathlib import Path

import quota_history
import quota_pacing
from quota_data import CodexExtras, ResetCredit, Snapshot
from quota_recommendations import QuotaCandidate, recommend_use_next
from widget_state import initial_window_position


class TestQuotaPacing(unittest.TestCase):
    def test_calculate_pace_states(self):
        on_pace = quota_pacing.calculate_pace(71.2, 1000, 2000, 1692)
        self.assertEqual(on_pace.status, "On pace")
        self.assertAlmostEqual(on_pace.elapsed_percent, 69.2, places=1)
        self.assertAlmostEqual(on_pace.projected_percent, 102.9, places=0)

        self.assertEqual(quota_pacing.calculate_pace(85.0, 1000, 2000, 1500).status, "Ahead of pace")
        self.assertEqual(quota_pacing.calculate_pace(20.0, 1000, 2000, 1500).status, "Under pace")
        self.assertEqual(quota_pacing.calculate_pace(100.0, 1000, 2000, 1500).status, "Limit reached")
        self.assertIsNone(quota_pacing.calculate_pace(10.0, 1000, 2000, 1020).projected_percent)
        self.assertIsNone(quota_pacing.calculate_pace(50.0, 2000, 1000, 1500))

    def test_formatting_and_url_validation(self):
        self.assertEqual(quota_pacing.format_cents(40000), "$400")
        self.assertEqual(quota_pacing.format_cents(249050), "$2,490.50")
        self.assertIsNone(quota_pacing.format_cents("400"))
        self.assertEqual(quota_pacing.format_plan_name("plus"), "Plus")
        self.assertEqual(quota_pacing.format_plan_name("Ultra"), "Ultra")
        self.assertIsNotNone(quota_pacing.safe_dashboard_url("https://cursor.com/dashboard/spending"))
        self.assertIsNotNone(quota_pacing.safe_dashboard_url("https://grok.com/dashboard"))
        self.assertIsNone(quota_pacing.safe_dashboard_url("http://cursor.com/dashboard"))
        self.assertIsNone(quota_pacing.safe_dashboard_url("https://evil.example/cursor.com"))

    def test_active_reset_credits_and_codex_source(self):
        snap = Snapshot(
            limits={},
            timestamp=1000,
            source="Live",
            extras=CodexExtras(
                plan_type="plus",
                reset_credits=(
                    ResetCredit("Expired", 900),
                    ResetCredit("Active", 2000),
                ),
            ),
        )
        active = quota_pacing.active_reset_credits(snap, 1000)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].title, "Active")
        self.assertEqual(quota_pacing.codex_source_label(snap), "Plus · Live")


class TestQuotaHistory(unittest.TestCase):
    def test_record_deduplicate_and_burn_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "history.sqlite3"
            reset = 10_000_000
            self.assertTrue(quota_history.record_sample("grok_build", reset, 20.0, 9_000_000, db))
            # Duplicate within 5 minutes and < 0.2% change is skipped
            self.assertFalse(quota_history.record_sample("grok_build", reset, 20.1, 9_000_120, db))
            # Significant jump or later timestamp is recorded
            self.assertTrue(quota_history.record_sample("grok_build", reset, 30.0, 9_086_400, db))
            samples = quota_history.read_cycle_samples("grok_build", reset, db)
            self.assertEqual(len(samples), 2)

            estimate = quota_history.calculate_burn_rate(samples, 30.0, reset, 9_086_400)
            self.assertIsNotNone(estimate)
            self.assertAlmostEqual(estimate.percent_per_day, 10.0, places=1)
            self.assertIn("10.0%/day", quota_history.format_burn_estimate(estimate))


class TestRecommendationsAndPosition(unittest.TestCase):
    def test_recommend_use_next_prefers_urgent_spare_quota(self):
        now = 1_700_000_000
        candidates = [
            QuotaCandidate("Grok Build Monthly", 90.0, now - 20 * 86400, now + 10 * 86400, "Grok Build"),
            QuotaCandidate("Grok Bot", 30.0, now - 5 * 86400, now + 2 * 86400, "Grok Bot"),
            QuotaCandidate("Exhausted", 99.0, now - 3600, now + 3600, "Codex"),
        ]
        rec = recommend_use_next(candidates, now)
        self.assertIsNotNone(rec)
        self.assertEqual(rec.name, "Grok Bot")
        self.assertIn("under pace", rec.reason)

    def test_initial_window_position_default(self):
        x, y = initial_window_position({}, 360, 400, 1920, 1080)
        self.assertEqual((x, y), (1920 - 360 - 34, 54))


if __name__ == "__main__":
    unittest.main()

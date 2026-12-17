import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import elevenlabs_limits
import pacing_notice
import quota_alerts
import widget_rendering
import widget_state


SAMPLE_SUBSCRIPTION = {
    "tier": "creator",
    "character_count": 13276,
    "character_limit": 128353,
    "can_extend_character_limit": False,
    "next_character_count_reset_unix": 1797868390,
    "voice_slots_used": 1,
    "voice_limit": 30,
    "status": "active",
    "billing_period": "monthly_period",
    "character_refresh_period": "monthly_period",
    "current_overage": {"amount": "0", "currency": "usd"},
}


class TestElevenLabsEnvReader(unittest.TestCase):
    def test_reads_key_from_dotenv_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "# Comment\nexport ELEVENLABS_API_KEY=\"sk_test_12345\"\n",
                encoding="utf-8-sig",
            )
            self.assertEqual(elevenlabs_limits.read_elevenlabs_api_key(env_file), "sk_test_12345")

    def test_reads_unquoted_key_with_inline_comment(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("ELEVENLABS_API_KEY=sk_abc99 # my key\n", encoding="utf-8")
            self.assertEqual(elevenlabs_limits.read_elevenlabs_api_key(env_file), "sk_abc99")

    def test_falls_back_to_environment_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_env = Path(tmp) / ".env"
            with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "sk_from_env"}, clear=False):
                self.assertEqual(elevenlabs_limits.read_elevenlabs_api_key(missing_env), "sk_from_env")

    def test_rejects_empty_or_whitespace_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("ELEVENLABS_API_KEY=bad key with spaces\n", encoding="utf-8")
            with patch.dict(os.environ, {"ELEVENLABS_API_KEY": ""}, clear=False):
                self.assertIsNone(elevenlabs_limits.read_elevenlabs_api_key(env_file))


class TestElevenLabsParser(unittest.TestCase):
    def test_parse_creator_subscription(self):
        quota = elevenlabs_limits.parse_subscription(SAMPLE_SUBSCRIPTION)
        self.assertIsNotNone(quota)
        self.assertEqual(quota.tier, "creator")
        self.assertEqual(quota.period, "Monthly")
        self.assertEqual(quota.character_count, 13276)
        self.assertEqual(quota.character_limit, 128353)
        self.assertAlmostEqual(quota.used_percent, 100.0 * 13276 / 128353, places=4)
        self.assertEqual(quota.resets_at, 1797868390)
        self.assertIsNotNone(quota.starts_at)
        self.assertLess(quota.starts_at, quota.resets_at)
        self.assertEqual(quota.voice_slots_used, 1)
        self.assertEqual(quota.voice_limit, 30)
        self.assertEqual(elevenlabs_limits.remaining_credits(quota), 115077)

    def test_parse_clamps_overage_percent_and_remaining(self):
        payload = {
            **SAMPLE_SUBSCRIPTION,
            "character_count": 150000,
            "character_limit": 100000,
            "current_overage": {"amount": "4.50", "currency": "usd"},
        }
        quota = elevenlabs_limits.parse_subscription(payload)
        self.assertEqual(quota.used_percent, 100.0)
        self.assertEqual(elevenlabs_limits.remaining_credits(quota), 0)
        self.assertEqual(quota.overage_amount, "4.50")
        self.assertEqual(quota.overage_currency, "usd")

    def test_parse_handles_zero_limit_and_missing_reset(self):
        quota = elevenlabs_limits.parse_subscription({
            "character_count": 0,
            "character_limit": 0,
            "next_character_count_reset_unix": None,
        })
        self.assertIsNotNone(quota)
        self.assertIsNone(quota.used_percent)
        self.assertIsNone(quota.resets_at)
        self.assertIsNone(quota.starts_at)

    def test_subtract_calendar_months_clamps_month_end(self):
        march_31 = int(datetime(2026, 3, 31, 12, 0, tzinfo=timezone.utc).timestamp())
        feb_28 = int(datetime(2026, 2, 28, 12, 0, tzinfo=timezone.utc).timestamp())
        self.assertEqual(elevenlabs_limits.subtract_calendar_months(march_31, 1), feb_28)


class TestElevenLabsFormattingAndIntegration(unittest.TestCase):
    def test_compact_credit_formatting_and_labels(self):
        self.assertEqual(elevenlabs_limits.format_credit_compact(850), "850")
        self.assertEqual(elevenlabs_limits.format_credit_compact(100000), "100k")
        self.assertEqual(elevenlabs_limits.format_credit_compact(128353), "128.4k")
        self.assertEqual(elevenlabs_limits.format_credit_compact(1250000), "1.25M")

        quota = elevenlabs_limits.parse_subscription(SAMPLE_SUBSCRIPTION)
        reading = elevenlabs_limits.ElevenLabsReading(quota, 1797000000, "Live")
        self.assertEqual(widget_rendering.elevenlabs_source_text("Live", reading, False), "Creator · Live")
        self.assertEqual(widget_rendering.elevenlabs_caption_text(quota), "Monthly · 128.4k")
        self.assertEqual(widget_rendering.elevenlabs_usage_text(quota, quota.used_percent), "10.3% · 115.1k left")
        self.assertEqual(
            widget_rendering.elevenlabs_tooltip_prefix(quota),
            "13,276 / 128,353 credits (115,077 left) · All roll over (cap 242,000)",
        )

    def test_rollover_forecast_cases(self):
        # Active Creator well under 2x rollover cap -> 0 at risk
        safe_quota = elevenlabs_limits.parse_subscription(SAMPLE_SUBSCRIPTION)
        safe = elevenlabs_limits.forecast_rollover(safe_quota)
        self.assertEqual(safe.max_rollover, 242_000)
        self.assertEqual(safe.credits_at_risk, 0)
        self.assertEqual(safe.credits_rolling_over, 115_077)

        # Active Creator over 2x rollover cap -> excess at risk
        overflow_quota = elevenlabs_limits.parse_subscription({
            **SAMPLE_SUBSCRIPTION,
            "character_count": 40_000,
            "character_limit": 340_000,
        })
        overflow = elevenlabs_limits.forecast_rollover(overflow_quota)
        self.assertEqual(overflow.credits_at_risk, 58_000)
        self.assertEqual(overflow.credits_rolling_over, 242_000)
        self.assertIn("58,000 will expire at reset", widget_rendering.elevenlabs_tooltip_prefix(overflow_quota))

        # Legacy 100k Creator override -> 200k rollover cap
        legacy_overflow = elevenlabs_limits.forecast_rollover(overflow_quota, base_credits_override=100_000)
        self.assertEqual(legacy_overflow.max_rollover, 200_000)
        self.assertEqual(legacy_overflow.credits_at_risk, 100_000)

        # Free tier -> no rollover, all remaining at risk
        free_quota = elevenlabs_limits.parse_subscription({
            **SAMPLE_SUBSCRIPTION,
            "tier": "free",
            "character_count": 2_000,
            "character_limit": 10_000,
        })
        free_fc = elevenlabs_limits.forecast_rollover(free_quota)
        self.assertEqual(free_fc.max_rollover, 0)
        self.assertEqual(free_fc.credits_at_risk, 8_000)

        # Scheduled downgrade -> all remaining at risk
        downgrade_quota = elevenlabs_limits.parse_subscription({
            **SAMPLE_SUBSCRIPTION,
            "pending_change": {"kind": "change", "next_tier": "starter"},
        })
        self.assertEqual(elevenlabs_limits.forecast_rollover(downgrade_quota).credits_at_risk, 115_077)

        # Scheduled cancellation -> all remaining at risk
        cancel_quota = elevenlabs_limits.parse_subscription({
            **SAMPLE_SUBSCRIPTION,
            "pending_change": {"kind": "cancellation"},
        })
        self.assertEqual(elevenlabs_limits.forecast_rollover(cancel_quota).credits_at_risk, 115_077)

        # Scheduled upgrade -> credits carry over, 0 at risk
        upgrade_quota = elevenlabs_limits.parse_subscription({
            **SAMPLE_SUBSCRIPTION,
            "pending_change": {"kind": "change", "next_tier": "pro"},
        })
        self.assertEqual(elevenlabs_limits.forecast_rollover(upgrade_quota).credits_at_risk, 0)

    def test_expiry_notices_and_tray_tooltip(self):
        # Safe reading under rollover cap produces no alert and normal tray tooltip
        safe_quota = elevenlabs_limits.parse_subscription(SAMPLE_SUBSCRIPTION)
        now = 1797800000
        safe_widget = SimpleNamespace(
            snapshot=None,
            grok_readings=lambda: ((None, ""), (None, ""), None),
            elevenlabs_reading=elevenlabs_limits.ElevenLabsReading(safe_quota, now - 60, "Live"),
            elevenlabs_row=None,
            quota_alerts=True,
            shown_notices=set(),
        )
        self.assertEqual(pacing_notice.collect_elevenlabs_expiry_notices(safe_widget, now, 600), [])
        self.assertIn("11Labs 10.3%", widget_state.build_tray_tooltip(safe_widget))
        self.assertNotIn("expiring", widget_state.build_tray_tooltip(safe_widget))

        # Overflow reading produces expiry alert and expiring tray tooltip
        overflow_quota = elevenlabs_limits.parse_subscription({
            **SAMPLE_SUBSCRIPTION,
            "character_count": 40_000,
            "character_limit": 340_000,
        })
        overflow_widget = SimpleNamespace(
            snapshot=None,
            grok_readings=lambda: ((None, ""), (None, ""), None),
            elevenlabs_reading=elevenlabs_limits.ElevenLabsReading(overflow_quota, now - 60, "Live"),
            elevenlabs_row=None,
            quota_alerts=True,
            shown_notices=set(),
        )
        orig_record = pacing_notice.record_notice
        pacing_notice.record_notice = lambda *args, **kwargs: True
        try:
            items = pacing_notice.collect_elevenlabs_expiry_notices(overflow_widget, now, 600)
            self.assertEqual(len(items), 1)
            self.assertTrue(items[0].is_elevenlabs)
            self.assertIn("58,000 credits will be lost on reset", items[0].detail)
            self.assertIn("Final 48 hours", items[0].title)
            # Stale reading returns empty
            self.assertEqual(pacing_notice.collect_elevenlabs_expiry_notices(overflow_widget, now + 1000, 600), [])
        finally:
            pacing_notice.record_notice = orig_record
        self.assertIn("11Labs 11.8% (58k expiring)", widget_state.build_tray_tooltip(overflow_widget))


if __name__ == "__main__":
    unittest.main()

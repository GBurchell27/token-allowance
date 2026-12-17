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
            "13,276 / 128,353 credits (115,077 left)",
        )

    def test_alert_checks_and_tray_tooltip(self):
        quota = elevenlabs_limits.parse_subscription(SAMPLE_SUBSCRIPTION)
        now = 1797800000
        reading = elevenlabs_limits.ElevenLabsReading(quota, now - 60, "Live")
        widget = SimpleNamespace(
            snapshot=None,
            grok_readings=lambda: ((None, ""), (None, ""), None),
            elevenlabs_reading=reading,
            elevenlabs_row="el_row",
        )
        checks = pacing_notice.elevenlabs_alert_checks(widget, now, 600)
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0][2], "ElevenLabs")
        self.assertEqual(checks[0][4], 2 * quota_alerts.DAY)
        self.assertEqual(pacing_notice.elevenlabs_alert_checks(widget, now + 1000, 600), ())
        self.assertIn("11Labs 10.3%", widget_state.build_tray_tooltip(widget))


if __name__ == "__main__":
    unittest.main()

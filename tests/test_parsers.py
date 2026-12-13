import unittest
from datetime import datetime, timezone

import claude_limits
import codex_limits
import cursor_limits
import grok_limits
from quota_data import WINDOWS


SAMPLE_CURRENT_PERIOD = {
    "billingCycleStart": "1795348308000",
    "billingCycleEnd": "1797940308000",
    "planUsage": {
        "totalSpend": 249050,
        "includedSpend": 40000,
        "bonusSpend": 209050,
        "limit": 40000,
        "remainingBonus": False,
        "bonusTooltip": "Free provider bonus usage.",
        "autoPercentUsed": 80.8,
        "apiPercentUsed": 13.25,
        "totalPercentUsed": 71.15,
    },
    "spendLimitUsage": {
        "limitType": "user",
        "individualUsed": 500,
        "individualLimit": 5000,
    },
    "autoBucketModels": ["default", "composer-2", "grok-4.7"],
}

SAMPLE_SAND_USAGE = {
    "currentPeriodStart": "2026-12-08T11:51:53.223Z",
    "nextResetTimestampUtc": "2026-12-15T11:51:53.223Z",
    "usagePercent": 41.93,
    "hasAvailableUsage": True,
    "hasNonZeroIncludedLimit": True,
    "cursorPlanName": "Ultra",
    "grokPlanLabel": "Grok Bot Plan",
    "onDemandSettings": {
        "dashboardUrl": "https://cursor.com/dashboard/spending?for=user_123",
    },
}


class TestCursorParsers(unittest.TestCase):
    def test_parse_build_and_other_usage(self):
        build = cursor_limits.parse_build_usage(SAMPLE_CURRENT_PERIOD)
        other = cursor_limits.parse_build_other_usage(SAMPLE_CURRENT_PERIOD)
        self.assertIsNotNone(build)
        self.assertIsNotNone(other)
        self.assertEqual(build.period, "Monthly")
        self.assertAlmostEqual(build.used_percent, 71.15)
        self.assertEqual(other.period, "Monthly")
        self.assertAlmostEqual(other.used_percent, 13.25)
        self.assertEqual(build.resets_at, other.resets_at)

    def test_parse_build_other_missing_returns_none(self):
        data = {
            "billingCycleStart": "1795348308000",
            "billingCycleEnd": "1797940308000",
            "planUsage": {"totalPercentUsed": 50},
        }
        self.assertIsNotNone(cursor_limits.parse_build_usage(data))
        self.assertIsNone(cursor_limits.parse_build_other_usage(data))

    def test_parse_build_details(self):
        details = cursor_limits.parse_build_details(SAMPLE_CURRENT_PERIOD)
        self.assertIsNotNone(details)
        self.assertAlmostEqual(details.auto_percent, 80.8)
        self.assertEqual(details.total_spend_cents, 249050)
        self.assertEqual(details.included_spend_cents, 40000)
        self.assertEqual(details.bonus_spend_cents, 209050)
        self.assertEqual(details.limit_cents, 40000)
        self.assertFalse(details.remaining_bonus)
        self.assertEqual(details.auto_bucket_models, ("default", "composer-2", "grok-4.7"))
        self.assertEqual(details.spend_limit_used_cents, 500)
        self.assertEqual(details.spend_limit_cap_cents, 5000)

    def test_parse_bot_usage_and_details(self):
        bot = cursor_limits.parse_bot_usage(SAMPLE_SAND_USAGE)
        details = cursor_limits.parse_bot_details(SAMPLE_SAND_USAGE)
        self.assertIsNotNone(bot)
        self.assertEqual(bot.period, "Weekly")
        self.assertAlmostEqual(bot.used_percent, 41.93)
        self.assertIsNotNone(details)
        self.assertEqual(details.plan_name, "Ultra")
        self.assertEqual(details.bot_plan_label, "Grok Bot Plan")
        self.assertTrue(details.has_available_usage)
        self.assertEqual(details.dashboard_url, "https://cursor.com/dashboard/spending?for=user_123")

    def test_parse_bot_details_rejects_unsafe_url(self):
        unsafe = {**SAMPLE_SAND_USAGE, "onDemandSettings": {"dashboardUrl": "javascript:alert(1)"}}
        details = cursor_limits.parse_bot_details(unsafe)
        self.assertIsNone(details.dashboard_url)


class TestCodexParsers(unittest.TestCase):
    def test_parse_windows_and_extras(self):
        bucket = {
            "primary": {"windowDurationMins": WINDOWS[0], "usedPercent": 12.5, "resetsAt": 1800000000},
            "secondary": {"windowDurationMins": WINDOWS[1], "usedPercent": 45, "resetsAt": 1800500000},
            "planType": "plus",
            "credits": {"hasCredits": True, "unlimited": False, "balance": "12.50"},
        }
        result = {
            "rateLimitResetCredits": {
                "credits": [
                    {"status": "available", "title": "Full reset", "expiresAt": 1800900000, "description": "Free reset"},
                    {"status": "used", "title": "Old reset", "expiresAt": 1800900000},
                ]
            }
        }
        windows = codex_limits.parse_windows(bucket)
        self.assertAlmostEqual(windows[WINDOWS[0]].used_percent, 12.5)
        self.assertEqual(windows[WINDOWS[1]].used_percent, 45)

        extras = codex_limits.parse_extras(result, bucket)
        self.assertEqual(extras.plan_type, "plus")
        self.assertTrue(extras.has_credits)
        self.assertEqual(extras.credit_balance, "12.50")
        self.assertEqual(len(extras.reset_credits), 1)
        self.assertEqual(extras.reset_credits[0].title, "Full reset")


class TestGrokAndClaudeParsers(unittest.TestCase):
    def test_grok_parse_quota_monthly_fallback(self):
        payload = {
            "config": {
                "billingPeriodStart": "2026-11-22T12:00:00Z",
                "billingPeriodEnd": "2026-12-22T12:00:00Z",
                "monthlyLimit": {"val": 200},
                "used": {"val": 50},
            }
        }
        quota = grok_limits.parse_quota(payload)
        self.assertIsNotNone(quota)
        self.assertEqual(quota.period, "Monthly")
        self.assertAlmostEqual(quota.used_percent, 25.0)

    def test_claude_parse_usage_lines(self):
        now = datetime(2026, 12, 13, 6, 0, tzinfo=timezone.utc)
        text = (
            "Current session: 18% used · resets 11am (UTC)\n"
            "Current week (all models): 42% used · resets Dec 19, 8pm (UTC)\n"
            "Current week (Opus): 10% used · resets Dec 19, 8pm (UTC)\n"
        )
        parsed = claude_limits.parse_usage_lines(text, now)
        selected = claude_limits.select_windows(parsed)
        self.assertEqual([w.caption for w in selected], ["5-hour", "Weekly", "Opus weekly"])
        self.assertAlmostEqual(selected[0].limit.used_percent, 18.0)


if __name__ == "__main__":
    unittest.main()

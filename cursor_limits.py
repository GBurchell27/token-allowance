import base64
import json
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from grok_limits import GrokQuota, parse_timestamp
from quota_pacing import safe_dashboard_url


DASHBOARD = "https://api2.cursor.sh/aiserver.v1.DashboardService"


@dataclass(frozen=True)
class BuildPlanDetails:
    auto_percent: float | None = None
    total_spend_cents: int | None = None
    included_spend_cents: int | None = None
    bonus_spend_cents: int | None = None
    limit_cents: int | None = None
    remaining_bonus: bool | None = None
    bonus_tooltip: str | None = None
    auto_bucket_models: tuple[str, ...] = ()
    spend_limit_type: str | None = None
    spend_limit_used_cents: int | None = None
    spend_limit_cap_cents: int | None = None


@dataclass(frozen=True)
class BotPlanDetails:
    plan_name: str | None = None
    bot_plan_label: str | None = None
    has_available_usage: bool | None = None
    dashboard_url: str | None = None


@dataclass(frozen=True)
class CursorQuotas:
    bot: GrokQuota | None
    build: GrokQuota | None
    status: str
    build_other: GrokQuota | None = None
    build_details: BuildPlanDetails | None = None
    bot_details: BotPlanDetails | None = None


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def valid_access_token(value):
    if not isinstance(value, str) or not value or not all(32 < ord(char) < 127 for char in value):
        return False
    parts = value.split(".")
    if len(parts) != 3:
        return True
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        expires = claims.get("exp") if isinstance(claims, dict) else None
    except ValueError:
        return False
    return type(expires) not in (int, float) or expires > time.time()


def read_cursor_login():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    cursor_dir = Path(appdata) / "Cursor"
    cli_dir = Path(os.environ.get("CURSOR_CONFIG_DIR") or cursor_dir)
    try:
        auth = json.loads((cli_dir / "auth.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        auth = None
    if isinstance(auth, dict):
        for key in ("accessToken", "access_token", "cursor-access-token"):
            token = auth.get(key)
            if valid_access_token(token):
                return token

    database = cursor_dir / "User" / "globalStorage" / "state.vscdb"
    if database.is_file():
        try:
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                row = db.execute(
                    "SELECT value FROM ItemTable WHERE key = ?", ("cursorAuth/accessToken",)
                ).fetchone()
            if row and valid_access_token(row[0]):
                return row[0]
        except sqlite3.Error:
            pass
    return None


def read_dashboard(method, token):
    request = Request(f"{DASHBOARD}/{method}", data=b"{}", headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
    })
    # Never forward a signed-in session to another URL after a redirect.
    with build_opener(NoRedirects()).open(request, timeout=10) as response:
        data = json.loads(response.read(256 * 1024))
    return data if isinstance(data, dict) else {}


def usage_percent(value):
    return float(value) if type(value) in (int, float) and 0 <= value <= 100 else None


def parse_bot_usage(data):
    if (data.get("usesPooledEnterpriseAllowance") is True
            or data.get("hasNonZeroIncludedLimit") is False):
        return None
    reset = parse_timestamp(data.get("nextResetTimestampUtc"))
    if reset is None:
        return None
    return GrokQuota(usage_percent(data.get("usagePercent")), reset, "Weekly", False,
                     parse_timestamp(data.get("currentPeriodStart")))


def parse_build_period(data):
    if not isinstance(data, dict):
        return None
    reset = parse_timestamp(data.get("billingCycleEnd"), milliseconds=True)
    if reset is None:
        return None
    start = parse_timestamp(data.get("billingCycleStart"), milliseconds=True)
    span_days = (reset - start) / 86400 if start is not None else 0
    period = "Billing cycle"
    if 6.5 <= span_days <= 7.5:
        period = "Weekly"
    elif 27 <= span_days <= 32:
        period = "Monthly"
    return start, reset, period


def parse_build_usage(data):
    cycle = parse_build_period(data)
    if cycle is None:
        return None
    start, reset, period = cycle
    usage = data.get("planUsage")
    percent = usage_percent(usage.get("totalPercentUsed")) if isinstance(usage, dict) else None
    return GrokQuota(percent, reset, period, False, start)


def parse_build_other_usage(data):
    cycle = parse_build_period(data)
    if cycle is None:
        return None
    start, reset, period = cycle
    usage = data.get("planUsage")
    percent = usage_percent(usage.get("apiPercentUsed")) if isinstance(usage, dict) else None
    if percent is None:
        return None
    return GrokQuota(percent, reset, period, False, start)


def optional_int(value):
    return value if type(value) is int and value >= 0 else None


def optional_str(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def parse_bot_details(data):
    if not isinstance(data, dict):
        return None
    on_demand = data.get("onDemandSettings")
    on_demand = on_demand if isinstance(on_demand, dict) else {}
    has_avail = data.get("hasAvailableUsage")
    details = BotPlanDetails(
        plan_name=optional_str(data.get("cursorPlanName")),
        bot_plan_label=optional_str(data.get("grokPlanLabel")),
        has_available_usage=has_avail if isinstance(has_avail, bool) else None,
        dashboard_url=safe_dashboard_url(on_demand.get("dashboardUrl")),
    )
    if not any((details.plan_name, details.bot_plan_label,
                details.has_available_usage is not None, details.dashboard_url)):
        return None
    return details


def parse_build_details(data):
    if not isinstance(data, dict):
        return None
    usage = data.get("planUsage")
    usage = usage if isinstance(usage, dict) else {}
    spend = data.get("spendLimitUsage")
    spend = spend if isinstance(spend, dict) else {}
    models = data.get("autoBucketModels")
    model_names = tuple(
        name.strip() for name in models if isinstance(name, str) and name.strip()
    ) if isinstance(models, list) else ()
    rem_bonus = usage.get("remainingBonus")
    used_cents = optional_int(spend.get("individualUsed"))
    if used_cents is None:
        used_cents = optional_int(spend.get("pooledUsed"))
    cap_cents = optional_int(spend.get("individualLimit"))
    if cap_cents is None:
        cap_cents = optional_int(spend.get("pooledLimit"))
    details = BuildPlanDetails(
        auto_percent=usage_percent(usage.get("autoPercentUsed")),
        total_spend_cents=optional_int(usage.get("totalSpend")),
        included_spend_cents=optional_int(usage.get("includedSpend")),
        bonus_spend_cents=optional_int(usage.get("bonusSpend")),
        limit_cents=optional_int(usage.get("limit")),
        remaining_bonus=rem_bonus if isinstance(rem_bonus, bool) else None,
        bonus_tooltip=optional_str(usage.get("bonusTooltip")),
        auto_bucket_models=model_names,
        spend_limit_type=optional_str(spend.get("limitType")),
        spend_limit_used_cents=used_cents,
        spend_limit_cap_cents=cap_cents,
    )
    if details == BuildPlanDetails():
        return None
    return details


def read_dashboard_result(method, token):
    try:
        return read_dashboard(method, token), False
    except HTTPError as error:
        auth_error = error.code in (401, 403)
        error.close()
        return None, auth_error
    except (URLError, OSError, ValueError):
        return None, False


def fetch_cursor_quotas():
    token = read_cursor_login()
    if token is None:
        return CursorQuotas(None, None, "Sign in to Grok Build")

    bot_data, bot_auth_error = read_dashboard_result("GetSandUsageStatus", token)
    build_data, build_auth_error = read_dashboard_result("GetCurrentPeriodUsage", token)
    bot = parse_bot_usage(bot_data) if bot_data is not None else None
    build = parse_build_usage(build_data) if build_data is not None else None
    build_other = parse_build_other_usage(build_data) if build_data is not None else None
    build_details = parse_build_details(build_data) if build_data is not None else None
    bot_details = parse_bot_details(bot_data) if bot_data is not None else None

    if bot is not None and build is not None:
        status = "Dashboard live"
    elif bot_auth_error and build_auth_error:
        status = "Grok Build sign-in rejected"
    else:
        status = "Usage unavailable"
    return CursorQuotas(bot, build, status, build_other, build_details, bot_details)

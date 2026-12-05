import math
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from stdio_rpc import rpc_connection


@dataclass(frozen=True)
class GrokQuota:
    used_percent: float | None
    resets_at: float | None
    period: str
    shared_weekly: bool
    starts_at: float | None = None


def parse_timestamp(value, *, milliseconds=False):
    try:
        if milliseconds:
            if type(value) not in (str, int):
                return None
            timestamp = int(value) / 1000
            datetime.fromtimestamp(timestamp)
        else:
            if not isinstance(value, str):
                return None
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if date.tzinfo is None:
                return None
            timestamp = date.timestamp()
        return timestamp if timestamp > 0 else None
    except (ValueError, OverflowError, OSError):
        return None


def parse_quota(result):
    config = result.get("config") if isinstance(result, dict) else None
    if not isinstance(config, dict):
        return None

    period = config.get("currentPeriod")
    period = period if isinstance(period, dict) else {}
    cadence = {
        "USAGE_PERIOD_TYPE_WEEKLY": "Weekly",
        "USAGE_PERIOD_TYPE_MONTHLY": "Monthly",
    }.get(period.get("type"), "Monthly" if not period and config.get("billingPeriodEnd")
          else "Allowance")
    reset = parse_timestamp(period.get("end") or config.get("billingPeriodEnd"))
    start = parse_timestamp(period.get("start") or config.get("billingPeriodStart"))

    percent = config.get("creditUsagePercent")
    if type(percent) not in (int, float) or not math.isfinite(percent):
        percent = None
        limit = config.get("monthlyLimit")
        used = config.get("used")
        if isinstance(limit, dict) and isinstance(used, dict):
            limit, used = limit.get("val"), used.get("val", 0)
            if type(limit) is int and limit > 0 and type(used) is int:
                percent = 100 * used / limit
                if cadence == "Allowance":
                    cadence = "Monthly"
    if reset is None and percent is None:
        return None
    if percent is not None:
        percent = min(100, max(0, percent))
    return GrokQuota(percent, reset, cadence,
                     cadence == "Weekly" and config.get("isUnifiedBillingUser") is True, start)


def find_grok_cli():
    name = "grok.exe" if os.name == "nt" else "grok"
    grok_home = Path(os.environ.get("GROK_HOME") or Path.home() / ".grok")
    binary_dir = Path(os.environ.get("GROK_BIN_DIR") or grok_home / "bin")
    installed = binary_dir / name
    return shutil.which(name) or (str(installed) if installed.is_file() else None)


def fetch_grok_quota():
    executable = find_grok_cli()
    if not executable:
        return None

    try:
        with rpc_connection([executable, "agent", "stdio"], timeout=20, version="2.0") as call:
            call("initialize", {
                "protocolVersion": 1, "clientCapabilities": {},
                "clientInfo": {"name": "ai-quota-meter", "version": "1.0"},
            })
            # Use the CLI's existing sign-in. No authenticate or prompt request.
            return parse_quota(call("_x.ai/billing", {}))
    except (OSError, RuntimeError):
        return None

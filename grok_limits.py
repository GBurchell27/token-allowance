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
    end = period.get("end") or config.get("billingPeriodEnd")
    reset = None
    if isinstance(end, str):
        try:
            end_time = datetime.fromisoformat(end.replace("Z", "+00:00"))
            if end_time.tzinfo is not None:
                reset = end_time.timestamp()
        except (ValueError, OverflowError, OSError):
            pass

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
                     cadence == "Weekly" and config.get("isUnifiedBillingUser") is True)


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

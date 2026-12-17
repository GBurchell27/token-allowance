import calendar
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


ENV_FILE = Path(__file__).with_name(".env")
ENV_VAR_NAME = "ELEVENLABS_API_KEY"
SUBSCRIPTION_URL = "https://api.elevenlabs.io/v1/user/subscription"
DASHBOARD_URL = "https://elevenlabs.io/app/subscription"

REFRESH_PERIODS = {
    "monthly_period": ("Monthly", 1),
    "3_month_period": ("Quarterly", 3),
    "6_month_period": ("6-month", 6),
    "annual_period": ("Annual", 12),
}


@dataclass(frozen=True)
class ElevenLabsQuota:
    used_percent: float | None
    resets_at: int | None
    starts_at: int | None
    period: str
    character_count: int | None
    character_limit: int | None
    tier: str | None = None
    subscription_status: str | None = None
    voice_slots_used: int | None = None
    voice_limit: int | None = None
    can_extend_limit: bool | None = None
    overage_amount: str | None = None
    overage_currency: str | None = None


@dataclass(frozen=True)
class ElevenLabsReading:
    quota: ElevenLabsQuota | None
    captured_at: float | None
    status: str


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def is_valid_api_key(value):
    return (
        isinstance(value, str)
        and bool(value)
        and all(32 < ord(char) < 127 for char in value)
    )


def parse_env_value(raw_value):
    value = raw_value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1].strip()
    comment_index = value.find(" #")
    if comment_index != -1:
        value = value[:comment_index].strip()
    return value


def read_env_key(env_file=ENV_FILE, key_name=ENV_VAR_NAME):
    try:
        lines = Path(env_file).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[7:].strip()
        if "=" not in stripped:
            continue
        name, raw_value = stripped.split("=", 1)
        if name.strip() == key_name:
            candidate = parse_env_value(raw_value)
            if is_valid_api_key(candidate):
                return candidate
    return None


def read_elevenlabs_api_key(env_file=ENV_FILE):
    file_key = read_env_key(env_file, ENV_VAR_NAME)
    if file_key is not None:
        return file_key
    env_key = os.environ.get(ENV_VAR_NAME, "").strip()
    return env_key if is_valid_api_key(env_key) else None


def optional_non_negative_int(value):
    return value if type(value) is int and value >= 0 else None


def optional_str(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def subtract_calendar_months(timestamp, months):
    moment = datetime.fromtimestamp(timestamp, tz=timezone.utc)
    total_months = moment.year * 12 + (moment.month - 1) - months
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    start = moment.replace(year=year, month=month, day=day)
    return int(start.timestamp())


def parse_period_info(data):
    raw = optional_str(data.get("character_refresh_period")) or optional_str(data.get("billing_period"))
    if raw and raw in REFRESH_PERIODS:
        return REFRESH_PERIODS[raw]
    return "Monthly", 1


def parse_overage(data):
    overage = data.get("current_overage")
    if not isinstance(overage, dict):
        return None, None
    amount = optional_str(str(overage.get("amount"))) if overage.get("amount") is not None else None
    currency = optional_str(overage.get("currency"))
    return amount, currency


def parse_subscription(data):
    if not isinstance(data, dict):
        return None
    count = optional_non_negative_int(data.get("character_count"))
    limit = optional_non_negative_int(data.get("character_limit"))
    reset_raw = data.get("next_character_count_reset_unix")
    resets_at = reset_raw if type(reset_raw) is int and reset_raw > 0 else None
    if resets_at is not None:
        try:
            datetime.fromtimestamp(resets_at)
        except (OSError, OverflowError, ValueError):
            resets_at = None

    if count is None and limit is None and resets_at is None:
        return None

    used_percent = None
    if count is not None and limit is not None and limit > 0:
        used_percent = min(100.0, max(0.0, 100.0 * count / limit))

    period, months = parse_period_info(data)
    starts_at = subtract_calendar_months(resets_at, months) if resets_at is not None else None
    can_extend = data.get("can_extend_character_limit")
    overage_amount, overage_currency = parse_overage(data)

    return ElevenLabsQuota(
        used_percent=used_percent,
        resets_at=resets_at,
        starts_at=starts_at,
        period=period,
        character_count=count,
        character_limit=limit,
        tier=optional_str(data.get("tier")),
        subscription_status=optional_str(data.get("status")),
        voice_slots_used=optional_non_negative_int(data.get("voice_slots_used")),
        voice_limit=optional_non_negative_int(data.get("voice_limit")),
        can_extend_limit=can_extend if isinstance(can_extend, bool) else None,
        overage_amount=overage_amount,
        overage_currency=overage_currency,
    )


def format_credit_compact(value):
    if type(value) is not int or value < 0:
        return ""
    if value >= 1_000_000:
        return f"{value / 1_000_000:.2f}".rstrip("0").rstrip(".") + "M"
    if value >= 1_000:
        return f"{value / 1_000:.1f}".rstrip("0").rstrip(".") + "k"
    return str(value)


def remaining_credits(quota):
    if quota is None or quota.character_count is None or quota.character_limit is None:
        return None
    return max(0, quota.character_limit - quota.character_count)


def http_error_status(error):
    body = ""
    try:
        body = error.read(4096).decode("utf-8", errors="replace").lower()
    except OSError:
        pass
    finally:
        error.close()
    if error.code in (401, 403):
        if "missing_permissions" in body or "user_read" in body:
            return "Needs user_read scope"
        return "API key rejected"
    if error.code == 429:
        return "Rate limited"
    return "Usage unavailable"


def request_subscription(api_key):
    request = Request(SUBSCRIPTION_URL, headers={
        "xi-api-key": api_key,
        "Accept": "application/json",
    })
    with build_opener(NoRedirects()).open(request, timeout=10) as response:
        payload = json.loads(response.read(256 * 1024))
    return payload if isinstance(payload, dict) else {}


def fetch_elevenlabs_reading(env_file=ENV_FILE):
    api_key = read_elevenlabs_api_key(env_file)
    if api_key is None:
        return ElevenLabsReading(None, None, "")
    try:
        payload = request_subscription(api_key)
    except HTTPError as error:
        return ElevenLabsReading(None, None, http_error_status(error))
    except (URLError, OSError, ValueError):
        return ElevenLabsReading(None, None, "Usage unavailable")

    quota = parse_subscription(payload)
    if quota is None:
        return ElevenLabsReading(None, time.time(), "No quota reported")
    return ElevenLabsReading(quota, time.time(), "Live")

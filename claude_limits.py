import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from quota_data import Limit, Snapshot, WINDOWS


CACHE_FILE = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    / "AIQuotaMeter" / "claude-quota.json"
)
CLAUDE_WINDOWS = dict(zip(("five_hour", "seven_day"), WINDOWS))


def parse_windows(data):
    source = data.get("rate_limits") if isinstance(data, dict) else None
    if not isinstance(source, dict):
        return {}

    limits = {}
    for name in CLAUDE_WINDOWS:
        window = source.get(name)
        if not isinstance(window, dict):
            continue
        percent = window.get("used_percentage")
        if type(percent) not in (int, float) or not 0 <= percent <= 100:
            percent = None
        reset = window.get("resets_at")
        if type(reset) is not int or reset <= 0:
            reset = None
        else:
            try:
                datetime.fromtimestamp(reset)
            except (OSError, OverflowError, ValueError):
                reset = None
        if percent is not None or reset is not None:
            limits[name] = Limit(percent, reset)
    return limits


def write_snapshot(limits, cache_file):
    import tempfile

    data = {
        "captured_at": time.time(),
        "rate_limits": {
            name: {"used_percentage": limit.used_percent, "resets_at": limit.resets_at}
            for name, limit in limits.items()
        },
    }
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    # Claude Code can invoke the status line from more than one session at once.
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=cache_file.parent, delete=False,
        ) as stream:
            temp_path = Path(stream.name)
            json.dump(data, stream)
        temp_path.replace(cache_file)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def read_claude_snapshot(cache_file=CACHE_FILE):
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        limits = parse_windows(data)
        if not limits:
            return None
        captured_at = data.get("captured_at")
        if type(captured_at) not in (int, float) or not 0 < captured_at <= time.time() + 60:
            return None
        datetime.fromtimestamp(captured_at)
    except (OSError, OverflowError, ValueError):
        return None
    return Snapshot(
        {CLAUDE_WINDOWS[name]: limit for name, limit in limits.items()},
        captured_at,
        "Claude Code",
    )


@dataclass(frozen=True)
class NamedLimit:
    caption: str
    limit: Limit


@dataclass(frozen=True)
class ClaudeReading:
    windows: tuple
    captured_at: float | None
    status: str


WINDOW_CAPTIONS = {WINDOWS[0]: "5-hour", WINDOWS[1]: "Weekly"}
USAGE_LINE = re.compile(
    r"^Current (session|week \(([^)]+)\)):\s*([0-9]+(?:\.[0-9]+)?)% used"
    r"(?:\s+\S+\s+resets\s+(.+))?$",
)
RESET_LINE = re.compile(
    r"^(?:([A-Za-z]{3})\s+([0-9]{1,2})(?:,|\s+at)?\s+)?"
    r"([0-9]{1,2})(?::([0-9]{2}))?\s*(am|pm)\s*\(([^)]+)\)$",
)
MONTHS = {
    name: index for index, name in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        start=1,
    )
}


def reading_from_snapshot(snapshot):
    windows = tuple(
        NamedLimit(WINDOW_CAPTIONS[duration], limit)
        for duration, limit in snapshot.limits.items()
        if duration in WINDOW_CAPTIONS
    )
    return ClaudeReading(windows, snapshot.timestamp, "Saved")


def fetch_claude_reading(now=None):
    moment = now if isinstance(now, datetime) and now.tzinfo else datetime.now().astimezone()
    text, status = run_usage_command()
    if not text:
        return ClaudeReading((), None, status or "Usage unavailable")
    windows = select_windows(parse_usage_lines(text, moment))
    if not windows:
        return ClaudeReading((), time.time(), "No window reported")
    return ClaudeReading(windows, time.time(), "Live")


def run_usage_command():
    executable = shutil.which("claude")
    if not executable:
        return None, "Install Claude Code"
    try:
        completed = subprocess.run(
            [executable, "--safe-mode", "-p", "/usage",
             "--output-format", "json", "--no-session-persistence"],
            capture_output=True, timeout=30, cwd=Path.home(),
            encoding="utf-8", errors="replace", check=False,
            **hidden_subprocess_flags(),
        )
    except (subprocess.TimeoutExpired, OSError):
        return None, "Usage unavailable"
    text, status = usage_text(completed.stdout)
    if text is not None:
        return text, None
    if status:
        return None, status
    if completed.returncode != 0:
        return None, sign_in_status(completed.stderr)
    return None, "Usage unavailable"


def hidden_subprocess_flags():
    if os.name != "nt":
        return {}
    return {"creationflags": subprocess.CREATE_NO_WINDOW}


def usage_text(stdout):
    payload = json_object(stdout)
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, str) or not result.strip():
        return None, None
    if payload.get("is_error") is True:
        return None, sign_in_status(result)
    return result, None


def json_object(stdout):
    if not stdout or len(stdout) > 1_000_000:
        return None
    try:
        return json.loads(stdout)
    except ValueError:
        start, end = stdout.find("{"), stdout.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(stdout[start:end + 1])
    except ValueError:
        return None


def sign_in_status(text):
    lowered = text.lower()
    if "sign in" in lowered or "log in" in lowered or "/login" in lowered:
        return "Sign in to Claude Code"
    return "Usage unavailable"


def parse_usage_lines(text, now):
    windows = [parse_usage_line(line.strip(), now) for line in text.splitlines()]
    return [window for window in windows if window is not None]


def parse_usage_line(line, now):
    match = USAGE_LINE.match(line)
    if not match:
        return None
    kind, model, percent, reset_text = match.groups()
    used = float(percent)
    if not 0 <= used <= 1000:
        return None
    reset = parse_reset(reset_text, now) if reset_text else None
    return NamedLimit(window_caption(kind, model), Limit(used, reset))


def window_caption(kind, model):
    if kind == "session":
        return "5-hour"
    if model and model.casefold() == "all models":
        return "Weekly"
    return f"{model} weekly"


def select_windows(found):
    session = next((item for item in found if item.caption == "5-hour"), None)
    weekly = next((item for item in found if item.caption == "Weekly"), None)
    models = [item for item in found if item.caption not in ("5-hour", "Weekly")]
    models.sort(key=lambda item: -(item.limit.used_percent or 0))
    chosen = [item for item in (session, weekly) if item is not None]
    chosen.extend(models[:2])
    return tuple(chosen)


def parse_reset(text, now):
    match = RESET_LINE.match(text.strip())
    if not match:
        return None
    month_name, day, hour, minute, meridiem, zone = match.groups()
    try:
        zone_info = ZoneInfo(zone.strip())
    except (ZoneInfoNotFoundError, ValueError):
        return None
    clock = twenty_four_hour(hour, minute, meridiem)
    if clock is None:
        return None
    return reset_timestamp(now, zone_info, month_name, day, clock)


def twenty_four_hour(hour, minute, meridiem):
    hour = int(hour)
    minute = int(minute or 0)
    if not 1 <= hour <= 12 or minute > 59:
        return None
    hour %= 12
    if meridiem == "pm":
        hour += 12
    return hour, minute


def reset_timestamp(now, zone_info, month_name, day, clock):
    hour, minute = clock
    local_now = now.astimezone(zone_info)
    if not month_name:
        moment = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if moment.timestamp() < local_now.timestamp():
            moment += timedelta(days=1)
        return int(moment.timestamp())
    month = MONTHS.get(month_name[:1].upper() + month_name[1:].lower())
    if month is None:
        return None
    try:
        moment = datetime(local_now.year, month, int(day), hour, minute, tzinfo=zone_info)
    except ValueError:
        return None
    if moment.timestamp() < local_now.timestamp() - 86400:
        moment = roll_forward_one_year(moment)
    return int(moment.timestamp()) if moment is not None else None


def roll_forward_one_year(moment):
    try:
        return moment.replace(year=moment.year + 1)
    except ValueError:
        return None


def main():
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Read quota data from a Claude Code status line.")
    parser.add_argument("--passthrough", action="store_true",
                        help="Forward the input to an existing status line command.")
    args = parser.parse_args()
    payload = sys.stdin.buffer.read()
    try:
        limits = parse_windows(json.loads(payload))
        if limits:
            write_snapshot(limits, CACHE_FILE)
    except (OSError, ValueError):
        limits = {}

    if args.passthrough:
        sys.stdout.buffer.write(payload)
        return
    parts = [
        f"{label} {limits[name].used_percent:g}%"
        for name, label in (("five_hour", "5h"), ("seven_day", "7d"))
        if name in limits and limits[name].used_percent is not None
    ]
    if parts:
        print("Claude quota | " + " | ".join(parts))


if __name__ == "__main__":
    main()

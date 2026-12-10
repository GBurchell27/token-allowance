import json
import os
import time
from datetime import datetime
from pathlib import Path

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

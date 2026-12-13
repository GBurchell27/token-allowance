import json
import os
import shutil
import subprocess
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from quota_data import CodexExtras, Limit, ResetCredit, Snapshot, WINDOWS
from stdio_rpc import rpc_connection


CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def parse_windows(bucket, *, local=False):
    duration_key, usage_key, reset_key = (
        ("window_minutes", "used_percent", "resets_at") if local
        else ("windowDurationMins", "usedPercent", "resetsAt")
    )
    limits = {}
    for window in (bucket.get("primary"), bucket.get("secondary")):
        if not isinstance(window, dict) or window.get(duration_key) not in WINDOWS:
            continue
        percent = window.get(usage_key)
        reset = window.get(reset_key)
        limits[window[duration_key]] = Limit(
            min(100, max(0, percent)) if type(percent) in (int, float) else None,
            reset if type(reset) is int and reset > 0 else None,
        )
    return limits


@lru_cache(maxsize=1)
def desktop_executable():
    if os.name != "nt":
        return None
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    shell /= "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command",
             "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"],
            capture_output=True, text=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    location = result.stdout.strip()
    if location:
        executable = Path(location) / "app" / "resources" / "codex.exe"
        if executable.is_file():
            return str(executable)
    return None


def find_codex():
    executable = shutil.which("codex.exe" if os.name == "nt" else "codex")
    return executable or desktop_executable()


def parse_reset_credits(result):
    block = result.get("rateLimitResetCredits") if isinstance(result, dict) else None
    items = block.get("credits") if isinstance(block, dict) else None
    if not isinstance(items, list):
        return ()
    credits = []
    for item in items:
        if not isinstance(item, dict) or item.get("status") != "available":
            continue
        title = item.get("title")
        title = title.strip() if isinstance(title, str) and title.strip() else "Rate limit reset"
        expires = item.get("expiresAt")
        expires = float(expires) if type(expires) in (int, float) and expires > 0 else None
        description = item.get("description")
        description = description.strip() if isinstance(description, str) else ""
        credits.append(ResetCredit(title, expires, description))
    return tuple(credits)


def parse_extras(result, bucket):
    plan = bucket.get("planType")
    plan = plan.strip() if isinstance(plan, str) and plan.strip() else None
    credits_obj = bucket.get("credits") if isinstance(bucket.get("credits"), dict) else {}
    balance = credits_obj.get("balance")
    balance_text = str(balance).strip() if balance is not None and str(balance).strip() else None
    return CodexExtras(
        plan_type=plan,
        has_credits=credits_obj.get("hasCredits") is True,
        unlimited_credits=credits_obj.get("unlimited") is True,
        credit_balance=balance_text,
        reset_credits=parse_reset_credits(result),
    )


def read_live():
    executable = find_codex()
    if not executable:
        raise RuntimeError("Codex executable not found")

    with rpc_connection([executable, "app-server", "--listen", "stdio://"]) as call:
        call("initialize", {"clientInfo": {
            "name": "ai_quota_meter", "title": "AI Quota Meter", "version": "1.0",
        }})
        call("initialized", {}, notify=True)
        result = call("account/rateLimits/read")

    buckets = result.get("rateLimitsByLimitId") or {}
    bucket = buckets.get("codex") or result.get("rateLimits")
    if not isinstance(bucket, dict) or bucket.get("limitId") not in (None, "codex"):
        raise RuntimeError("Codex quota bucket not found")
    return Snapshot(parse_windows(bucket), time.time(), "Live", parse_extras(result, bucket))


@lru_cache(maxsize=32)
def read_session_tail(path, _modified, size):
    start = max(0, size - 1024 * 1024)
    offset = max(0, start - 1)
    with path.open("rb") as stream:
        stream.seek(offset)
        tail = stream.read(size - offset)
    first = 0
    if start:
        boundary = tail.find(b"\n")
        if boundary < 0:
            return None
        first = boundary + 1

    # Find candidate lines without copying the rest of the log into a list.
    end = len(tail)
    while (marker := tail.rfind(b'"token_count"', first, end)) >= 0:
        line_start = max(first, tail.rfind(b"\n", first, marker) + 1)
        newline = tail.find(b"\n", marker, end)
        line_end = end if newline < 0 else newline
        end = line_start
        if tail.find(b'"rate_limits"', line_start, line_end) < 0:
            continue
        try:
            event = json.loads(tail[line_start:line_end])
            payload = event.get("payload")
            if event.get("type") != "event_msg" or payload.get("type") != "token_count":
                continue
            bucket = payload.get("rate_limits")
            if not isinstance(bucket, dict) or bucket.get("limit_id") not in (None, "codex"):
                continue
            limits = parse_windows(bucket, local=True)
            if limits:
                timestamp = datetime.fromisoformat(event["timestamp"]).timestamp()
                return Snapshot(limits, timestamp, "Local")
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return None


def read_local():
    candidates = []
    for path in (CODEX_HOME / "sessions").glob("*/*/*/rollout-*.jsonl"):
        try:
            stat = path.stat()
            candidates.append((stat.st_mtime_ns, stat.st_size, path))
        except OSError:
            continue

    snapshots = []
    for modified, size, path in sorted(candidates, reverse=True)[:12]:
        try:
            snapshot = read_session_tail(path, modified, size)
        except OSError:
            continue
        if snapshot:
            snapshots.append(snapshot)
    return max(snapshots, key=lambda snapshot: snapshot.timestamp, default=None)


def fetch_snapshot():
    try:
        return read_live()
    except (OSError, RuntimeError):
        return read_local()

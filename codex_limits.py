import json
import os
import shutil
import subprocess
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from quota_data import Limit, Snapshot, WINDOWS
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
    return Snapshot(parse_windows(bucket), time.time(), "Live")


@lru_cache(maxsize=32)
def read_session_tail(path, _modified, size):
    start = max(0, size - 1024 * 1024)
    with path.open("rb") as stream:
        if start:
            stream.seek(start - 1)
            stream.readline()
        lines = stream.read().splitlines()
    for line in reversed(lines):
        if b'"token_count"' not in line or b'"rate_limits"' not in line:
            continue
        try:
            event = json.loads(line)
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

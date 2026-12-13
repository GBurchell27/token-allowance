import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path


HISTORY_DB = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    / "AIQuotaMeter" / "quota-history.sqlite3"
)
MIN_SAMPLE_GAP = 5 * 60
MIN_DELTA_PERCENT = 0.2
RETENTION_SECONDS = 45 * 24 * 60 * 60


@dataclass(frozen=True)
class BurnEstimate:
    percent_per_day: float
    seconds_to_empty: float | None
    window_hours: float


def ensure_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS usage_samples (
        bucket TEXT NOT NULL,
        cycle_reset INTEGER NOT NULL,
        recorded_at INTEGER NOT NULL,
        used_percent REAL NOT NULL,
        PRIMARY KEY (bucket, cycle_reset, recorded_at)
    )""")


def record_sample(bucket, resets_at, used_percent, now, db_path=HISTORY_DB):
    if not bucket or resets_at is None or used_percent is None:
        return False
    cycle_minute = int(resets_at // 60)
    recorded_at = int(now)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path, timeout=1)) as db, db:
        ensure_schema(db)
        latest = db.execute(
            """SELECT recorded_at, used_percent FROM usage_samples
               WHERE bucket = ? AND cycle_reset = ?
               ORDER BY recorded_at DESC LIMIT 1""",
            (bucket, cycle_minute),
        ).fetchone()
        if latest is not None:
            prev_ts, prev_pct = latest
            if recorded_at - prev_ts < MIN_SAMPLE_GAP and abs(used_percent - prev_pct) < MIN_DELTA_PERCENT:
                return False
        db.execute(
            "INSERT OR REPLACE INTO usage_samples VALUES (?, ?, ?, ?)",
            (bucket, cycle_minute, recorded_at, float(used_percent)),
        )
        db.execute(
            "DELETE FROM usage_samples WHERE recorded_at < ?",
            (recorded_at - RETENTION_SECONDS,),
        )
    return True


def read_cycle_samples(bucket, resets_at, db_path=HISTORY_DB):
    if not bucket or resets_at is None or not db_path.is_file():
        return ()
    cycle_minute = int(resets_at // 60)
    try:
        with closing(sqlite3.connect(db_path, timeout=1)) as db:
            ensure_schema(db)
            rows = db.execute(
                """SELECT recorded_at, used_percent FROM usage_samples
                   WHERE bucket = ? AND cycle_reset = ?
                   ORDER BY recorded_at ASC""",
                (bucket, cycle_minute),
            ).fetchall()
    except sqlite3.Error:
        return ()
    return tuple((int(ts), float(pct)) for ts, pct in rows)


def calculate_burn_rate(samples, used_percent, resets_at, now, *, lookback_hours=72):
    if len(samples) < 2 or used_percent is None:
        return None
    cutoff = now - lookback_hours * 3600
    recent = [s for s in samples if s[0] >= cutoff]
    if len(recent) < 2:
        recent = list(samples)
    start_ts, start_pct = recent[0]
    end_ts, end_pct = recent[-1]
    span = end_ts - start_ts
    delta = end_pct - start_pct
    if span < 15 * 60 or delta <= 0:
        return None
    rate_per_sec = delta / span
    rate_per_day = rate_per_sec * 86400
    remaining = max(0.0, 100.0 - used_percent)
    seconds_to_empty = remaining / rate_per_sec if remaining > 0 else 0.0
    if resets_at is not None and seconds_to_empty > resets_at - now:
        seconds_to_empty = None
    return BurnEstimate(rate_per_day, seconds_to_empty, span / 3600)


def format_burn_estimate(estimate):
    if estimate is None:
        return ""
    if estimate.percent_per_day >= 100:
        rate_text = f"~{estimate.percent_per_day / 24:.1f}%/hr"
    else:
        rate_text = f"~{estimate.percent_per_day:.1f}%/day"
    if estimate.seconds_to_empty is None:
        return f"Recent burn {rate_text}"
    if estimate.seconds_to_empty < 3600:
        eta = f"~{max(1, int(estimate.seconds_to_empty // 60))}m"
    elif estimate.seconds_to_empty < 48 * 3600:
        eta = f"~{estimate.seconds_to_empty / 3600:.0f}h"
    else:
        eta = f"~{estimate.seconds_to_empty / 86400:.1f}d"
    return f"Recent burn {rate_text} · hits 100% in {eta}"

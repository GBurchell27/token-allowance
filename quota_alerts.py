import os
from contextlib import closing
from pathlib import Path


DAY = 24 * 60 * 60
HISTORY_FILE = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    / "AIQuotaMeter" / "weekly-alerts.sqlite3"
)


def reset_due(quota, now, lead):
    return (
        quota is not None
        and quota.used_percent is not None
        and 0 <= quota.used_percent < 100
        and quota.resets_at is not None
        and 0 < quota.resets_at - now <= lead
    )


def halfway_due(quota, now):
    if not reset_due(quota, now, 7 * DAY) or quota.period != "Weekly":
        return False
    start = quota.starts_at if quota.starts_at is not None else quota.resets_at - 7 * DAY
    span = quota.resets_at - start
    return 6.5 * DAY <= span <= 7.5 * DAY and now >= start + span / 2 and quota.used_percent < 50


def record_notice(pool, reset, stage, now, history_file=HISTORY_FILE):
    import sqlite3

    history_file.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(history_file, timeout=1)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS notices (
            pool TEXT, reset_minute INTEGER, stage TEXT,
            PRIMARY KEY (pool, reset_minute, stage)
        )""")
        db.execute("DELETE FROM notices WHERE reset_minute < ?", (int((now - DAY) // 60),))
        inserted = db.execute(
            "INSERT OR IGNORE INTO notices VALUES (?, ?, ?)", (pool, int(reset // 60), stage)
        )
        return inserted.rowcount == 1

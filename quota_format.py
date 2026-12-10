import calendar
import math
from datetime import datetime, time as clock_time, timedelta


def scheduled_reset(now, reset_time, *, weekday=None, monthday=None):
    today = now.date()
    if weekday is not None:
        day = today + timedelta(days=(weekday - today.weekday()) % 7)
        if day == today and reset_time is not None and now.time() >= reset_time:
            day += timedelta(days=7)
    else:
        year, month = today.year, today.month
        day = today.replace(day=min(monthday, calendar.monthrange(year, month)[1]))
        if day < today or (day == today and reset_time is not None and now.time() >= reset_time):
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
            day = today.replace(year=year, month=month,
                                day=min(monthday, calendar.monthrange(year, month)[1]))
    return datetime.combine(day, reset_time or clock_time())


def countdown(seconds):
    minutes = max(1, math.ceil(seconds / 60))
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if seconds < 60:
        return "<1m"
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {minutes:02}m" if hours else f"{minutes}m"


def date_label(value):
    return f"{value:%a} {value.day} {value:%b}"


def reset_label(reset, now):
    days = (reset.date() - now.date()).days
    day = {0: "today", 1: "tomorrow"}.get(days, date_label(reset))
    return f"Resets {day} at {reset:%H:%M}"


def format_percent(value):
    return f"{value:.1f}".rstrip("0").rstrip(".") + "%"

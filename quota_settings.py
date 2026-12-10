import json
from datetime import datetime
from pathlib import Path


SETTINGS_FILE = Path(__file__).with_name("reset-times.json")


def parse_time(value):
    value = value.strip()
    return datetime.strptime(value, "%H:%M").time() if value else None


def load_settings():
    try:
        settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(settings, dict):
        return {}, {}
    times = {}
    for service in ("grok", "cursor"):
        try:
            times[service] = parse_time(settings.get(service, ""))
        except (AttributeError, ValueError):
            continue
    return times, settings


def save_settings(updates):
    _, settings = load_settings()
    settings.update(updates)
    temporary = SETTINGS_FILE.with_name(f".{SETTINGS_FILE.stem}.tmp")
    try:
        temporary.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        temporary.replace(SETTINGS_FILE)
    finally:
        temporary.unlink(missing_ok=True)

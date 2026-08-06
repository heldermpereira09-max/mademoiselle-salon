from datetime import datetime, timezone
from zoneinfo import ZoneInfo

LISBON_TZ = ZoneInfo("Europe/Lisbon")


def utc_now():
    """UTC persisted as a naive value for compatibility with existing SQLite columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_lisbon_time(value):
    if value is None:
        return None
    source = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return source.astimezone(LISBON_TZ)


def format_lisbon_datetime(value, pattern="%d/%m/%Y %H:%M"):
    converted = to_lisbon_time(value)
    return converted.strftime(pattern) if converted else "—"

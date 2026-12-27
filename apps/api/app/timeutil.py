from datetime import datetime, timezone

def as_utc(dt: datetime) -> datetime:
    """SQLite hands back naive datetimes, treat them as UTC"""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
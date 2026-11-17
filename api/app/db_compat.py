"""
Cross-dialect SQL helpers. Use these instead of PostgreSQL-specific functions
so the codebase works on both PostgreSQL (production) and SQLite (local/dev).
"""
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import String, cast, func

from app.database import IS_SQLITE


def json_extract_text(col, key: str):
    """ORM expression: extract a text/scalar value from a JSON column at the given key."""
    if IS_SQLITE:
        return func.json_extract(col, f"$.{key}")
    return cast(col[key], String)


def json_sql_not_eq(column_name: str, key: str, value: str, *, is_sqlite: bool | None = None) -> str:
    """Raw SQL fragment: column JSON key != value (returns NULL-safe expression)."""
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return f"(json_extract({column_name}, '$.{key}') IS NULL OR json_extract({column_name}, '$.{key}') != '{value}')"
    return f"({column_name} IS NULL OR {column_name}->>'{key}' IS NULL OR {column_name}->>'{key}' != '{value}')"


def json_sql_extract(column_name: str, key: str, *, is_sqlite: bool | None = None) -> str:
    """Raw SQL fragment: extract a JSON key as text."""
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return f"json_extract({column_name}, '$.{key}')"
    return f"{column_name}->>'{key}'"


def epoch_diff_ms(ts_col: str, prev_col: str, *, is_sqlite: bool | None = None) -> str:
    """Raw SQL expression: milliseconds between two timestamp columns."""
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return f"(julianday({ts_col}) - julianday({prev_col})) * 86400000.0"
    return f"EXTRACT(EPOCH FROM ({ts_col} - {prev_col})) * 1000"


def trunc_day(col, *, is_sqlite: bool | None = None):
    """Truncate a timestamp to day. Returns a string "YYYY-MM-DD" on both dialects."""
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return func.strftime("%Y-%m-%d", col)
    return cast(func.date_trunc("day", col), String)


def trunc_hour(col, *, is_sqlite: bool | None = None):
    """Truncate a timestamp to hour. Returns ISO string on both dialects."""
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return func.strftime("%Y-%m-%dT%H:00:00", col)
    return cast(func.date_trunc("hour", col), String)


def now_sql() -> str:
    """Current timestamp expression for raw SQL."""
    return "datetime('now')" if IS_SQLITE else "now()"


def interval_hours_ago(hours: int) -> str:
    """Raw SQL expression: current time minus N hours."""
    if IS_SQLITE:
        return f"datetime('now', '-{hours} hours')"
    return f"now() - interval '{hours} hours'"


def interval_days_ago(days: int) -> str:
    """Raw SQL expression: current time minus N days."""
    if IS_SQLITE:
        return f"datetime('now', '-{days} days')"
    return f"now() - interval '{days} days'"


def id_param(value) -> str:
    """UUID as a raw-SQL bind parameter in the form the database stores it.

    SQLite's Uuid type stores dashless hex; PostgreSQL takes the dashed form. Raw SQL that
    compares against an id column must use the matching form. Raises ValueError if invalid.
    """
    parsed = uuid.UUID(str(value))
    return parsed.hex if IS_SQLITE else str(parsed)


def timestamp_cutoff(*, hours: float = 0, minutes: float = 0):
    """Bind parameter for "newer than N ago" against events.timestamp / alert_events.fired_at.

    SQLite stores these as "YYYY-MM-DD HH:MM:SS" text, so the cutoff must use that exact
    format to compare correctly; PostgreSQL takes a datetime.
    """
    cutoff = datetime.now(UTC) - timedelta(hours=hours, minutes=minutes)
    return cutoff.strftime("%Y-%m-%d %H:%M:%S") if IS_SQLITE else cutoff


def hour_cutoff(hours: float):
    """Same as timestamp_cutoff but for metrics_hourly.hour, which SQLite stores as ISO text."""
    cutoff = (datetime.now(UTC) - timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)
    return cutoff.isoformat() if IS_SQLITE else cutoff


def require_postgres() -> None:
    """Router dependency for endpoints whose SQL is PostgreSQL-only (FILTER, EXTRACT(EPOCH), ...)."""
    if IS_SQLITE:
        raise HTTPException(status_code=501, detail="This endpoint requires PostgreSQL; it is not available on SQLite.")

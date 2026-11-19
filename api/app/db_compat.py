# Cross-dialect SQL helpers. Use these instead of PostgreSQL-specific functions
# so the codebase works on both PostgreSQL (production) and SQLite (local/dev).

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from typing import cast as typing_cast  # sqlalchemy's cast is imported above for SQL expressions

from sqlalchemy import String, cast, func, literal_column
from sqlalchemy.engine import CursorResult, Result
from sqlalchemy.sql.elements import ColumnElement

from app.database import IS_SQLITE


def json_extract_text(col: Any, key: str) -> ColumnElement[Any]:
    if IS_SQLITE:
        return func.json_extract(col, f"$.{key}")
    return cast(col[key], String)


# Raw SQL fragment: column JSON key != value (returns NULL-safe expression).
def json_sql_not_eq(
    column_name: str, key: str, value: str, *, is_sqlite: bool | None = None
) -> str:
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return f"(json_extract({column_name}, '$.{key}') IS NULL OR json_extract({column_name}, '$.{key}') != '{value}')"
    return f"({column_name} IS NULL OR {column_name}->>'{key}' IS NULL OR {column_name}->>'{key}' != '{value}')"


def json_sql_extract(column_name: str, key: str, *, is_sqlite: bool | None = None) -> str:
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return f"json_extract({column_name}, '$.{key}')"
    return f"{column_name}->>'{key}'"


def epoch_diff_ms(ts_col: str, prev_col: str, *, is_sqlite: bool | None = None) -> str:
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return f"(julianday({ts_col}) - julianday({prev_col})) * 86400000.0"
    return f"EXTRACT(EPOCH FROM ({ts_col} - {prev_col})) * 1000"


def trunc_day(col: Any, *, is_sqlite: bool | None = None) -> ColumnElement[Any]:
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return func.strftime("%Y-%m-%d", col)
    # The unit is a literal, not a bind parameter: PostgreSQL treats the two copies of the
    # expression (select list and GROUP BY) as different when each carries its own parameter.
    return cast(func.date_trunc(literal_column("'day'"), col), String)


def trunc_hour(col: Any, *, is_sqlite: bool | None = None) -> ColumnElement[Any]:
    use_sqlite = IS_SQLITE if is_sqlite is None else is_sqlite
    if use_sqlite:
        return func.strftime("%Y-%m-%dT%H:00:00", col)
    return cast(func.date_trunc(literal_column("'hour'"), col), String)


def now_sql() -> str:
    return "datetime('now')" if IS_SQLITE else "now()"


def interval_hours_ago(hours: int) -> str:
    if IS_SQLITE:
        return f"datetime('now', '-{hours} hours')"
    return f"now() - interval '{hours} hours'"


def interval_days_ago(days: int) -> str:
    if IS_SQLITE:
        return f"datetime('now', '-{days} days')"
    return f"now() - interval '{days} days'"


# UUID as a raw-SQL bind parameter in the form the database stores it.
#
# SQLite's Uuid type stores dashless hex; PostgreSQL takes the dashed form. Raw SQL that
# compares against an id column must use the matching form. Raises ValueError if invalid.
def id_param(value: uuid.UUID | str) -> str:
    parsed = uuid.UUID(str(value))
    return parsed.hex if IS_SQLITE else str(parsed)


# Bind parameter for "newer than N ago" against events.timestamp / alert_events.fired_at.
#
# SQLite stores these as "YYYY-MM-DD HH:MM:SS" text, so the cutoff must use that exact
# format to compare correctly; PostgreSQL takes a datetime.
def timestamp_cutoff(*, hours: float = 0, minutes: float = 0) -> str | datetime:
    cutoff = datetime.now(UTC) - timedelta(hours=hours, minutes=minutes)
    return cutoff.strftime("%Y-%m-%d %H:%M:%S") if IS_SQLITE else cutoff


# Same as timestamp_cutoff but for metrics_hourly.hour, which SQLite stores as ISO text.
def timestamp_bound(value: datetime) -> str | datetime:
    """A request or calendar time as a bind parameter comparable with events.timestamp.

    SQLite keeps naive-UTC "YYYY-MM-DD HH:MM:SS" text, so the string form must match exactly.
    """
    utc = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return utc.strftime("%Y-%m-%d %H:%M:%S") if IS_SQLITE else utc


def hour_cutoff(hours: float) -> str | datetime:
    cutoff = (datetime.now(UTC) - timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)
    return cutoff.isoformat() if IS_SQLITE else cutoff


# Rows affected by an UPDATE/DELETE. Session.execute is typed as a plain Result, but a
# DML statement always yields a CursorResult, which is where rowcount lives.
def rowcount(result: Result[Any]) -> int:
    return int(typing_cast(CursorResult[Any], result).rowcount)

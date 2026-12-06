# Cross-dialect SQL helpers. Use these instead of PostgreSQL-specific functions
# so the codebase works on both PostgreSQL (production) and SQLite (local/dev).

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from typing import cast as typing_cast  # sqlalchemy's cast is imported above for SQL expressions

from sqlalchemy import String, cast, func, inspect, literal_column, text
from sqlalchemy.engine import Connection, CursorResult, Result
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


# Older versions wrote ids into these tables through raw SQL with dashes, while SQLAlchemy stores
# and compares them without, so rows written that way became invisible to every query after an
# upgrade. The names below are constants, never user input.
_RAW_SQL_ID_COLUMNS = {
    "alert_rules": ("id", "org_id"),
    "alert_events": ("id", "rule_id", "org_id"),
    "recommendations": ("id", "org_id"),
    "metrics_hourly": ("id", "org_id"),
    "monthly_usage": ("id", "org_id"),
}


# Strips the dashes once, on SQLite only. OR IGNORE leaves a row alone if its dash-free form would
# collide with one that already exists, rather than failing startup. Returns the values changed.
def strip_dashes_from_legacy_sqlite_ids(conn: Connection) -> int:
    present = set(inspect(conn).get_table_names())
    changed = 0
    for table, columns in _RAW_SQL_ID_COLUMNS.items():
        if table not in present:
            continue
        for column in columns:
            result = conn.execute(
                text(
                    f"UPDATE OR IGNORE {table} SET {column} = replace({column}, '-', '') "
                    f"WHERE {column} LIKE '%-%'"
                )
            )
            changed += max(result.rowcount, 0)
    return changed

# Stats endpoint - monthly cost, event counts, historical spend.

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.database import IS_SQLITE, get_db
from app.db_compat import timestamp_bound
from app.deps import get_current_org_from_jwt
from app.models.event import Event
from app.models.organization import Organization

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stats", tags=["stats"])


def _month_start(now: datetime, back: int = 0) -> datetime:
    month = now.year * 12 + now.month - 1 - back
    return datetime(month // 12, month % 12 + 1, 1, tzinfo=UTC)


# Totals for runs inside [start, end). Read from the events themselves, so a new run shows at once
# and the figure is the same on SQLite and PostgreSQL; the monthly rollup table is only a cache
# that a daily job fills.
def _runs_between(
    db: Session, org: Organization, start: datetime | None, end: datetime | None
) -> dict[str, Any]:
    stmt = select(func.count(Event.id), func.coalesce(func.sum(Event.cost_usd), 0)).where(
        Event.org_id == org.id, Event.kind == "run"
    )
    if start:
        stmt = stmt.where(Event.timestamp >= timestamp_bound(start))
    if end:
        stmt = stmt.where(Event.timestamp < timestamp_bound(end))
    count, cost = db.execute(stmt).one()
    return {"event_count": int(count), "total_cost_usd": float(cost or 0)}


@router.get("/monthly")
def get_monthly_stats(
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Cost and run counts for this month and last month, the last 6 months, and all time."""
    now = datetime.now(UTC)
    try:
        months = [
            (_month_start(now, back), _month_start(now, back - 1)) for back in range(5, -1, -1)
        ]
        history = [
            {"month": start.strftime("%Y-%m"), **_runs_between(db, org, start, end)}
            for start, end in months
        ]
        return {
            "this_month": _runs_between(db, org, months[-1][0], None),
            "last_month": _runs_between(db, org, months[-2][0], months[-2][1]),
            "history": history,
            "all_time": _runs_between(db, org, None, None),
        }
    except Exception:
        db.rollback()
        logger.exception("[stats] Unexpected error fetching monthly stats for org %s", org.id)
        raise HTTPException(status_code=500, detail="Failed to load stats") from None


@router.get("/daily-cost")
def get_daily_cost(
    days: int = 30,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return daily cost totals for the last N days."""
    org_id = str(org.id)
    days = max(7, min(days, 90))

    if IS_SQLITE:
        from datetime import timedelta

        from sqlalchemy import func

        from app.models.event import Event

        try:
            cutoff = datetime.now(UTC) - timedelta(days=days)
            # strftime keeps the day as plain text; casting to DATE makes the ORM parse it back and fail.
            day = func.strftime("%Y-%m-%d", Event.timestamp)
            rows = (
                db.query(
                    day.label("day"),
                    func.coalesce(func.sum(Event.cost_usd), 0).label("cost"),
                    func.count(Event.id).label("runs"),
                )
                .filter(Event.org_id == org.id, Event.timestamp >= cutoff, Event.kind == "run")
                .group_by(day)
                .order_by(day)
                .all()
            )
            return [
                {"date": str(r.day), "cost_usd": float(r.cost), "runs": int(r.runs)} for r in rows
            ]
        except Exception as exc:
            logger.warning("[stats] SQLite daily-cost failed: %s", exc)
            return []

    try:
        pg_rows = db.execute(
            text("""
            SELECT
                DATE(timestamp AT TIME ZONE 'UTC') AS day,
                COALESCE(SUM(cost_usd), 0)         AS cost_usd,
                COUNT(*)                            AS runs
            FROM events
            WHERE org_id = :org_id
              AND timestamp >= NOW() - (:days || ' days')::interval
              AND kind = 'run'
            GROUP BY day
            ORDER BY day ASC
        """),
            {"org_id": org_id, "days": days},
        ).fetchall()
        return [
            {"date": str(r[0]), "cost_usd": float(r[1] or 0), "runs": int(r[2])} for r in pg_rows
        ]
    except Exception:
        db.rollback()
        return []


@router.get("/week-comparison")
def get_week_comparison(
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Current 7 days vs previous 7 days: error rate, cost, run count, avg duration."""
    org_id = str(org.id)

    if IS_SQLITE:
        import uuid as _uuid
        from datetime import timedelta

        from sqlalchemy import case, func

        from app.models.event import Event

        try:
            org_uuid = _uuid.UUID(org_id) if isinstance(org_id, str) else org_id
            cutoff_7d = datetime.now(UTC) - timedelta(days=7)
            cutoff_14d = datetime.now(UTC) - timedelta(days=14)
            cur = (
                db.query(
                    func.count(Event.id).label("runs"),
                    func.coalesce(func.sum(Event.cost_usd), 0).label("cost"),
                    func.avg(Event.duration_ms).label("duration_ms"),
                    func.avg(case((Event.status == "failed", 1.0), else_=0.0)).label("error_rate"),
                )
                .filter(Event.org_id == org_uuid, Event.timestamp >= cutoff_7d, Event.kind == "run")
                .one()
            )
            prev = (
                db.query(
                    func.count(Event.id).label("runs"),
                    func.coalesce(func.sum(Event.cost_usd), 0).label("cost"),
                    func.avg(Event.duration_ms).label("duration_ms"),
                    func.avg(case((Event.status == "failed", 1.0), else_=0.0)).label("error_rate"),
                )
                .filter(
                    Event.org_id == org_uuid,
                    Event.timestamp >= cutoff_14d,
                    Event.timestamp < cutoff_7d,
                    Event.kind == "run",
                )
                .one()
            )

            def pct(c: int | float | None, p: int | float | None) -> float | None:
                if not p:
                    return None
                return round(((float(c or 0) - float(p or 0)) / float(p)) * 100, 1)

            result = {
                "runs": {
                    "current": cur.runs,
                    "previous": prev.runs,
                    "pct_change": pct(cur.runs, prev.runs),
                },
                "cost_usd": {
                    "current": round(float(cur.cost), 6),
                    "previous": round(float(prev.cost), 6),
                    "pct_change": pct(cur.cost, prev.cost),
                },
                "error_rate": {
                    "current": round(float(cur.error_rate or 0) * 100, 2),
                    "previous": round(float(prev.error_rate or 0) * 100, 2),
                    "pct_change": None,
                },
                "duration_ms": {
                    "current": round(float(cur.duration_ms or 0), 1),
                    "previous": round(float(prev.duration_ms or 0), 1),
                    "pct_change": pct(cur.duration_ms, prev.duration_ms),
                },
            }
            return result
        except Exception as exc:
            logger.warning("[stats] SQLite week-comparison fallback: %s", exc)
            return {"runs": {}, "cost_usd": {}, "error_rate": {}, "duration_ms": {}}

    try:
        row = db.execute(
            text("""
            SELECT
                COUNT(*) FILTER (WHERE timestamp >= now() - INTERVAL '7 days')                                    AS cur_runs,
                COUNT(*) FILTER (WHERE timestamp >= now() - INTERVAL '14 days'
                                   AND timestamp <  now() - INTERVAL '7 days')                                    AS prev_runs,
                COALESCE(SUM(cost_usd) FILTER (WHERE timestamp >= now() - INTERVAL '7 days'), 0)                  AS cur_cost,
                COALESCE(SUM(cost_usd) FILTER (WHERE timestamp >= now() - INTERVAL '14 days'
                                               AND  timestamp <  now() - INTERVAL '7 days'), 0)                   AS prev_cost,
                AVG(CASE WHEN status = 'failed' AND timestamp >= now() - INTERVAL '7 days'
                         THEN 1.0 ELSE 0.0 END)                                                                   AS cur_error_rate,
                AVG(CASE WHEN status = 'failed'
                          AND timestamp >= now() - INTERVAL '14 days'
                          AND timestamp <  now() - INTERVAL '7 days'
                         THEN 1.0 ELSE 0.0 END)                                                                   AS prev_error_rate,
                AVG(duration_ms) FILTER (WHERE timestamp >= now() - INTERVAL '7 days')                            AS cur_duration_ms,
                AVG(duration_ms) FILTER (WHERE timestamp >= now() - INTERVAL '14 days'
                                           AND timestamp <  now() - INTERVAL '7 days')                            AS prev_duration_ms
            FROM events
            WHERE org_id = :org_id
              AND kind = 'run'
        """),
            {"org_id": org_id},
        ).one()

        def pct_change(cur: int | float | None, prev: int | float | None) -> float | None:
            if cur is None or prev is None or prev == 0:
                return None
            return round(((cur - prev) / prev) * 100, 1)

        result = {
            "current": {
                "runs": int(row[0] or 0),
                "cost": float(row[2] or 0),
                "error_rate": float(row[4] or 0),
                "duration_ms": float(row[6]) if row[6] is not None else None,
            },
            "previous": {
                "runs": int(row[1] or 0),
                "cost": float(row[3] or 0),
                "error_rate": float(row[5] or 0),
                "duration_ms": float(row[7]) if row[7] is not None else None,
            },
            "delta": {
                "runs_pct": pct_change(row[0] or 0, row[1] or 0),
                "cost_pct": pct_change(row[2] or 0, row[3] or 0),
                "error_rate_pct": pct_change(row[4] or 0, row[5] or 0),
                "duration_pct": pct_change(row[6], row[7]),
            },
        }
        return result
    except Exception:
        db.rollback()
        return {"current": {}, "previous": {}, "delta": {}}


# Interpolated into SQL as a column name, so it must stay an allowlist and never user input.
_DIMENSION_FIELDS = frozenset({"workflow_id", "skill_name", "toolset", "host_id"})


def _stats_by_dimension(
    field: str,
    window_hours: int,
    org: Organization,
    db: Session,
) -> dict[str, Any]:
    if field not in _DIMENSION_FIELDS:
        raise ValueError(f"unsupported stats dimension: {field!r}")
    org_id = str(org.id)
    try:
        if IS_SQLITE:
            import uuid as _uuid
            from datetime import timedelta

            from sqlalchemy import case, func

            from app.models.event import Event as _Event

            org_uuid = _uuid.UUID(org_id) if isinstance(org_id, str) else org_id
            cutoff = datetime.now(UTC) - timedelta(hours=window_hours)
            dim_col = getattr(_Event, field)
            rows = (
                db.query(
                    dim_col.label("dim"),
                    func.count(_Event.id).label("runs"),
                    func.coalesce(func.sum(_Event.cost_usd), 0).label("cost_usd"),
                    func.avg(_Event.duration_ms).label("avg_duration_ms"),
                    func.sum(case((_Event.status == "failed", 1), else_=0)).label("failed_runs"),
                )
                .filter(
                    _Event.org_id == org_uuid,
                    _Event.timestamp >= cutoff,
                    _Event.kind == "run",
                    dim_col.isnot(None),
                )
                .group_by(dim_col)
                .order_by(func.coalesce(func.sum(_Event.cost_usd), 0).desc())
                .limit(100)
                .all()
            )
            items = [
                {
                    "name": str(r.dim),
                    "runs": int(r.runs),
                    "cost_usd": float(r.cost_usd),
                    "avg_duration_ms": float(r.avg_duration_ms)
                    if r.avg_duration_ms is not None
                    else None,
                    "failed_runs": int(r.failed_runs),
                }
                for r in rows
            ]
        else:
            # field is always one of the four hardcoded values — safe to interpolate
            rows = db.execute(
                text(f"""
                SELECT {field} AS dim, COUNT(*) AS runs,
                       COALESCE(SUM(cost_usd),0) AS cost_usd,
                       AVG(duration_ms) AS avg_duration_ms,
                       COUNT(*) FILTER (WHERE status='failed') AS failed_runs
                FROM events
                WHERE org_id=:org_id
                  AND timestamp >= now() - (:wh * INTERVAL '1 hour')
                  AND {field} IS NOT NULL
                  AND kind = 'run'
                GROUP BY {field} ORDER BY cost_usd DESC LIMIT 100
            """),
                {"org_id": org_id, "wh": window_hours},
            ).fetchall()
            items = [
                {
                    "name": str(r[0]),
                    "runs": int(r[1]),
                    "cost_usd": float(r[2]),
                    "avg_duration_ms": float(r[3]) if r[3] is not None else None,
                    "failed_runs": int(r[4]),
                }
                for r in rows
            ]
        return {"dimension_name": field, "window_hours": window_hours, "items": items}
    except Exception:
        db.rollback()
        logger.exception("[stats] by-%s failed for org %s", field, org_id)
        return {"dimension_name": field, "window_hours": window_hours, "items": []}


@router.get("/by-workflow")
def get_stats_by_workflow(
    window_hours: int = Query(default=24, ge=1, le=720),
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _stats_by_dimension("workflow_id", window_hours, org, db)


@router.get("/by-skill")
def get_stats_by_skill(
    window_hours: int = Query(default=24, ge=1, le=720),
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _stats_by_dimension("skill_name", window_hours, org, db)


@router.get("/by-toolset")
def get_stats_by_toolset(
    window_hours: int = Query(default=24, ge=1, le=720),
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _stats_by_dimension("toolset", window_hours, org, db)


@router.get("/by-host")
def get_stats_by_host(
    window_hours: int = Query(default=24, ge=1, le=720),
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _stats_by_dimension("host_id", window_hours, org, db)

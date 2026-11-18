"""
SLO (Service Level Objective) endpoint - ingest pipeline health and run quality metrics.
Returns aggregate statistics for a configurable look-back window (default 24 h).

Works on PostgreSQL and SQLite. SQLite has no PERCENTILE_CONT, so there the percentiles are
computed in Python with the same linear interpolation.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import IS_SQLITE, get_db
from app.db_compat import hour_cutoff, id_param, json_sql_extract, json_sql_not_eq, timestamp_cutoff
from app.deps import get_current_org_from_jwt
from app.models.organization import Organization

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/slo", tags=["slo"])


def _percentile(values: list[float], q: float) -> float | None:
    """Linear-interpolated percentile (same as PostgreSQL PERCENTILE_CONT)."""
    if not values:
        return None
    ordered = sorted(values)
    pos = q * (len(ordered) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def _as_datetime(value: object) -> datetime | None:
    """MAX(timestamp) is a datetime on PostgreSQL and text on SQLite."""
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace(" ", "T"))


def _iso(value: object) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


@router.get("")
def get_slo(
    window_hours: int = Query(default=24, ge=1, le=720),
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Ingest pipeline health and run quality metrics for the given look-back window.

    window_hours - look-back window in hours (1-720, default 24).
    """
    org_id = id_param(org.id)
    trend_hours = min(window_hours, 24)
    p = {
        "org_id": org_id,
        "cutoff": timestamp_cutoff(hours=window_hours),
        "trend_cutoff": timestamp_cutoff(hours=trend_hours),
        "hour_cutoff": hour_cutoff(window_hours),
    }
    not_summary = json_sql_not_eq("run_metadata", "event_name", "session_metrics")
    event_name = json_sql_extract("run_metadata", "event_name")

    try:
        if IS_SQLITE:
            pct_sql = "NULL AS p50_ms, NULL AS p95_ms, NULL AS p99_ms,"
            hour_expr = "strftime('%Y-%m-%dT%H:00:00', timestamp)"
        else:
            pct_sql = """
                PERCENTILE_CONT(0.5)  WITHIN GROUP (ORDER BY duration_ms)
                    FILTER (WHERE duration_ms IS NOT NULL AND duration_ms > 0)                    AS p50_ms,
                PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)
                    FILTER (WHERE duration_ms IS NOT NULL AND duration_ms > 0)                    AS p95_ms,
                PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY duration_ms)
                    FILTER (WHERE duration_ms IS NOT NULL AND duration_ms > 0)                    AS p99_ms,"""
            hour_expr = "date_trunc('hour', timestamp)"

        core = list(
            db.execute(
                text(f"""
            SELECT
                COUNT(*)                                                                          AS total_runs,
                SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END)                               AS success_runs,
                SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END)                                AS failed_runs,
                SUM(CASE WHEN status NOT IN ('success', 'failed') THEN 1 ELSE 0 END)              AS other_runs,
                MAX(timestamp)                                                                    AS latest_event_at,
                COUNT(DISTINCT agent_id)                                                          AS agents_active,
                {pct_sql}
                AVG(CASE WHEN duration_ms IS NOT NULL AND duration_ms > 0 THEN duration_ms END)   AS avg_ms,
                COALESCE(SUM(cost_usd), 0)                                                        AS total_cost_usd,
                AVG(CASE WHEN cost_usd IS NOT NULL AND cost_usd > 0 THEN cost_usd END)            AS avg_cost_usd
            FROM events
            WHERE org_id       = :org_id
              AND timestamp    >= :cutoff
              AND {not_summary}
        """),
                p,
            ).one()
        )

        if IS_SQLITE:
            durations = [
                float(r[0])
                for r in db.execute(
                    text(f"""
                    SELECT duration_ms FROM events
                    WHERE org_id = :org_id AND timestamp >= :cutoff
                      AND duration_ms IS NOT NULL AND duration_ms > 0
                      AND {not_summary}
                """),
                    p,
                ).fetchall()
            ]
            core[6] = _percentile(durations, 0.50)
            core[7] = _percentile(durations, 0.95)
            core[8] = _percentile(durations, 0.99)

        agents_total_row = db.execute(
            text("""
            SELECT COUNT(DISTINCT agent_id) FROM events WHERE org_id = :org_id
        """),
            {"org_id": org_id},
        ).fetchone()

        error_rows = db.execute(
            text(f"""
            SELECT error_message, COUNT(*) AS cnt
            FROM events
            WHERE org_id        = :org_id
              AND timestamp     >= :cutoff
              AND error_message IS NOT NULL
              AND error_message != ''
              AND {not_summary}
            GROUP BY error_message
            ORDER BY cnt DESC
            LIMIT 5
        """),
            p,
        ).fetchall()

        trend_rows = db.execute(
            text(f"""
            SELECT
                {hour_expr}                                                   AS hour,
                COUNT(*)                                                      AS total,
                SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END)           AS successes
            FROM events
            WHERE org_id    = :org_id
              AND timestamp >= :trend_cutoff
              AND {not_summary}
            GROUP BY 1
            ORDER BY 1 ASC
        """),
            p,
        ).fetchall()

        total = int(core[0] or 0)
        successes = int(core[1] or 0)
        failures = int(core[2] or 0)
        others = int(core[3] or 0)
        latest_at = _as_datetime(core[4])
        now_utc = datetime.now(tz=UTC)

        success_rate = round(successes / total, 4) if total > 0 else None
        error_rate = round(failures / total, 4) if total > 0 else None

        freshness_seconds = None
        if latest_at is not None:
            if latest_at.tzinfo is None:
                latest_at = latest_at.replace(tzinfo=UTC)
            freshness_seconds = int((now_utc - latest_at).total_seconds())

        # --- pipeline: freshness (event timestamp minus the client's own ts) ---
        fresh = None
        try:
            if IS_SQLITE:
                rows = db.execute(
                    text(f"""
                    SELECT
                      MAX(0, (julianday(timestamp) - 2440587.5) * 86400000.0
                             - CAST(json_extract(run_metadata, '$.ts') AS REAL)) AS freshness_ms,
                      CASE WHEN COALESCE({event_name}, '') IN ('agent_end', 'session_metrics')
                           THEN 'summary' ELSE 'activity' END AS cls
                    FROM events
                    WHERE org_id = :org_id
                      AND timestamp >= :cutoff
                      AND json_extract(run_metadata, '$.ts') IS NOT NULL
                      AND COALESCE({event_name}, '') NOT LIKE 'audit_%'
                """),
                    p,
                ).fetchall()
                activity = [float(r[0]) for r in rows if r[1] == "activity"]
                summary = [float(r[0]) for r in rows if r[1] == "summary"]
                fresh = (
                    _percentile(activity, 0.5),
                    _percentile(activity, 0.99),
                    _percentile(summary, 0.99),
                )
            else:
                fresh = db.execute(
                    text("""
                    SELECT
                      PERCENTILE_CONT(0.5)  WITHIN GROUP (ORDER BY freshness_ms) FILTER (WHERE cls = 'activity') AS p50_activity_ms,
                      PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY freshness_ms) FILTER (WHERE cls = 'activity') AS p99_activity_ms,
                      PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY freshness_ms) FILTER (WHERE cls = 'summary')  AS p99_summary_ms
                    FROM (
                      SELECT
                        GREATEST(0, EXTRACT(EPOCH FROM timestamp) * 1000 - (run_metadata->>'ts')::bigint) AS freshness_ms,
                        CASE WHEN COALESCE(run_metadata->>'event_name','') IN ('agent_end','session_metrics') THEN 'summary' ELSE 'activity' END AS cls
                      FROM events
                      WHERE org_id = :org_id
                        AND timestamp >= :cutoff
                        AND run_metadata->>'ts' IS NOT NULL
                        AND COALESCE(run_metadata->>'event_name','') NOT LIKE 'audit_%'
                    ) sub
                """),
                    p,
                ).fetchone()
        except Exception:
            db.rollback()
            fresh = None

        # --- pipeline: audit counts ---
        audit = None
        try:
            recovered = (
                "CAST(json_extract(run_metadata, '$.metadata.recovered_count') AS INTEGER)"
                if IS_SQLITE
                else "(run_metadata->'metadata'->>'recovered_count')::int"
            )
            audit = db.execute(
                text(f"""
                SELECT
                  SUM(CASE WHEN {event_name} = 'audit_access_denied' THEN 1 ELSE 0 END)   AS access_denied_count,
                  COALESCE(SUM(CASE WHEN {event_name} = 'audit_wal_recovery'
                    THEN COALESCE({recovered}, 0) ELSE 0 END), 0) AS wal_recovered_count,
                  SUM(CASE WHEN {event_name} = 'audit_dlq_alert' THEN 1 ELSE 0 END)        AS dlq_alert_count,
                  SUM(CASE WHEN {event_name} = 'audit_redaction_change' THEN 1 ELSE 0 END) AS redaction_changes
                FROM events
                WHERE org_id = :org_id AND timestamp >= :cutoff
            """),
                p,
            ).fetchone()
        except Exception:
            db.rollback()
            audit = None

        # --- pipeline: duplicate count ---
        dup_count = 0
        try:
            dup_row = db.execute(
                text("""
                SELECT COALESCE(SUM(duplicate_count), 0) FROM metrics_hourly
                WHERE org_id = :org_id AND hour >= :hour_cutoff
            """),
                p,
            ).fetchone()
            dup_count = int(dup_row[0] or 0) if dup_row else 0
        except Exception:
            db.rollback()
            dup_count = 0

        result = {
            "window_hours": window_hours,
            "generated_at": now_utc.isoformat(),
            "runs": {
                "total": total,
                "success": successes,
                "failed": failures,
                "other": others,
                "success_rate": success_rate,
                "error_rate": error_rate,
            },
            "freshness": {
                "latest_event_at": latest_at.isoformat() if latest_at else None,
                "age_seconds": freshness_seconds,
                "agents_active": int(core[5] or 0),
                "agents_total": int(agents_total_row[0] or 0) if agents_total_row else 0,
            },
            "latency": {
                "p50_ms": round(float(core[6]), 1) if core[6] is not None else None,
                "p95_ms": round(float(core[7]), 1) if core[7] is not None else None,
                "p99_ms": round(float(core[8]), 1) if core[8] is not None else None,
                "avg_ms": round(float(core[9]), 1) if core[9] is not None else None,
            },
            "cost": {
                "total_usd": round(float(core[10]), 6),
                "avg_per_run_usd": round(float(core[11]), 6) if core[11] is not None else None,
            },
            "top_errors": [{"message": row[0], "count": int(row[1])} for row in error_rows],
            "trend": [
                {
                    "hour": _iso(row[0]),
                    "total": int(row[1]),
                    "successes": int(row[2] or 0),
                    "success_rate": round(int(row[2] or 0) / int(row[1]), 4)
                    if int(row[1]) > 0
                    else None,
                }
                for row in trend_rows
            ],
        }
        result["pipeline"] = {
            "ingest": {
                "access_denied_count": int(audit[0] or 0) if audit else 0,
                "wal_recovered_count": int(audit[1] or 0) if audit else 0,
                "dlq_alert_count": int(audit[2] or 0) if audit else 0,
                "redaction_changes": int(audit[3] or 0) if audit else 0,
                "duplicate_count": int(dup_count or 0),
                "ingest_success_rate": round(1.0 - (int(audit[0] or 0) / max(total, 1)), 6)
                if (total > 0 and audit)
                else None,
            },
            "freshness": {
                "p50_activity_ms": round(float(fresh[0]), 1)
                if fresh and fresh[0] is not None
                else None,
                "p99_activity_ms": round(float(fresh[1]), 1)
                if fresh and fresh[1] is not None
                else None,
                "p99_summary_ms": round(float(fresh[2]), 1)
                if fresh and fresh[2] is not None
                else None,
                "slo_activity_met": (float(fresh[1]) <= 5000)
                if fresh and fresh[1] is not None
                else None,
                "slo_summary_met": (float(fresh[2]) <= 30000)
                if fresh and fresh[2] is not None
                else None,
            },
        }
        return result

    except Exception:
        db.rollback()
        logger.exception("[slo] Unexpected error for org %s", org_id)
        raise HTTPException(status_code=500, detail="Failed to load SLO data") from None

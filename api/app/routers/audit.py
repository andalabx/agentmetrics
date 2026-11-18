"""
Security audit stream - surfaces redaction policy usage across agent runs.

Useful for compliance review: shows which policy versions are active, flags
any runs collected under debug mode (full data exposure), and reports
platform/agent coverage.
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.db_compat import id_param, json_sql_extract, timestamp_cutoff
from app.deps import get_current_org_from_jwt
from app.models.organization import Organization

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/audit", tags=["audit"])


def _iso(value: object) -> str | None:
    """Timestamps are datetimes on PostgreSQL and text on SQLite."""
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


@router.get("")
def get_audit_stream(
    window_hours: int = Query(default=168, ge=1, le=2160),  # default 7 days
    agent_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Security audit stream for redaction policy usage.

    Returns a summary of redaction policy versions, platform distribution,
    and a list of recent runs flagged for security review (debug mode, missing
    policy version, or unknown platform).

    window_hours - look-back window in hours (1-2160, default 168 = 7 days).
    agent_id    - filter to a specific agent (optional).
    limit       - max number of flagged events to return (1-1000, default 100).
    """
    org_id = id_param(org.id)
    try:
        # agent_filter interpolates only the hardcoded string "AND agent_id = :agent_id"
        # or "". The actual agent_id value always travels through a bind parameter.
        agent_filter = "AND agent_id = :agent_id" if agent_id else ""
        agent_params: dict[str, Any] = {
            "org_id": org_id,
            "cutoff": timestamp_cutoff(hours=window_hours),
        }
        if agent_id:
            agent_params["agent_id"] = agent_id

        policy = json_sql_extract("run_metadata", "redaction_policy_version")
        platform = json_sql_extract("run_metadata", "platform")
        event_name = json_sql_extract("run_metadata", "event_name")

        policy_rows = db.execute(
            text(f"""
            SELECT
                COALESCE({policy}, 'unknown') AS policy_version,
                COUNT(*)                      AS cnt
            FROM events
            WHERE org_id   = :org_id
              AND timestamp >= :cutoff
              AND kind = 'run'
              {agent_filter}
            GROUP BY policy_version
            ORDER BY cnt DESC
        """),
            agent_params,
        ).fetchall()

        platform_rows = db.execute(
            text(f"""
            SELECT
                COALESCE({platform}, 'unknown') AS platform,
                COUNT(*)                        AS cnt
            FROM events
            WHERE org_id   = :org_id
              AND timestamp >= :cutoff
              AND kind = 'run'
              {agent_filter}
            GROUP BY platform
            ORDER BY cnt DESC
        """),
            agent_params,
        ).fetchall()

        # Flags: debug mode (data exposure risk), no policy version (unversioned
        # clients), or unknown platform (possible unmanaged integration).
        flagged_rows = db.execute(
            text(f"""
            SELECT
                trace_id,
                agent_id,
                timestamp,
                {policy}     AS policy_version,
                {platform}   AS platform,
                {event_name} AS event_name,
                CASE
                    WHEN {policy} LIKE '%-debug'
                        THEN 'debug_mode'
                    WHEN {policy} IS NULL
                        THEN 'no_policy_version'
                    ELSE 'unknown_platform'
                END AS flag_reason
            FROM events
            WHERE org_id   = :org_id
              AND timestamp >= :cutoff
              AND kind = 'run'
              {agent_filter}
              AND (
                  {policy} LIKE '%-debug'
                  OR {policy} IS NULL
                  OR {platform} IS NULL
              )
            ORDER BY timestamp DESC
            LIMIT :limit
        """),
            {**agent_params, "limit": limit},
        ).fetchall()

        totals_row = db.execute(
            text(f"""
            SELECT
                COUNT(*)                                                                      AS total,
                SUM(CASE WHEN {policy} LIKE '%-debug' THEN 1 ELSE 0 END)                      AS debug_count,
                SUM(CASE WHEN {policy} IS NULL THEN 1 ELSE 0 END)                             AS no_policy_count,
                COUNT(DISTINCT agent_id)                                                      AS agent_count
            FROM events
            WHERE org_id   = :org_id
              AND timestamp >= :cutoff
              AND kind = 'run'
              {agent_filter}
        """),
            agent_params,
        ).one()

        result = {
            "window_hours": window_hours,
            "agent_filter": agent_id,
            "summary": {
                "total_runs": int(totals_row[0] or 0),
                "debug_runs": int(totals_row[1] or 0),
                "no_policy_runs": int(totals_row[2] or 0),
                "agents_covered": int(totals_row[3] or 0),
            },
            "policy_versions": {row[0]: int(row[1]) for row in policy_rows},
            "platforms": {row[0]: int(row[1]) for row in platform_rows},
            "flagged_events": [
                {
                    "trace_id": row[0],
                    "agent_id": row[1],
                    "timestamp": _iso(row[2]),
                    "policy_version": row[3],
                    "platform": row[4],
                    "event_name": row[5],
                    "flag_reason": row[6],
                }
                for row in flagged_rows
            ],
        }
        return result

    except Exception:
        db.rollback()
        logger.exception("[audit] Unexpected error for org %s", org_id)
        raise HTTPException(status_code=500, detail="Failed to load audit data") from None

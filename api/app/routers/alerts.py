"""
Alert rules CRUD + manual fire endpoint.
Alert evaluation runs in the background via the aggregation job.
"""

import uuid
from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.db_compat import id_param, rowcount
from app.deps import get_current_org_from_jwt
from app.models.organization import Organization
from app.schemas.agent import AlertRule, AlertRuleCreate, AlertRulePatch
from app.services import audit_log

router = APIRouter(prefix="/alerts", tags=["alerts"])


def _to_rule(row: Mapping[Any, Any] | None) -> AlertRule:
    """PostgreSQL returns uuid columns as UUID objects, SQLite as text; the schema wants a str id."""
    if row is None:
        raise HTTPException(status_code=404, detail="Alert rule not found")
    data = dict(row)
    data["id"] = str(data["id"])
    return AlertRule(**data)


@router.get("", response_model=list[AlertRule])
def list_alert_rules(
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> list[AlertRule]:
    from app.hooks import _provision_default_alert_rules

    _provision_default_alert_rules(str(org.id), db)

    rows = (
        db.execute(
            text("SELECT * FROM alert_rules WHERE org_id = :org_id ORDER BY created_at ASC"),
            {"org_id": id_param(org.id)},
        )
        .mappings()
        .all()
    )
    return [_to_rule(r) for r in rows]


@router.post("", response_model=AlertRule, status_code=201)
def create_alert_rule(
    request: Request,
    body: AlertRuleCreate,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> AlertRule:
    valid_metrics = {"error_rate", "cost_usd", "duration_ms", "run_count", "loop_count"}
    valid_operators = {"gt", "lt", "gte", "lte"}
    if body.metric not in valid_metrics:
        raise HTTPException(status_code=422, detail=f"metric must be one of {valid_metrics}")
    if body.operator not in valid_operators:
        raise HTTPException(status_code=422, detail=f"operator must be one of {valid_operators}")

    rule_id = id_param(uuid.uuid4())
    db.execute(
        text("""
            INSERT INTO alert_rules
                (id, org_id, agent_id, name, metric, operator, threshold,
                 window_minutes, notify_email, enabled)
            VALUES
                (:id, :org_id, :agent_id, :name, :metric, :operator, :threshold,
                 :window_minutes, :notify_email, :enabled)
        """),
        {
            "id": rule_id,
            "org_id": id_param(org.id),
            "agent_id": body.agent_id,
            "name": body.name,
            "metric": body.metric,
            "operator": body.operator,
            "threshold": body.threshold,
            "window_minutes": body.window_minutes,
            "notify_email": body.notify_email,
            "enabled": True,
        },
    )
    audit_log.record(
        db,
        org,
        "alert_rule.created",
        "alert_rule",
        rule_id,
        {"name": body.name, "metric": body.metric, "threshold": body.threshold},
        request,
    )
    db.commit()

    row = (
        db.execute(
            text("SELECT * FROM alert_rules WHERE id = :id"),
            {"id": rule_id},
        )
        .mappings()
        .first()
    )
    return _to_rule(row)


@router.patch("/{rule_id}", response_model=AlertRule)
def update_alert_rule(
    request: Request,
    rule_id: str,
    body: AlertRulePatch,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> AlertRule:
    try:
        rule_id = id_param(rule_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid rule_id") from None

    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=422, detail="No valid fields to update")

    # Column name is safe - comes from Pydantic model field names, not user input
    _SAFE_COLS = {"name", "threshold", "window_minutes", "notify_email", "enabled"}
    set_clause = ", ".join(f"{k} = :{k}" for k in updates if k in _SAFE_COLS)
    params = {k: v for k, v in updates.items() if k in _SAFE_COLS}
    params["rule_id"] = rule_id
    params["org_id"] = id_param(org.id)

    result = db.execute(
        text(f"UPDATE alert_rules SET {set_clause} WHERE id = :rule_id AND org_id = :org_id"),
        params,
    )
    if rowcount(result):
        audit_log.record(
            db,
            org,
            "alert_rule.updated",
            "alert_rule",
            rule_id,
            {"fields": sorted(k for k in params if k not in ("rule_id", "org_id"))},
            request,
        )
    db.commit()
    if rowcount(result) == 0:
        raise HTTPException(status_code=404, detail="Alert rule not found")

    row = (
        db.execute(
            text("SELECT * FROM alert_rules WHERE id = :id"),
            {"id": rule_id},
        )
        .mappings()
        .first()
    )
    return _to_rule(row)


@router.delete("/{rule_id}", status_code=204)
def delete_alert_rule(
    request: Request,
    rule_id: str,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> None:
    try:
        rule_id = id_param(rule_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid rule_id") from None
    result = db.execute(
        text("DELETE FROM alert_rules WHERE id = :id AND org_id = :org_id"),
        {"id": rule_id, "org_id": id_param(org.id)},
    )
    if rowcount(result):
        audit_log.record(db, org, "alert_rule.deleted", "alert_rule", rule_id, None, request)
    db.commit()
    if rowcount(result) == 0:
        raise HTTPException(status_code=404, detail="Alert rule not found")


@router.get("/history", response_model=list[dict[str, Any]])
def get_alert_history(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return recent fired alert events with rule context."""
    try:
        rows = (
            db.execute(
                text("""
            SELECT
                ae.id,
                ae.rule_id,
                ae.value,
                ae.notified,
                ae.fired_at,
                COALESCE(r.name,         '[Deleted rule]') AS rule_name,
                COALESCE(r.metric,       'unknown')        AS metric,
                COALESCE(r.operator,     'gt')             AS operator,
                COALESCE(r.threshold,    0)                AS threshold,
                r.agent_id,
                COALESCE(r.window_minutes, 60)             AS window_minutes
            FROM alert_events ae
            LEFT JOIN alert_rules r ON r.id = ae.rule_id
            WHERE ae.org_id = :org_id
            ORDER BY ae.fired_at DESC
            LIMIT :limit OFFSET :offset
        """),
                {"org_id": id_param(org.id), "limit": limit, "offset": offset},
            )
            .mappings()
            .all()
        )

        return [dict(r) for r in rows]
    except Exception:
        return []

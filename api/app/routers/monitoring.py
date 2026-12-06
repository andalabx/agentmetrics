# Agent-down monitoring: heartbeats, and the per-agent silence alert settings.

import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.rate_limit import check_rate_limit
from app.database import get_db
from app.deps import get_current_org_from_api_key
from app.models.monitoring import AgentMonitoring
from app.models.organization import Organization
from app.services import audit_log, monitoring_service

router = APIRouter(tags=["monitoring"])

_AGENT_ID = re.compile(r"^[\w.:@/\- ]{1,255}$")


class Heartbeat(BaseModel):
    agent_id: str = Field(min_length=1, max_length=255)
    # "running" while alive; "stopped" when shutting down on purpose, so it is not an outage.
    state: Literal["running", "stopped"] = "running"

    @field_validator("agent_id")
    @classmethod
    def _valid_agent_id(cls, v: str) -> str:
        if not _AGENT_ID.match(v):
            raise ValueError("agent_id contains unsupported characters")
        return v


class MonitoringPatch(BaseModel):
    enabled: bool | None = None
    mode: Literal["fixed", "learned"] | None = None
    threshold_minutes: int | None = Field(
        default=None,
        ge=monitoring_service.MIN_THRESHOLD_MINUTES,
        le=monitoring_service.MAX_THRESHOLD_MINUTES,
    )


@router.post("/heartbeat", status_code=204)
def heartbeat(
    body: Heartbeat,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> None:
    # A heartbeat every few seconds is a client bug; the cap is far above any sane interval.
    check_rate_limit(f"heartbeat:{org.id}", limit=600)
    monitoring_service.record_heartbeat(db, org.id, body.agent_id, body.state)
    db.commit()


@router.get("/monitoring")
def list_monitoring(
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ids = db.scalars(select(AgentMonitoring.agent_id).where(AgentMonitoring.org_id == org.id)).all()
    return {"agents": [monitoring_service.describe(db, org.id, a) for a in sorted(ids)]}


@router.get("/agents/{agent_id}/monitoring")
def get_monitoring(
    agent_id: str,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return monitoring_service.describe(db, org.id, agent_id)


@router.patch("/agents/{agent_id}/monitoring")
def update_monitoring(
    agent_id: str,
    body: MonitoringPatch,
    request: Request,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = monitoring_service.get_or_create(db, org.id, agent_id)
    changed: list[str] = []
    for field in ("enabled", "mode", "threshold_minutes"):
        value = getattr(body, field)
        if value is not None:
            setattr(row, field, value)
            changed.append(field)
    audit_log.record(
        db, org, "agent.monitoring_updated", "agent", agent_id, {"fields": changed}, request
    )
    db.commit()
    return monitoring_service.describe(db, org.id, agent_id)

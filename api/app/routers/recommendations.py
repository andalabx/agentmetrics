import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.db_compat import id_param
from app.deps import get_current_org_from_jwt
from app.models.organization import Organization
from app.schemas.agent import Recommendation
from app.services import recommendation_service as service

router = APIRouter(prefix="/recommendations", tags=["recommendations"])


class StatusUpdate(BaseModel):
    status: str  # open | in_progress | snoozed | dismissed
    snooze_days: int = service.SNOOZE_DAYS


class Settings(BaseModel):
    notify: bool


class Applied(BaseModel):
    message: str
    recommendation: Recommendation


def _parse_id(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(id_param(value)))
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid recommendation id") from None


@router.get("", response_model=list[Recommendation])
def get_recommendations(
    agent_id: str | None = None,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> list[Recommendation]:
    """Every recommendation, newest findings included. Checked again when the last check is over an hour old."""
    service.refresh(db, org)
    recs = service.list_all(db, org.id)
    return [r for r in recs if agent_id is None or r.agent_id == agent_id]


@router.get("/settings", response_model=Settings)
def get_settings(org: Organization = Depends(get_current_org_from_jwt)) -> Settings:
    return Settings(notify=service.notify_enabled(org))


@router.patch("/settings", response_model=Settings)
def update_settings(
    body: Settings,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> Settings:
    service.set_notify(db, org, body.notify)
    return Settings(notify=service.notify_enabled(org))


@router.get("/{recommendation_id}", response_model=Recommendation)
def get_recommendation(
    recommendation_id: str,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> Recommendation:
    service.refresh(db, org)
    row = service.get_row(db, org.id, _parse_id(recommendation_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Recommendation not found")
    return service.to_schema(row)


@router.patch("/{recommendation_id}", response_model=dict[str, str])
def update_recommendation_status(
    recommendation_id: str,
    body: StatusUpdate,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Open, mark in progress, snooze for a number of days, or dismiss a recommendation."""
    allowed = {"open", "in_progress", "snoozed", "dismissed"}
    if body.status not in allowed:
        raise HTTPException(status_code=422, detail=f"status must be one of {sorted(allowed)}")
    if not 1 <= body.snooze_days <= 90:
        raise HTTPException(status_code=422, detail="snooze_days must be from 1 to 90")
    row = service.get_row(db, org.id, _parse_id(recommendation_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Recommendation not found")
    service.set_status(db, row, body.status, days=body.snooze_days)
    return {"id": recommendation_id, "status": body.status}


@router.post("/{recommendation_id}/apply", response_model=Applied)
def apply_recommendation(
    recommendation_id: str,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> Applied:
    """Do what the recommendation's button says, for the kinds that can be done in one click."""
    row = service.get_row(db, org.id, _parse_id(recommendation_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Recommendation not found")
    message = service.apply(db, org, row)
    if message is None:
        raise HTTPException(status_code=422, detail="This recommendation has no one-click action")
    return Applied(message=message, recommendation=service.to_schema(row))

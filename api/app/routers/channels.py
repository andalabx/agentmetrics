"""Notification channels: where fired alerts are delivered."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.rate_limit import check_rate_limit
from app.database import get_db
from app.deps import get_current_org_from_jwt
from app.models.channels import NotificationChannel
from app.models.organization import Organization
from app.services import audit_log, notifiers
from app.services.notification_service import MAX_CHANNELS_PER_ORG, deliver, to_public
from app.services.notifiers import NotifyError

router = APIRouter(prefix="/channels", tags=["channels"])

ChannelType = Literal["slack", "discord", "telegram", "email"]


class ChannelCreate(BaseModel):
    type: ChannelType
    name: str = Field(min_length=1, max_length=100)
    config: dict[str, Any]


class ChannelPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    enabled: bool | None = None
    # Merged over the stored config, so a secret that is not resent keeps its current value.
    config: dict[str, Any] | None = None


def _validated(channel_type: str, config: dict[str, Any]) -> dict[str, Any]:
    if channel_type == "email" and not notifiers.email_available():
        raise HTTPException(
            status_code=400,
            detail="Email is not set up on this server. Set AGENTMETRICS_SMTP_HOST (see the self-hosting guide).",
        )
    try:
        return notifiers.validate_config(channel_type, config)
    except NotifyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _get(db: Session, org: Organization, channel_id: str) -> NotificationChannel:
    try:
        cid = uuid.UUID(channel_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Channel not found") from None
    channel = db.scalar(
        select(NotificationChannel).where(
            NotificationChannel.id == cid, NotificationChannel.org_id == org.id
        )
    )
    if channel is None:
        raise HTTPException(status_code=404, detail="Channel not found")
    return channel


@router.get("")
def list_channels(
    org: Organization = Depends(get_current_org_from_jwt), db: Session = Depends(get_db)
) -> dict[str, Any]:
    channels = db.scalars(
        select(NotificationChannel)
        .where(NotificationChannel.org_id == org.id)
        .order_by(NotificationChannel.created_at)
    ).all()
    return {
        "channels": [to_public(c) for c in channels],
        # The UI greys out email when the server has no SMTP settings.
        "available": {
            t: (t != "email" or notifiers.email_available()) for t in notifiers.CHANNEL_TYPES
        },
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_channel(
    request: Request,
    body: ChannelCreate,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    count = db.scalar(
        select(func.count())
        .select_from(NotificationChannel)
        .where(NotificationChannel.org_id == org.id)
    )
    if (count or 0) >= MAX_CHANNELS_PER_ORG:
        raise HTTPException(status_code=409, detail=f"At most {MAX_CHANNELS_PER_ORG} channels")
    channel = NotificationChannel(
        org_id=org.id,
        type=body.type,
        name=body.name.strip(),
        config=_validated(body.type, body.config),
    )
    db.add(channel)
    db.flush()
    # The target is a secret; the log records that a channel exists, not where it points.
    audit_log.record(
        db,
        org,
        "channel.created",
        "channel",
        str(channel.id),
        {"type": body.type, "name": channel.name},
        request,
    )
    db.commit()
    db.refresh(channel)
    return to_public(channel)


@router.patch("/{channel_id}")
def update_channel(
    request: Request,
    channel_id: str,
    body: ChannelPatch,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    channel = _get(db, org, channel_id)
    changed: list[str] = []
    if body.name is not None:
        channel.name = body.name.strip()
        changed.append("name")
    if body.enabled is not None:
        channel.enabled = body.enabled
        changed.append("enabled")
    if body.config is not None:
        channel.config = _validated(channel.type, {**channel.config, **body.config})
        changed.append("config")
    audit_log.record(
        db, org, "channel.updated", "channel", str(channel.id), {"fields": changed}, request
    )
    db.commit()
    db.refresh(channel)
    return to_public(channel)


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(
    request: Request,
    channel_id: str,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> Response:
    channel = _get(db, org, channel_id)
    audit_log.record(
        db,
        org,
        "channel.deleted",
        "channel",
        str(channel.id),
        {"type": channel.type, "name": channel.name},
        request,
    )
    db.delete(channel)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{channel_id}/test")
def test_channel(
    request: Request,
    channel_id: str,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Send a sample alert to one channel so the user can see it arrive."""
    check_rate_limit(f"channel-test:{org.id}", limit=10)
    channel = _get(db, org, channel_id)
    error = deliver(db, channel, notifiers.test_message())
    audit_log.record(
        db, org, "channel.tested", "channel", str(channel.id), {"ok": error is None}, request
    )
    db.commit()
    return {"ok": error is None, "error": error}

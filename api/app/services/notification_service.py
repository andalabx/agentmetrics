# Which channels get an alert, and what happened when we tried to reach them.

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.channels import NotificationChannel
from app.models.organization import Organization
from app.services import notifiers
from app.services.notifiers import AlertMessage, NotifyError

logger = logging.getLogger(__name__)

MAX_CHANNELS_PER_ORG = 20


# ISO time marked as UTC. SQLite hands timestamps back without a zone, and a browser would
# read an unmarked time as local.
def _utc_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


# The channel as the API returns it: secrets masked, delivery status included.
def to_public(channel: NotificationChannel) -> dict[str, Any]:
    return {
        "id": str(channel.id),
        "type": channel.type,
        "name": channel.name,
        "config": notifiers.mask_config(channel.type, channel.config),
        "enabled": channel.enabled,
        "last_status": channel.last_status,
        "last_error": channel.last_error,
        "last_sent_at": _utc_iso(channel.last_sent_at),
    }


# One delivery attempt. Returns the error text, or None on success. Touches no database.
def _attempt(channel_type: str, config: dict[str, Any], message: AlertMessage) -> str | None:
    try:
        notifiers.send(channel_type, config, message)
    except NotifyError as exc:
        return str(exc)
    except Exception as exc:
        # A bug in one sender must not stop the other channels from being tried.
        logger.exception("[notify] unexpected failure sending to %s channel", channel_type)
        return f"Unexpected error ({type(exc).__name__})"
    return None


def _record(channel: NotificationChannel, error: str | None) -> None:
    channel.last_status = "error" if error else "ok"
    channel.last_error = error[:500] if error else None
    channel.last_sent_at = datetime.now(UTC)
    if error:
        logger.warning("[notify] %s channel %s failed: %s", channel.type, channel.id, error)


# Send to one channel and record the outcome. Returns the error text, or None on success.
#
# The caller commits.
def deliver(db: Session, channel: NotificationChannel, message: AlertMessage) -> str | None:
    error = _attempt(channel.type, dict(channel.config), message)
    _record(channel, error)
    return error


# Send a fired alert to every enabled channel of the org. Returns how many accepted it.
#
# Channels are contacted in parallel so one slow service cannot hold up the rest. The caller
# commits.
def dispatch_alert(
    db: Session, org_id: uuid.UUID | str, rule: dict[str, Any], actual: float, threshold: float
) -> int:
    return dispatch_message(db, org_id, notifiers.build_message(rule, actual, threshold))


# Send an already-built message to every enabled channel of the org. Returns how many accepted
# it. The caller commits.
def dispatch_message(db: Session, org_id: uuid.UUID | str, message: AlertMessage) -> int:
    channels = db.scalars(
        select(NotificationChannel).where(
            NotificationChannel.org_id == uuid.UUID(str(org_id)),
            NotificationChannel.enabled.is_(True),
        )
    ).all()
    if not channels:
        return 0
    # Plain values go to the worker threads; the ORM objects stay in this thread.
    jobs = [(c.type, dict(c.config)) for c in channels]
    with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
        errors = list(pool.map(lambda job: _attempt(job[0], job[1], message), jobs))
    for channel, error in zip(channels, errors, strict=True):
        _record(channel, error)
    db.flush()
    return sum(1 for e in errors if e is None)


# Move a Slack webhook saved in organization settings (the old single-webhook setup) into a
# channel, once. Returns how many orgs were migrated.
def migrate_legacy_slack(db: Session) -> int:
    moved = 0
    for org in db.scalars(select(Organization)).all():
        settings = dict(org.settings or {})
        url = settings.get("slack_webhook")
        if not url:
            continue
        try:
            config = notifiers.validate_config("slack", {"webhook_url": url})
        except NotifyError:
            config = None
        if config is not None:
            db.add(NotificationChannel(org_id=org.id, type="slack", name="Slack", config=config))
            moved += 1
        settings.pop("slack_webhook", None)
        org.settings = settings
    if moved:
        db.commit()
        logger.info("[startup] Moved %d Slack webhook(s) into notification channels", moved)
    else:
        db.rollback()
    return moved

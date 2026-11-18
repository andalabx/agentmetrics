import logging
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.organization import Organization

logger = logging.getLogger("agentmetrics")


def client_ip(request: Request | None) -> str | None:
    """The direct peer address. X-Forwarded-For is client-controlled unless a proxy sets it, so
    it is deliberately not trusted here."""
    if request is not None and request.client is not None:
        return request.client.host
    return None


def record(
    db: Session,
    org: Organization,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    details: dict[str, Any] | None = None,
    request: Request | None = None,
) -> None:
    """Append an audit row to the caller's transaction (the caller commits).

    Never put secrets in `details`: log that a value changed, not the value.
    """
    try:
        db.add(
            AuditLog(
                org_id=org.id,
                action=action,
                entity_type=entity_type,
                entity_id=None if entity_id is None else str(entity_id)[:255],
                details=details,
                client_ip=client_ip(request),
            )
        )
    except Exception:
        # Auditing must never take down the operation it describes.
        logger.exception("[audit-log] could not record %s", action)

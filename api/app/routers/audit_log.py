from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_org_from_api_key
from app.models.audit_log import AuditLog
from app.models.organization import Organization

router = APIRouter(prefix="/audit-log", tags=["audit-log"])


@router.get("")
def list_audit_log(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=64),
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Newest first: who changed or deleted what, and from which address."""
    query = select(AuditLog).where(AuditLog.org_id == org.id)
    if action:
        query = query.where(AuditLog.action == action)
    rows = (
        db.execute(query.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return {
        "entries": [
            {
                "id": str(r.id),
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "details": r.details,
                "client_ip": r.client_ip,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
        "limit": limit,
        "offset": offset,
    }

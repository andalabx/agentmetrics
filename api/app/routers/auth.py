from __future__ import annotations

import hashlib
import secrets

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_org_from_api_key
from app.models.organization import Organization
from app.schemas.auth import OrgResponse, RotateKeyResponse, UpdateOrgRequest
from app.services import audit_log
from app.services.key_file import refresh_key_file

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/me", response_model=OrgResponse)
def me(request: Request, org: Organization = Depends(get_current_org_from_api_key)) -> OrgResponse:
    return OrgResponse(
        id=str(org.id),
        email=org.email,
        company_name=org.company_name,
        plan=org.plan,
        scope=getattr(request.state, "key_scope", "admin"),
    )


@router.patch("/me", response_model=OrgResponse)
def update_me(
    request: Request,
    body: UpdateOrgRequest,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> OrgResponse:
    if body.company_name is not None:
        org.company_name = body.company_name.strip()
    audit_log.record(
        db,
        org,
        "org.updated",
        "organization",
        str(org.id),
        {"company_name_changed": body.company_name is not None},
        request,
    )
    db.commit()
    db.refresh(org)
    return OrgResponse(
        id=str(org.id),
        email=org.email,
        company_name=org.company_name,
        plan=org.plan,
    )


# Invalidate the current API key and issue a new one. The new raw key is returned exactly once —
# store it immediately.
@router.post("/rotate-key", response_model=RotateKeyResponse)
def rotate_key(
    request: Request,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> RotateKeyResponse:
    raw_key = "am_" + secrets.token_urlsafe(32)
    org.sdk_key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
    audit_log.record(db, org, "api_key.rotated", "organization", str(org.id), None, request)
    db.commit()
    refresh_key_file(raw_key)
    return RotateKeyResponse(api_key=raw_key)

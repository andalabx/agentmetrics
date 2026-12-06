import hashlib
import secrets
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.db_compat import id_param
from app.deps import SCOPES, get_current_org_from_api_key
from app.models.api_key import ApiKey
from app.models.organization import Organization
from app.schemas.auth import KeyCreate, KeyCreated, KeyResponse
from app.services import audit_log

router = APIRouter(prefix="/keys", tags=["keys"])

_MAX_KEYS = 50


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


def _shape(key: ApiKey) -> KeyResponse:
    return KeyResponse(
        id=str(key.id),
        name=key.name,
        scope=key.scope,
        prefix=key.key_prefix,
        created_at=_iso(key.created_at),
        last_used_at=_iso(key.last_used_at),
    )


@router.get("", response_model=list[KeyResponse])
def list_keys(
    org: Organization = Depends(get_current_org_from_api_key), db: Session = Depends(get_db)
) -> list[KeyResponse]:
    """The extra keys for this workspace. The key made with the workspace is not listed."""
    rows = db.scalars(
        select(ApiKey)
        .where(ApiKey.org_id == org.id, ApiKey.revoked_at.is_(None))
        .order_by(ApiKey.created_at)
    ).all()
    return [_shape(r) for r in rows]


@router.post("", response_model=KeyCreated, status_code=201)
def create_key(
    request: Request,
    body: KeyCreate,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> KeyCreated:
    """Make a key limited to one scope. The raw key is returned once."""
    if body.scope not in SCOPES:
        raise HTTPException(status_code=422, detail=f"scope must be one of {list(SCOPES)}")
    active = len(
        db.scalars(
            select(ApiKey.id).where(ApiKey.org_id == org.id, ApiKey.revoked_at.is_(None))
        ).all()
    )
    if active >= _MAX_KEYS:
        raise HTTPException(status_code=409, detail=f"At most {_MAX_KEYS} keys. Revoke one first.")
    raw = f"am_{body.scope}_{secrets.token_urlsafe(32)}"
    key = ApiKey(
        org_id=org.id,
        name=body.name,
        scope=body.scope,
        key_prefix=raw[:14],
        key_hash=hashlib.sha256(raw.encode()).hexdigest(),
    )
    db.add(key)
    db.flush()
    audit_log.record(
        db,
        org,
        "api_key.created",
        "api_key",
        str(key.id),
        {"scope": key.scope, "name": key.name},
        request,
    )
    db.commit()
    db.refresh(key)
    return KeyCreated(**_shape(key).model_dump(), api_key=raw)


@router.delete("/{key_id}", status_code=204)
def revoke_key(
    key_id: str,
    request: Request,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> None:
    """Stop a key working at once."""
    try:
        wanted = uuid.UUID(str(id_param(key_id)))
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid key id") from None
    key = db.scalar(
        select(ApiKey).where(
            ApiKey.id == wanted, ApiKey.org_id == org.id, ApiKey.revoked_at.is_(None)
        )
    )
    if key is None:
        raise HTTPException(status_code=404, detail="Key not found")
    if getattr(request.state, "key_id", None) == key.id:
        raise HTTPException(status_code=409, detail="This is the key you are using now.")
    key.revoked_at = datetime.now(UTC)
    audit_log.record(
        db,
        org,
        "api_key.revoked",
        "api_key",
        str(key.id),
        {"scope": key.scope, "name": key.name},
        request,
    )
    db.commit()

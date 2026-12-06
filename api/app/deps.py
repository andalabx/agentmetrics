import hashlib
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core import auth_throttle
from app.database import get_db
from app.models.api_key import ApiKey
from app.models.organization import Organization

# What a key may do. "admin" is everything. "read" is every GET except the key and audit
# endpoints. "ingest" is sending events and nothing else.
SCOPES = ("read", "ingest", "admin")
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_INGEST_PATHS = frozenset(
    {"/v1/events", "/v1/events/batch", "/v1/traces", "/v1/infra/metrics", "/v1/heartbeat"}
)
_READ_FORBIDDEN_PREFIXES = ("/v1/audit", "/v1/keys", "/v1/auth/")
_LAST_USED_EVERY = timedelta(minutes=5)


def scope_allows(scope: str, method: str, path: str) -> bool:
    path = path.rstrip("/") or "/"
    if scope == "admin":
        return True
    if scope == "ingest":
        return method == "POST" and path in _INGEST_PATHS
    if scope == "read":
        if method not in _SAFE_METHODS:
            return False
        if path == "/v1/auth/me":
            return True
        return not path.startswith(_READ_FORBIDDEN_PREFIXES)
    return False


def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _extract_key(authorization: str | None, x_api_key: str | None) -> str | None:
    if authorization:
        parts = authorization.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    return x_api_key or None


def get_current_org_from_api_key(
    request: Request,
    authorization: str | None = Header(None, alias="Authorization"),
    x_api_key: str | None = Header(None, alias="X-API-Key"),
    db: Session = Depends(get_db),
) -> Organization:
    addr = request.client.host if request.client else "unknown"
    auth_throttle.check_not_blocked(addr)
    raw_key = _extract_key(authorization, x_api_key)
    if not raw_key:
        auth_throttle.record_failure(addr)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API key required — pass 'Authorization: Bearer <key>' or 'X-API-Key: <key>'",
            headers={"WWW-Authenticate": "Bearer"},
        )
    key_hash = _hash_key(raw_key)
    extra = (
        db.query(ApiKey).filter(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None)).first()
    )
    if extra is not None:
        org = db.get(Organization, extra.org_id)
        scope = extra.scope
    else:
        # The key made with the workspace is not a row in api_keys. It stays an admin key.
        org = db.query(Organization).filter(Organization.sdk_key_hash == key_hash).first()
        scope = "admin"
    if not org:
        auth_throttle.record_failure(addr)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    auth_throttle.clear(addr)
    if not scope_allows(scope, request.method, request.url.path):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"This key has the {scope} scope and cannot do that.",
        )
    request.state.key_scope = scope
    request.state.key_id = extra.id if extra is not None else None
    if extra is not None:
        _touch(db, extra)
    return org


# Note when an extra key was last used, at most every few minutes, so reading does not write on
# every request.
def _touch(db: Session, key: ApiKey) -> None:
    now = datetime.now(UTC)
    last = key.last_used_at
    if last is not None:
        last = last if last.tzinfo else last.replace(tzinfo=UTC)
        if now - last < _LAST_USED_EVERY:
            return
    try:
        key.last_used_at = now
        db.commit()
    except Exception:
        db.rollback()


# Dashboard routes were originally wired to a JWT dep.
# For single-tenant self-hosted, the same API key serves both SDK and dashboard.
get_current_org_from_jwt = get_current_org_from_api_key


# Unauthenticated org lookup — for the /health endpoint only.
# Every other route must use get_current_org_from_api_key.
def get_default_org(db: Session = Depends(get_db)) -> Organization:
    org = db.query(Organization).first()
    if not org:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server not initialized — restart to provision the default organization",
        )
    return org

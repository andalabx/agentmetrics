# Replaces the main key from the machine that runs the server, for someone who has lost it.
# There is no web route for this on purpose: a route anyone could call would let anyone take the server
# over. Access to the machine and its database is what proves the person owns it.

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.models.api_key import ApiKey
from app.models.organization import Organization
from app.services import audit_log


class NoWorkspaceError(Exception):
    pass


# Returns the new key, shown to the person once, and how many access keys were revoked. The old main key
# stops working on the next request, because every request looks its key up in the database.
def reset_main_key(db: Session, *, revoke_access_keys: bool = False) -> tuple[str, int]:
    org = db.query(Organization).first()
    if org is None:
        raise NoWorkspaceError
    raw_key = "am_" + secrets.token_urlsafe(32)
    org.sdk_key_hash = hashlib.sha256(raw_key.encode()).hexdigest()

    revoked = 0
    if revoke_access_keys:
        now = datetime.now(UTC)
        for key in db.query(ApiKey).filter(ApiKey.org_id == org.id, ApiKey.revoked_at.is_(None)):
            key.revoked_at = now
            revoked += 1

    audit_log.record(
        db,
        org,
        "api_key.reset",
        "organization",
        str(org.id),
        {"via": "local command", "access_keys_revoked": revoked},
    )
    db.commit()
    return raw_key, revoked

import datetime
import uuid

from sqlalchemy import DateTime, ForeignKey, Index, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


# An extra key for a workspace, limited to one scope: "read" (every GET except the key and audit
# endpoints), "ingest" (sending events only) or "admin" (everything). The key that was created
# with the workspace is not a row here; it stays an admin key, so nothing that already works
# stops working. Only a hash is kept. The table is access_keys because the first migration
# already made an unused api_keys table with other columns. PostgreSQL gets this one from
# migration 022; SQLite builds it from here.
class ApiKey(Base):
    __tablename__ = "access_keys"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    # The first characters of the key, so a person can tell keys apart. Not enough to use it.
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_used_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (Index("ix_access_keys_org", "org_id"),)

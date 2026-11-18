import uuid

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, String, Uuid, func

from app.database import Base


class AuditLog(Base):
    """Who changed what. Rows are appended by app.services.audit_log and never edited.

    PostgreSQL gets this table from migration 018; SQLite builds it from this model.
    """
    __tablename__ = "audit_log"

    id          = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id      = Column(Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    action      = Column(String(64), nullable=False)
    entity_type = Column(String(64), nullable=False)
    entity_id   = Column(String(255), nullable=True)
    details     = Column(JSON, nullable=True)
    client_ip   = Column(String(64), nullable=True)
    created_at  = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (Index("ix_audit_log_org_created", "org_id", "created_at"),)

"""Alert and recommendation tables.

PostgreSQL gets these from Alembic migration 008. SQLite has no migrations, so these models
exist so create_all() builds the same tables there. The code reads and writes them with raw
SQL; keep column names in sync with migration 008.
"""
import uuid

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)

from app.database import Base


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id             = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id         = Column(Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    agent_id       = Column(String(255), nullable=True)
    name           = Column(String(255), nullable=False)
    metric         = Column(String(100), nullable=False)
    operator       = Column(String(10), nullable=False)
    threshold      = Column(Float, nullable=False)
    window_minutes = Column(Integer, default=60)
    notify_email   = Column(Boolean, default=True)
    enabled        = Column(Boolean, default=True)
    last_fired_at  = Column(DateTime(timezone=True), nullable=True)
    created_at     = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_alert_rules_org_enabled", "org_id", "enabled"),)


class AlertEvent(Base):
    __tablename__ = "alert_events"

    id       = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rule_id  = Column(Uuid(as_uuid=True), ForeignKey("alert_rules.id", ondelete="CASCADE"), nullable=False)
    org_id   = Column(Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    value    = Column(Float, nullable=True)
    message  = Column(Text, nullable=True)
    notified = Column(Boolean, default=False)
    fired_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_alert_events_org", "org_id"),
        Index("ix_alert_events_rule", "rule_id"),
    )


class Recommendation(Base):
    __tablename__ = "recommendations"

    id                   = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id               = Column(Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    agent_id             = Column(String(255), nullable=True)
    type                 = Column(String(50), nullable=False)
    priority             = Column(String(20), default="medium")
    title                = Column(String(255), nullable=False)
    description          = Column(Text, nullable=True)
    estimated_saving_usd = Column(Float, nullable=True)
    status               = Column(String(20), default="open")
    extra                = Column("metadata", JSON, nullable=True)
    created_at           = Column(DateTime(timezone=True), server_default=func.now())
    updated_at           = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_recommendations_org_status", "org_id", "status"),
        Index("ix_recommendations_org_agent", "org_id", "agent_id"),
    )

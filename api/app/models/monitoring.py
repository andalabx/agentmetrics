import datetime
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


# Per-agent "is it still alive?" settings and state. One row per agent that has either turned
# monitoring on or sent a heartbeat. The alert is off until `enabled` is set, so merely
# existing never notifies anyone. PostgreSQL gets this table from migration 021; SQLite
# builds it from here.
class AgentMonitoring(Base):
    __tablename__ = "agent_monitoring"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    agent_id: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # "fixed" uses threshold_minutes; "learned" derives the limit from the agent's own history.
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="fixed")
    threshold_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    # What the agent last told us about itself: "running" or "stopped" (a clean shutdown).
    heartbeat_state: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_heartbeat_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Last status the checker acted on, so a notification goes out once per change.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    status_since: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("org_id", "agent_id", name="uq_agent_monitoring_org_agent"),
        Index("ix_agent_monitoring_org", "org_id"),
    )

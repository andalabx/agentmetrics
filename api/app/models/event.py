import datetime
import uuid
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Event(Base):
    __tablename__ = "events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    trace_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )  # client idempotency key
    agent_id: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # success | failed | timeout | killed | cancelled
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Float, default=0.0)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    input_tokens: Mapped[float | None] = mapped_column(Float, nullable=True)
    output_tokens: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    timestamp: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    # Added in migration 005, renamed metadata→run_metadata in migration 012
    run_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    step_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tool_calls: Mapped[int | None] = mapped_column(Integer, nullable=True)
    environment: Mapped[str | None] = mapped_column(String(50), nullable=True)
    version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Promoted from JSONB in migration 012 (v2 schema)
    cache_read_tokens: Mapped[float | None] = mapped_column(Float, nullable=True)
    cache_write_tokens: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_tokens: Mapped[float | None] = mapped_column(Float, nullable=True)
    tool_errors: Mapped[int | None] = mapped_column(Integer, nullable=True)
    llm_calls: Mapped[int | None] = mapped_column(Integer, nullable=True)
    images_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    subagents_spawned: Mapped[int | None] = mapped_column(Integer, nullable=True)
    subagent_errors: Mapped[int | None] = mapped_column(Integer, nullable=True)
    compactions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resets: Mapped[int | None] = mapped_column(Integer, nullable=True)
    loop_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    host_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    workflow_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    skill_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    toolset: Mapped[str | None] = mapped_column(String(100), nullable=True)
    secrets_blocked_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pii_detected_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # run | span | note. Only runs are counted; see app.core.event_kinds.
    kind: Mapped[str] = mapped_column(
        String(8), nullable=False, default="run", server_default="run"
    )
    # Position of a span in its trace's tree. A root has no parent.
    span_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parent_span_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        Index("ix_events_org_agent_ts", "org_id", "agent_id", "timestamp"),
        Index("ix_events_org_kind_ts", "org_id", "kind", "timestamp"),
        Index("ix_events_org_trace", "org_id", "trace_id"),
        Index("ix_events_org_id", "org_id"),
        # Idempotency: event_id is the key when the client sends one; otherwise one event
        # per (trace_id, agent_id). One trace can legitimately hold many events that differ
        # only by event_id (session_start, llm_input, ...), so trace_id alone is not a key.
        Index(
            "uq_events_org_event_id",
            "org_id",
            "event_id",
            unique=True,
            sqlite_where=text("event_id IS NOT NULL"),
            postgresql_where=text("event_id IS NOT NULL"),
        ),
        Index(
            "uq_events_org_trace_agent_noid",
            "org_id",
            "trace_id",
            "agent_id",
            unique=True,
            sqlite_where=text("event_id IS NULL"),
            postgresql_where=text("event_id IS NULL"),
        ),
    )

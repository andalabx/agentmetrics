import datetime
import uuid
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Float,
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


class MetricsHourly(Base):
    """
    One row per (org, agent, UTC hour). Written by the hourly aggregation job.
    Uses generic SQLAlchemy types so create_all() works on SQLite.
    PostgreSQL uses the Alembic migration (007); this model is for SQLite only.
    """

    __tablename__ = "metrics_hourly"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    agent_id: Mapped[str] = mapped_column(String(255), nullable=False)
    hour: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    run_count: Mapped[int | None] = mapped_column(Integer, default=0)
    success_count: Mapped[int | None] = mapped_column(Integer, default=0)
    failure_count: Mapped[int | None] = mapped_column(Integer, default=0)

    avg_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p50_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p99_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    total_cost_usd: Mapped[float | None] = mapped_column(Float, default=0.0)
    total_input_tokens: Mapped[int | None] = mapped_column(BigInteger, default=0)
    total_output_tokens: Mapped[int | None] = mapped_column(BigInteger, default=0)
    cost_by_model: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    error_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    loop_count: Mapped[int | None] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    duplicate_count: Mapped[int | None] = mapped_column(Integer, default=0)
    wal_recovered_count: Mapped[int | None] = mapped_column(Integer, default=0)
    access_denied_count: Mapped[int | None] = mapped_column(Integer, default=0)
    dlq_alert_count: Mapped[int | None] = mapped_column(Integer, default=0)

    __table_args__ = (
        UniqueConstraint("org_id", "agent_id", "hour", name="ix_metrics_hourly_org_agent_hour"),
        Index("ix_metrics_hourly_org_hour", "org_id", "hour"),
    )


class InfraMetric(Base):
    __tablename__ = "infra_metrics"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    host_id: Mapped[str] = mapped_column(String(255), nullable=False)
    agent_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ts: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    cpu_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mem_used_mb: Mapped[float | None] = mapped_column(Float, nullable=True)
    mem_total_mb: Mapped[float | None] = mapped_column(Float, nullable=True)
    disk_used_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_rx_kbps: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_tx_kbps: Mapped[float | None] = mapped_column(Float, nullable=True)
    custom: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    __table_args__ = (
        Index("ix_infra_metrics_org_host_ts", "org_id", "host_id", "ts"),
        Index("ix_infra_metrics_org_ts", "org_id", "ts"),
    )


class MonthlyUsage(Base):
    """
    One row per (org, YYYY-MM). Written by the daily aggregation job.
    """

    __tablename__ = "monthly_usage"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    year_month: Mapped[str] = mapped_column(String(7), nullable=False)  # e.g. "2024-01"
    event_count: Mapped[int | None] = mapped_column(Integer, default=0)
    total_cost_usd: Mapped[float | None] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("org_id", "year_month", name="ix_monthly_usage_org_month"),)

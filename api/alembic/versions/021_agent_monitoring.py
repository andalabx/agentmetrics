"""agent_monitoring: per-agent silence alert settings, heartbeat and status

Revision ID: 021
Revises: 020
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import UUID

revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "agent_monitoring" in inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "agent_monitoring",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "org_id",
            UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("agent_id", sa.String(255), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("mode", sa.String(16), nullable=False, server_default="fixed"),
        sa.Column("threshold_minutes", sa.Integer, nullable=False, server_default="60"),
        sa.Column("heartbeat_state", sa.String(16), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="ok"),
        sa.Column("status_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("org_id", "agent_id", name="uq_agent_monitoring_org_agent"),
    )
    op.create_index("ix_agent_monitoring_org", "agent_monitoring", ["org_id"])


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_agent_monitoring_org")
    op.execute("DROP TABLE IF EXISTS agent_monitoring")

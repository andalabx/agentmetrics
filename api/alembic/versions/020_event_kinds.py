"""events.kind, span_id, parent_span_id: tell runs, steps and notes apart

Every lifecycle hook, LLM call and tool call used to be counted as a run. Existing rows are
classified from their event name with the same rules the API applies on ingest.

Revision ID: 020
Revises: 019
Create Date: 2026-11-18
"""

import sqlalchemy as sa
from alembic import op
from app.core.event_kinds import sql_case_for_backfill
from sqlalchemy import inspect

revision = "020"
down_revision = "019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("events")}
    if "kind" not in cols:
        op.add_column(
            "events", sa.Column("kind", sa.String(8), nullable=False, server_default="run")
        )
    if "span_id" not in cols:
        op.add_column("events", sa.Column("span_id", sa.String(64), nullable=True))
    if "parent_span_id" not in cols:
        op.add_column("events", sa.Column("parent_span_id", sa.String(64), nullable=True))

    name = "run_metadata->>'event_name'"
    op.execute(f"UPDATE events SET kind = {sql_case_for_backfill(name)}")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_events_org_kind_ts ON events (org_id, kind, timestamp)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_events_org_trace ON events (org_id, trace_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_events_org_trace")
    op.execute("DROP INDEX IF EXISTS ix_events_org_kind_ts")
    op.drop_column("events", "parent_span_id")
    op.drop_column("events", "span_id")
    op.drop_column("events", "kind")

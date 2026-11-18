"""events.event_id column + idempotency unique indexes

Adds a real event_id column (previously only inside run_metadata), backfills it, removes
true duplicates, and adds partial unique indexes so concurrent retries cannot double-insert:
  - (org_id, event_id) where event_id is set
  - (org_id, trace_id, agent_id) where event_id is not set

Revision ID: 017
Revises: 016
Create Date: 2026-11-17
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "017"
down_revision = "016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("events")}
    if "event_id" not in cols:
        op.add_column("events", sa.Column("event_id", sa.String(64), nullable=True))

    op.execute("""
        UPDATE events SET event_id = LEFT(run_metadata->>'event_id', 64)
        WHERE event_id IS NULL AND run_metadata->>'event_id' IS NOT NULL
    """)

    # Remove true duplicates, keeping the earliest row of each group.
    for partition, condition in (
        ("org_id, event_id", "event_id IS NOT NULL"),
        ("org_id, trace_id, agent_id", "event_id IS NULL"),
    ):
        op.execute(f"""
            DELETE FROM events WHERE id IN (
                SELECT id FROM (
                    SELECT id, ROW_NUMBER() OVER (
                        PARTITION BY {partition} ORDER BY timestamp ASC, id ASC
                    ) AS rn
                    FROM events WHERE {condition}
                ) ranked WHERE rn > 1
            )
        """)

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_events_org_event_id "
        "ON events (org_id, event_id) WHERE event_id IS NOT NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_events_org_trace_agent_noid "
        "ON events (org_id, trace_id, agent_id) WHERE event_id IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_events_org_trace_agent_noid")
    op.execute("DROP INDEX IF EXISTS uq_events_org_event_id")
    op.drop_column("events", "event_id")

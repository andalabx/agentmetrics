"""Alembic migrations against a real PostgreSQL (skipped on SQLite, which has no migrations)."""

import uuid

import pytest
from app.database import IS_SQLITE, engine
from sqlalchemy import inspect, text

pytestmark = pytest.mark.skipif(IS_SQLITE, reason="migrations only exist for PostgreSQL")


@pytest.fixture
def alembic_cfg():
    from alembic.config import Config

    return Config("alembic.ini")


@pytest.fixture(autouse=True)
def back_at_head(alembic_cfg):
    """Whatever a test does, leave the shared schema at head for the tests that follow."""
    from alembic import command

    yield
    command.upgrade(alembic_cfg, "head")


def test_full_downgrade_and_upgrade_cycle(alembic_cfg):
    from alembic import command

    command.downgrade(alembic_cfg, "base")
    assert "events" not in inspect(engine).get_table_names()
    command.upgrade(alembic_cfg, "head")
    tables = set(inspect(engine).get_table_names())
    assert {
        "events",
        "organizations",
        "alert_rules",
        "alert_events",
        "recommendations",
        "audit_log",
    } <= tables


def test_017_adds_event_id_and_unique_indexes(alembic_cfg):
    cols = {c["name"] for c in inspect(engine).get_columns("events")}
    assert "event_id" in cols
    index_names = {i["name"] for i in inspect(engine).get_indexes("events")}
    assert {"uq_events_org_event_id", "uq_events_org_trace_agent_noid"} <= index_names


def test_017_backfills_event_id_and_removes_only_true_duplicates(alembic_cfg):
    from alembic import command

    command.downgrade(alembic_cfg, "016")
    org_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO organizations (id, email, company_name) VALUES (:id, 'm@x.io', 'm')"),
            {"id": org_id},
        )
        rows = [
            # same trace, different event_id: both are legitimate events of one run
            ("t1", "hermes", '{"event_id": "A"}', "2026-01-01 00:00:00+00"),
            ("t1", "hermes", '{"event_id": "B"}', "2026-01-01 00:00:01+00"),
            # true duplicate of B (same event_id): the later one must go
            ("t1", "hermes", '{"event_id": "B"}', "2026-01-01 00:00:09+00"),
            # no event_id: deduplicated on (trace_id, agent_id)
            ("t2", "py", None, "2026-01-01 00:00:00+00"),
            ("t2", "py", None, "2026-01-01 00:00:05+00"),
            # same trace as t2 but another agent: kept
            ("t2", "other", None, "2026-01-01 00:00:06+00"),
        ]
        for trace, agent, meta, ts in rows:
            conn.execute(
                text("""
                    INSERT INTO events (id, org_id, trace_id, agent_id, status, timestamp, run_metadata)
                    VALUES (gen_random_uuid(), :org, :trace, :agent, 'success', :ts, CAST(:meta AS jsonb))
                """),
                {"org": org_id, "trace": trace, "agent": agent, "ts": ts, "meta": meta},
            )

    command.upgrade(alembic_cfg, "head")

    with engine.begin() as conn:
        kept = conn.execute(
            text(
                "SELECT trace_id, agent_id, event_id FROM events ORDER BY trace_id, agent_id, event_id"
            )
        ).all()
        conn.execute(text("DELETE FROM organizations WHERE id = :id"), {"id": org_id})
    assert [tuple(r) for r in kept] == [
        ("t1", "hermes", "A"),
        ("t1", "hermes", "B"),
        ("t2", "other", None),
        ("t2", "py", None),
    ]

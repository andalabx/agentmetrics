# Regression tests for features that silently returned nothing on the default SQLite install.

from datetime import UTC, datetime, timedelta

from app.core.activity_store import store
from app.models.event import Event
from app.services import alert_service


def _ev(client, trace, **kw):
    body = {
        "trace_id": trace,
        "agent_id": kw.pop("agent_id", "agent-a"),
        "status": kw.pop("status", "success"),
    }
    body.update(kw)
    r = client.post("/v1/events", json=body)
    assert r.status_code == 201, r.text
    return r


def test_run_detail_is_found(client):
    _ev(client, "run-detail-1", duration_ms=120, cost_usd=0.01, model="claude-sonnet-4-5")
    r = client.get("/v1/runs/run-detail-1")
    assert r.status_code == 200, r.text
    assert r.json()["trace_id"] == "run-detail-1"
    assert client.get("/v1/runs/does-not-exist").status_code == 404


def test_agent_hourly_buckets_recent_runs(client):
    _ev(client, "h1")
    _ev(client, "h2", status="failed", error="boom")
    rows = client.get("/v1/agents/agent-a/hourly").json()
    assert sum(r["runs"] for r in rows) == 2
    assert sum(r["failed"] for r in rows) == 1


def test_daily_cost_reports_spend(client):
    _ev(client, "d1", cost_usd=0.25)
    _ev(client, "d2", cost_usd=0.25)
    rows = client.get("/v1/stats/daily-cost?days=7").json()
    assert len(rows) == 1
    assert rows[0]["cost_usd"] == 0.5 and rows[0]["runs"] == 2


def test_agent_detail_has_latency_and_totals(client):
    for i, d in enumerate([100, 200, 300, 400]):
        _ev(
            client,
            f"t{i}",
            duration_ms=d,
            input_tokens=10,
            output_tokens=5,
            tool_calls=2,
            metadata={"tool_names": ["search", "fetch"]},
        )
    detail = client.get("/v1/agents/agent-a").json()
    assert detail["latency"]["p50"] == 250.0
    assert detail["latency"]["p95"] is not None
    assert detail["total_input_tokens"] == 40
    assert detail["total_output_tokens"] == 20
    assert detail["total_tool_calls"] == 8
    assert set(detail["top_tools"]) == {"search", "fetch"}


def test_latency_alert_can_fire(client, org, db):
    for i in range(5):
        _ev(client, f"lat{i}", duration_ms=5000)
    created = client.post(
        "/v1/alerts",
        json={
            "name": "slow",
            "metric": "duration_ms",
            "operator": "gt",
            "threshold": 1000,
            "window_minutes": 60,
        },
    )
    assert created.status_code == 201, created.text
    alert_service._last_realtime_eval.clear()
    alert_service.evaluate_alerts_for_org(str(org.id), db)
    history = client.get("/v1/alerts/history").json()
    assert any(e["rule_name"] == "slow" for e in history)


def test_ingest_feeds_activity_stream(client, org):
    org_id = str(org.id)
    q = store.subscribe(org_id)
    try:
        _ev(client, "act-1", status="failed", error="boom", cost_usd=0.5)
        _ev(client, "act-2", platform="openclaw")
        events = []
        while not q.empty():
            events.append(q.get_nowait())
    finally:
        store.unsubscribe(org_id, q)
    assert [e["data"]["trace_id"] for e in events] == ["act-1"]
    assert events[0]["type"] == "run_end" and events[0]["data"]["error"] == "boom"


def test_blank_trace_ids_become_distinct_runs(client):
    _ev(client, "")
    _ev(client, "  ")
    runs = client.get("/v1/agents/agent-a/runs").json()["runs"]
    ids = [r["trace_id"] for r in runs]
    assert len(ids) == 2 and len(set(ids)) == 2 and all(i.startswith("auto-") for i in ids)
    assert client.get(f"/v1/runs/{ids[0]}").status_code == 200


def test_retention_is_off_by_default_and_opt_in(client, db, monkeypatch):
    from app import worker
    from app.config import settings

    _ev(client, "old-1")
    db.query(Event).update({Event.timestamp: datetime.now(UTC) - timedelta(days=30)})
    db.commit()

    monkeypatch.setattr(worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)

    assert settings.RETENTION_DAYS == 0
    worker._job_retention()
    assert db.query(Event).count() == 1

    monkeypatch.setattr(settings, "RETENTION_DAYS", 7)
    worker._job_retention()
    assert db.query(Event).count() == 0
    # The count above leaves a read transaction open on this shared session; on PostgreSQL the
    # table cleanup after the test would wait for it forever.
    db.rollback()


def test_input_limits(client):
    assert (
        client.post(
            "/v1/alerts",
            json={
                "name": "x",
                "metric": "error_rate",
                "operator": "gt",
                "threshold": 1,
                "window_minutes": 1,
            },
        ).status_code
        == 422
    )
    assert client.put("/v1/agents/agent-a/name", json={"name": "x" * 500}).status_code == 422

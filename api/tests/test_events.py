def test_ingest_event_success(client):
    res = client.post(
        "/v1/events",
        json={
            "trace_id": "trace-001",
            "agent_id": "my_agent",
            "status": "success",
            "duration_ms": 1200.0,
            "cost_usd": 0.002,
        },
    )
    assert res.status_code == 201
    assert res.json()["status"] == "accepted"


# Cost is recalculated server-side when token counts are provided.
def test_ingest_event_with_tokens(client):
    res = client.post(
        "/v1/events",
        json={
            "trace_id": "trace-002",
            "agent_id": "my_agent",
            "status": "success",
            "model": "gpt-4o-mini",
            "input_tokens": 1000,
            "output_tokens": 500,
            "cost_usd": 0.0,
        },
    )
    assert res.status_code == 201


def test_ingest_event_failed_status(client):
    res = client.post(
        "/v1/events",
        json={
            "trace_id": "trace-003",
            "agent_id": "my_agent",
            "status": "failed",
            "error": "TimeoutError: LLM did not respond",
        },
    )
    assert res.status_code == 201


# A second event with the same trace_id is silently dropped.
def test_ingest_event_duplicate_trace_id_deduplicated(client):
    payload = {"trace_id": "trace-dup", "agent_id": "a", "status": "success"}
    client.post("/v1/events", json=payload)
    res = client.post("/v1/events", json=payload)
    assert res.status_code == 201


# The Overview briefing used PostgreSQL-only SQL and failed on the default SQLite install.
def test_fleet_briefing_works_on_sqlite(client):
    client.post(
        "/v1/events",
        json={"trace_id": "br-1", "agent_id": "a", "status": "success", "cost_usd": 0.5},
    )
    client.post("/v1/events", json={"trace_id": "br-2", "agent_id": "a", "status": "failed"})
    r = client.get("/v1/fleet/briefing")
    assert r.status_code == 200
    body = r.json()
    assert "2 runs" in body["headline"]


def test_stats_dimension_is_an_allowlist(client, org, db):
    import pytest
    from app.routers.stats import _stats_by_dimension

    with pytest.raises(ValueError, match="unsupported stats dimension"):
        _stats_by_dimension("model; DROP TABLE events; --", 24, org, db)
    for route in ("by-workflow", "by-skill", "by-toolset", "by-host"):
        assert client.get(f"/v1/stats/{route}").status_code == 200, route


def test_monthly_stats_count_this_month_only_and_update_at_once(client):
    client.post(
        "/v1/events", json={"trace_id": "m1", "agent_id": "a", "status": "success", "cost_usd": 2.0}
    )
    body = client.get("/v1/stats/monthly").json()
    assert body["this_month"] == {"event_count": 1, "total_cost_usd": 2.0}
    assert body["last_month"] == {"event_count": 0, "total_cost_usd": 0.0}
    assert len(body["history"]) == 6 and body["history"][-1]["event_count"] == 1
    assert body["all_time"]["event_count"] == 1

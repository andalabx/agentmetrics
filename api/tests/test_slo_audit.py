"""SLO and audit endpoints must work on the default SQLite install."""


def _ev(client, trace, **kw):
    body = {
        "trace_id": trace,
        "agent_id": kw.pop("agent_id", "agent-a"),
        "status": kw.pop("status", "success"),
    }
    body.update(kw)
    assert client.post("/v1/events", json=body).status_code == 201


def test_slo_core_numbers_and_percentiles(client):
    for i, d in enumerate([100, 200, 300, 400]):
        _ev(client, f"slo-ok-{i}", duration_ms=d, cost_usd=0.5)
    _ev(client, "slo-bad", status="failed", error="boom", duration_ms=0)

    r = client.get("/v1/slo")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["runs"]["total"] == 5
    assert body["runs"]["success"] == 4 and body["runs"]["failed"] == 1
    assert body["runs"]["success_rate"] == 0.8 and body["runs"]["error_rate"] == 0.2

    # linear-interpolated percentiles over [100, 200, 300, 400] (zero durations are ignored)
    lat = body["latency"]
    assert lat["p50_ms"] == 250.0
    assert lat["p95_ms"] == 385.0
    assert lat["p99_ms"] == 397.0
    assert lat["avg_ms"] == 250.0

    assert body["cost"]["total_usd"] == 2.0
    assert body["top_errors"] == [{"message": "boom", "count": 1}]
    assert body["freshness"]["agents_active"] == 1
    assert body["freshness"]["age_seconds"] is not None and body["freshness"]["age_seconds"] < 120
    assert sum(t["total"] for t in body["trend"]) == 5
    assert body["pipeline"]["ingest"]["dlq_alert_count"] == 0


def test_slo_with_no_events(client):
    r = client.get("/v1/slo")
    assert r.status_code == 200
    body = r.json()
    assert body["runs"]["total"] == 0 and body["runs"]["success_rate"] is None
    assert body["latency"]["p50_ms"] is None and body["trend"] == []


def test_slo_counts_pipeline_audit_events(client):
    _ev(client, "a1", event_name="audit_dlq_alert")
    _ev(client, "a2", event_name="audit_access_denied")
    _ev(client, "a3", event_name="audit_dlq_alert")
    ingest = client.get("/v1/slo").json()["pipeline"]["ingest"]
    assert ingest["dlq_alert_count"] == 2
    assert ingest["access_denied_count"] == 1


def test_slo_freshness_uses_client_timestamp(client):
    import time

    _ev(client, "fresh-1", ts=int(time.time() * 1000) - 2000, event_name="llm_input")
    fresh = client.get("/v1/slo").json()["pipeline"]["freshness"]
    assert fresh["p50_activity_ms"] is not None
    assert fresh["p50_activity_ms"] >= 0


def test_audit_summary_policies_and_flags(client):
    _ev(client, "au-1", redaction_policy_version="strict-v1", platform="hermes")
    _ev(client, "au-2", redaction_policy_version="strict-v1-debug", platform="hermes")
    _ev(client, "au-3", platform="hermes")  # no policy version
    _ev(client, "au-4", redaction_policy_version="strict-v1")  # unknown platform

    r = client.get("/v1/audit")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["summary"]["total_runs"] == 4
    assert body["summary"]["debug_runs"] == 1
    assert body["summary"]["no_policy_runs"] == 1
    assert body["policy_versions"] == {"strict-v1": 2, "strict-v1-debug": 1, "unknown": 1}
    assert body["platforms"] == {"hermes": 3, "unknown": 1}

    reasons = {f["trace_id"]: f["flag_reason"] for f in body["flagged_events"]}
    assert reasons == {
        "au-2": "debug_mode",
        "au-3": "no_policy_version",
        "au-4": "unknown_platform",
    }
    assert all(isinstance(f["timestamp"], str) for f in body["flagged_events"])


def test_audit_agent_filter(client):
    _ev(client, "af-1", agent_id="x", redaction_policy_version="v1", platform="p")
    _ev(client, "af-2", agent_id="y", redaction_policy_version="v1", platform="p")
    body = client.get("/v1/audit", params={"agent_id": "x"}).json()
    assert body["summary"]["total_runs"] == 1 and body["agent_filter"] == "x"

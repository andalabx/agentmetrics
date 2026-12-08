def _recovery(client, trace_id, count=None):
    metadata = {} if count is None else {"recovered_count": count}
    r = client.post(
        "/v1/events",
        json={
            "trace_id": trace_id,
            "agent_id": "slo-agent",
            "status": "success",
            "event_name": "audit_wal_recovery",
            "metadata": metadata,
        },
    )
    assert r.status_code == 201, r.text


def test_wal_recovered_count_sums_the_recovered_counts(client):
    _recovery(client, "slo-wal-1", 3)
    _recovery(client, "slo-wal-2", 4)
    # no count given: it is a plain recovery event, not zero
    _recovery(client, "slo-wal-3")

    ingest = client.get("/v1/slo").json()["pipeline"]["ingest"]
    assert ingest["wal_recovered_count"] == 3 + 4

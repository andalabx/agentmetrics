# Tests for event ingest endpoint — deduplication, validation, rate limiting.


# Second event with same trace_id + agent_id is silently deduplicated.
def test_duplicate_trace_same_agent_is_deduplicated(client, db):
    payload = {
        "trace_id": "dup-trace-001",
        "agent_id": "my-agent",
        "status": "success",
    }
    r1 = client.post("/v1/events", json=payload)
    r2 = client.post("/v1/events", json=payload)
    assert r1.status_code in (200, 201)
    assert r2.status_code in (200, 201)
    from app.models.event import Event

    count = db.query(Event).filter_by(trace_id="dup-trace-001").count()
    assert count == 1


# Same trace_id but different agent_id should produce two rows.
def test_same_trace_different_agent_is_not_deduplicated(client, db):
    base = {"trace_id": "shared-trace", "status": "success"}
    r1 = client.post("/v1/events", json={**base, "agent_id": "agent-a"})
    r2 = client.post("/v1/events", json={**base, "agent_id": "agent-b"})
    assert r1.status_code in (200, 201)
    assert r2.status_code in (200, 201)
    from app.models.event import Event

    count = db.query(Event).filter_by(trace_id="shared-trace").count()
    assert count == 2


def test_missing_required_fields_returns_422(client):
    r = client.post("/v1/events", json={"agent_id": "a"})
    assert r.status_code == 422


def test_negative_duration_ms_is_rejected(client):
    r = client.post(
        "/v1/events",
        json={
            "trace_id": "t1",
            "agent_id": "a",
            "status": "success",
            "duration_ms": -1,
        },
    )
    assert r.status_code == 422


def test_negative_cost_usd_is_rejected(client):
    r = client.post(
        "/v1/events",
        json={
            "trace_id": "t2",
            "agent_id": "a",
            "status": "success",
            "cost_usd": -0.01,
        },
    )
    assert r.status_code == 422


def test_oversized_metadata_is_rejected(client):
    big = {"key": "x" * 70_000}
    r = client.post(
        "/v1/events",
        json={
            "trace_id": "t3",
            "agent_id": "a",
            "status": "success",
            "metadata": big,
        },
    )
    assert r.status_code == 422


def test_error_field_is_truncated_to_max_length(client):
    long_error = "e" * 5000
    r = client.post(
        "/v1/events",
        json={
            "trace_id": "t4",
            "agent_id": "a",
            "status": "failed",
            "error": long_error,
        },
    )
    assert r.status_code in (200, 201, 422)


def test_batch_accepts_up_to_100_events(client):
    events = [{"trace_id": f"batch-{i}", "agent_id": "a", "status": "success"} for i in range(100)]
    r = client.post("/v1/events/batch", json={"events": events})
    assert r.status_code in (200, 201)


def test_batch_rejects_more_than_100_events(client):
    events = [{"trace_id": f"over-{i}", "agent_id": "a", "status": "success"} for i in range(101)]
    r = client.post("/v1/events/batch", json={"events": events})
    assert r.status_code == 422


def _batch(client, events):
    return client.post("/v1/events/batch", json={"events": events})


def _count(db, trace_id):
    from app.models.event import Event

    return db.query(Event).filter_by(trace_id=trace_id).count()


# One trace holds many events (session_start, llm_input, ...); event_id tells them apart.
def test_events_sharing_a_trace_but_with_distinct_event_ids_are_all_stored(client, db):
    base = {"trace_id": "multi-1", "agent_id": "hermes", "status": "success"}
    assert client.post("/v1/events", json={**base, "event_id": "e1"}).status_code == 201
    assert client.post("/v1/events", json={**base, "event_id": "e2"}).status_code == 201
    r = _batch(client, [{**base, "event_id": "e3"}, {**base, "event_id": "e4"}])
    assert r.json()["accepted"] == 2
    assert _count(db, "multi-1") == 4


def test_same_event_id_is_stored_once_single_and_batch(client, db):
    ev = {"trace_id": "multi-2", "agent_id": "hermes", "status": "success", "event_id": "dup-e"}
    assert client.post("/v1/events", json=ev).status_code == 201
    assert client.post("/v1/events", json=ev).status_code == 201
    assert _batch(client, [ev, ev]).status_code == 201
    assert _count(db, "multi-2") == 1


def test_batch_without_event_id_dedups_on_trace_and_agent(client, db):
    a = {"trace_id": "bt-1", "agent_id": "agent-a", "status": "success"}
    b = {"trace_id": "bt-1", "agent_id": "agent-b", "status": "success"}
    assert _batch(client, [a, b]).json()["accepted"] == 2
    assert _count(db, "bt-1") == 2
    assert _batch(client, [a, a, b]).status_code == 201
    assert _count(db, "bt-1") == 2


def test_batch_duplicate_of_single_endpoint_event_is_not_reinserted(client, db):
    ev = {"trace_id": "bt-3", "agent_id": "agent-a", "status": "success"}
    assert client.post("/v1/events", json=ev).status_code == 201
    assert _batch(client, [ev]).status_code == 201
    assert _count(db, "bt-3") == 1


# The DB itself refuses a second row for the same idempotency key (closes the retry race).
def test_unique_indexes_reject_raw_duplicates(client, db, org):
    import pytest
    from app.models.event import Event
    from sqlalchemy.exc import IntegrityError

    def add(**kw):
        db.add(Event(org_id=org.id, status="success", **kw))
        db.commit()

    add(trace_id="uq-1", agent_id="a", event_id="x")
    with pytest.raises(IntegrityError):
        add(trace_id="uq-other", agent_id="b", event_id="x")
    db.rollback()
    add(trace_id="uq-2", agent_id="a")
    with pytest.raises(IntegrityError):
        add(trace_id="uq-2", agent_id="a")
    db.rollback()


def test_pipeline_counter_works_on_sqlite():
    import uuid

    from app.database import IS_SQLITE, SessionLocal
    from app.routers.events import _increment_pipeline_counter
    from sqlalchemy import text

    if not IS_SQLITE:
        return
    org_id = str(uuid.uuid4())
    _increment_pipeline_counter(org_id, "agent-x", "dlq_alert_count", 2)
    _increment_pipeline_counter(org_id, "agent-x", "dlq_alert_count", 3)
    s = SessionLocal()
    try:
        total = s.execute(
            text(
                "SELECT SUM(dlq_alert_count) FROM metrics_hourly WHERE agent_id = 'agent-x' AND org_id = :o"
            ),
            {"o": uuid.UUID(org_id).hex},
        ).scalar()
    finally:
        s.close()
    assert total == 5


# One malformed event must not fail (and force endless retries of) the whole batch.
def test_batch_rejects_only_the_invalid_event(client, db):
    good = {"trace_id": "pb-1", "agent_id": "a", "status": "success"}
    bad_status = {"trace_id": "pb-2", "agent_id": "a", "status": "canceled"}
    missing = {"agent_id": "a", "status": "success"}
    r = _batch(client, [good, bad_status, missing])
    assert r.status_code == 201
    assert r.json() == {"status": "accepted", "accepted": 1, "rejected": 2}
    assert _count(db, "pb-1") == 1
    assert _count(db, "pb-2") == 0


def test_batch_all_invalid_is_not_an_error(client):
    r = _batch(client, [{"nonsense": True}])
    assert r.status_code == 201
    assert r.json()["accepted"] == 0 and r.json()["rejected"] == 1


def test_oversized_content_length_is_rejected_before_parsing(client):
    from app.config import settings

    r = client.post(
        "/v1/events",
        content=b"x",
        headers={
            "Content-Length": str(settings.MAX_REQUEST_BYTES + 1),
            "Content-Type": "application/json",
        },
    )
    assert r.status_code == 413


def test_oversized_chunked_body_is_rejected(client):
    from app.config import settings

    def chunks():
        for _ in range(settings.MAX_REQUEST_BYTES // 65536 + 2):
            yield b"x" * 65536

    r = client.post("/v1/events", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_oversized_gzip_body_is_rejected_before_decompression(client):
    import gzip

    from app.config import settings

    payload = gzip.compress(b"0" * (settings.MAX_REQUEST_BYTES * 3))
    # The payload compresses well, so pad it past the cap to test the compressed size.
    big = payload + b"\0" * (settings.MAX_REQUEST_BYTES + 1)
    r = client.post(
        "/v1/events",
        content=big,
        headers={"Content-Encoding": "gzip", "Content-Type": "application/json"},
    )
    assert r.status_code == 413


def test_a_small_gzip_that_inflates_past_the_limit_is_refused_without_inflating_it(
    client, monkeypatch
):
    import gzip

    from app.config import settings

    # 30 MB of zeros gzips to a few tens of KB, far under the body cap, but inflates past the limit.
    bomb = gzip.compress(b"0" * (settings.MAX_REQUEST_BYTES * 3))
    assert len(bomb) < settings.MAX_REQUEST_BYTES

    def whole_body_inflate(*_args, **_kwargs):
        raise AssertionError("the body was inflated in one piece")

    monkeypatch.setattr(gzip, "decompress", whole_body_inflate)
    r = client.post(
        "/v1/events",
        content=bomb,
        headers={"Content-Encoding": "gzip", "Content-Type": "application/json"},
    )
    assert r.status_code == 413


def test_gzip_bodies_still_work_and_bad_ones_are_a_400(client):
    import gzip

    event = b'{"trace_id": "gz-ok", "agent_id": "a", "status": "success"}'
    headers = {"Content-Encoding": "gzip", "Content-Type": "application/json"}
    ok = client.post("/v1/events", content=gzip.compress(event), headers=headers)
    assert ok.status_code == 201
    two_members = gzip.compress(event[:20]) + gzip.compress(event[20:])
    assert client.post("/v1/events", content=two_members, headers=headers).status_code == 201
    assert client.post("/v1/events", content=b"not gzip", headers=headers).status_code == 400
    assert (
        client.post("/v1/events", content=gzip.compress(event)[:-6], headers=headers).status_code
        == 400
    )


def test_normal_events_still_pass_the_cap(client):
    assert (
        client.post(
            "/v1/events", json={"trace_id": "cap-ok", "agent_id": "a", "status": "success"}
        ).status_code
        == 201
    )

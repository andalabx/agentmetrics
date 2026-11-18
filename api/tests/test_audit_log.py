"""Audit log of destructive/config changes, and throttling of failed key attempts."""

import uuid

from tests.conftest import TEST_API_KEY


def _entries(client, **params):
    r = client.get("/v1/audit-log", params=params)
    assert r.status_code == 200, r.text
    return r.json()["entries"]


def test_deleting_an_agent_is_recorded(client):
    client.post("/v1/events", json={"trace_id": "d1", "agent_id": "doomed", "status": "success"})
    assert client.delete("/v1/agents/doomed").status_code == 204

    entry = next(e for e in _entries(client) if e["action"] == "agent.deleted")
    assert entry["entity_type"] == "agent" and entry["entity_id"] == "doomed"
    assert entry["details"] == {"events_deleted": 1}
    assert entry["client_ip"]


def test_failed_delete_is_not_recorded(client):
    assert client.delete("/v1/agents/never-existed").status_code == 404
    assert not [e for e in _entries(client) if e["action"] == "agent.deleted"]


def test_alert_rule_lifecycle_is_recorded(client):
    created = client.post(
        "/v1/alerts",
        json={
            "name": "r",
            "metric": "run_count",
            "operator": "gt",
            "threshold": 5,
            "window_minutes": 60,
        },
    ).json()
    client.patch(f"/v1/alerts/{created['id']}", json={"threshold": 9})
    client.delete(f"/v1/alerts/{created['id']}")

    actions = [e["action"] for e in _entries(client) if e["action"].startswith("alert_rule.")]
    assert sorted(actions) == ["alert_rule.created", "alert_rule.deleted", "alert_rule.updated"]
    updated = next(e for e in _entries(client) if e["action"] == "alert_rule.updated")
    assert updated["details"] == {"fields": ["threshold"]}


def test_channel_changes_are_logged_without_the_secret_target(client):
    url = "https://hooks.slack.com/services/T0/B0/very-secret-token"
    created = client.post(
        "/v1/channels", json={"type": "slack", "name": "Ops", "config": {"webhook_url": url}}
    )
    assert created.status_code == 201

    entry = next(e for e in _entries(client) if e["action"] == "channel.created")
    assert entry["details"] == {"type": "slack", "name": "Ops"}
    assert "very-secret-token" not in str(_entries(client))


def test_key_rotation_is_recorded_and_the_old_key_stops_working(client):
    new_key = client.post("/v1/auth/rotate-key").json()["api_key"]

    assert client.get("/v1/auth/me").status_code == 401  # the client still sends the old key
    entries = client.get("/v1/audit-log", headers={"Authorization": f"Bearer {new_key}"}).json()[
        "entries"
    ]
    assert any(e["action"] == "api_key.rotated" for e in entries)


def test_audit_log_requires_a_key_and_supports_filtering(client):
    client.post("/v1/events", json={"trace_id": "x", "agent_id": "a", "status": "success"})
    client.put("/v1/agents/a/name", json={"name": "Alpha"})
    client.delete("/v1/agents/a")

    only_deleted = _entries(client, action="agent.deleted")
    assert [e["action"] for e in only_deleted] == ["agent.deleted"]
    assert len(_entries(client, limit=1)) == 1

    assert client.get("/v1/audit-log", headers={"Authorization": ""}).status_code == 401


def test_ten_failed_attempts_block_the_address_until_the_window_passes(client):
    bad = {"Authorization": "Bearer am_not_a_real_key"}
    for _ in range(10):
        assert client.get("/v1/auth/me", headers=bad).status_code == 401

    blocked = client.get("/v1/auth/me", headers=bad)
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    # even a correct key is refused while the address is blocked
    assert (
        client.get("/v1/auth/me", headers={"Authorization": f"Bearer {TEST_API_KEY}"}).status_code
        == 429
    )


def test_a_successful_login_clears_the_failure_count(client):
    bad = {"Authorization": "Bearer nope"}
    for _ in range(9):
        client.get("/v1/auth/me", headers=bad)
    assert (
        client.get("/v1/auth/me", headers={"Authorization": f"Bearer {TEST_API_KEY}"}).status_code
        == 200
    )
    for _ in range(9):
        assert client.get("/v1/auth/me", headers=bad).status_code == 401


def test_throttle_is_per_address_and_bounded():
    from app.core import auth_throttle

    for _ in range(auth_throttle.MAX_FAILURES):
        auth_throttle.record_failure("10.0.0.1")
    auth_throttle.check_not_blocked("10.0.0.2")  # a different address is unaffected

    for i in range(auth_throttle._MAX_TRACKED_ADDRESSES + 50):
        auth_throttle.record_failure(f"addr-{uuid.uuid4()}-{i}")
    assert len(auth_throttle._failures) <= auth_throttle._MAX_TRACKED_ADDRESSES

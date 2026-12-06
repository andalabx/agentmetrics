# Keys limited to one scope: read, ingest or admin. The key made with the workspace stays admin.

import uuid

import pytest
from app.deps import scope_allows
from app.main import app
from fastapi.testclient import TestClient


def make(client, scope, name="k"):
    res = client.post("/v1/keys", json={"name": name, "scope": scope})
    assert res.status_code == 201, res.text
    return res.json()


def as_key(raw):
    return TestClient(app, headers={"X-API-Key": raw})


@pytest.mark.parametrize(
    ("scope", "method", "path", "allowed"),
    [
        ("admin", "DELETE", "/v1/agents/x", True),
        ("admin", "GET", "/v1/keys", True),
        ("read", "GET", "/v1/agents", True),
        ("read", "GET", "/v1/auth/me", True),
        ("read", "HEAD", "/v1/runs", True),
        ("read", "POST", "/v1/events", False),
        ("read", "PATCH", "/v1/alerts/1", False),
        ("read", "DELETE", "/v1/agents/x", False),
        ("read", "GET", "/v1/keys", False),
        ("read", "GET", "/v1/audit-log", False),
        ("read", "GET", "/v1/audit", False),
        ("read", "POST", "/v1/auth/rotate-key", False),
        ("ingest", "POST", "/v1/events", True),
        ("ingest", "POST", "/v1/events/", True),
        ("ingest", "POST", "/v1/events/batch", True),
        ("ingest", "POST", "/v1/traces", True),
        ("ingest", "POST", "/v1/infra/metrics", True),
        ("ingest", "POST", "/v1/heartbeat", True),
        ("ingest", "GET", "/v1/agents", False),
        ("ingest", "POST", "/v1/alerts", False),
        ("nonsense", "GET", "/v1/agents", False),
    ],
)
def test_what_each_scope_may_do(scope, method, path, allowed):
    assert scope_allows(scope, method, path) is allowed


class TestMakingKeys:
    def test_a_new_key_is_shown_once_and_never_stored_in_the_clear(self, client, db):
        made = make(client, "read", "Hermes")
        assert made["api_key"].startswith("am_read_") and made["prefix"] == made["api_key"][:14]
        assert made["name"] == "Hermes" and made["scope"] == "read"
        listed = client.get("/v1/keys").json()
        assert [k["name"] for k in listed] == ["Hermes"]
        assert "api_key" not in listed[0] and "key_hash" not in listed[0]
        from app.models.api_key import ApiKey

        assert made["api_key"] not in str(db.query(ApiKey).one().__dict__)

    def test_bad_scope_and_name_are_refused(self, client):
        assert client.post("/v1/keys", json={"name": "k", "scope": "root"}).status_code == 422
        assert client.post("/v1/keys", json={"name": " ", "scope": "read"}).status_code == 422

    def test_there_is_a_limit(self, client):
        for i in range(50):
            make(client, "read", f"k{i}")
        assert client.post("/v1/keys", json={"name": "x", "scope": "read"}).status_code == 409

    def test_the_workspace_key_is_still_admin(self, client):
        assert client.get("/v1/auth/me").json()["scope"] == "admin"
        assert client.get("/v1/keys").status_code == 200

    def test_making_and_revoking_are_audited_without_the_key(self, client):
        made = make(client, "read", "Hermes")
        assert client.delete(f"/v1/keys/{made['id']}").status_code == 204
        entries = client.get("/v1/audit-log").json()
        text = str(entries)
        assert "api_key.created" in text and "api_key.revoked" in text
        assert made["api_key"] not in text


class TestReadKey:
    def test_it_can_read(self, client):
        key = as_key(make(client, "read")["api_key"])
        assert key.get("/v1/agents").status_code == 200
        assert key.get("/v1/alerts").status_code == 200
        assert key.get("/v1/channels").status_code == 200
        assert key.get("/v1/recommendations").status_code == 200
        me = key.get("/v1/auth/me")
        assert me.status_code == 200 and me.json()["scope"] == "read"

    def test_it_cannot_change_anything(self, client):
        key = as_key(make(client, "read")["api_key"])
        assert (
            key.post(
                "/v1/events", json={"trace_id": "t", "agent_id": "a", "status": "success"}
            ).status_code
            == 403
        )
        assert key.post("/v1/alerts", json={}).status_code == 403
        assert key.patch("/v1/auth/me", json={"company_name": "x"}).status_code == 403
        assert key.delete("/v1/agents/a").status_code == 403
        assert key.post("/v1/auth/rotate-key").status_code == 403
        assert (
            key.patch(f"/v1/recommendations/{uuid.uuid4()}", json={"status": "open"}).status_code
            == 403
        )

    def test_it_cannot_see_keys_or_the_audit_log(self, client):
        key = as_key(make(client, "read")["api_key"])
        for path in ("/v1/keys", "/v1/audit-log", "/v1/audit"):
            res = key.get(path)
            assert res.status_code == 403, path
            assert res.json()["detail"] == "This key has the read scope and cannot do that."

    def test_a_denied_call_does_not_count_as_a_failed_login(self, client):
        key = as_key(make(client, "read")["api_key"])
        for _ in range(15):
            key.delete("/v1/agents/a")
        assert key.get("/v1/agents").status_code == 200


class TestIngestKey:
    def test_it_can_only_send(self, client):
        key = as_key(make(client, "ingest")["api_key"])
        body = {"trace_id": "t1", "agent_id": "a", "status": "success"}
        assert key.post("/v1/events", json=body).status_code == 201
        assert (
            key.post("/v1/events/batch", json={"events": [{**body, "trace_id": "t2"}]}).status_code
            == 201
        )
        assert key.get("/v1/agents").status_code == 403
        assert key.get("/v1/auth/me").status_code == 403


class TestRevoking:
    def test_a_revoked_key_stops_working_at_once(self, client):
        made = make(client, "read")
        key = as_key(made["api_key"])
        assert key.get("/v1/agents").status_code == 200
        assert client.delete(f"/v1/keys/{made['id']}").status_code == 204
        assert key.get("/v1/agents").status_code == 401
        assert client.get("/v1/keys").json() == []

    def test_a_key_cannot_revoke_itself(self, client):
        made = make(client, "admin")
        key = as_key(made["api_key"])
        res = key.delete(f"/v1/keys/{made['id']}")
        assert (
            res.status_code == 409 and res.json()["detail"] == "This is the key you are using now."
        )
        assert key.get("/v1/agents").status_code == 200

    def test_unknown_and_malformed_ids(self, client):
        assert client.delete(f"/v1/keys/{uuid.uuid4()}").status_code == 404
        assert client.delete("/v1/keys/not-a-uuid").status_code == 422

    def test_last_used_is_noted(self, client):
        made = make(client, "read")
        assert client.get("/v1/keys").json()[0]["last_used_at"] is None
        as_key(made["api_key"]).get("/v1/agents")
        assert client.get("/v1/keys").json()[0]["last_used_at"] is not None


def test_a_wrong_key_is_still_refused(client):
    assert as_key("am_read_nonsense").get("/v1/agents").status_code == 401

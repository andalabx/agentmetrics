# The MCP server at /mcp on the API's own address. Only when the agentmetrics-mcp package is
# installed; the full round trip with a real key is in the package's live tests.

import pytest

pytest.importorskip("agentmetrics_mcp")


def test_mcp_needs_a_key_and_says_how_to_get_one(client):
    res = client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": ""}
    )
    assert res.status_code == 401
    assert "Access keys" in res.json()["error"]


def test_a_get_to_mcp_is_not_swallowed_by_the_dashboard(client):
    res = client.get("/mcp", headers={"Authorization": ""})
    assert res.status_code == 401 and res.headers["content-type"].startswith("application/json")


def test_the_trailing_slash_is_the_same_door(client):
    assert client.post("/mcp/", json={}, headers={"Authorization": ""}).status_code == 401


def test_mcp_responses_get_the_api_security_headers(client):
    res = client.post("/mcp", json={}, headers={"Authorization": ""})
    assert res.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"

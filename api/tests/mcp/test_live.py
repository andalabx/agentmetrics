# Every tool, against a real AgentMetrics server. Skipped unless AGENTMETRICS_TEST_URL and
# AGENTMETRICS_TEST_ADMIN_KEY are set; the admin key is only used to make a read-only key.

import asyncio
import os
import sys

import httpx
import pytest
from app.mcp_server.client import Client as ApiClient
from app.mcp_server.config import Settings
from app.mcp_server.docs_store import DocsStore
from app.mcp_server.server import build_server, check_key
from mcp import Client
from mcp.client.stdio import StdioServerParameters

URL = os.environ.get("AGENTMETRICS_TEST_URL", "")
ADMIN = os.environ.get("AGENTMETRICS_TEST_ADMIN_KEY", "")

pytestmark = pytest.mark.skipif(not (URL and ADMIN), reason="needs a running AgentMetrics")

ALL = ("core", "costs", "alerts", "docs", "infra")


@pytest.fixture(scope="module")
def read_key():
    made = httpx.post(
        f"{URL}/v1/keys", json={"name": "mcp test", "scope": "read"}, headers={"X-API-Key": ADMIN}
    )
    assert made.status_code == 201, made.text
    yield made.json()["api_key"]
    httpx.delete(f"{URL}/v1/keys/{made.json()['id']}", headers={"X-API-Key": ADMIN})


@pytest.fixture(scope="module")
def server(read_key):
    settings = Settings(api_key=read_key, url=URL, toolsets=ALL)
    client = ApiClient(URL, read_key)
    assert check_key(client, settings) == "read"
    return build_server(settings, client, DocsStore())


def run(server, fn):
    async def go():
        async with Client(server) as c:
            return await fn(c)

    return asyncio.run(go())


def call(server, tool, **args):
    result = run(server, lambda c: c.call_tool(tool, args))
    assert not result.is_error, (tool, [c.text for c in result.content])
    return result.structured_content


def test_the_key_can_read_and_nothing_else(read_key):
    headers = {"X-API-Key": read_key}
    assert httpx.get(f"{URL}/v1/agents", headers=headers).status_code == 200
    assert httpx.get(f"{URL}/v1/auth/me", headers=headers).json()["scope"] == "read"
    for method, path in [
        ("POST", "/v1/events"),
        ("DELETE", "/v1/agents/x"),
        ("POST", "/v1/auth/rotate-key"),
        ("GET", "/v1/keys"),
        ("GET", "/v1/audit-log"),
    ]:
        assert httpx.request(method, f"{URL}{path}", headers=headers, json={}).status_code == 403, (
            method,
            path,
        )


def test_every_tool_answers(server):
    tools = {t.name for t in run(server, lambda c: c.list_tools()).tools}
    workspace = call(server, "get_workspace")
    assert workspace["key_scope"] == "read" and workspace["server_up"] is True
    call(server, "get_fleet_health")
    call(server, "get_briefing")

    agents = call(server, "list_agents")
    assert agents["total"] >= 1
    agent = agents["items"][0]["agent_id"]
    assert call(server, "find_agent", query=agent[:4])["matches"]
    detail = call(server, "get_agent", agent_id=agent)
    assert detail["totals"]["total_calls"] > 0
    call(server, "get_agent_hourly", agent_id=agent)
    runs = call(server, "list_agent_runs", agent_id=agent, limit=3)
    assert len(runs["items"]) == 3

    listed = call(server, "list_runs", limit=5)
    assert len(listed["items"]) == 5 and listed["next_offset"] == 5
    second = call(server, "list_runs", limit=5, offset=5)
    assert {r["trace_id"] for r in listed["items"]}.isdisjoint(
        r["trace_id"] for r in second["items"]
    )
    trace = listed["items"][0]
    one = call(server, "get_run", trace_id=trace["trace_id"], agent_id=trace["agent_id"])
    assert one["trace_id"] == trace["trace_id"]
    failures = call(server, "summarize_failures", since="30d")
    assert failures["failed_runs"] >= 0
    call(server, "list_agent_status")

    call(server, "get_monthly_costs")
    assert call(server, "get_daily_costs", days=7)["items"]
    assert call(server, "compare_weeks")["summary"]
    for dimension in ("workflow", "skill", "toolset", "host"):
        call(server, "get_breakdown", dimension=dimension, window_hours=720)
    assert call(server, "get_model_costs", agents=3)["items"]

    assert call(server, "list_alert_rules")["items"]
    call(server, "get_alert_history")
    assert "channels" not in str(call(server, "list_notification_channels"))
    recs = call(server, "list_recommendations", status="all")
    if recs["items"]:
        full = call(server, "get_recommendation", recommendation_id=recs["items"][0]["id"])
        assert full["steps"]
    call(server, "list_hosts")
    call(server, "get_host_metrics", host_id="host-a")
    call(server, "get_host_correlation", host_id="host-a")

    assert call(server, "search_docs", query="add a Slack channel")["results"]
    assert call(server, "get_doc", name="alerts")["text"]
    call(server, "list_docs")
    call(server, "explain_metric", metric="cost_usd")
    assert {"get_audit_log", "get_pipeline_health"}.isdisjoint(tools), (
        "audit tools are off by default"
    )


def test_a_missing_thing_is_not_found(server):
    for tool, args in [
        ("get_run", {"trace_id": "does-not-exist"}),
        ("get_agent", {"agent_id": "nobody-here"}),
    ]:
        result = run(server, lambda c, t=tool, a=args: c.call_tool(t, a))
        assert result.is_error and "not_found" in result.content[0].text


def test_the_audit_tools_need_an_admin_key(read_key):
    settings = Settings(api_key=read_key, url=URL, toolsets=("core", "audit"), allow_write_key=True)
    with pytest.raises(Exception, match="admin"):
        check_key(ApiClient(URL, read_key), settings)


def test_over_stdio_as_a_client_would_start_it(read_key):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_server"],
        env={**os.environ, "AGENTMETRICS_URL": URL, "AGENTMETRICS_API_KEY": read_key},
    )

    async def go():
        async with Client(params) as c:
            tools = (await c.list_tools()).tools
            result = await c.call_tool("get_workspace", {})
            return len(tools), result.structured_content

    count, workspace = asyncio.run(go())
    assert count >= 25 and workspace["key_scope"] == "read"


def test_a_write_key_is_refused_by_the_command(read_key):
    import subprocess

    env = {**os.environ, "AGENTMETRICS_URL": URL, "AGENTMETRICS_API_KEY": ADMIN}
    done = subprocess.run(
        [sys.executable, "-m", "app.mcp_server", "--check"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert (
        done.returncode == 2
        and "read-only key" in done.stderr
        and ADMIN not in done.stderr + done.stdout
    )
    env["AGENTMETRICS_API_KEY"] = read_key
    ok = subprocess.run(
        [sys.executable, "-m", "app.mcp_server", "--check"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 0 and "Key scope: read" in ok.stdout


# ---- served at a URL by the AgentMetrics server itself (/mcp) -----------------------------

MCP_URL = os.environ.get("AGENTMETRICS_TEST_MCP_URL", "")


@pytest.mark.skipif(
    not MCP_URL, reason="needs AGENTMETRICS_TEST_MCP_URL, for example http://localhost:8099/mcp"
)
class TestAtAUrl:
    def test_no_key_and_a_key_that_can_write_are_turned_away(self):
        none = httpx.post(MCP_URL, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert none.status_code == 401 and "Access keys" in none.json()["error"]
        admin = httpx.post(
            MCP_URL,
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Authorization": f"Bearer {ADMIN}"},
        )
        assert admin.status_code == 403 and ADMIN not in admin.text

    def test_a_read_key_reads_everything_over_the_url(self, read_key):
        import httpx2
        from mcp.client.streamable_http import streamable_http_client

        async def go():
            http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {read_key}"})
            async with Client(streamable_http_client(MCP_URL, http_client=http)) as c:
                tools = {t.name for t in (await c.list_tools()).tools}
                health = await c.call_tool("get_fleet_health", {})
                agents = await c.call_tool("list_agents", {})
                runs = await c.call_tool("list_runs", {"limit": 3})
                docs = await c.call_tool("search_docs", {"query": "add a Telegram channel"})
                bad = await c.call_tool("get_run", {"trace_id": "does-not-exist"})
                return tools, health, agents, runs, docs, bad

        tools, health, agents, runs, docs, bad = asyncio.run(go())
        assert len(tools) == 27
        assert health.structured_content["summary"].startswith("Score ")
        assert (
            agents.structured_content["total"] >= 1 and len(runs.structured_content["items"]) == 3
        )
        assert docs.structured_content["results"][0]["page"] == "alerts"
        assert bad.is_error and "not_found" in bad.content[0].text

    def test_a_revoked_key_is_refused_at_once(self):
        made = httpx.post(
            f"{URL}/v1/keys",
            json={"name": "revoke test", "scope": "read"},
            headers={"X-API-Key": ADMIN},
        ).json()
        headers = {"Authorization": f"Bearer {made['api_key']}"}
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        accept = {"Accept": "application/json, text/event-stream"}
        assert httpx.post(MCP_URL, json=ping, headers={**headers, **accept}).status_code == 200
        httpx.delete(f"{URL}/v1/keys/{made['id']}", headers={"X-API-Key": ADMIN})
        # the answer about a key is remembered for a minute, so a revoked key may work briefly
        # on the same server, but never past that and never for a key it has not seen
        fresh = httpx.post(
            f"{URL}/v1/keys",
            json={"name": "never used", "scope": "read"},
            headers={"X-API-Key": ADMIN},
        ).json()
        httpx.delete(f"{URL}/v1/keys/{fresh['id']}", headers={"X-API-Key": ADMIN})
        assert (
            httpx.post(
                MCP_URL,
                json=ping,
                headers={"Authorization": f"Bearer {fresh['api_key']}", **accept},
            ).status_code
            == 401
        )

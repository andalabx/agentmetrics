# The MCP server served at a URL: a key on every request, read-only keys only.

import asyncio
import json
from typing import Any

import httpx
import httpx2
import pytest
from app.mcp_server.config import ConfigError, Settings, load_for_http
from app.mcp_server.docs_store import DocsStore
from app.mcp_server.http import McpHttp, standalone_app
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

READ = "am_read_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
OTHER = "am_read_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
ADMIN = "am_admin_CCCCCCCCCCCCCCCCCCCCCCCCCCCC"
INGEST = "am_ingest_DDDDDDDDDDDDDDDDDDDDDDDDDDDD"


@pytest.fixture
def mcp_http(api):
    api.keys = {READ: "read", OTHER: "read", ADMIN: "admin", INGEST: "ingest"}
    settings = Settings(api_key="", url="")
    return McpHttp(
        settings,
        base_url="http://agentmetrics.test",
        docs=DocsStore(),
        transport=httpx.MockTransport(api),
    )


def with_app(mcp_http, fn):
    app = standalone_app(mcp_http)

    async def go():
        async with mcp_http.lifespan():
            transport = httpx2.ASGITransport(app=app)
            return await fn(transport)

    return asyncio.run(go())


def raw(mcp_http, headers=None, path="/mcp", body=None):
    async def fn(transport):
        async with httpx2.AsyncClient(transport=transport, base_url="http://localhost:8099") as c:
            return await c.post(
                path,
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                    **(headers or {}),
                },
                content=json.dumps(body or {"jsonrpc": "2.0", "id": 1, "method": "ping"}),
            )

    return with_app(mcp_http, fn)


def connect(mcp_http, headers, work):
    async def fn(transport):
        client = httpx2.AsyncClient(
            transport=transport, headers=headers, base_url="http://localhost:8099"
        )
        async with Client(
            streamable_http_client("http://localhost:8099/mcp", http_client=client)
        ) as c:
            return await work(c)

    return with_app(mcp_http, fn)


def test_no_key_is_turned_away_and_told_how_to_get_one(mcp_http):
    res = raw(mcp_http)
    assert res.status_code == 401
    assert "Authorization: Bearer" in res.json()["error"] and "Access keys" in res.json()["error"]


def test_a_wrong_key_is_refused(mcp_http):
    res = raw(mcp_http, {"Authorization": "Bearer am_read_nonsense"})
    assert res.status_code == 401 and "refused" in res.json()["error"]


@pytest.mark.parametrize("key", [ADMIN, INGEST])
def test_a_key_that_can_do_more_than_read_is_refused(mcp_http, key):
    res = raw(mcp_http, {"Authorization": f"Bearer {key}"})
    assert res.status_code == 403
    assert "Use a read-only access key" in res.json()["error"] and key not in res.text


def test_a_read_key_lists_the_tools_and_calls_one(mcp_http):
    async def work(c):
        tools = {t.name for t in (await c.list_tools()).tools}
        result = await c.call_tool("get_fleet_health", {})
        return tools, result

    tools, result = connect(mcp_http, {"Authorization": f"Bearer {READ}"}, work)
    assert len(tools) == 27 and "get_run" in tools
    assert not result.is_error and result.structured_content["summary"].startswith("Score ")


def test_the_x_api_key_header_works_too(mcp_http):
    async def work(c):
        return (await c.call_tool("get_workspace", {})).structured_content

    out = connect(mcp_http, {"X-API-Key": READ}, work)
    assert out["key_scope"] == "read" and out["company"] == "My Agents"


def test_a_trailing_slash_works(mcp_http):
    res = raw(mcp_http, {"Authorization": f"Bearer {READ}"}, path="/mcp/")
    assert res.status_code == 200


def test_each_caller_reads_with_its_own_key(mcp_http, api):
    async def fn(transport):
        for key in (READ, OTHER):
            client = httpx2.AsyncClient(
                transport=transport,
                headers={"Authorization": f"Bearer {key}"},
                base_url="http://localhost:8099",
            )
            async with Client(
                streamable_http_client("http://localhost:8099/mcp", http_client=client)
            ) as c:
                await c.call_tool("list_agents", {})

    with_app(mcp_http, fn)
    reads = [r for r in api.requests if r.url.path == "/v1/agents"]
    assert {r.headers["x-api-key"] for r in reads} == {READ, OTHER}


def test_it_only_reads_and_never_shows_a_key(mcp_http, api):
    async def work(c):
        calls: list[tuple[str, dict[str, Any]]] = [
            ("list_agents", {}),
            ("get_model_costs", {}),
            ("list_recommendations", {}),
        ]
        results = [await c.call_tool(name, args) for name, args in calls]
        return json.dumps([r.structured_content for r in results])

    text = connect(mcp_http, {"Authorization": f"Bearer {READ}"}, work)
    assert {r.method for r in api.requests} == {"GET"}
    assert READ not in text


def test_a_revoked_key_stops_working(mcp_http, api):
    assert raw(mcp_http, {"Authorization": f"Bearer {OTHER}"}).status_code == 200
    # a new gate remembers nothing, so the next request asks AgentMetrics again
    del api.keys[OTHER]
    fresh = McpHttp(
        Settings(api_key="", url=""),
        base_url="http://agentmetrics.test",
        docs=DocsStore(),
        transport=httpx.MockTransport(api),
    )
    assert raw(fresh, {"Authorization": f"Bearer {OTHER}"}).status_code == 401


def test_the_audit_group_is_not_served_over_http():
    with pytest.raises(ConfigError, match="not served over HTTP"):
        load_for_http({"AGENTMETRICS_MCP_TOOLSETS": "core,audit"})
    assert load_for_http({}).toolsets == ("core", "costs", "alerts", "docs")


def test_the_command_serves_at_a_url_on_its_own():
    from app.mcp_server.cli import _parser

    args = _parser().parse_args(["--transport", "streamable-http", "--port", "8201"])
    assert args.transport == "streamable-http" and args.port == 8201 and args.host == "127.0.0.1"
    assert _parser().parse_args([]).transport == "stdio"

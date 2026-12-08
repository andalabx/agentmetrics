import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.mcp_server.client import Client as ApiClient
from app.mcp_server.config import Settings
from app.mcp_server.docs_store import DocsStore
from app.mcp_server.server import build_server
from mcp import Client

FIXTURES = Path(__file__).parent / "fixtures"
KEY = "am_read_SECRETKEYVALUE1234567890"

# Real responses from a running AgentMetrics, saved once and replayed here.
_EXACT = {
    "/health": "health",
    "/v1/auth/me": "v1_auth_me",
    "/v1/fleet/health": "v1_fleet_health",
    "/v1/fleet/briefing": "v1_fleet_briefing",
    "/v1/agents": "v1_agents",
    "/v1/agents/names": "v1_agents_names",
    "/v1/agents/research-agent": "v1_agents_research-agent",
    "/v1/agents/research-agent/hourly": "v1_agents_research-agent_hourly",
    "/v1/agents/research-agent/runs": "v1_agents_research-agent_runs_limit_2",
    "/v1/runs": "v1_runs_limit_2",
    "/v1/runs/research-agent-29": "v1_runs_research-agent-29_agent_id_research-agent",
    "/v1/stats/monthly": "v1_stats_monthly",
    "/v1/stats/daily-cost": "v1_stats_daily-cost_days_7",
    "/v1/stats/week-comparison": "v1_stats_week-comparison",
    "/v1/stats/by-workflow": "v1_stats_by-workflow",
    "/v1/stats/by-skill": "v1_stats_by-skill",
    "/v1/stats/by-toolset": "v1_stats_by-toolset",
    "/v1/stats/by-host": "v1_stats_by-host",
    "/v1/alerts": "v1_alerts",
    "/v1/alerts/history": "v1_alerts_history_limit_3",
    "/v1/channels": "v1_channels",
    "/v1/recommendations": "v1_recommendations",
    "/v1/monitoring": "v1_monitoring",
    "/v1/slo": "v1_slo",
    "/v1/audit-log": "v1_audit-log_limit_3",
    "/v1/audit": "v1_audit",
    "/v1/infra/hosts": "v1_infra_hosts",
    "/v1/infra/metrics": "v1_infra_metrics_host_id_host-a",
    "/v1/infra/correlation": "v1_infra_correlation_host_id_host-a",
}


def load(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def last(api: "FakeApi", path: str) -> httpx.Request:
    """The newest request the server made to one path."""
    return [r for r in api.requests if r.url.path == path][-1]


class FakeApi:
    """Stands in for the AgentMetrics server and remembers every request it was sent."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.override: dict[str, Any] = {}
        self.status: dict[str, int] = {}
        # When set, only these keys are known, each with its scope.
        self.keys: dict[str, str] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if self.keys:
            sent = request.headers.get("x-api-key", "")
            if sent not in self.keys:
                return httpx.Response(401, json={"detail": "Invalid API key"})
            if path == "/v1/auth/me":
                return httpx.Response(200, json={**load("v1_auth_me"), "scope": self.keys[sent]})
        if path in self.status:
            return httpx.Response(self.status[path], json={"detail": "x"})
        if path in self.override:
            return httpx.Response(200, json=self.override[path])
        if path in _EXACT:
            return httpx.Response(200, json=load(_EXACT[path]))
        known = {a["agent_id"] for a in load("v1_agents")}
        if (
            path.startswith("/v1/agents/")
            and path.count("/") == 3
            and path.rsplit("/", 1)[1] in known
        ):
            detail = load("v1_agents_research-agent")
            return httpx.Response(200, json={**detail, "agent_id": path.rsplit("/", 1)[1]})
        if path.startswith("/v1/recommendations/"):
            wanted = path.rsplit("/", 1)[1]
            for rec in load("v1_recommendations"):
                if rec["id"] == wanted:
                    return httpx.Response(200, json=rec)
        return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture
def api() -> FakeApi:
    return FakeApi()


def make_settings(**over: Any) -> Settings:
    base: dict[str, Any] = {"api_key": KEY, "url": "http://agentmetrics.test"}
    base.update(over)
    return Settings(**base)


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def server(api: FakeApi, settings: Settings):  # type: ignore[no-untyped-def]  # returns a test double that the tests treat as the server
    client = ApiClient(settings.url, settings.api_key, transport=httpx.MockTransport(api))
    return build_server(settings, client, DocsStore())


def call(server: Any, tool: str, /, **arguments: Any) -> Any:
    async def go() -> Any:
        async with Client(server) as c:
            return await c.call_tool(tool, arguments)

    return asyncio.run(go())


def ok(server: Any, tool: str, /, **arguments: Any) -> dict[str, Any]:
    result = call(server, tool, **arguments)
    assert not result.is_error, [c.text for c in result.content]
    return result.structured_content  # type: ignore[no-any-return]  # the mcp client types structured_content as Any


def error(server: Any, tool: str, /, **arguments: Any) -> str:
    result = call(server, tool, **arguments)
    assert result.is_error, result.structured_content
    return " ".join(c.text for c in result.content)

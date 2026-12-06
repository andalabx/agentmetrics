# The audit toolset (opt in, needs a key with the admin scope): who changed what, how redaction
# is used and how healthy ingest is.

from typing import Any

from mcp.server import MCPServer

from agentmetrics_mcp.context import Context, read_tool
from agentmetrics_mcp.errors import fail
from agentmetrics_mcp.text import as_of, clean, fit, page, percent, utc


def register(mcp: MCPServer, ctx: Context) -> None:
    tool = read_tool(mcp)

    @tool
    def get_audit_log(
        action: str | None = None, limit: int | None = None, offset: int = 0
    ) -> dict[str, Any]:
        """Who changed or deleted what, and from which address. action filters by name, such as agent.deleted or channel.created."""
        size = ctx.limit(limit)
        data = ctx.client.get(
            "/v1/audit-log", {"action": action, "limit": size, "offset": max(0, offset)}
        )
        items = [
            {
                "id": e.get("id"),
                "action": clean(e.get("action"), 80),
                "entity_type": clean(e.get("entity_type"), 60),
                "entity_id": clean(e.get("entity_id"), 200),
                "details": e.get("details"),
                "client_ip": clean(e.get("client_ip"), 60),
                "at": utc(e.get("created_at")),
            }
            for e in data.get("entries", [])
        ]
        more = len(items) == size
        result = page(items, offset + len(items) + (1 if more else 0), offset, size)
        result["total"] = None if more else offset + len(items)
        return fit({**result, "offset": offset})

    @tool
    def get_redaction_audit(window_hours: int = 24, agent_id: str | None = None) -> dict[str, Any]:
        """How the redaction policy has been used over the last 1 to 720 hours: runs in debug mode, runs with no policy, and flagged events."""
        if not 1 <= window_hours <= 720:
            raise fail("invalid_argument", "window_hours must be from 1 to 720.")
        data = ctx.client.get("/v1/audit", {"window_hours": window_hours, "agent_id": agent_id})
        flagged = [
            {
                "trace_id": clean(f.get("trace_id"), 200),
                "agent_id": clean(f.get("agent_id"), 200),
                "at": utc(f.get("timestamp")),
                "reason": clean(f.get("flag_reason"), 200),
            }
            for f in (data.get("flagged_events") or [])[: ctx.settings.max_rows]
        ]
        return fit(
            {
                "as_of": as_of(),
                "summary": data.get("summary"),
                "policy_versions": data.get("policy_versions"),
                "flagged_events": flagged,
            }
        )

    @tool
    def get_pipeline_health(window_hours: int = 24) -> dict[str, Any]:
        """Ingest health over the last 1 to 720 hours: success rate, freshness, latency, cost and the most common errors."""
        if not 1 <= window_hours <= 720:
            raise fail("invalid_argument", "window_hours must be from 1 to 720.")
        s = ctx.client.get("/v1/slo", {"window_hours": window_hours})
        runs = s.get("runs") or {}
        return fit(
            {
                "as_of": as_of(),
                "window_hours": window_hours,
                "runs": {
                    **runs,
                    "success_rate_text": percent(runs.get("success_rate")),
                    "error_rate_text": percent(runs.get("error_rate")),
                },
                "freshness": s.get("freshness"),
                "latency": s.get("latency"),
                "cost": s.get("cost"),
                "top_errors": [
                    {"error": clean(e.get("message")), "count": e.get("count")}
                    for e in (s.get("top_errors") or [])[:10]
                ],
                "pipeline": s.get("pipeline"),
            }
        )

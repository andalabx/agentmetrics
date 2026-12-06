# The infra toolset (opt in): hosts and their metrics.

from typing import Any

from mcp.server import MCPServer

from agentmetrics_mcp.context import Context, read_tool
from agentmetrics_mcp.errors import fail
from agentmetrics_mcp.text import as_of, clean, fit, page, utc


def register(mcp: MCPServer, ctx: Context) -> None:
    tool = read_tool(mcp)

    @tool
    def list_hosts() -> dict[str, Any]:
        """The hosts that report metrics, and when each was last seen."""
        rows = ctx.client.get("/v1/infra/hosts")
        items = [
            {
                "host_id": clean(h.get("host_id"), 200),
                "last_seen": utc(h.get("last_seen")),
                "metric_count": h.get("metric_count"),
            }
            for h in rows
        ]
        return fit({**page(items, len(items), 0, len(items)), "offset": 0})

    @tool
    def get_host_metrics(host_id: str, window_hours: int = 1, limit: int = 100) -> dict[str, Any]:
        """CPU, memory, disk and network samples for one host over the last 1 to 168 hours."""
        if not 1 <= window_hours <= 168:
            raise fail("invalid_argument", "window_hours must be from 1 to 168.")
        size = max(1, min(limit, ctx.settings.max_rows * 4))
        rows = ctx.client.get(
            "/v1/infra/metrics", {"host_id": host_id, "window_hours": window_hours, "limit": size}
        )
        keep = (
            "cpu_pct",
            "mem_used_mb",
            "mem_total_mb",
            "disk_used_pct",
            "net_rx_kbps",
            "net_tx_kbps",
        )
        items = [{"ts": utc(r.get("ts")), **{k: r.get(k) for k in keep}} for r in rows]
        return fit(
            {**page(items, len(items), 0, size), "offset": 0, "host_id": clean(host_id, 200)}
        )

    @tool
    def get_host_correlation(host_id: str, window_hours: int = 1) -> dict[str, Any]:
        """Agent activity lined up with one host's metrics over the last 1 to 168 hours: runs, failures and cost beside CPU and memory."""
        if not 1 <= window_hours <= 168:
            raise fail("invalid_argument", "window_hours must be from 1 to 168.")
        data = ctx.client.get(
            "/v1/infra/correlation", {"host_id": host_id, "window_hours": window_hours}
        )
        return fit({"as_of": as_of(), **data})

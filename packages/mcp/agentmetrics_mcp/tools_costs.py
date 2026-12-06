# The costs toolset: spend and usage.

from typing import Any

from mcp.server import MCPServer

from agentmetrics_mcp.context import Context, read_tool
from agentmetrics_mcp.errors import fail
from agentmetrics_mcp.text import as_of, clean, duration, fit, money, percent

_DIMENSIONS = ("workflow", "skill", "toolset", "host")
_TOP_AGENTS = 10


def _change(block: dict[str, Any], kind: str) -> dict[str, Any]:
    cur, prev, pct = block.get("current"), block.get("previous"), block.get("pct_change")
    out: dict[str, Any] = {"current": cur, "previous": prev, "change_pct": pct}
    if kind == "cost":
        out.update(current_text=money(cur), previous_text=money(prev))
    elif kind == "rate":
        out.update(current_text=percent(cur), previous_text=percent(prev))
    elif kind == "duration":
        out.update(current_text=duration(cur), previous_text=duration(prev))
    return out


def register(mcp: MCPServer, ctx: Context) -> None:
    tool = read_tool(mcp)

    @tool
    def get_monthly_costs() -> dict[str, Any]:
        """Spend this month, last month, the last six months and all time. Cost is in US dollars."""
        m = ctx.client.get("/v1/stats/monthly")

        def block(b: dict[str, Any] | None) -> dict[str, Any]:
            b = b or {}
            return {**b, "total_cost_text": money(b.get("total_cost_usd"))}

        return fit(
            {
                "as_of": as_of(),
                "this_month": block(m.get("this_month")),
                "last_month": block(m.get("last_month")),
                "all_time": block(m.get("all_time")),
                "history": [
                    {**b, "total_cost_text": money(b.get("total_cost_usd"))}
                    for b in m.get("history") or []
                ],
            }
        )

    @tool
    def get_daily_costs(days: int = 14) -> dict[str, Any]:
        """Spend and runs per day for the last 1 to 90 days."""
        if not 1 <= days <= 90:
            raise fail("invalid_argument", "days must be from 1 to 90.")
        rows = ctx.client.get("/v1/stats/daily-cost", {"days": days})
        return fit(
            {
                "as_of": as_of(),
                "items": [{**r, "cost_text": money(r.get("cost_usd"))} for r in rows],
            }
        )

    @tool
    def compare_weeks() -> dict[str, Any]:
        """The last 7 days against the 7 before: runs, cost, error rate and average duration."""
        w = ctx.client.get("/v1/stats/week-comparison")
        cost = w.get("cost_usd") or {}
        rate = w.get("error_rate") or {}
        parts = []
        if cost.get("pct_change") is not None:
            parts.append(
                f"Cost is {'up' if cost['pct_change'] > 0 else 'down'} {abs(cost['pct_change']):.0f}%."
            )
        if rate.get("current") is not None:
            parts.append(f"Error rate is {percent(rate.get('current'))}.")
        return {
            "as_of": as_of(),
            "runs": _change(w.get("runs") or {}, "count"),
            "cost": _change(cost, "cost"),
            "error_rate": _change(rate, "rate"),
            "average_duration": _change(w.get("duration_ms") or {}, "duration"),
            "summary": " ".join(parts) or "Not enough data to compare yet.",
        }

    @tool
    def get_breakdown(dimension: str = "workflow", window_hours: int = 24) -> dict[str, Any]:
        """Usage by workflow, skill, toolset or host over the last 1 to 720 hours: runs, cost, failures and average duration."""
        if dimension not in _DIMENSIONS:
            raise fail("invalid_argument", f"dimension must be one of {', '.join(_DIMENSIONS)}.")
        if not 1 <= window_hours <= 720:
            raise fail("invalid_argument", "window_hours must be from 1 to 720.")
        data = ctx.client.get(f"/v1/stats/by-{dimension}", {"window_hours": window_hours})
        items = [
            {
                "name": clean(i.get("name"), 120),
                "runs": i.get("runs"),
                "failed_runs": i.get("failed_runs"),
                "cost_usd": i.get("cost_usd"),
                "cost_text": money(i.get("cost_usd")),
                "avg_duration_text": duration(i.get("avg_duration_ms")),
            }
            for i in data.get("items", [])[: ctx.settings.max_rows]
        ]
        return fit(
            {"as_of": as_of(), "dimension": dimension, "window_hours": window_hours, "items": items}
        )

    @tool
    def get_model_costs(agents: int = 5) -> dict[str, Any]:
        """Which models cost the most, added up across the agents that spend the most. agents is how many of the top spenders to include (1 to 10)."""
        if not 1 <= agents <= _TOP_AGENTS:
            raise fail("invalid_argument", f"agents must be from 1 to {_TOP_AGENTS}.")
        listed = ctx.client.get("/v1/agents", {"limit": 500})
        top = sorted(listed, key=lambda a: a.get("total_cost") or 0, reverse=True)[:agents]
        from agentmetrics_mcp.client import seg

        totals: dict[str, dict[str, Any]] = {}
        for a in top:
            detail = ctx.client.get(f"/v1/agents/{seg(str(a.get('agent_id')))}")
            for m in detail.get("cost_by_model") or []:
                name = clean(m.get("model"), 120) or "unknown"
                t = totals.setdefault(name, {"model": name, "cost_usd": 0.0, "runs": 0})
                t["cost_usd"] += m.get("cost_usd") or 0.0
                t["runs"] += m.get("calls") or 0
        items = sorted(totals.values(), key=lambda t: -t["cost_usd"])
        for t in items:
            t["cost_text"] = money(t["cost_usd"])
        return {
            "as_of": as_of(),
            "agents_included": len(top),
            "items": items[:15],
            "note": "Adds up the models of the agents that spend the most. Other agents are not counted.",
        }

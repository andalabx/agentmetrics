# The alerts toolset: rules, history, channels and recommendations.

from datetime import timedelta
from typing import Any

from mcp.server import MCPServer

from agentmetrics_mcp.client import seg
from agentmetrics_mcp.context import Context, read_tool, run_item
from agentmetrics_mcp.errors import fail
from agentmetrics_mcp.text import as_of, clean, fit, iso, page, parse_time, utc

_OPERATORS = {"gt": "above", "gte": "at or above", "lt": "below", "lte": "at or below"}
_STATUSES = ("open", "in_progress", "snoozed", "dismissed", "done")


def _rule(r: dict[str, Any], ctx: Context) -> dict[str, Any]:
    agent = r.get("agent_id")
    return {
        "id": r.get("id"),
        "name": clean(r.get("name"), 120),
        "metric": r.get("metric"),
        "operator": r.get("operator"),
        "operator_text": _OPERATORS.get(str(r.get("operator")), r.get("operator")),
        "threshold": r.get("threshold"),
        "window_minutes": r.get("window_minutes"),
        "agent_id": clean(agent, 200),
        "scope": ctx.display(agent) or clean(agent, 200) if agent else "All agents",
        "enabled": r.get("enabled"),
    }


def _recommendation(r: dict[str, Any], full: bool) -> dict[str, Any]:
    out = {
        "id": r.get("id"),
        "title": clean(r.get("title"), 200),
        "summary": clean(r.get("summary"), 400),
        "area": r.get("area"),
        "priority": r.get("priority"),
        "status": r.get("status"),
        "agent_id": clean(r.get("agent_id"), 200),
        "estimated_savings_usd": r.get("estimated_savings_usd"),
        "first_seen": utc(r.get("first_seen_at")),
    }
    if full:
        action = r.get("action") or {}
        out.update(
            {
                "why": clean(r.get("why"), 500),
                "evidence": [clean(e, 300) for e in (r.get("evidence") or [])[:10]],
                "steps": [clean(s, 300) for s in (r.get("steps") or [])[:10]],
                "fix": r.get("fix") or None,
                "clears_when": clean(r.get("clears_when"), 300),
                "action": {
                    "label": clean(action.get("label"), 100),
                    "to": clean(action.get("to"), 300),
                }
                if action.get("label")
                else None,
                "fixed_note": clean(r.get("fixed_note"), 300),
            }
        )
    return out


def register(mcp: MCPServer, ctx: Context) -> None:
    tool = read_tool(mcp)

    @tool
    def list_alert_rules() -> dict[str, Any]:
        """The alert rules: what each measures, its threshold and window, which agent it covers and whether it is on."""
        rules = [_rule(r, ctx) for r in ctx.client.get("/v1/alerts")]
        return fit({**page(rules, len(rules), 0, len(rules)), "offset": 0})

    @tool
    def get_alert_history(limit: int | None = None, offset: int = 0) -> dict[str, Any]:
        """Alerts that fired, newest first: which rule, the value that crossed the threshold, when, and whether any notification channel accepted the message."""
        size = ctx.limit(limit)
        rows = ctx.client.get("/v1/alerts/history", {"limit": size, "offset": max(0, offset)})
        items = [
            {
                "id": r.get("id"),
                "rule": clean(r.get("rule_name"), 120),
                "metric": r.get("metric"),
                "value": r.get("value"),
                "threshold": r.get("threshold"),
                "operator_text": _OPERATORS.get(str(r.get("operator")), r.get("operator")),
                "agent_id": clean(r.get("agent_id"), 200),
                "window_minutes": r.get("window_minutes"),
                "fired_at": utc(r.get("fired_at")),
                "notified": bool(r.get("notified")),
            }
            for r in rows
        ]
        more = len(rows) == size
        result = page(items, offset + len(items) + (1 if more else 0), offset, size)
        result["total"] = None if more else offset + len(items)
        return fit({**result, "offset": offset})

    @tool
    def get_alert_detail(alert_id: str) -> dict[str, Any]:
        """One fired alert with the runs behind it: the runs in the rule's window before it fired, failed ones first."""
        history = ctx.client.get("/v1/alerts/history", {"limit": 500})
        found = next((r for r in history if str(r.get("id")) == alert_id), None)
        if found is None:
            raise fail("not_found", "That alert is not in the recent history.")
        fired = parse_time(utc(found.get("fired_at")))
        window = int(found.get("window_minutes") or 60)
        runs: list[dict[str, Any]] = []
        if fired is not None:
            data = ctx.client.get(
                "/v1/runs",
                {
                    "agent_id": found.get("agent_id"),
                    "since": iso(fired - timedelta(minutes=window)),
                    "until": iso(fired + timedelta(minutes=1)),
                    "limit": 100,
                },
            )
            runs = [run_item(r, ctx) for r in data.get("runs", [])]
        runs.sort(key=lambda r: r["status"] == "success")
        return fit(
            {
                "as_of": as_of(),
                "alert": {
                    "id": found.get("id"),
                    "rule": clean(found.get("rule_name"), 120),
                    "metric": found.get("metric"),
                    "value": found.get("value"),
                    "threshold": found.get("threshold"),
                    "operator_text": _OPERATORS.get(
                        str(found.get("operator")), found.get("operator")
                    ),
                    "window_minutes": window,
                    "fired_at": utc(found.get("fired_at")),
                    "notified": bool(found.get("notified")),
                },
                "runs_in_window": len(runs),
                "items": runs[: ctx.settings.max_rows],
            }
        )

    @tool
    def list_notification_channels() -> dict[str, Any]:
        """Where alerts are sent: each channel's type, whether it is on, and whether the last send worked. Secrets are masked."""
        data = ctx.client.get("/v1/channels")
        items = [
            {
                "id": c.get("id"),
                "type": c.get("type"),
                "name": clean(c.get("name"), 120),
                "enabled": c.get("enabled"),
                "last_status": c.get("last_status"),
                "last_error": clean(c.get("last_error"), 300),
                "last_sent_at": utc(c.get("last_sent_at")),
            }
            for c in data.get("channels", [])
        ]
        return fit(
            {
                **page(items, len(items), 0, len(items)),
                "offset": 0,
                "available": data.get("available"),
            }
        )

    @tool
    def list_recommendations(
        status: str = "open", agent_id: str | None = None, limit: int | None = None
    ) -> dict[str, Any]:
        """What AgentMetrics recommends doing, worst first: each has a title that is the action, the key fact, how serious it is, and the saving when one can be worked out. status is open, in_progress, snoozed, dismissed, done or all. Use get_recommendation for the steps."""
        if status != "all" and status not in _STATUSES:
            raise fail("invalid_argument", f"status must be all or one of {', '.join(_STATUSES)}.")
        rows = ctx.client.get("/v1/recommendations", {"agent_id": agent_id})
        rows = [r for r in rows if status == "all" or r.get("status") == status]
        size = ctx.limit(limit)
        items = [_recommendation(r, full=False) for r in rows[:size]]
        return fit({**page(items, len(rows), 0, size), "offset": 0})

    @tool
    def get_recommendation(recommendation_id: str) -> dict[str, Any]:
        """One recommendation in full: why it matters, the evidence, the steps to take, a code example when there is one, and how it clears."""
        r = ctx.client.get(f"/v1/recommendations/{seg(recommendation_id)}")
        return fit({"as_of": as_of(), **_recommendation(r, full=True)})

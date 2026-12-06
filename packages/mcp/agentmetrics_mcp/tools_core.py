# The core toolset: the workspace, the fleet, agents and runs.

import difflib
from datetime import timedelta
from typing import Any

from mcp.server import MCPServer

from agentmetrics_mcp.client import seg
from agentmetrics_mcp.context import Context, agent_item, read_tool, run_item
from agentmetrics_mcp.errors import fail
from agentmetrics_mcp.text import (
    as_of,
    clean,
    duration,
    fit,
    iso,
    money,
    now,
    page,
    parse_time,
    utc,
)

_AGENT_FETCH = 500
_FAILURE_FETCH = 200
_SECTIONS = ("totals", "latency", "cost", "tools", "errors", "recent_runs")


def register(mcp: MCPServer, ctx: Context) -> None:
    tool = read_tool(mcp)

    @tool
    def get_workspace() -> dict[str, Any]:
        """Which AgentMetrics workspace this is connected to, what the key may do, and whether the server is up."""
        me = ctx.client.get("/v1/auth/me")
        try:
            up = ctx.client.get("/health").get("status") == "ok"
        except Exception:
            up = False
        return {
            "as_of": as_of(),
            "company": clean(me.get("company_name"), 100),
            "plan": me.get("plan"),
            "key_scope": me.get("scope", "admin"),
            "server_up": up,
            "url": ctx.settings.url,
        }

    @tool
    def get_fleet_health() -> dict[str, Any]:
        """Overall fleet health from 0 to 100 with its parts, agent counts, alerts in the last 24 hours and the cost change on last week."""
        h = ctx.client.get("/v1/fleet/health")
        parts = h.get("breakdown") or {}
        # Each part has its own maximum, so the weakest is the one furthest below it.
        maximum = {"success": 40, "cost": 30, "alerts": 20, "latency": 10}
        ratios = {k: parts[k] / maximum[k] for k in parts if k in maximum}
        weakest = min(ratios, key=lambda k: ratios[k]) if ratios else None
        delta = h.get("cost_delta_pct")
        summary = f"Score {h.get('score', 0):.0f} of 100."
        if weakest and ratios[weakest] < 0.95:
            summary += f" The weakest part is {weakest}."
        if delta is not None:
            summary += f" Cost is {'up' if delta > 0 else 'down'} {abs(delta):.0f}% on last week."
        return {"as_of": as_of(), **h, "summary": summary}

    @tool
    def get_briefing() -> dict[str, Any]:
        """The briefing for the last 24 hours: what happened and what needs attention."""
        b = ctx.client.get("/v1/fleet/briefing")
        stats = b.get("stats") or {}
        return {
            "as_of": as_of(),
            "headline": clean(b.get("headline"), 400),
            "body": clean(b.get("body"), 800),
            "needs_attention": clean(b.get("cta"), 300),
            "stats": {**stats, "total_cost_text": money(stats.get("total_cost"))},
        }

    @tool
    def list_agents(
        limit: int | None = None,
        offset: int = 0,
        sort: str = "recent",
        status: str = "all",
        platform: str | None = None,
    ) -> dict[str, Any]:
        """List agents with runs, failures, success rate, cost and last seen. sort is recent, cost, failures or name. status is all, active (seen in the last hour) or idle."""
        if sort not in ("recent", "cost", "failures", "name"):
            raise fail("invalid_argument", "sort must be recent, cost, failures or name.")
        if status not in ("all", "active", "idle"):
            raise fail("invalid_argument", "status must be all, active or idle.")
        data = ctx.client.get("/v1/agents", {"limit": _AGENT_FETCH, "platform": platform})
        cutoff = now() - timedelta(hours=1)
        rows = []
        for a in data:
            seen = parse_time(utc(a.get("last_seen")))
            active = bool(seen and seen >= cutoff)
            if (status == "active" and not active) or (status == "idle" and active):
                continue
            item = agent_item(a, ctx)
            item["idle_minutes"] = (
                None if seen is None else int((now() - seen).total_seconds() // 60)
            )
            rows.append(item)
        keys: dict[str, Any] = {
            "recent": lambda r: r["last_seen"] or "",
            "cost": lambda r: r["total_cost_usd"] or 0,
            "failures": lambda r: r["failed"] or 0,
            "name": lambda r: (r["display_name"] or r["agent_id"] or "").lower(),
        }
        rows.sort(key=keys[sort], reverse=sort != "name")
        size = ctx.limit(limit)
        shown = rows[offset : offset + size]
        return fit({**page(shown, len(rows), offset, size), "offset": offset})

    @tool
    def find_agent(query: str) -> dict[str, Any]:
        """Find which agent id matches a description such as 'the support one'. Matches ids and display names."""
        if not query.strip():
            raise fail("invalid_argument", "Say what to look for.")
        names = ctx.names()
        agents = ctx.client.get("/v1/agents", {"limit": _AGENT_FETCH})
        q = query.strip().lower()
        scored = []
        for a in agents:
            agent_id = str(a.get("agent_id"))
            label = names.get(agent_id, "")
            hay = f"{agent_id} {label}".lower()
            score = (
                1.0
                if q in hay
                else max(
                    difflib.SequenceMatcher(None, q, agent_id.lower()).ratio(),
                    difflib.SequenceMatcher(None, q, label.lower()).ratio() if label else 0,
                )
            )
            if any(word in hay for word in q.split()):
                score = max(score, 0.8)
            if score >= 0.5:
                scored.append((score, agent_item(a, ctx)))
        scored.sort(key=lambda s: -s[0])
        return {"as_of": as_of(), "matches": [item for _, item in scored[:5]]}

    @tool
    def get_agent(agent_id: str, sections: list[str] | None = None) -> dict[str, Any]:
        """One agent in depth. sections can include totals, latency, cost, tools, errors and recent_runs. Ask for fewer to keep the answer small."""
        want = list(sections) if sections else list(_SECTIONS)
        bad = [s for s in want if s not in _SECTIONS]
        if bad:
            raise fail(
                "invalid_argument", f"Unknown section {bad[0]}. Choose from {', '.join(_SECTIONS)}."
            )
        a = ctx.client.get(f"/v1/agents/{seg(agent_id)}")
        out: dict[str, Any] = {
            "as_of": as_of(),
            "agent_id": clean(a.get("agent_id"), 200),
            "display_name": ctx.display(agent_id),
        }
        if "totals" in want:
            out["totals"] = {
                **{k: a.get(k) for k in ("total_calls", "successful", "failed", "success_rate")},
                "success_rate_text": f"{a.get('success_rate', 0):.1f}%",
                "last_seen": utc(a.get("last_seen")),
                "mttr_ms": a.get("mttr_ms"),
                "mttr_text": duration(a.get("mttr_ms")),
                "loop_count": a.get("loop_count"),
                "total_tool_calls": a.get("total_tool_calls"),
                "total_tool_errors": a.get("total_tool_errors"),
                "total_input_tokens": a.get("total_input_tokens"),
                "total_output_tokens": a.get("total_output_tokens"),
            }
        if "latency" in want:
            lat = a.get("latency") or {}
            out["latency"] = {
                **lat,
                **{f"{k}_text": duration(v) for k, v in lat.items() if isinstance(v, (int, float))},
            }
        if "cost" in want:
            out["cost"] = {
                "total_usd": a.get("total_cost"),
                "total_text": money(a.get("total_cost")),
                "avg_per_run_text": money(a.get("avg_cost")),
                "by_day": [
                    {**d, "cost_text": money(d.get("cost"))}
                    for d in (a.get("cost_by_day") or [])[-14:]
                ],
                "by_model": [
                    {
                        "model": clean(m.get("model"), 120),
                        "cost_usd": m.get("cost_usd"),
                        "cost_text": money(m.get("cost_usd")),
                        "runs": m.get("calls"),
                        "input_tokens": m.get("input_tokens"),
                        "output_tokens": m.get("output_tokens"),
                    }
                    for m in (a.get("cost_by_model") or [])[:10]
                ],
            }
        if "tools" in want:
            out["tools"] = [clean(t, 120) for t in (a.get("top_tools") or [])[:20]]
        if "errors" in want:
            out["errors"] = [
                {"error": clean(e.get("error_message")), "count": e.get("count")}
                for e in (a.get("top_errors") or [])[:10]
            ]
        if "recent_runs" in want:
            out["recent_runs"] = [
                run_item({**r, "agent_id": agent_id}, ctx)
                for r in (a.get("recent_runs") or [])[:10]
            ]
        return fit(out)

    @tool
    def get_agent_hourly(agent_id: str) -> dict[str, Any]:
        """Runs, failures and cost per hour for the last 24 hours for one agent."""
        rows = ctx.client.get(f"/v1/agents/{seg(agent_id)}/hourly")
        return fit(
            {
                "as_of": as_of(),
                "agent_id": clean(agent_id, 200),
                "items": [
                    {**r, "hour": clean(r.get("hour"), 40), "cost_text": money(r.get("cost_usd"))}
                    for r in rows
                ],
            }
        )

    @tool
    def list_agent_runs(
        agent_id: str, limit: int | None = None, offset: int = 0, platform: str | None = None
    ) -> dict[str, Any]:
        """An agent's recent runs, newest first."""
        size = ctx.limit(limit)
        data = ctx.client.get(
            f"/v1/agents/{seg(agent_id)}/runs",
            {"limit": size, "offset": max(0, offset), "platform": platform},
        )
        items = [run_item({**r, "agent_id": agent_id}, ctx) for r in data.get("runs", [])]
        return fit({**page(items, data.get("total", len(items)), offset, size), "offset": offset})

    @tool
    def list_runs(
        agent_id: str | None = None,
        status: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Runs across the fleet, newest first. since and until accept ISO 8601 or 24h, 7d, today, yesterday, this_week. status is success, failed, timeout, killed or cancelled."""
        size = ctx.limit(limit)
        data = ctx.client.get(
            "/v1/runs",
            {
                "agent_id": agent_id,
                "status": status,
                "since": iso(parse_time(since)),
                "until": iso(parse_time(until)),
                "limit": size,
                "offset": max(0, offset),
            },
        )
        items = [run_item(r, ctx) for r in data.get("runs", [])]
        return fit({**page(items, data.get("total", len(items)), offset, size), "offset": offset})

    @tool
    def get_run(trace_id: str, agent_id: str | None = None) -> dict[str, Any]:
        """One run with its totals, the models and tools it used, and its steps and errors."""
        r = ctx.client.get(f"/v1/runs/{seg(trace_id)}", {"agent_id": agent_id})
        out = run_item(r, ctx)
        out.update(
            {
                "as_of": as_of(),
                "environment": clean(r.get("environment"), 60),
                "version": clean(r.get("version"), 60),
                "tool_names": [clean(t, 120) for t in (r.get("tool_names") or [])[:30]],
                "counts": {
                    k: r.get(k)
                    for k in (
                        "llm_calls",
                        "tool_errors",
                        "loop_count",
                        "subagents_spawned",
                        "subagent_errors",
                        "compactions",
                        "resets",
                        "cache_read_tokens",
                        "cache_write_tokens",
                    )
                    if r.get(k) is not None
                },
                "steps": [
                    {
                        "name": clean(s.get("name"), 80),
                        "kind": s.get("kind"),
                        "status": s.get("status"),
                        "duration_text": duration(s.get("duration_ms")),
                        "model": clean(s.get("model"), 120),
                        "tool_names": [clean(t, 120) for t in (s.get("tool_names") or [])[:5]],
                        "error": clean(s.get("error_message")),
                    }
                    for s in (r.get("steps") or [])[:60]
                ],
            }
        )
        if ctx.settings.include_content:
            out["metadata"] = r.get("metadata")
        return fit(out)

    @tool
    def summarize_failures(since: str = "7d", agent_id: str | None = None) -> dict[str, Any]:
        """Why runs are failing: failed runs grouped by error, with counts, the agents they belong to and example runs."""
        first = parse_time(since)
        data = ctx.client.get(
            "/v1/runs",
            {
                "status": "failed",
                "since": iso(first),
                "agent_id": agent_id,
                "limit": _FAILURE_FETCH,
            },
        )
        runs = data.get("runs", [])
        groups: dict[str, dict[str, Any]] = {}
        for r in runs:
            key = clean(r.get("error_message"), 160) or "No error message"
            g = groups.setdefault(key, {"error": key, "count": 0, "agents": set(), "examples": []})
            g["count"] += 1
            g["agents"].add(clean(r.get("agent_id"), 120))
            if len(g["examples"]) < 3:
                g["examples"].append(
                    {
                        "trace_id": clean(r.get("trace_id"), 200),
                        "agent_id": clean(r.get("agent_id"), 120),
                    }
                )
        ranked = sorted(groups.values(), key=lambda g: -g["count"])[:10]
        for g in ranked:
            g["agents"] = sorted(a for a in g["agents"] if a)
        total = data.get("total", len(runs))
        return {
            "as_of": as_of(),
            "since": iso(first),
            "failed_runs": total,
            "groups": ranked,
            "sampled": total > len(runs),
            "note": None
            if total <= len(runs)
            else f"Grouped from the newest {len(runs)} of {total} failed runs.",
        }

    @tool
    def list_agent_status() -> dict[str, Any]:
        """Which agents have the quiet-agent alert on, and whether each is ok, silent, stopped or still learning. Silent means it stopped reporting."""
        data = ctx.client.get("/v1/monitoring")
        items = [
            {
                "agent_id": clean(a.get("agent_id"), 200),
                "display_name": ctx.display(str(a.get("agent_id"))),
                "alert_on": a.get("enabled"),
                "status": a.get("status"),
                "mode": a.get("mode"),
                "threshold_minutes": a.get("limit_minutes") or a.get("threshold_minutes"),
                "last_heard": utc(a.get("last_activity_at")),
                "heartbeat": a.get("heartbeat_state"),
            }
            for a in data.get("agents", [])
        ]
        return fit({**page(items, len(items), 0, len(items)), "offset": 0})

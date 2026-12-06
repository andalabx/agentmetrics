import json

import pytest

from .conftest import error, last, load, ok

DEFAULT_TOOLS = {
    "get_workspace",
    "get_fleet_health",
    "get_briefing",
    "list_agents",
    "find_agent",
    "get_agent",
    "get_agent_hourly",
    "list_agent_runs",
    "list_runs",
    "get_run",
    "summarize_failures",
    "list_agent_status",
    "get_monthly_costs",
    "get_daily_costs",
    "compare_weeks",
    "get_breakdown",
    "get_model_costs",
    "list_alert_rules",
    "get_alert_history",
    "get_alert_detail",
    "list_notification_channels",
    "list_recommendations",
    "get_recommendation",
    "search_docs",
    "get_doc",
    "list_docs",
    "explain_metric",
}


class TestCore:
    def test_workspace(self, server):
        out = ok(server, "get_workspace")
        assert out["company"] == "My Agents" and out["server_up"] is True
        assert out["key_scope"] == "admin" and out["as_of"].endswith("Z")

    def test_fleet_health_has_a_sentence_to_quote(self, server, api):
        api.override["/v1/fleet/health"] = {
            "score": 81.2,
            "breakdown": {"success": 36.4, "cost": 30.0, "alerts": 20.0, "latency": 2.9},
            "cost_delta_pct": 50.0,
        }
        out = ok(server, "get_fleet_health")
        assert (
            out["summary"]
            == "Score 81 of 100. The weakest part is latency. Cost is up 50% on last week."
        )

    def test_a_perfect_fleet_has_no_weakest_part(self, server, api):
        api.override["/v1/fleet/health"] = {
            "score": 100.0,
            "breakdown": {"success": 40.0, "cost": 30.0, "alerts": 20.0, "latency": 10.0},
            "cost_delta_pct": None,
        }
        assert ok(server, "get_fleet_health")["summary"] == "Score 100 of 100."

    def test_briefing(self, server):
        out = ok(server, "get_briefing")
        assert out["headline"] and out["stats"]["total_cost_text"].startswith("$")

    def test_list_agents(self, server):
        out = ok(server, "list_agents")
        assert out["total"] == 3 and out["next_offset"] is None and out["truncated"] is False
        first = out["items"][0]
        assert {
            "agent_id",
            "runs",
            "failed",
            "success_rate_text",
            "total_cost_text",
            "last_seen",
            "idle_minutes",
        } <= first.keys()
        assert first["success_rate_text"].endswith("%")

    def test_list_agents_sorts_and_pages(self, server):
        by_failures = ok(server, "list_agents", sort="failures", limit=2)
        assert (
            len(by_failures["items"]) == 2
            and by_failures["next_offset"] == 2
            and by_failures["total"] == 3
        )
        rows = [i["failed"] for i in by_failures["items"]]
        assert rows == sorted(rows, reverse=True)
        rest = ok(server, "list_agents", sort="failures", limit=2, offset=2)
        assert len(rest["items"]) == 1 and rest["next_offset"] is None
        by_name = ok(server, "list_agents", sort="name")
        names = [i["agent_id"] for i in by_name["items"]]
        assert names == sorted(names)

    def test_list_agents_rejects_bad_choices(self, server):
        assert "invalid_argument" in error(server, "list_agents", sort="nonsense")
        assert "invalid_argument" in error(server, "list_agents", status="nonsense")

    def test_idle_filter(self, server, api):
        from datetime import UTC, datetime

        agents = load("v1_agents")
        recent = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
        for a in agents:
            a["last_seen"] = recent
        agents[0]["last_seen"] = "2020-01-01T00:00:00"
        api.override["/v1/agents"] = agents
        assert ok(server, "list_agents", status="idle")["total"] == 1
        assert ok(server, "list_agents", status="active")["total"] == 2

    def test_find_agent(self, server):
        out = ok(server, "find_agent", query="research")
        assert out["matches"][0]["agent_id"] == "research-agent"
        assert ok(server, "find_agent", query="zzzzqqqq")["matches"] == []
        assert "invalid_argument" in error(server, "find_agent", query=" ")

    def test_get_agent_sections(self, server):
        everything = ok(server, "get_agent", agent_id="research-agent")
        assert {"totals", "latency", "cost", "tools", "errors", "recent_runs"} <= everything.keys()
        assert everything["latency"]["p95_text"].endswith("s")
        assert everything["cost"]["by_model"][0]["cost_text"].startswith("$")
        small = ok(server, "get_agent", agent_id="research-agent", sections=["errors"])
        assert "errors" in small and "totals" not in small
        assert small["errors"][0]["error"] == "Billing tool timed out after 10s"

    def test_get_agent_unknown_and_bad_section(self, server):
        assert "not_found" in error(server, "get_agent", agent_id="nobody")
        assert "invalid_argument" in error(
            server, "get_agent", agent_id="research-agent", sections=["nope"]
        )

    def test_hourly(self, server):
        out = ok(server, "get_agent_hourly", agent_id="research-agent")
        assert out["items"] and out["items"][0]["hour"] == "19:00" and out["items"][0]["cost_text"]

    def test_runs(self, server):
        out = ok(server, "list_runs", status="failed", since="24h", limit=10)
        run = out["items"][0]
        assert {
            "trace_id",
            "agent_id",
            "duration_text",
            "cost_text",
            "price_status",
            "error",
        } <= run.keys()
        assert run["duration_text"].endswith(("s", "ms")) and run["cost_text"].startswith("$")

    def test_runs_pass_the_filters_on(self, server, api):
        ok(
            server,
            "list_runs",
            agent_id="research-agent",
            status="failed",
            since="2026-12-01T00:00:00Z",
            limit=7,
            offset=3,
        )
        params = dict(last(api, "/v1/runs").url.params)
        assert params["agent_id"] == "research-agent" and params["status"] == "failed"
        assert (
            params["since"] == "2026-12-01T00:00:00Z"
            and params["limit"] == "7"
            and params["offset"] == "3"
        )

    def test_a_bad_time_is_an_argument_error(self, server):
        assert "invalid_argument" in error(server, "list_runs", since="whenever")

    def test_agent_runs(self, server):
        out = ok(server, "list_agent_runs", agent_id="research-agent", limit=2)
        assert out["items"] and all(r["agent_id"] == "research-agent" for r in out["items"])

    def test_one_run(self, server):
        out = ok(server, "get_run", trace_id="research-agent-29", agent_id="research-agent")
        assert out["trace_id"] == "research-agent-29" and out["tool_names"] == [
            "search_docs",
            "billing",
        ]
        assert "metadata" not in out
        assert "not_found" in error(server, "get_run", trace_id="nothing")

    def test_summarize_failures_groups_by_error(self, server, api):
        runs = [
            {
                "trace_id": f"t{i}",
                "agent_id": "a" if i % 2 else "b",
                "status": "failed",
                "error_message": "Timeout" if i < 3 else "Bad key",
            }
            for i in range(5)
        ]
        api.override["/v1/runs"] = {"total": 9, "runs": runs}
        out = ok(server, "summarize_failures", since="7d")
        assert out["groups"][0] == {
            "error": "Timeout",
            "count": 3,
            "agents": ["a", "b"],
            "examples": out["groups"][0]["examples"],
        }
        assert out["failed_runs"] == 9 and out["sampled"] is True and "newest 5 of 9" in out["note"]

    def test_agent_status(self, server):
        out = ok(server, "list_agent_status")
        assert out["items"][0]["status"] in {"ok", "silent", "stopped", "learning"}


class TestCosts:
    def test_monthly(self, server):
        out = ok(server, "get_monthly_costs")
        assert out["this_month"]["total_cost_text"].startswith("$") and "history" in out

    def test_daily_and_its_limits(self, server, api):
        assert ok(server, "get_daily_costs", days=7)["items"][0]["cost_text"].startswith("$")
        assert dict(last(api, "/v1/stats/daily-cost").url.params)["days"] == "7"
        assert "invalid_argument" in error(server, "get_daily_costs", days=0)
        assert "invalid_argument" in error(server, "get_daily_costs", days=91)

    def test_compare_weeks(self, server):
        out = ok(server, "compare_weeks")
        assert out["cost"]["current_text"].startswith("$") and out["error_rate"][
            "current_text"
        ].endswith("%")
        assert out["summary"]

    def test_breakdown(self, server):
        out = ok(server, "get_breakdown", dimension="host", window_hours=24)
        assert out["items"][0]["name"] in {"host-a", "host-b"} and out["items"][0]["cost_text"]
        assert "invalid_argument" in error(server, "get_breakdown", dimension="color")
        assert "invalid_argument" in error(server, "get_breakdown", window_hours=1000)

    def test_model_costs_adds_up_agents(self, server):
        out = ok(server, "get_model_costs", agents=3)
        assert out["agents_included"] == 3 and out["items"] and out["items"][0]["cost_text"]
        assert "invalid_argument" in error(server, "get_model_costs", agents=50)


class TestAlerts:
    def test_rules(self, server):
        out = ok(server, "list_alert_rules")
        rule = out["items"][0]
        assert rule["operator_text"] == "above" and rule["scope"] == "All agents"

    def test_history_and_detail(self, server, api):
        api.override["/v1/alerts/history"] = [
            {
                "id": "a1",
                "rule_id": "r",
                "value": 0.4,
                "notified": True,
                "fired_at": "2026-12-06T10:00:00",
                "rule_name": "High error rate",
                "metric": "error_rate",
                "operator": "gt",
                "threshold": 0.1,
                "agent_id": None,
                "window_minutes": 60,
            }
        ]
        hist = ok(server, "get_alert_history")
        assert (
            hist["items"][0]["rule"] == "High error rate" and hist["items"][0]["notified"] is True
        )
        detail = ok(server, "get_alert_detail", alert_id="a1")
        assert (
            detail["alert"]["fired_at"] == "2026-12-06T10:00:00Z" and detail["runs_in_window"] >= 1
        )
        params = dict(last(api, "/v1/runs").url.params)
        assert params["since"] == "2026-12-06T09:00:00Z"
        assert "not_found" in error(server, "get_alert_detail", alert_id="nope")

    def test_channels_never_show_secrets(self, server):
        out = ok(server, "list_notification_channels")
        text = json.dumps(out)
        assert (
            out["items"][0]["type"] == "slack"
            and "config" not in text
            and "hooks.slack" not in text
        )

    def test_recommendations_list_and_one(self, server):
        listed = ok(server, "list_recommendations")
        assert listed["items"], "the fixture has at least one open recommendation"
        first = listed["items"][0]
        assert {"title", "summary", "area", "priority", "status"} <= first.keys()
        assert "steps" not in first
        full = ok(server, "get_recommendation", recommendation_id=first["id"])
        assert full["steps"] and full["why"] and full["clears_when"] and full["action"]["label"]
        assert "not_found" in error(server, "get_recommendation", recommendation_id="nope")

    def test_recommendation_status_is_checked(self, server):
        assert "invalid_argument" in error(server, "list_recommendations", status="nonsense")
        assert ok(server, "list_recommendations", status="done")["items"] == []


class TestDocs:
    def test_how_to_questions_find_the_page(self, server):
        out = ok(server, "search_docs", query="how do I add a Telegram channel")
        assert out["results"][0]["page"] == "alerts"
        assert (
            "Telegram" in out["results"][0]["passage"]
            or "BotFather" in out["results"][0]["passage"]
        )

    def test_nothing_matching(self, server):
        out = ok(server, "search_docs", query="zzzzqqqq")
        assert out["results"] == [] and "Nothing matched" in out["note"]

    def test_a_page_and_the_list(self, server):
        pages = ok(server, "list_docs")["items"]
        assert "alerts" in {p["name"] for p in pages} and "recommendations" in {
            p["name"] for p in pages
        }
        doc = ok(server, "get_doc", name="alerts")
        assert doc["text"].startswith("# Alerts and notifications")
        assert "not_found" in error(server, "get_doc", name="../../etc/passwd")

    def test_metric_glossary(self, server):
        out = ok(server, "explain_metric", metric="Error Rate")
        assert "fraction" in out["unit"] and out["metric"] == "error_rate"
        assert "not_found" in error(server, "explain_metric", metric="vibes")


def test_the_default_tools(server):
    import asyncio

    from mcp import Client

    async def names():
        async with Client(server) as c:
            return {t.name for t in (await c.list_tools()).tools}

    assert asyncio.run(names()) == DEFAULT_TOOLS


@pytest.mark.parametrize("limit", [1, 3])
def test_the_row_cap_is_respected(server, limit):
    assert len(ok(server, "list_agents", limit=limit)["items"]) == limit

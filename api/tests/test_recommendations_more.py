# The second set of recommendations: tools, versions, hosts, subagents, loops, context, personal
# data, outliers, the slowest step and the retention period.

import itertools
from datetime import UTC, datetime, timedelta

from app.config import settings
from app.models import Event
from app.models import Recommendation as RecommendationRow
from app.services import recommendation_rules as rules
from app.services import recommendation_rules_more as more

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
_ids = itertools.count(1)


def run(db, org, agent="aboki", hours_ago=30.0, **over):
    fields = {
        "status": "success",
        "cost_usd": 0.01,
        "duration_ms": 2000.0,
        "model": "claude-haiku-4-5",
        "input_tokens": 100.0,
        "output_tokens": 50.0,
    }
    fields.update(over)
    db.add(
        Event(
            org_id=org.id,
            agent_id=agent,
            trace_id=f"r{next(_ids)}",
            kind="run",
            timestamp=NOW - timedelta(hours=hours_ago),
            **fields,
        )
    )


def runs(db, org, n, start, end, **over):
    for i in range(n):
        run(db, org, hours_ago=start - (start - end) * (i / max(n - 1, 1)), **over)


def call(
    db, org, tool, agent="aboki", hours_ago=30.0, status="success", duration=500.0, error=None
):
    db.add(
        Event(
            org_id=org.id,
            agent_id=agent,
            trace_id=f"s{next(_ids)}",
            kind="span",
            status=status,
            duration_ms=duration,
            error_message=error,
            timestamp=NOW - timedelta(hours=hours_ago),
            run_metadata={"event_name": "tool_end", "tool_names": [tool]},
        )
    )


def calls(db, org, tool, n, start, end, **over):
    for i in range(n):
        call(db, org, tool, hours_ago=start - (start - end) * (i / max(n - 1, 1)), **over)


def evaluate(db, org):
    db.commit()
    findings, outcomes = rules.evaluate(db, org.id, NOW)
    return {(f.type, f.subject): f for f in findings}, outcomes


def one(db, org, kind, subject=""):
    found, _ = evaluate(db, org)
    return found[(kind, subject)]


class TestTools:
    def test_a_tool_that_fails_often(self, db, org):
        runs(db, org, 6, 6 * 24, 30)
        calls(db, org, "web_search", 12, 5 * 24, 40, status="success")
        calls(db, org, "web_search", 6, 5 * 24, 40, status="failed", error="HTTP 503")
        calls(db, org, "web_search", 9, 12 * 24, 9 * 24, status="success")
        calls(db, org, "web_search", 1, 12 * 24, 9 * 24, status="failed")
        f = one(db, org, "tool_fails", "web_search")
        assert f.title == "Fix the web_search tool in aboki"
        assert f.summary == "6 of 18 calls to web_search failed this week."
        assert f.evidence[0] == "6 of 18 calls failed this week."
        assert f.evidence[1] == "Last week 1 of 10 failed."
        assert "6 calls: HTTP 503" in f.evidence
        assert f.evidence[-1].startswith("Last failure: Dec")
        assert f.steps[1] == "Check what the agent sent to web_search and the error that came back."
        assert f.action_label == "Open a failed call" and f.action_to.startswith("/traces/s")
        assert f.area == "Reliability" and f.severity == "medium"

    def test_each_tool_is_judged_on_its_own(self, db, org):
        runs(db, org, 6, 6 * 24, 30)
        calls(db, org, "good_tool", 20, 5 * 24, 40, status="success")
        calls(db, org, "bad_tool", 10, 5 * 24, 40, status="failed")
        found, _ = evaluate(db, org)
        assert ("tool_fails", "bad_tool") in found and ("tool_fails", "good_tool") not in found

    def test_a_few_calls_are_not_a_trend(self, db, org):
        runs(db, org, 6, 6 * 24, 30)
        calls(db, org, "web_search", 9, 5 * 24, 40, status="failed")
        assert ("tool_fails", "web_search") not in evaluate(db, org)[0]

    def test_a_tool_that_recovered_says_so(self, db, org):
        runs(db, org, 6, 6 * 24, 30)
        calls(db, org, "web_search", 10, 5 * 24, 40, status="failed")
        calls(db, org, "web_search", 4, 20, 2, status="success")
        found, outcomes = evaluate(db, org)
        assert ("tool_fails", "web_search") not in found
        assert outcomes[("aboki", "tool_fails", "web_search")] == "0% of web_search calls fail now."


class TestVersionsAndHosts:
    def test_a_new_version_that_fails_more(self, db, org):
        runs(db, org, 10, 12 * 24, 8 * 24, version="1.0")
        runs(db, org, 6, 6 * 24, 3 * 24, version="1.0")
        runs(db, org, 5, 3 * 24, 30, version="1.1", status="success")
        runs(db, org, 5, 20, 2, version="1.1", status="failed")
        f = one(db, org, "version_regression", "1.1")
        assert f.title == "Fix or roll back version 1.1 of aboki"
        assert f.summary == "50% of runs on 1.1 fail, against 0% before."
        assert f.evidence[0] == "5 of 10 runs on 1.1 failed this week."
        assert f.evidence[1] == "0 of 16 runs on earlier versions failed."
        assert f.severity == "high"

    def test_one_version_is_nothing_to_compare(self, db, org):
        runs(db, org, 20, 6 * 24, 2, version="1.0", status="failed")
        assert not [k for k in evaluate(db, org)[0] if k[0] == "version_regression"]

    def test_a_version_that_is_no_worse_is_left_alone(self, db, org):
        runs(db, org, 10, 12 * 24, 8 * 24, version="1.0", status="failed")
        runs(db, org, 5, 6 * 24, 3 * 24, version="1.0", status="failed")
        runs(db, org, 10, 3 * 24, 2, version="1.1", status="failed")
        assert not [k for k in evaluate(db, org)[0] if k[0] == "version_regression"]

    def test_one_host_that_fails(self, db, org):
        runs(db, org, 10, 6 * 24, 40, host_id="host-a", status="success")
        runs(db, org, 6, 20, 2, host_id="host-a", status="failed")
        runs(db, org, 10, 6 * 24, 3, host_id="host-b", status="success")
        f = one(db, org, "host_fails", "host-a")
        assert f.title == "Check the host host-a running aboki"
        assert f.summary == "6 of 6 failures ran on host-a."
        assert f.evidence == [
            "6 of 16 runs on host-a failed.",
            "0 of 10 runs on other hosts failed.",
        ]

    def test_failures_spread_across_hosts_are_not_a_host_problem(self, db, org):
        runs(db, org, 6, 6 * 24, 40, host_id="host-a", status="failed")
        runs(db, org, 6, 6 * 24, 40, host_id="host-b", status="failed")
        assert not [k for k in evaluate(db, org)[0] if k[0] == "host_fails"]


class TestInsideRuns:
    def test_subagents_that_fail(self, db, org):
        runs(db, org, 6, 6 * 24, 2, subagents_spawned=2, subagent_errors=1)
        f = one(db, org, "subagent_errors")
        assert f.title == "Fix the failing subagents of aboki"
        assert f.summary == "6 of 12 subagents ended in error this week."
        assert f.evidence == ["6 of 12 subagents ended in error.", "6 runs had at least one."]

    def test_few_subagents_are_not_a_trend(self, db, org):
        runs(db, org, 3, 6 * 24, 2, subagents_spawned=2, subagent_errors=2)
        assert ("subagent_errors", "") not in evaluate(db, org)[0]

    def test_repeated_calls(self, db, org):
        runs(db, org, 4, 6 * 24, 2, loop_count=6)
        f = one(db, org, "repeated_calls")
        assert f.title == "Stop aboki repeating the same tool call"
        assert f.summary == (
            "4 runs repeated the same tool call 3 times in a row. The worst did it 6 times."
        )

    def test_a_single_loop_is_not_a_pattern(self, db, org):
        runs(db, org, 4, 6 * 24, 2, loop_count=1)
        assert ("repeated_calls", "") not in evaluate(db, org)[0]

    def test_the_context_filling_up(self, db, org):
        runs(db, org, 6, 6 * 24, 2, compactions=3)
        f = one(db, org, "context_full")
        assert f.title == "Keep the context of aboki from filling up"
        assert f.summary == "18 compactions and 0 resets across 6 runs this week."

    def test_resets_count_too(self, db, org):
        runs(db, org, 6, 6 * 24, 2, resets=1)
        assert (
            one(db, org, "context_full").summary
            == "0 compactions and 6 resets across 6 runs this week."
        )

    def test_one_compaction_per_run_is_normal(self, db, org):
        runs(db, org, 6, 6 * 24, 2, compactions=1)
        assert ("context_full", "") not in evaluate(db, org)[0]

    def test_personal_data(self, db, org):
        runs(db, org, 4, 20, 2, pii_detected_count=2)
        f = one(db, org, "pii")
        assert f.title == "Keep personal data out of the run text of aboki"
        assert f.summary == "8 items of personal data were removed from run text this week."
        assert f.area == "Safety" and f.severity == "medium"

    def test_personal_data_from_days_ago_is_not_flagged_today(self, db, org):
        runs(db, org, 4, 5 * 24, 3 * 24, pii_detected_count=2)
        found, outcomes = evaluate(db, org)
        assert ("pii", "") not in found
        assert (
            outcomes[("aboki", "pii", "")] == "No personal data was removed in the last 24 hours."
        )


class TestOutliersAndSteps:
    def test_a_few_runs_that_cost_most(self, db, org):
        runs(db, org, 23, 6 * 24, 2 * 24, cost_usd=0.05)
        run(db, org, hours_ago=3, cost_usd=3.0)
        f = one(db, org, "cost_outliers")
        assert f.title == "Rein in the costliest runs of aboki"
        assert f.summary == "The costliest run made up 72% of this week's spend."
        assert f.evidence[0] == "The costliest run cost $3.00. The median run cost $0.05."

    def test_even_costs_have_no_outlier(self, db, org):
        runs(db, org, 24, 6 * 24, 2, cost_usd=0.2)
        assert ("cost_outliers", "") not in evaluate(db, org)[0]

    def test_each_run_costing_more(self, db, org):
        runs(db, org, 20, 13 * 24, 8 * 24, cost_usd=0.10, input_tokens=1000.0)
        runs(db, org, 20, 6 * 24, 2, cost_usd=0.14, input_tokens=1500.0)
        f = one(db, org, "cost_per_run_up")
        assert f.title == "Find why each run of aboki costs more"
        assert f.summary == "$0.14 per run, up from $0.10, with 50% more input tokens."

    def test_a_big_rise_is_left_to_the_spend_recommendation(self, db, org):
        runs(db, org, 20, 13 * 24, 8 * 24, cost_usd=0.10, input_tokens=1000.0)
        runs(db, org, 20, 6 * 24, 2, cost_usd=0.30, input_tokens=3000.0)
        found, _ = evaluate(db, org)
        assert ("cost_per_run_up", "") not in found and ("spend_up", "") in found

    def test_some_runs_much_slower(self, db, org):
        runs(db, org, 20, 6 * 24, 2 * 24, duration_ms=5000.0)
        runs(db, org, 2, 6 * 24, 2 * 24, duration_ms=120_000.0)
        f = one(db, org, "slow_outliers")
        assert f.title == "Find why some runs of aboki take so long"
        assert f.summary == "The slowest runs take 23 times the median: 1 min 54 s against 5 s."

    def test_steady_runs_have_no_slow_outliers(self, db, org):
        runs(db, org, 24, 6 * 24, 2, duration_ms=40_000.0)
        assert ("slow_outliers", "") not in evaluate(db, org)[0]

    def test_the_step_that_takes_most_of_the_time(self, db, org):
        runs(db, org, 10, 6 * 24, 3 * 24, duration_ms=10_000.0)
        calls(db, org, "db_query", 12, 6 * 24, 3 * 24, duration=6000.0)
        f = one(db, org, "slow_step", "db_query")
        assert f.title == "Speed up the db_query step in aboki"
        assert f.summary == "72% of run time is spent on db_query."
        assert f.evidence[0] == "12 calls took 1 min 12 s of 1 min 40 s of run time."
        assert f.evidence[1] == "The average call takes 6 s."

    def test_a_quick_tool_is_not_the_slow_step(self, db, org):
        runs(db, org, 10, 6 * 24, 3 * 24, duration_ms=10_000.0)
        calls(db, org, "db_query", 12, 6 * 24, 3 * 24, duration=500.0)
        assert ("slow_step", "db_query") not in evaluate(db, org)[0]


class TestRetention:
    def test_a_big_database_with_no_retention(self, db, org, monkeypatch):
        monkeypatch.setattr(more, "_RETENTION_EVENTS", 5)
        monkeypatch.setattr(settings, "RETENTION_DAYS", 0)
        runs(db, org, 6, 6 * 24, 2)
        f = one(db, org, "retention")
        assert f.title == "Set a retention period"
        assert f.summary == "Your database holds 6 events and nothing is deleted."
        assert (
            f.agent_id is None and f.steps[1] == "Set AGENTMETRICS_RETENTION_DAYS to that number."
        )

    def test_a_set_retention_clears_it(self, db, org, monkeypatch):
        monkeypatch.setattr(more, "_RETENTION_EVENTS", 5)
        monkeypatch.setattr(settings, "RETENTION_DAYS", 30)
        runs(db, org, 6, 6 * 24, 2)
        found, outcomes = evaluate(db, org)
        assert ("retention", "") not in found
        assert outcomes[("", "retention", "")] == "A retention period is set."

    def test_a_small_database_needs_nothing(self, db, org, monkeypatch):
        monkeypatch.setattr(settings, "RETENTION_DAYS", 0)
        runs(db, org, 6, 6 * 24, 2)
        assert ("retention", "") not in evaluate(db, org)[0]


class TestLifeOfAnItemWithASubject:
    def test_each_tool_has_its_own_item_that_closes_with_a_note(self, db, org):
        from app.services import recommendation_service as service

        runs(db, org, 6, 6 * 24, 30)
        calls(db, org, "web_search", 10, 5 * 24, 40, status="failed")
        calls(db, org, "db_query", 10, 5 * 24, 40, status="failed")
        db.commit()
        findings, outcomes = rules.evaluate(db, org.id, NOW)
        service.sync(db, org.id, findings, outcomes, NOW)
        db.commit()
        saved = {
            r.extra["subject"]: r
            for r in db.query(RecommendationRow).all()
            if r.type == "tool_fails"
        }
        assert set(saved) == {"web_search", "db_query"}

        # web_search recovers; db_query keeps failing
        calls(db, org, "web_search", 4, 20, 2, status="success")
        calls(db, org, "db_query", 4, 20, 2, status="failed")
        db.commit()
        later = NOW
        for _ in range(2):
            findings, outcomes = rules.evaluate(db, org.id, later)
            service.sync(db, org.id, findings, outcomes, later)
            db.commit()
            later += timedelta(hours=1)
        assert saved["web_search"].status == "done"
        assert saved["web_search"].extra["fixed_note"] == "0% of web_search calls fail now."
        assert saved["db_query"].status == "open"


class TestThroughIngest:
    """The same recommendations, from events posted the way an agent posts them."""

    def post(self, client, **fields):
        body = {"trace_id": f"i{next(_ids)}", "agent_id": "aboki", "status": "success", **fields}
        assert client.post("/v1/events", json=body).status_code == 201, body

    def test_events_from_an_agent_raise_the_recommendations(self, client):
        for _ in range(6):
            self.post(
                client,
                event_name="agent_end",
                duration_ms=1000,
                compactions=3,
                loop_count=4,
                subagents_spawned=2,
                subagent_errors=1,
                pii_detected_count=1,
                secrets_blocked_count=1,
                version="1.1",
                host_id="host-a",
            )
        for _ in range(10):
            self.post(
                client,
                event_name="tool_end",
                status="failed",
                duration_ms=200,
                error="HTTP 503",
                tool_names=["web_search"],
            )
        found = {(r["type"], r["subject"]): r for r in client.get("/v1/recommendations").json()}
        assert ("tool_fails", "web_search") in found
        assert found[("tool_fails", "web_search")]["title"] == "Fix the web_search tool in aboki"
        for kind in ("context_full", "repeated_calls", "subagent_errors", "pii", "secrets"):
            assert (kind, "") in found, sorted(found)

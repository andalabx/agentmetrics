# Recommendations: what each rule flags from the last 7 days of runs, the words it uses, how an
# item moves through its life, and the API around it.

import itertools
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from app.models import Event, NotificationChannel
from app.models import Recommendation as RecommendationRow
from app.services import recommendation_rules as rules
from app.services import recommendation_service as service

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
CLOCK = {"now": NOW}
_ids = itertools.count(1)


def clock():
    return CLOCK["now"]


# The API reads the real clock, so API tests build their runs around it.
@pytest.fixture
def live_clock():
    CLOCK["now"] = datetime.now(UTC).replace(microsecond=0)
    yield
    CLOCK["now"] = NOW


def add(db, org, agent="aboki", hours_ago=1.0, **over):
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
            trace_id=f"t{next(_ids)}",
            kind="run",
            timestamp=clock() - timedelta(hours=hours_ago),
            **fields,
        )
    )


# n runs spread evenly from `start` hours ago to `end` hours ago.
def spread(db, org, n, start, end, agent="aboki", **over):
    for i in range(n):
        hours = start - (start - end) * (i / max(n - 1, 1))
        add(db, org, agent, hours_ago=hours, **over)


def run_rules(db, org):
    db.commit()
    findings, outcomes = rules.evaluate(db, org.id, clock())
    return {f.type: f for f in findings}, outcomes


# A quiet previous week with healthy runs, so this week is compared with something.
def healthy_prev(db, org, n=10, **over):
    spread(db, org, n, 13 * 24, 8 * 24, **over)


class TestFailures:
    def test_started_failing(self, db, org):
        healthy_prev(db, org)
        spread(db, org, 6, 6 * 24, 30, status="success")
        spread(
            db, org, 4, 20, 2, status="failed", error_message="Rate limit exceeded", cost_usd=0.1
        )
        found, _ = run_rules(db, org)
        f = found["started_failing"]
        assert f.title == "Fix the new errors in aboki"
        assert f.summary == "4 of 10 runs failed this week. Last week: 0 of 10."
        assert f.severity == "high" and f.area == "Reliability"
        assert f.evidence[0] == "4 of 10 runs failed this week."
        assert f.evidence[1] == "Last week 0 of 10 failed."
        assert f.evidence[2].startswith("First failure: Dec 5,")
        assert "4 runs: Rate limit exceeded" in f.evidence
        assert "$0.40 was spent on runs that failed." in f.evidence
        assert f.steps[0] == "Open the latest failed run."
        assert f.action_label == "Open the latest failed run"
        assert f.action_to.startswith("/traces/t") and "agent=aboki" in f.action_to

    def test_keeps_failing_when_last_week_was_bad_too(self, db, org):
        spread(db, org, 10, 13 * 24, 8 * 24, status="failed")
        spread(db, org, 10, 6 * 24, 2, status="failed")
        found, _ = run_rules(db, org)
        assert "started_failing" not in found
        f = found["keeps_failing"]
        assert f.title == "Fix the repeated errors in aboki"
        assert f.summary == "10 of 10 runs failed this week and 10 of 10 the week before."

    def test_a_fixed_agent_is_not_flagged_and_says_how_it_looks_now(self, db, org):
        healthy_prev(db, org)
        spread(db, org, 4, 6 * 24, 2 * 24, status="failed")
        spread(db, org, 6, 20, 1, status="success")
        found, outcomes = run_rules(db, org)
        assert "started_failing" not in found
        assert outcomes[("aboki", "started_failing", "")] == "Failure rate is back to 0%."

    def test_a_handful_of_runs_is_not_a_trend(self, db, org):
        spread(db, org, 4, 20, 2, status="failed")
        found, _ = run_rules(db, org)
        assert not found.keys() & {"started_failing", "keeps_failing"}

    def test_timeouts(self, db, org):
        spread(db, org, 6, 6 * 24, 30)
        spread(db, org, 3, 10, 2, status="timeout", duration_ms=200_000.0, cost_usd=0.2)
        f = run_rules(db, org)[0]["timeouts"]
        assert f.title == "Stop the timeouts in aboki"
        assert f.summary == "3 runs timed out or were stopped this week."
        assert f.evidence == [
            "3 runs timed out or were stopped.",
            "The slowest took 3 min 20 s.",
            "$0.60 was spent on them.",
        ]


class TestCost:
    def test_spend_up(self, db, org):
        spread(db, org, 10, 13 * 24, 8 * 24, cost_usd=0.1)
        spread(db, org, 8, 6 * 24, 2 * 24, cost_usd=0.4)
        spread(db, org, 4, 20, 1, cost_usd=0.4)
        f = run_rules(db, org)[0]["spend_up"]
        assert f.title == "Bring down the spend on aboki"
        assert f.summary == "$4.80 this week, up from $1.00."
        assert f.evidence[0] == "$4.80 this week and $1.00 the week before."
        assert "Spend is up 380%." in f.evidence
        assert "Each run costs more: $0.40 against $0.10." in f.evidence
        assert f.action_label == "Open the costliest run"

    def test_spend_that_came_back_down_is_not_flagged(self, db, org):
        spread(db, org, 10, 13 * 24, 8 * 24, cost_usd=0.1)
        spread(db, org, 12, 6 * 24, 2 * 24, cost_usd=0.4)
        spread(db, org, 3, 20, 1, cost_usd=0.01)
        found, outcomes = run_rules(db, org)
        assert "spend_up" not in found and ("aboki", "spend_up", "") in outcomes

    def test_failed_spend(self, db, org):
        spread(db, org, 6, 6 * 24, 30, cost_usd=0.2)
        spread(db, org, 6, 20, 1, cost_usd=0.5, status="failed", error_message="boom")
        f = run_rules(db, org)[0]["failed_spend"]
        assert f.title == "Stop paying for the failed runs of aboki"
        assert f.summary == "$3.00 of $4.20 this week was spent on runs that failed."
        assert f.saving == 3.0

    def test_cache_written_and_never_read(self, db, org):
        spread(db, org, 6, 20, 1, cache_write_tokens=20_000.0, cache_read_tokens=0.0)
        f = run_rules(db, org)[0]["cache_writes_unread"]
        assert f.title == "Start reading the prompt cache in aboki"
        assert f.summary == "120,000 tokens written to the cache and 0 read back."
        assert f.steps[2].startswith("The cache lasts 5 minutes by default")

    def test_cache_off_needs_the_client_to_report_cache_use(self, db, org):
        spread(db, org, 6, 20, 1, input_tokens=9000.0, cache_read_tokens=0.0)
        f = run_rules(db, org)[0]["caching"]
        assert f.title == "Turn on the prompt cache for aboki"
        assert f.summary == "6 runs used 54,000 input tokens and none came from the cache."
        assert "cache_control" in f.fix

    def test_cache_off_says_nothing_when_cache_use_is_not_measured(self, db, org):
        spread(db, org, 6, 20, 1, input_tokens=9000.0)
        assert "caching" not in run_rules(db, org)[0]

    def test_openai_cache(self, db, org):
        spread(db, org, 6, 20, 1, model="gpt-4o-mini", input_tokens=3000.0, cache_read_tokens=0.0)
        f = run_rules(db, org)[0]["cache_openai"]
        assert f.title == "Make the prompts of aboki cacheable"
        assert f.steps[2] == "Prompts need at least 1,024 tokens to be cached."

    def test_cheaper_model(self, db, org):
        spread(
            db,
            org,
            22,
            6 * 24,
            1,
            model="claude-opus-4-5",
            cost_usd=0.2,
            input_tokens=545.0,
            output_tokens=136.0,
        )
        f = run_rules(db, org)[0]["model_switch"]
        assert f.title == "Try claude-sonnet-4-5 for aboki"
        assert f.summary.startswith("The same tokens would have cost $")
        assert f.summary.endswith("instead of $4.40.")
        assert f.evidence[0] == "You spent $4.40 on claude-opus-4-5, which is $0.20 per run."
        assert f.saving > 0

    def test_no_cost_recorded(self, db, org):
        spread(db, org, 5, 20, 1, cost_usd=0.0, model="mystery-1")
        f = run_rules(db, org)[0]["instrumentation"]
        assert f.title == "Record the cost of aboki"
        assert f.evidence == [
            "5 runs with no cost recorded.",
            "The model mystery-1 has no price in the price table.",
        ]


class TestSpeedSafetySetup:
    def test_slower(self, db, org):
        spread(db, org, 12, 13 * 24, 8 * 24, duration_ms=20_000.0)
        spread(db, org, 12, 6 * 24, 1, duration_ms=45_000.0)
        f = run_rules(db, org)[0]["slower"]
        assert f.title == "Speed up aboki"
        assert f.summary == "95% of runs finished within 45 s this week, up from 20 s."
        assert f.evidence[1] == "The median is 45 s."

    def test_secrets(self, db, org):
        spread(db, org, 5, 20, 1, secrets_blocked_count=2)
        f = run_rules(db, org)[0]["secrets"]
        assert f.title == "Keep secrets out of the run text of aboki"
        assert f.summary == "10 secrets were removed from run text this week."
        assert f.severity == "high" and f.area == "Safety"

    def test_quiet_alert_off_for_an_agent_that_runs_daily(self, db, org):
        for day in range(6):
            add(db, org, hours_ago=2 + day * 24)
        f = run_rules(db, org)[0]["quiet_alert_off"]
        assert f.title == "Turn on the quiet alert for aboki"
        assert f.summary == "It ran on 6 of the last 7 days and the quiet alert is off."
        assert f.evidence[2] == "Quiet alert: off." and f.apply is True

    def test_an_agent_that_runs_twice_a_week_is_left_alone(self, db, org):
        add(db, org, hours_ago=5)
        add(db, org, hours_ago=80)
        assert "quiet_alert_off" not in run_rules(db, org)[0]

    def test_no_channel(self, db, org):
        add(db, org)
        f = run_rules(db, org)[0]["no_channel"]
        assert f.title == "Add a notification channel" and f.agent_id is None
        assert f.evidence == ["1 agent reported in the last 7 days.", "0 channels are switched on."]
        db.add(
            NotificationChannel(
                org_id=org.id, type="slack", name="s", config={"webhook_url": "x"}, enabled=True
            )
        )
        found, outcomes = run_rules(db, org)
        assert "no_channel" not in found and ("", "no_channel", "") in outcomes

    def test_a_silent_workspace_gets_nothing(self, db, org):
        assert run_rules(db, org) == ({}, {})


def check(db, org, at=None):
    at = at or clock()
    findings, outcomes = rules.evaluate(db, org.id, at)
    db.commit()
    return service.sync(db, org.id, findings, outcomes, at), findings


def rows(db):
    return {(r.type, r.agent_id): r for r in db.query(RecommendationRow).all()}


def make_failing(db, org):
    healthy_prev(db, org)
    spread(db, org, 6, 6 * 24, 30, status="success")
    spread(db, org, 4, 20, 2, status="failed", error_message="boom")
    db.commit()


class TestLifeOfAnItem:
    def test_new_items_are_open_and_the_high_ones_are_announced(self, db, org):
        make_failing(db, org)
        announced, _ = check(db, org)
        row = rows(db)[("started_failing", "aboki")]
        assert row.status == "open"
        assert row in announced
        assert row.extra["first_seen_at"] and row.extra["summary"]

    def test_it_closes_only_after_two_checks_without_the_problem(self, db, org):
        make_failing(db, org)
        check(db, org)
        later = clock() + timedelta(days=2)
        for i in range(6):
            # healthy runs after the failures
            add(db, org, hours_ago=-(48 - 2 - i))
        db.commit()
        check(db, org, later)
        assert rows(db)[("started_failing", "aboki")].status == "open"
        check(db, org, later + timedelta(hours=1))
        row = rows(db)[("started_failing", "aboki")]
        assert row.status == "done"
        assert row.extra["fixed_note"] == "Failure rate is back to 0%."
        assert row.extra["resolved_at"]

    def test_a_returning_problem_reopens_and_is_announced_again(self, db, org):
        make_failing(db, org)
        check(db, org)
        row = rows(db)[("started_failing", "aboki")]
        row.status = "done"
        db.commit()
        announced, _ = check(db, org)
        assert rows(db)[("started_failing", "aboki")].status == "open"
        assert row in announced

    def test_dismissed_stays_dismissed_while_the_problem_lasts(self, db, org):
        make_failing(db, org)
        check(db, org)
        service.set_status(db, rows(db)[("started_failing", "aboki")], "dismissed", clock())
        announced, _ = check(db, org)
        assert rows(db)[("started_failing", "aboki")].status == "dismissed" and not announced

    def test_snooze_ends_and_the_item_comes_back(self, db, org):
        make_failing(db, org)
        check(db, org)
        row = rows(db)[("started_failing", "aboki")]
        service.set_status(db, row, "snoozed", clock(), days=7)
        check(db, org, clock() + timedelta(days=3))
        assert row.status == "snoozed"
        # the snooze runs out while it is still failing
        row.extra = {**row.extra, "snoozed_until": (clock() - timedelta(hours=1)).isoformat()}
        db.commit()
        check(db, org)
        assert row.status == "open"


@pytest.mark.usefixtures("live_clock")
class TestApi:
    def test_list_carries_everything_a_page_needs(self, client, db, org):
        make_failing(db, org)
        for item in client.get("/v1/recommendations").json():
            if item["type"] == "started_failing":
                break
        else:
            pytest.fail("no started_failing item")
        assert item["title"] == "Fix the new errors in aboki"
        assert item["area"] == "Reliability" and item["priority"] == "high"
        assert item["summary"] and item["why"] and item["steps"] and item["clears_when"]
        assert item["action"]["label"] == "Open the latest failed run"
        assert item["status"] == "open" and item["id"]

    def test_one_item_by_id_and_unknown_ids(self, client, db, org):
        make_failing(db, org)
        listed = client.get("/v1/recommendations").json()
        one = client.get(f"/v1/recommendations/{listed[0]['id']}")
        assert one.status_code == 200 and one.json()["id"] == listed[0]["id"]
        assert client.get(f"/v1/recommendations/{uuid.uuid4()}").status_code == 404
        assert client.get("/v1/recommendations/not-a-uuid").status_code == 422

    def test_status_changes_validate_and_stick(self, client, db, org):
        make_failing(db, org)
        rec = next(
            r for r in client.get("/v1/recommendations").json() if r["type"] == "started_failing"
        )
        bad = client.patch(f"/v1/recommendations/{rec['id']}", json={"status": "bogus"})
        assert bad.status_code == 422
        assert (
            client.patch(
                f"/v1/recommendations/{rec['id']}", json={"status": "resolved"}
            ).status_code
            == 422
        )
        assert (
            client.patch(f"/v1/recommendations/{uuid.uuid4()}", json={"status": "open"}).status_code
            == 404
        )
        snooze = client.patch(
            f"/v1/recommendations/{rec['id']}", json={"status": "snoozed", "snooze_days": 3}
        )
        assert snooze.status_code == 200
        again = client.get(f"/v1/recommendations/{rec['id']}").json()
        assert again["status"] == "snoozed" and again["snoozed_until"]
        assert (
            client.patch(
                f"/v1/recommendations/{rec['id']}", json={"status": "snoozed", "snooze_days": 0}
            ).status_code
            == 422
        )
        assert (
            client.patch(
                f"/v1/recommendations/{rec['id']}", json={"status": "in_progress"}
            ).status_code
            == 200
        )
        assert client.get(f"/v1/recommendations/{rec['id']}").json()["status"] == "in_progress"

    def test_the_briefing_counts_the_open_ones(self, client, db, org):
        make_failing(db, org)
        client.get("/v1/recommendations")
        assert client.get("/v1/fleet/briefing").json()["stats"]["rec_count"] >= 1

    def test_filter_by_agent(self, client, db, org):
        make_failing(db, org)
        assert client.get("/v1/recommendations?agent_id=nobody").json() == []
        assert client.get("/v1/recommendations?agent_id=aboki").json()

    def test_the_one_click_action_turns_the_quiet_alert_on(self, client, db, org):
        for day in range(6):
            add(db, org, hours_ago=2 + day * 24)
        db.commit()
        rec = next(
            r for r in client.get("/v1/recommendations").json() if r["type"] == "quiet_alert_off"
        )
        assert rec["action"]["apply"] is True
        done = client.post(f"/v1/recommendations/{rec['id']}/apply")
        assert done.status_code == 200, done.text
        assert done.json()["message"].startswith("The quiet alert is on.")
        assert done.json()["recommendation"]["status"] == "done"
        assert client.get("/v1/agents/aboki/monitoring").json()["enabled"] is True

    def test_other_kinds_have_no_one_click_action(self, client, db, org):
        make_failing(db, org)
        rec = next(
            r for r in client.get("/v1/recommendations").json() if r["type"] == "started_failing"
        )
        assert client.post(f"/v1/recommendations/{rec['id']}/apply").status_code == 422

    def test_the_notify_switch_is_off_until_turned_on(self, client):
        assert client.get("/v1/recommendations/settings").json() == {"notify": False}
        assert client.patch("/v1/recommendations/settings", json={"notify": True}).json() == {
            "notify": True
        }
        assert client.get("/v1/recommendations/settings").json() == {"notify": True}


@pytest.mark.usefixtures("live_clock")
class TestAnnouncements:
    def test_a_new_high_priority_item_goes_to_the_channels_once(self, db, org, monkeypatch):
        sent: list[Any] = []

        def record(db, org_id, message):
            sent.append(message)
            return 1

        monkeypatch.setattr("app.services.notification_service.dispatch_message", record)
        make_failing(db, org)
        service.set_notify(db, org, True)
        assert service.refresh(db, org, clock(), force=True)
        titles = [m.title for m in sent]
        assert "Fix the new errors in aboki" in titles
        message = next(m for m in sent if m.title == "Fix the new errors in aboki")
        assert message.summary == "4 of 10 runs failed this week. Last week: 0 of 10."
        assert message.note == "Open the recommendation to see what to do."
        assert message.link_text == "See the recommendation"
        assert "/recommendations/" in message.url
        count = len(sent)
        service.refresh(db, org, clock() + timedelta(hours=1), force=True)
        assert len(sent) == count

    def test_nothing_is_sent_while_the_switch_is_off(self, db, org, monkeypatch):
        sent: list[Any] = []

        def record(db, org_id, message):
            sent.append(message)
            return 1

        monkeypatch.setattr("app.services.notification_service.dispatch_message", record)
        make_failing(db, org)
        service.refresh(db, org, clock(), force=True)
        assert sent == []

    def test_new_wording_is_applied_at_the_next_visit(self, db, org):
        make_failing(db, org)
        service.refresh(db, org, clock())
        row = rows(db)[("started_failing", "aboki")]
        row.title = "docs-assistant started failing"
        org.settings = {**org.settings, "recommendations_version": 1}
        db.commit()
        assert service.refresh(db, org, clock() + timedelta(minutes=5)) is True
        assert rows(db)[("started_failing", "aboki")].title == "Fix the new errors in aboki"

    def test_a_recent_check_is_not_repeated(self, db, org):
        make_failing(db, org)
        assert service.refresh(db, org, clock()) is True
        assert service.refresh(db, org, clock() + timedelta(minutes=10)) is False
        assert service.refresh(db, org, clock() + timedelta(minutes=10), force=True) is True

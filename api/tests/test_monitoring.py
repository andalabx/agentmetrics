# Agent-down monitoring: the status rules, learned limits, heartbeats, the API and the checker.

from datetime import UTC, datetime, timedelta

import pytest
from app.models.channels import NotificationChannel
from app.models.event import Event
from app.models.monitoring import AgentMonitoring
from app.services import monitoring_service as ms

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def ago(minutes):
    return NOW - timedelta(minutes=minutes)


def status(**kw):
    base = {"now": NOW, "last_activity": None, "heartbeat_state": None, "heartbeat_at": None}
    return ms.compute_status(**{**base, **kw})


class TestStatusRules:
    def test_recent_activity_is_ok(self):
        assert status(last_activity=ago(10), limit_minutes=60) == "ok"

    def test_quiet_past_the_limit_is_silent(self):
        assert status(last_activity=ago(61), limit_minutes=60) == "silent"

    def test_exactly_at_the_limit_is_still_ok(self):
        assert status(last_activity=ago(60), limit_minutes=60) == "ok"

    def test_never_seen_is_not_silent(self):
        assert status(last_activity=None, limit_minutes=60) == "ok"

    def test_clean_stop_is_not_an_outage(self):
        got = status(
            last_activity=ago(500),
            heartbeat_state="stopped",
            heartbeat_at=ago(500),
            limit_minutes=60,
        )
        assert got == "stopped"

    def test_activity_after_a_stop_cancels_it(self):
        got = status(
            last_activity=ago(5), heartbeat_state="stopped", heartbeat_at=ago(500), limit_minutes=60
        )
        assert got == "ok"

    def test_no_limit_yet_means_learning(self):
        assert status(last_activity=ago(500), limit_minutes=None) == "learning"

    def test_naive_timestamps_are_read_as_utc(self):
        assert status(last_activity=ago(90).replace(tzinfo=None), limit_minutes=60) == "silent"


class TestLearnedLimit:
    def test_not_enough_runs(self):
        assert ms.learned_threshold_minutes([ago(i * 10) for i in range(19)]) is None

    def test_steady_agent_gets_the_floor(self):
        # Runs every 2 minutes: three times the gap is 6, under the 15 minute floor.
        assert ms.learned_threshold_minutes([ago(i * 2) for i in range(40)]) == 15

    def test_hourly_agent_gets_about_three_hours(self):
        assert ms.learned_threshold_minutes([ago(i * 60) for i in range(30)]) == 180

    def test_one_long_gap_widens_it(self):
        stamps = [ago(i * 10) for i in range(30)] + [ago(2000 + i * 10) for i in range(30)]
        got = ms.learned_threshold_minutes(stamps)
        assert got is not None and got >= 15


def add_events(db, org, agent, minutes_ago, tag=""):
    for i, m in enumerate(minutes_ago):
        db.add(
            Event(
                org_id=org.id,
                trace_id=f"{agent}-{tag}{i}",
                agent_id=agent,
                status="success",
                timestamp=ago(m),
            )
        )
    db.commit()


class TestApi:
    def test_default_is_off(self, client):
        body = client.get("/v1/agents/a1/monitoring").json()
        assert body["enabled"] is False and body["mode"] == "fixed"
        assert body["limit_minutes"] == 60 and body["status"] == "ok"

    def test_turn_on_with_a_limit(self, client):
        r = client.patch(
            "/v1/agents/a1/monitoring", json={"enabled": True, "threshold_minutes": 30}
        )
        assert r.status_code == 200
        assert r.json()["enabled"] is True and r.json()["limit_minutes"] == 30

    @pytest.mark.parametrize("bad", [0, 4, 10081, -1])
    def test_limit_out_of_range_rejected(self, client, bad):
        assert (
            client.patch("/v1/agents/a1/monitoring", json={"threshold_minutes": bad}).status_code
            == 422
        )

    def test_unknown_mode_rejected(self, client):
        assert client.patch("/v1/agents/a1/monitoring", json={"mode": "magic"}).status_code == 422

    def test_heartbeat_marks_alive(self, client):
        assert client.post("/v1/heartbeat", json={"agent_id": "a1"}).status_code == 204
        body = client.get("/v1/agents/a1/monitoring").json()
        assert body["heartbeat_state"] == "running" and body["last_heartbeat_at"]

    def test_stopped_heartbeat(self, client):
        client.post("/v1/heartbeat", json={"agent_id": "a1", "state": "stopped"})
        assert client.get("/v1/agents/a1/monitoring").json()["status"] == "stopped"

    def test_bad_heartbeat_rejected(self, client):
        assert client.post("/v1/heartbeat", json={"agent_id": ""}).status_code == 422
        assert (
            client.post("/v1/heartbeat", json={"agent_id": "a", "state": "dead"}).status_code == 422
        )
        assert client.post("/v1/heartbeat", json={"agent_id": "a<script>"}).status_code == 422

    def test_needs_a_key(self, client):
        client.headers.pop("Authorization")
        assert client.post("/v1/heartbeat", json={"agent_id": "a1"}).status_code == 401
        assert client.get("/v1/monitoring").status_code == 401

    def test_list_shows_agents_with_settings_or_heartbeats(self, client):
        client.post("/v1/heartbeat", json={"agent_id": "b"})
        client.patch("/v1/agents/a/monitoring", json={"enabled": True})
        assert [a["agent_id"] for a in client.get("/v1/monitoring").json()["agents"]] == ["a", "b"]

    def test_change_is_audited(self, client):
        client.patch("/v1/agents/a1/monitoring", json={"enabled": True})
        assert "agent.monitoring_updated" in client.get("/v1/audit-log").text


@pytest.fixture
def sent(monkeypatch):
    messages = []

    def fake(db, org_id, message):
        messages.append(message)
        return 1

    monkeypatch.setattr(ms, "dispatch_message", fake)
    return messages


def monitored(db, org, agent="a1", **kw):
    row = AgentMonitoring(
        org_id=org.id,
        agent_id=agent,
        enabled=True,
        mode="fixed",
        threshold_minutes=60,
        status="ok",
        **kw,
    )
    db.add(row)
    db.commit()
    return row


class TestChecker:
    def test_silent_agent_notifies_once(self, db, org, sent):
        add_events(db, org, "a1", [90])
        monitored(db, org)
        assert ms.check_all(db, NOW) == 1
        assert ms.check_all(db, NOW + timedelta(minutes=1)) == 0
        assert len(sent) == 1 and sent[0].kind == "silent"
        assert "a1" in sent[0].title and "for 90 minutes" in sent[0].summary

    def test_off_by_default_never_notifies(self, db, org, sent):
        add_events(db, org, "a1", [900])
        db.add(
            AgentMonitoring(
                org_id=org.id,
                agent_id="a1",
                enabled=False,
                status="ok",
                mode="fixed",
                threshold_minutes=60,
            )
        )
        db.commit()
        assert ms.check_all(db, NOW) == 0 and sent == []

    def test_healthy_agent_is_quiet(self, db, org, sent):
        add_events(db, org, "a1", [5])
        monitored(db, org)
        assert ms.check_all(db, NOW) == 0 and sent == []

    def test_recovery_notifies(self, db, org, sent):
        add_events(db, org, "a1", [90])
        monitored(db, org)
        ms.check_all(db, NOW)
        add_events(db, org, "a1", [0], tag="new")
        ms.check_all(db, NOW + timedelta(minutes=2))
        assert [m.kind for m in sent] == ["silent", "recovered"]

    def test_clean_stop_does_not_alert(self, db, org, sent):
        add_events(db, org, "a1", [300])
        row = monitored(db, org)
        row.heartbeat_state, row.last_heartbeat_at = "stopped", ago(299)
        db.commit()
        assert ms.check_all(db, NOW) == 0 and sent == []

    def test_heartbeat_keeps_an_idle_agent_alive(self, db, org, sent):
        add_events(db, org, "a1", [900])
        row = monitored(db, org)
        row.heartbeat_state, row.last_heartbeat_at = "running", ago(2)
        db.commit()
        assert ms.check_all(db, NOW) == 0 and sent == []

    def test_missing_heartbeats_alert_even_with_old_runs(self, db, org, sent):
        add_events(db, org, "a1", [900])
        row = monitored(db, org)
        row.heartbeat_state, row.last_heartbeat_at = "running", ago(120)
        db.commit()
        assert ms.check_all(db, NOW) == 1

    def test_learned_mode_waits_for_history(self, db, org, sent):
        add_events(db, org, "a1", [900])
        row = monitored(db, org)
        row.mode = "learned"
        db.commit()
        assert ms.check_all(db, NOW) == 0
        assert ms.describe(db, org.id, "a1", NOW)["status"] == "learning"

    def test_learned_mode_judges_by_own_rhythm(self, db, org, sent):
        # Hourly agent (limit 180 min): 100 minutes of quiet is normal, 200 is not.
        add_events(db, org, "a1", [100 + i * 60 for i in range(30)])
        row = monitored(db, org)
        row.mode = "learned"
        db.commit()
        assert ms.check_all(db, NOW) == 0
        assert ms.check_all(db, NOW + timedelta(minutes=100)) == 1

    def test_agents_are_judged_separately(self, db, org, sent):
        add_events(db, org, "a1", [200])
        add_events(db, org, "a2", [3])
        monitored(db, org, "a1")
        monitored(db, org, "a2")
        ms.check_all(db, NOW)
        assert [m.title for m in sent] == ["a1 stopped reporting"]

    def test_delivery_reaches_a_channel(self, db, org, monkeypatch):
        # Through the real dispatcher, to the real Slack sender with the network stubbed out.
        calls: list[dict[str, object]] = []

        class R:
            status_code = 200

        def post(url, **kw):
            calls.append(kw)
            return R()

        monkeypatch.setattr("app.services.notifiers.httpx.post", post)
        db.add(
            NotificationChannel(
                org_id=org.id,
                type="slack",
                name="s",
                config={"webhook_url": "https://hooks.slack.com/services/T0/B0/x"},
                enabled=True,
            )
        )
        db.commit()
        add_events(db, org, "a1", [90])
        monitored(db, org)
        assert ms.check_all(db, NOW) == 1
        assert "a1 stopped reporting" in str(calls[0]["json"])


def test_the_minute_check_is_actually_scheduled():
    from app import worker

    worker.start_worker()
    try:
        assert worker._scheduler is not None
        assert worker._scheduler.get_job("agent_monitoring") is not None
    finally:
        worker.stop_worker()

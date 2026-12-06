# Alerts, recommendations and the briefing must work on the default SQLite install.

import uuid


def _post_events(client, n=3, status="failed"):
    for i in range(n):
        r = client.post(
            "/v1/events",
            json={
                "trace_id": f"al-{status}-{i}",
                "agent_id": "agent-a",
                "status": status,
                "cost_usd": 0.1,
            },
        )
        assert r.status_code == 201


def test_default_rules_are_provisioned_and_listed(client):
    r = client.get("/v1/alerts")
    assert r.status_code == 200
    names = {rule["name"] for rule in r.json()}
    assert {"High error rate", "Cost spike"} <= names
    assert len(r.json()) == 8


def test_alert_rule_crud_roundtrip(client):
    created = client.post(
        "/v1/alerts",
        json={
            "name": "My rule",
            "metric": "run_count",
            "operator": "gt",
            "threshold": 1,
            "window_minutes": 60,
        },
    )
    assert created.status_code == 201
    rule_id = created.json()["id"]

    # the id the API hands out must be usable again, in the dashed form clients send back
    dashed = str(uuid.UUID(rule_id))
    patched = client.patch(f"/v1/alerts/{dashed}", json={"threshold": 5, "enabled": False})
    assert patched.status_code == 200
    assert patched.json()["threshold"] == 5
    assert patched.json()["enabled"] is False

    assert client.delete(f"/v1/alerts/{dashed}").status_code == 204
    assert client.delete(f"/v1/alerts/{dashed}").status_code == 404
    assert client.patch("/v1/alerts/not-a-uuid", json={"threshold": 1}).status_code == 422
    assert client.delete("/v1/alerts/not-a-uuid").status_code == 422


def test_alert_fires_and_shows_in_history_and_briefing(client, db, org):
    from app.services import alert_service

    client.post(
        "/v1/alerts",
        json={
            "name": "Any runs",
            "metric": "run_count",
            "operator": "gt",
            "threshold": 1,
            "window_minutes": 60,
        },
    )
    _post_events(client, n=3)

    alert_service._last_realtime_eval.clear()
    alert_service.evaluate_alerts_for_org(str(org.id), db)

    history = client.get("/v1/alerts/history").json()
    assert any(h["rule_name"] == "Any runs" for h in history)
    assert all(h["value"] is not None for h in history)

    briefing = client.get("/v1/fleet/briefing").json()
    assert briefing["stats"]["alert_count"] >= 1


def test_alert_does_not_refire_inside_its_window(client, db, org):
    from app.services import alert_service

    client.post(
        "/v1/alerts",
        json={
            "name": "Once",
            "metric": "run_count",
            "operator": "gt",
            "threshold": 1,
            "window_minutes": 60,
        },
    )
    _post_events(client, n=3)
    for _ in range(2):
        alert_service._last_realtime_eval.clear()
        alert_service.evaluate_alerts_for_org(str(org.id), db)

    once = [h for h in client.get("/v1/alerts/history").json() if h["rule_name"] == "Once"]
    assert len(once) == 1


def test_alert_not_fired_below_threshold(client, db, org):
    from app.services import alert_service

    client.post(
        "/v1/alerts",
        json={
            "name": "Quiet",
            "metric": "run_count",
            "operator": "gt",
            "threshold": 1000,
            "window_minutes": 60,
        },
    )
    _post_events(client, n=2, status="success")
    alert_service._last_realtime_eval.clear()
    alert_service.evaluate_alerts_for_org(str(org.id), db)

    assert not [h for h in client.get("/v1/alerts/history").json() if h["rule_name"] == "Quiet"]


def test_recommendation_status_update_validates_and_404s(client):
    assert (
        client.patch("/v1/recommendations/not-a-uuid", json={"status": "resolved"}).status_code
        == 422
    )
    assert (
        client.patch(f"/v1/recommendations/{uuid.uuid4()}", json={"status": "bogus"}).status_code
        == 422
    )
    assert (
        client.patch(f"/v1/recommendations/{uuid.uuid4()}", json={"status": "resolved"}).status_code
        == 404
    )


def test_recommendations_get_real_ids_and_dismissal_sticks(client):
    _post_events(client, n=3, status="failed")
    recs = client.get("/v1/recommendations").json()
    failed = [r for r in recs if r["type"] == "error_fix"]
    assert failed, recs
    rec = failed[0]
    assert rec["id"] and rec["status"] == "open"

    # same ids on a refresh: the row is reused, not duplicated
    assert [
        r["id"] for r in client.get("/v1/recommendations").json() if r["type"] == "error_fix"
    ] == [rec["id"]]
    assert client.get("/v1/fleet/briefing").json()["stats"]["rec_count"] >= 1

    # dismissal sticks, and the item is still returned (with its status) so the Insights
    # "Dismissed" tab and "Reopen" button have something to show
    dashed = str(uuid.UUID(rec["id"]))
    assert (
        client.patch(f"/v1/recommendations/{dashed}", json={"status": "dismissed"}).status_code
        == 200
    )
    after = [r for r in client.get("/v1/recommendations").json() if r["type"] == "error_fix"]
    assert [(r["id"], r["status"]) for r in after] == [(rec["id"], "dismissed")]
    assert client.get("/v1/fleet/briefing").json()["stats"]["rec_count"] == 0

    assert (
        client.patch(f"/v1/recommendations/{rec['id']}", json={"status": "open"}).status_code == 200
    )
    assert [
        r["status"] for r in client.get("/v1/recommendations").json() if r["type"] == "error_fix"
    ] == ["open"]


def test_in_progress_stays_visible_and_keeps_its_status(client):
    _post_events(client, n=3, status="failed")
    rec = next(r for r in client.get("/v1/recommendations").json() if r["type"] == "error_fix")
    assert (
        client.patch(f"/v1/recommendations/{rec['id']}", json={"status": "in_progress"}).status_code
        == 200
    )
    again = next(r for r in client.get("/v1/recommendations").json() if r["type"] == "error_fix")
    assert again["status"] == "in_progress" and again["id"] == rec["id"]


def test_recommendation_clears_when_condition_goes_away_and_reopens(db, org):
    from app.schemas.agent import Recommendation
    from app.services.recommendation_service import sync_recommendations
    from sqlalchemy import text

    def rec():
        return Recommendation(
            type="error_fix",
            title="t",
            description="d",
            estimated_savings_usd=1.0,
            agent_id="a",
        )

    assert [r.status for r in sync_recommendations(org.id, [rec()], db)] == ["open"]
    assert sync_recommendations(org.id, [], db) == []  # cleared ones are not returned
    status = db.execute(text("SELECT status FROM recommendations")).scalar()
    assert status == "cleared"
    reopened = sync_recommendations(org.id, [rec()], db)
    assert [r.status for r in reopened] == ["open"]
    assert db.execute(text("SELECT COUNT(*) FROM recommendations")).scalar() == 1


def test_recommendations_list_works(client):
    _post_events(client, n=2, status="success")
    assert client.get("/v1/recommendations").status_code == 200


def _fire_check(client, org, db, metric, threshold, n, status="failed"):
    from app.services import alert_service

    _post_events(client, n=n, status=status)
    client.post(
        "/v1/alerts",
        json={
            "name": "probe",
            "metric": metric,
            "operator": "gt",
            "threshold": threshold,
            "window_minutes": 60,
        },
    )
    alert_service._last_realtime_eval.clear()
    alert_service.evaluate_alerts_for_org(str(org.id), db)
    return [e for e in client.get("/v1/alerts/history").json() if e["rule_name"] == "probe"]


def test_error_rate_ignores_a_handful_of_runs(client, org, db):
    # One failure out of three runs is 100% on paper but not evidence of a problem.
    assert _fire_check(client, org, db, "error_rate", 0.1, n=3) == []


def test_error_rate_fires_once_there_are_enough_runs(client, org, db):
    fired = _fire_check(client, org, db, "error_rate", 0.1, n=5)
    assert len(fired) == 1 and fired[0]["value"] == 1.0


def test_run_count_needs_no_minimum(client, org, db):
    assert len(_fire_check(client, org, db, "run_count", 1, n=3, status="success")) == 1


def test_a_rule_records_when_it_last_fired(client, db, org):
    from app.services import alert_service
    from sqlalchemy import text

    created = client.post(
        "/v1/alerts",
        json={
            "name": "Stamped",
            "metric": "run_count",
            "operator": "gt",
            "threshold": 1,
            "window_minutes": 60,
        },
    ).json()
    stamp = text("SELECT last_fired_at FROM alert_rules WHERE id = :id")
    assert db.execute(stamp, {"id": created["id"]}).scalar() is None

    _post_events(client, n=3)
    alert_service._last_realtime_eval.clear()
    alert_service.evaluate_alerts_for_org(str(org.id), db)

    assert db.execute(stamp, {"id": created["id"]}).scalar() is not None


def test_the_first_evaluation_is_not_skipped_just_after_the_machine_booted(
    client, db, org, monkeypatch
):
    from app.services import alert_service

    client.post(
        "/v1/alerts",
        json={
            "name": "Just booted",
            "metric": "run_count",
            "operator": "gt",
            "threshold": 1,
            "window_minutes": 60,
        },
    )
    _post_events(client, n=3)

    # time.monotonic() counts from boot. A host that has been up for a few seconds must still
    # evaluate, which is what a fresh CI runner or a service started at boot is.
    monkeypatch.setattr(alert_service.time, "monotonic", lambda: 5.0)
    alert_service._last_realtime_eval.clear()
    alert_service.evaluate_alerts_for_org(str(org.id), db)

    history = client.get("/v1/alerts/history").json()
    assert any(h["rule_name"] == "Just booted" for h in history)


def test_runs_that_arrive_inside_the_window_get_one_follow_up_evaluation(
    client, db, org, monkeypatch
):
    from app.services import alert_service
    from sqlalchemy.orm import sessionmaker

    client.post(
        "/v1/alerts",
        json={
            "name": "Burst then silence",
            "metric": "run_count",
            "operator": "gt",
            "threshold": 1,
            "window_minutes": 60,
        },
    )
    scheduled = []
    monkeypatch.setattr(alert_service, "_schedule_followup", lambda o, d: scheduled.append((o, d)))
    monkeypatch.setattr("app.database.SessionLocal", sessionmaker(bind=db.get_bind()))
    alert_service._last_realtime_eval.clear()
    alert_service._pending_followup.clear()

    # The first run is evaluated at once and is not enough to fire; the rest arrive inside the
    # window and must not be forgotten.
    _post_events(client, n=1, status="success")
    alert_service.evaluate_alerts_for_org(str(org.id), db)
    _post_events(client, n=2, status="success")
    alert_service.evaluate_alerts_for_org(str(org.id), db)
    alert_service.evaluate_alerts_for_org(str(org.id), db)

    assert len(scheduled) == 1, "one follow-up, however many runs were skipped"
    assert 0 < scheduled[0][1] <= alert_service._DEBOUNCE_SECONDS
    assert client.get("/v1/alerts/history").json() == []

    # When the window ends the follow-up evaluates again and the alert fires.
    later = alert_service.time.monotonic() + alert_service._DEBOUNCE_SECONDS + 1
    monkeypatch.setattr(alert_service.time, "monotonic", lambda: later)
    alert_service._run_followup(scheduled[0][0])
    history = client.get("/v1/alerts/history").json()
    assert any(h["rule_name"] == "Burst then silence" for h in history)
    assert not alert_service._pending_followup


def test_a_quiet_window_schedules_no_follow_up(client, db, org, monkeypatch):
    from app.services import alert_service

    scheduled = []
    monkeypatch.setattr(alert_service, "_schedule_followup", lambda o, d: scheduled.append((o, d)))
    alert_service._last_realtime_eval.clear()
    alert_service._pending_followup.clear()

    alert_service.evaluate_alerts_for_org(str(org.id), db)
    assert scheduled == []

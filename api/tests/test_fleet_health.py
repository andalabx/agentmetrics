from datetime import UTC, datetime, timedelta

from app.models.event import Event


def _run(db, org, trace_id, days_ago, cost, duration_ms):
    db.add(
        Event(
            org_id=org.id,
            trace_id=trace_id,
            agent_id="fleet-agent",
            status="success",
            cost_usd=cost,
            duration_ms=duration_ms,
            kind="run",
            timestamp=datetime.now(UTC) - timedelta(days=days_ago),
        )
    )


def test_cost_change_and_latency_spread_are_computed(client, db, org):
    # This week: $3 over two runs of 100 ms and 300 ms. Last week: $2.
    _run(db, org, "fh-1", 1, 1.0, 100)
    _run(db, org, "fh-2", 2, 2.0, 300)
    # last week, not counted in the 7 day spread
    _run(db, org, "fh-3", 9, 2.0, 200)
    db.commit()

    body = client.get("/v1/fleet/health").json()
    assert body["cost_delta_pct"] == 50.0
    # Both feed the score: +50% cost is 12.5 of 30, and the spread below is 2.9 of 10 (it was a
    # flat 10 while SQLite did not compute it).
    assert body["breakdown"]["cost"] == 12.5
    # Sample deviation of 100 ms and 300 ms is sqrt(20000); over a mean of 200 that is 0.707.
    assert body["breakdown"]["latency"] == 2.9


def test_without_a_previous_week_there_is_no_cost_change(client, db, org):
    _run(db, org, "fh-solo", 1, 1.0, 100)
    db.commit()
    assert client.get("/v1/fleet/health").json()["cost_delta_pct"] is None


def test_the_score_accepts_the_decimals_postgresql_returns():
    from decimal import Decimal

    from app.routers.fleet import _compute_fleet_score

    scored = _compute_fleet_score([{"success_rate": Decimal("96.50")}], None, 0, None)
    # 96.5% of the 40 success points, plus full marks for cost, alerts and latency.
    assert scored["score"] == 98.6

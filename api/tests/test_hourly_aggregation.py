# The hourly totals on SQLite. Event times are stored as "YYYY-MM-DD HH:MM:SS", and the job used to
# compare them with a time written another way, so it found no events at all.

import datetime
import uuid

from app.models.event import Event
from app.models.metrics import MetricsHourly
from app.services import aggregation_service

UTC = datetime.UTC


def add_run(db, org, when, cost):
    db.add(
        Event(
            id=uuid.uuid4(),
            org_id=org.id,
            trace_id=str(uuid.uuid4()),
            agent_id="a1",
            status="success",
            timestamp=when,
            cost_usd=cost,
            model="m",
            input_tokens=10,
            output_tokens=5,
        )
    )
    db.commit()


def this_hour():
    return datetime.datetime.now(UTC).replace(minute=0, second=0, microsecond=0)


def test_the_hourly_job_counts_the_previous_hour(db, org):
    previous = this_hour() - datetime.timedelta(hours=1)
    add_run(db, org, previous + datetime.timedelta(minutes=10), 0.25)
    add_run(db, org, previous + datetime.timedelta(minutes=50), 0.75)
    # A run in another hour must not be counted.
    add_run(db, org, this_hour() - datetime.timedelta(hours=3), 9.0)

    aggregation_service.run_hourly_aggregation(db)

    row = db.query(MetricsHourly).one()
    assert row.run_count == 2
    assert row.total_cost_usd == 1.0


def test_the_startup_catch_up_fills_a_missing_hour_once(db, org):
    hour = this_hour() - datetime.timedelta(hours=3)
    add_run(db, org, hour + datetime.timedelta(minutes=5), 2.0)

    aggregation_service.backfill_missing_hours(db)
    aggregation_service.backfill_missing_hours(db)

    rows = db.query(MetricsHourly).all()
    assert len(rows) == 1
    assert rows[0].run_count == 1
    assert rows[0].total_cost_usd == 2.0


def test_redoing_an_hour_updates_its_row_instead_of_adding_one(db, org):
    hour = this_hour() - datetime.timedelta(hours=2)
    add_run(db, org, hour + datetime.timedelta(minutes=5), 1.0)
    aggregation_service.reaggregate_hours(db, [hour])
    add_run(db, org, hour + datetime.timedelta(minutes=20), 3.0)

    aggregation_service.reaggregate_hours(db, [hour, hour])

    row = db.query(MetricsHourly).one()
    assert row.run_count == 2
    assert row.total_cost_usd == 4.0

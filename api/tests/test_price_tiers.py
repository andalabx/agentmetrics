# Prices that depend on the prompt size, the hour or the date, the label on a price that is only
# an estimate, and the hourly totals after earlier runs were given a cost.

import datetime
import json
import uuid

import pytest
from app.core import price_data, pricing
from app.core.price_data import PriceDataError, Record, parse_dataset, select_record
from app.models.event import Event
from app.models.metrics import MetricsHourly
from app.routers.events import _event_time
from app.schemas.agent import RecentRun
from app.services import aggregation_service, price_refresh

UTC = datetime.UTC
BUNDLED = json.loads(pricing.BUNDLED_FILE.read_text(encoding="utf-8"))


def at(year, month, day, hour=0, minute=0):
    return datetime.datetime(year, month, day, hour, minute, tzinfo=UTC)


class TestPromptSize:
    def test_a_long_prompt_uses_the_long_context_rate(self):
        short = pricing.calculate_cost("gpt-5.5", 100_000, 1_000)
        long = pricing.calculate_cost("gpt-5.5", 300_000, 1_000)
        assert short == pytest.approx(100_000 * 5 / 1e6 + 1_000 * 30 / 1e6)
        assert long == pytest.approx(300_000 * 10 / 1e6 + 1_000 * 45 / 1e6)

    def test_the_boundary_is_the_published_limit(self):
        at_limit = pricing.calculate_cost("gpt-5.5", 272_000, 0)
        above = pricing.calculate_cost("gpt-5.5", 272_001, 0)
        assert at_limit == pytest.approx(272_000 * 5 / 1e6)
        assert above == pytest.approx(272_001 * 10 / 1e6)

    def test_cached_tokens_count_toward_the_prompt_size(self):
        cost = pricing.calculate_cost("gpt-5.5", 1_000, 0, cache_read_tokens=300_000)
        assert cost == pytest.approx(1_000 * 10 / 1e6 + 300_000 * 1 / 1e6)

    def test_a_model_with_one_price_is_not_affected_by_size(self):
        small = pricing.calculate_cost("ollama/llama3", 10, 10)
        big = pricing.calculate_cost("ollama/llama3", 10**9, 10**9)
        assert small == big == 0.0


class TestDates:
    def test_a_dated_price_change_takes_effect_on_the_day(self):
        before = pricing.calculate_cost(
            "gemini-3.6-flash", 1_000_000, 0, at=at(2026, 12, 31, 23, 59)
        )
        after = pricing.calculate_cost("gemini-3.6-flash", 1_000_000, 0, at=at(2027, 1, 1, 0, 0))
        assert before == pytest.approx(0.75)
        assert after == pytest.approx(1.5)

    def test_a_time_without_a_zone_is_taken_as_utc(self):
        naive = datetime.datetime(2027, 1, 1, 0, 0)
        assert pricing.calculate_cost("gemini-3.6-flash", 1_000_000, 0, at=naive) == pytest.approx(
            1.5
        )

    def test_another_zone_is_converted_to_utc_first(self):
        # 20:00 in New York is 01:00 UTC on 2027-01-01.
        late_in_new_york = datetime.datetime(
            2026, 12, 31, 20, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-5))
        )
        assert pricing.calculate_cost(
            "gemini-3.6-flash", 1_000_000, 0, at=late_in_new_york
        ) == pytest.approx(1.5)


class TestPeakHours:
    def test_peak_and_off_peak_follow_the_utc_hour(self):
        peak = pricing.calculate_cost("deepseek-v4-pro", 1_000_000, 0, at=at(2026, 12, 10, 2))
        off = pricing.calculate_cost("deepseek-v4-pro", 1_000_000, 0, at=at(2026, 12, 10, 12))
        assert peak == pytest.approx(1.32)
        assert off == pytest.approx(0.66)

    def test_the_weekend_is_off_peak(self):
        saturday_2am = at(2026, 12, 12, 2)
        assert pricing.calculate_cost(
            "deepseek-v4-pro", 1_000_000, 0, at=saturday_2am
        ) == pytest.approx(0.66)

    def test_the_end_of_a_peak_window_is_off_peak(self):
        assert pricing.calculate_cost(
            "deepseek-v4-pro", 1_000_000, 0, at=at(2026, 12, 10, 4, 0)
        ) == pytest.approx(0.66)
        assert pricing.calculate_cost(
            "deepseek-v4-pro", 1_000_000, 0, at=at(2026, 12, 10, 3, 59)
        ) == pytest.approx(1.32)


class TestSelectRecord:
    standard = Record("standard", 1.0, 2.0, max_prompt=100)
    long_context = Record("long_context", 3.0, 4.0, min_prompt=101)

    def test_picks_by_prompt_size(self):
        records = (self.standard, self.long_context)
        assert select_record(records, None, 100) is self.standard
        assert select_record(records, None, 101) is self.long_context

    def test_nothing_applies_when_every_record_is_out_of_force(self):
        ended = Record("standard", 1.0, 2.0, effective_to="2020-01-01")
        assert select_record((ended,), at(2026, 1, 1)) is None

    def test_an_unknown_time_uses_the_peak_rate_as_an_upper_bound(self):
        peak = Record("peak", 2.0, 4.0, days=("mon",), hours=(("01:00", "04:00"),))
        off = Record("off_peak", 1.0, 2.0)
        assert select_record((peak, off), None) is peak


class TestParsingTiers:
    def with_record(self, **record):
        data = json.loads(json.dumps(BUNDLED))
        model = next(m for m in data["models"] if m["id"] == "gpt-6.2-sol")
        model["prices"].append({"tier": "standard", "input": 1, "output": 2, **record})
        return json.dumps(data)

    @pytest.mark.parametrize(
        "extra",
        [
            {"conditions": {"min_prompt_tokens": -1}},
            {"conditions": {"min_prompt_tokens": 1.5}},
            {"conditions": {"max_prompt_tokens": True}},
            {"conditions": {"days_of_week": ["funday"]}},
            {"conditions": {"utc_hours": ["25:00-26:00"]}},
            {"conditions": {"utc_hours": ["01:00"]}},
            {"effective_from": "next tuesday"},
            {"effective_to": 20270101},
        ],
    )
    def test_rejects_odd_conditions_and_dates(self, extra):
        with pytest.raises(PriceDataError):
            parse_dataset(self.with_record(**extra))

    def test_a_tier_the_server_cannot_choose_is_dropped(self):
        table = parse_dataset(self.with_record(tier="batch", input=0.5, output=1.0))
        assert all(r.tier != "batch" for r in table.records["gpt-6.2-sol"])
        assert table.prices["gpt-6.2-sol"]["input"] == 2.0

    def test_a_regional_price_is_never_chosen(self):
        table = parse_dataset(self.with_record(conditions={"region": "in-region endpoint"}))
        assert len(table.records["gpt-6.2-sol"]) == len(
            parse_dataset(json.dumps(BUNDLED)).records["gpt-6.2-sol"]
        )

    def test_the_tiers_survive_saving_and_loading(self):
        table = parse_dataset(json.dumps(BUNDLED))
        again = parse_dataset(price_data.dump_table(table))
        assert again.records == table.records
        assert again.prices == table.prices


class TestPriceBasis:
    def test_a_vendor_verified_price_is_verified(self):
        assert pricing.price_basis("gpt-6.2-sol") == "verified"

    def test_a_reseller_price_is_an_estimate(self):
        assert pricing.price_basis("gpt-4.1-nano") == "estimate"

    def test_a_hand_kept_local_price_is_an_estimate(self):
        assert pricing.price_basis("groq/llama-3.3-70b-versatile") == "estimate"

    def test_free_and_unpriced_have_no_label(self):
        assert pricing.price_basis("ollama/llama3") is None
        assert pricing.price_basis("never-heard-of-it") is None
        assert pricing.price_basis(None) is None

    def test_the_run_payload_carries_it(self):
        run = RecentRun(
            trace_id="t",
            status="success",
            cost_usd=0.1,
            duration_ms=None,
            error_message=None,
            timestamp=datetime.datetime.now(UTC),
            model="gpt-4.1-nano",
        )
        assert run.model_dump()["price_basis"] == "estimate"


class TestEventTime:
    def test_a_recent_client_time_is_used(self):
        now = datetime.datetime.now(UTC)
        given = int((now - datetime.timedelta(hours=3)).timestamp() * 1000)
        assert abs(_event_time(given) - (now - datetime.timedelta(hours=3))) < datetime.timedelta(
            seconds=2
        )

    @pytest.mark.parametrize("bad", [None, 0, 10**18, -5, int(1e12) * 10])
    def test_a_missing_or_absurd_time_falls_back_to_now(self, bad):
        assert abs(_event_time(bad) - datetime.datetime.now(UTC)) < datetime.timedelta(seconds=2)

    def test_a_client_a_week_out_is_not_believed(self):
        week_ago = int((datetime.datetime.now(UTC) - datetime.timedelta(days=7)).timestamp() * 1000)
        assert abs(_event_time(week_ago) - datetime.datetime.now(UTC)) < datetime.timedelta(
            seconds=2
        )


class TestIngestUsesTheEventTime:
    def post(self, client, trace_id, ts):
        body = {
            "agent_id": "a1",
            "trace_id": trace_id,
            "status": "success",
            "model": "deepseek-v4-pro",
            "input_tokens": 1_000_000,
            "output_tokens": 0,
            "ts": ts,
        }
        assert client.post("/v1/events", json=body).status_code == 201

    def test_the_cost_follows_the_hour_the_run_happened(self, client, db, monkeypatch):
        # Freeze "now" so a run an hour ago lands in a known window.
        real = _event_time

        def fixed(ts_ms):
            return datetime.datetime.fromtimestamp(ts_ms / 1000, UTC) if ts_ms else real(ts_ms)

        monkeypatch.setattr("app.routers.events._event_time", fixed)
        peak = int(at(2026, 12, 10, 2).timestamp() * 1000)
        off = int(at(2026, 12, 10, 12).timestamp() * 1000)
        self.post(client, "peak-run", peak)
        self.post(client, "off-run", off)
        costs = {e.trace_id: e.cost_usd for e in db.query(Event).all()}
        assert costs["peak-run"] == pytest.approx(1.32)
        assert costs["off-run"] == pytest.approx(0.66)


class TestBackfillAfterAPrice:
    @pytest.fixture
    def restore_prices(self, monkeypatch):
        for name in ("MODEL_PRICES", "PRICE_PROVENANCE", "PRICE_RECORDS", "PRICE_DATASET_VERSION"):
            monkeypatch.setattr(pricing, name, getattr(pricing, name))

    def add(self, db, org, when, **fields):
        event = Event(
            id=uuid.uuid4(),
            org_id=org.id,
            trace_id=str(uuid.uuid4()),
            agent_id="a1",
            status="success",
            timestamp=when,
            **fields,
        )
        db.add(event)
        db.commit()
        return event.id

    def test_each_run_is_priced_at_its_own_time(self, db, org, restore_prices):
        peak = self.add(
            db,
            org,
            at(2026, 12, 10, 2),
            model="deepseek-v4-pro",
            input_tokens=1_000_000,
            output_tokens=0,
            cost_usd=0.0,
        )
        off = self.add(
            db,
            org,
            at(2026, 12, 10, 12),
            model="deepseek-v4-pro",
            input_tokens=1_000_000,
            output_tokens=0,
            cost_usd=0.0,
        )
        assert price_refresh.backfill(db) == 2
        db.expire_all()
        assert db.get(Event, peak).cost_usd == pytest.approx(1.32)
        assert db.get(Event, off).cost_usd == pytest.approx(0.66)

    def test_the_hourly_totals_are_redone(self, db, org, restore_prices):
        hour = (datetime.datetime.now(UTC) - datetime.timedelta(hours=5)).replace(
            minute=0, second=0, microsecond=0
        )
        self.add(
            db,
            org,
            hour + datetime.timedelta(minutes=10),
            model="deepseek-v4-pro",
            input_tokens=1_000_000,
            output_tokens=0,
            cost_usd=0.0,
        )
        aggregation_service.reaggregate_hours(db, [hour])
        assert db.query(MetricsHourly).one().total_cost_usd == 0

        assert price_refresh.backfill(db) == 1

        db.expire_all()
        row = db.query(MetricsHourly).one()
        assert row.total_cost_usd > 0

    def test_reaggregating_skips_the_current_hour(self, db, org):
        this_hour = datetime.datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        assert aggregation_service.reaggregate_hours(db, [this_hour]) == 0

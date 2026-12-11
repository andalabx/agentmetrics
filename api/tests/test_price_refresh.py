# The price list: the bundled snapshot, the file checks, the daily download, the unknown-model
# trigger and the fill-in of earlier runs. The download tests talk to a small local server; nothing
# here reaches the network.

import copy
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from app.config import Settings, settings
from app.core import price_data, pricing
from app.core.price_data import PriceDataError, parse_dataset
from app.models.event import Event
from app.services import price_refresh

BUNDLED = json.loads(pricing.BUNDLED_FILE.read_text(encoding="utf-8"))


def price_of(model):
    prices = pricing.get_price(model)
    assert prices is not None
    return prices


def source_of(model):
    source = pricing.price_provenance(model)
    assert source is not None
    return source


def make_settings(**values):
    return Settings(**{"_env_file": None, **values})


def dataset(**changes):
    data = copy.deepcopy(BUNDLED)
    data.update(changes)
    return data


def model_record(model_id, input_price, output_price, verified="2026-12-11"):
    return {
        "id": model_id,
        "prices": [
            {
                "tier": "standard",
                "input": input_price,
                "output": output_price,
                "cache_read": None,
                "provenance": {
                    "confidence": "vendor_verified",
                    "verified_at": verified,
                    "source_url": "https://example.test/pricing",
                },
            }
        ],
    }


def find(data, model_id):
    return next(m for m in data["models"] if m["id"] == model_id)


# Serves one payload, and counts the requests it gets.
class PriceServer:
    def __init__(self):
        self.body = b""
        self.status = 200
        self.hits = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits += 1
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(outer.body)

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/dataset.json"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def serve(self, data, status=200):
        self.body = json.dumps(data).encode() if not isinstance(data, bytes) else data
        self.status = status

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


# A local price server, with refresh turned on and everything it changes put back after.
@pytest.fixture
def server(monkeypatch, tmp_path):
    for name in (
        "MODEL_PRICES",
        "PRICE_PROVENANCE",
        "PRICE_RECORDS",
        "PRICE_DATASET_VERSION",
        "PRICE_TABLE_UPDATED",
    ):
        monkeypatch.setattr(pricing, name, getattr(pricing, name))
    monkeypatch.setattr(price_refresh, "_state", price_refresh._State())
    monkeypatch.setattr(price_refresh, "saved_file", lambda: tmp_path / "prices.json")
    srv = PriceServer()
    srv.serve(dataset())
    monkeypatch.setattr(settings, "PRICE_SOURCE", "modelprices")
    monkeypatch.setattr(settings, "PRICE_URL", srv.url)
    yield srv
    srv.stop()


class TestBundledSnapshot:
    def test_loads_and_prices_known_models(self):
        assert len(pricing.MODEL_PRICES) > 150
        assert price_of("gpt-6.2-sol")["input"] == 2.0
        assert source_of("gpt-6.2-sol").confidence == "vendor_verified"

    def test_local_only_entries_survive(self):
        assert pricing.get_price("ollama/llama3") == {"input": 0.0, "output": 0.0}
        assert pricing.price_provenance("ollama/llama3") is None

    def test_the_dataset_price_wins_over_a_local_one(self):
        assert price_of("kimi-k2.7-code")["input"] == 0.95

    def test_every_price_is_a_plausible_number(self):
        for key, entry in pricing.MODEL_PRICES.items():
            assert all(0 <= value <= price_data.MAX_PRICE for value in entry.values()), key

    def test_a_variant_is_still_not_priced_like_its_parent(self):
        assert pricing.price_status("gpt-5.5-mini") == "unpriced"


class TestParseDataset:
    def test_accepts_the_real_file(self):
        table = parse_dataset(json.dumps(BUNDLED))
        assert table.version == BUNDLED["dataset_version"]
        assert table.prices["gpt-6.2-sol"] == {"input": 2.0, "output": 10.0, "cache_read": 0.1}

    @pytest.mark.parametrize(
        "raw",
        [b"not json", b"[]", b"{}", json.dumps({"schema_version": 2, "models": []}).encode()],
    )
    def test_rejects_the_wrong_shape(self, raw):
        with pytest.raises(PriceDataError):
            parse_dataset(raw)

    def test_rejects_a_short_list(self):
        data = dataset()
        data["models"] = data["models"][:10]
        with pytest.raises(PriceDataError, match="incomplete"):
            parse_dataset(json.dumps(data))

    @pytest.mark.parametrize("bad", [-1, 5000, "2", True, float("nan")])
    def test_rejects_a_bad_price(self, bad):
        data = dataset()
        find(data, "gpt-6.2-sol")["prices"][0]["input"] = bad
        with pytest.raises(PriceDataError):
            parse_dataset(json.dumps(data))

    @pytest.mark.parametrize("bad", ["", "a b", "../x", "x" * 101, None, 5])
    def test_rejects_an_odd_model_id(self, bad):
        data = dataset()
        data["models"][0]["id"] = bad
        with pytest.raises(PriceDataError):
            parse_dataset(json.dumps(data))

    def test_rejects_a_huge_file(self):
        with pytest.raises(PriceDataError, match="large"):
            parse_dataset(b" " * (price_data.MAX_BYTES + 1))

    def test_a_listed_model_without_a_price_stays_unpriced(self):
        data = dataset()
        data["models"].append({"id": "future-model", "prices": []})
        assert "future-model" not in parse_dataset(json.dumps(data)).prices

    def test_dump_then_parse_gives_the_same_table(self):
        table = parse_dataset(json.dumps(BUNDLED))
        again = parse_dataset(price_data.dump_table(table))
        assert again.prices == table.prices
        assert again.provenance == table.provenance
        assert again.version == table.version


class TestSettings:
    def test_defaults_to_the_live_list(self):
        assert make_settings().PRICE_URL == "https://modelprices.andalabx.com/data/dataset.json"

    @pytest.mark.parametrize(
        "url",
        [
            "http://example.com/prices.json",
            "ftp://example.com/prices.json",
            "https://user:pw@example.com/prices.json",
            "https:///prices.json",
        ],
    )
    def test_refuses_an_unsafe_address(self, url):
        with pytest.raises(ValueError):
            make_settings(AGENTMETRICS_PRICE_URL=url)

    def test_accepts_https_and_local_http(self):
        make_settings(AGENTMETRICS_PRICE_URL="https://prices.example.org/dataset.json")
        make_settings(AGENTMETRICS_PRICE_URL="http://localhost:9000/dataset.json")


class TestRefresh:
    def test_a_new_model_becomes_priced(self, server):
        data = dataset(dataset_version="2026-12-11-1", generated_at="2026-12-11T06:00:00Z")
        data["models"].append(model_record("brand-new-model-1", 1.5, 6.0))
        server.serve(data)
        assert pricing.price_status("brand-new-model-1") == "unpriced"

        result = price_refresh.refresh("test")

        assert result.ok and result.changed
        assert result.added == ("brand-new-model-1",)
        assert pricing.get_price("brand-new-model-1") == {"input": 1.5, "output": 6.0}
        assert pricing.PRICE_DATASET_VERSION == "2026-12-11-1"
        assert source_of("brand-new-model-1").source_url == "https://example.test/pricing"

    def test_a_dated_variant_of_a_new_model_is_not_priced_like_it(self, server):
        data = dataset(generated_at="2026-12-11T06:00:00Z")
        data["models"].append(model_record("brand-new-model-1", 1.5, 6.0))
        server.serve(data)
        price_refresh.refresh("test")
        assert pricing.price_status("brand-new-model-1-20261211") == "priced"
        assert pricing.price_status("brand-new-model-1-mini") == "unpriced"

    def test_the_saved_copy_is_what_is_in_use_after_a_restart(self, server, tmp_path):
        data = dataset(dataset_version="2026-12-11-1", generated_at="2026-12-11T06:00:00Z")
        data["models"].append(model_record("brand-new-model-1", 1.5, 6.0))
        server.serve(data)
        price_refresh.refresh("test")
        assert (tmp_path / "prices.json").exists()

        # As after a restart: back to the bundled prices, then the saved copy.
        pricing.use_table(price_data.load_file(pricing.BUNDLED_FILE))
        assert pricing.price_status("brand-new-model-1") == "unpriced"
        assert price_refresh.load_saved() is True
        assert pricing.get_price("brand-new-model-1") == {"input": 1.5, "output": 6.0}

    def test_an_unchanged_list_changes_nothing(self, server, tmp_path):
        result = price_refresh.refresh("test")
        assert result.ok and not result.changed
        assert not (tmp_path / "prices.json").exists()

    def test_a_small_price_change_is_taken(self, server):
        data = dataset(dataset_version="2026-12-11-1", generated_at="2026-12-11T06:00:00Z")
        find(data, "gpt-6.2-sol")["prices"][0]["input"] = 1.8
        server.serve(data)
        result = price_refresh.refresh("test")
        assert result.changed and not result.held_back
        assert price_of("gpt-6.2-sol")["input"] == 1.8

    @pytest.mark.parametrize("new_input", [25.0, 0.1, 0.0])
    def test_a_huge_move_keeps_the_old_price(self, server, new_input):
        data = dataset(dataset_version="2026-12-11-1", generated_at="2026-12-11T06:00:00Z")
        find(data, "gpt-6.2-sol")["prices"][0]["input"] = new_input
        data["models"].append(model_record("brand-new-model-1", 1.5, 6.0))
        server.serve(data)

        result = price_refresh.refresh("test")

        assert result.held_back == ("gpt-6.2-sol",)
        assert price_of("gpt-6.2-sol")["input"] == 2.0
        # The rest of the file is still used.
        assert pricing.get_price("brand-new-model-1") is not None

    def test_a_held_price_stays_held_after_a_restart(self, server):
        data = dataset(dataset_version="2026-12-11-1", generated_at="2026-12-11T06:00:00Z")
        find(data, "gpt-6.2-sol")["prices"][0]["input"] = 25.0
        data["models"].append(model_record("brand-new-model-1", 1.5, 6.0))
        server.serve(data)
        price_refresh.refresh("test")
        pricing.use_table(price_data.load_file(pricing.BUNDLED_FILE))
        price_refresh.load_saved()
        assert price_of("gpt-6.2-sol")["input"] == 2.0

    def test_an_older_list_is_ignored(self, server):
        data = dataset(dataset_version="2026-01-01-1", generated_at="2026-01-01T00:00:00Z")
        data["models"].append(model_record("stale-model", 1.0, 2.0))
        server.serve(data)
        result = price_refresh.refresh("test")
        assert result.ok and not result.changed
        assert pricing.price_status("stale-model") == "unpriced"

    @pytest.mark.parametrize(
        "body,status", [(b"garbage", 200), (b"{}", 200), (b"", 500), (b"x", 404)]
    )
    def test_a_bad_download_keeps_the_current_prices(self, server, body, status):
        server.serve(body, status)
        before = pricing.MODEL_PRICES
        result = price_refresh.refresh("test")
        assert not result.ok
        assert pricing.MODEL_PRICES is before
        assert price_refresh.status()["last_error"]

    def test_an_unreachable_server_keeps_the_current_prices(self, server, monkeypatch):
        server.stop()
        before = pricing.MODEL_PRICES
        assert not price_refresh.refresh("test").ok
        assert pricing.MODEL_PRICES is before

    def test_a_redirect_is_not_followed(self, server, monkeypatch):
        server.status = 302
        assert not price_refresh.refresh("test").ok

    def test_off_never_contacts_the_server(self, server, monkeypatch):
        monkeypatch.setattr(settings, "PRICE_SOURCE", "off")
        assert not price_refresh.refresh("test").ok
        price_refresh.note_unknown("some-new-model")
        price_refresh.start()
        time.sleep(0.1)
        assert server.hits == 0

    def test_the_request_names_no_model_and_no_project(self, server):
        seen: dict[str, Any] = {}

        class Capture(BaseHTTPRequestHandler):
            def do_GET(self):
                seen["path"] = self.path
                seen["agent"] = self.headers.get("User-Agent")
                seen["others"] = sorted(k.lower() for k in self.headers.keys())
                self.send_response(500)
                self.end_headers()

            def log_message(self, *args):
                pass

        httpd = HTTPServer(("127.0.0.1", 0), Capture)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            settings.PRICE_URL = f"http://127.0.0.1:{httpd.server_address[1]}/dataset.json"
            price_refresh.refresh("test")
        finally:
            httpd.shutdown()
            httpd.server_close()
        assert seen["path"] == "/dataset.json"
        assert seen["agent"] == "price-refresh/1.0"
        assert "authorization" not in seen["others"] and "cookie" not in seen["others"]


class TestUnknownModel:
    @pytest.fixture
    def calls(self, monkeypatch):
        done = []
        monkeypatch.setattr(price_refresh, "_state", price_refresh._State())
        monkeypatch.setattr(settings, "PRICE_SOURCE", "modelprices")

        def fake(reason):
            done.append(reason)

        monkeypatch.setattr(price_refresh, "_refresh_and_backfill", fake)
        return done

    def wait_for(self, calls, count):
        deadline = time.time() + 3
        while len(calls) < count and time.time() < deadline:
            time.sleep(0.01)

    def test_one_refresh_for_a_burst_of_unknown_models(self, calls):
        for name in ("new-a", "new-b", "new-c"):
            price_refresh.note_unknown(name)
        self.wait_for(calls, 1)
        time.sleep(0.1)
        assert calls == ["unknown model"]

    def test_a_refresh_is_allowed_again_after_the_cooldown(self, calls, monkeypatch):
        price_refresh.note_unknown("new-a")
        self.wait_for(calls, 1)
        price_refresh._state.last_miss_refresh -= price_refresh.MISS_COOLDOWN_SECONDS + 1
        price_refresh.note_unknown("new-b")
        self.wait_for(calls, 2)
        assert len(calls) == 2

    def test_the_same_model_is_not_reported_twice(self, calls):
        price_refresh.note_unknown("new-a")
        self.wait_for(calls, 1)
        price_refresh._state.last_miss_refresh -= price_refresh.MISS_COOLDOWN_SECONDS + 1
        price_refresh.note_unknown("new-a")
        time.sleep(0.1)
        assert len(calls) == 1

    def test_a_flood_of_names_does_not_grow_memory(self, calls):
        for number in range(price_refresh._MAX_SEEN + 500):
            price_refresh.note_unknown(f"made-up-{number}")
        assert len(price_refresh._state.seen_unknown) <= price_refresh._MAX_SEEN

    def test_ingest_asks_for_prices_when_the_model_is_unknown(self, client, calls):
        body = {
            "agent_id": "a1",
            "trace_id": "t1",
            "status": "success",
            "model": "totally-new-model-9",
            "input_tokens": 10,
            "output_tokens": 5,
        }
        response = client.post("/v1/events", json=body)
        assert response.status_code == 201, response.text
        self.wait_for(calls, 1)
        assert calls == ["unknown model"]


class TestBackfill:
    def add(self, db, org, model, **fields):
        event = Event(
            id=uuid.uuid4(),
            org_id=org.id,
            trace_id=str(uuid.uuid4()),
            agent_id="a1",
            status="success",
            model=model,
            **fields,
        )
        db.add(event)
        db.commit()
        return event.id

    def cost(self, db, event_id):
        db.expire_all()
        return db.get(Event, event_id).cost_usd

    def test_fills_in_runs_for_a_model_priced_since(self, db, org, server):
        later = self.add(
            db,
            org,
            "brand-new-model-1",
            input_tokens=1_000_000,
            output_tokens=500_000,
            cost_usd=0.0,
        )
        missing = self.add(
            db, org, "brand-new-model-1", input_tokens=2_000_000, output_tokens=0, cost_usd=None
        )
        data = dataset(generated_at="2026-12-11T06:00:00Z")
        data["models"].append(model_record("brand-new-model-1", 1.5, 6.0))
        server.serve(data)
        price_refresh.refresh("test")

        assert price_refresh.backfill(db) == 2
        assert self.cost(db, later) == pytest.approx(1.5 + 3.0)
        assert self.cost(db, missing) == pytest.approx(3.0)

    def test_leaves_runs_that_already_have_a_cost(self, db, org, server):
        paid = self.add(
            db, org, "gpt-6.2-sol", input_tokens=1_000_000, output_tokens=0, cost_usd=9.99
        )
        price_refresh.backfill(db)
        assert self.cost(db, paid) == 9.99

    def test_leaves_runs_of_models_that_are_still_unpriced(self, db, org, server):
        unknown = self.add(
            db, org, "never-heard-of-it", input_tokens=100, output_tokens=100, cost_usd=0.0
        )
        assert price_refresh.backfill(db) == 0
        assert self.cost(db, unknown) == 0.0

    def test_leaves_runs_without_tokens_and_free_models(self, db, org, server):
        none = self.add(db, org, "gpt-6.2-sol", input_tokens=None, output_tokens=None, cost_usd=0.0)
        free = self.add(db, org, "ollama/llama3", input_tokens=500, output_tokens=500, cost_usd=0.0)
        assert price_refresh.backfill(db) == 0
        assert self.cost(db, none) == 0.0 and self.cost(db, free) == 0.0

    def test_a_run_whose_cost_stays_zero_does_not_loop(self, db, org, server):
        self.add(db, org, "gpt-6.2-sol", input_tokens=0, output_tokens=0, cost_usd=0.0)
        assert price_refresh.backfill(db) == 0

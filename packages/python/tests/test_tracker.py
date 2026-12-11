import asyncio
import logging
import sys

import pytest

from agentmetrics import tracker as tracker_module
from agentmetrics.tracker import (
    Tracker,
    _apply_scrub,
    _BatchSender,
    _count_loops,
    _extract_stream_usage,
    _step_payload,
    _wrap_async_stream,
    _wrap_sync_stream,
)


class FakeBatch:
    def __init__(self):
        self.events = []

    def enqueue(self, payload):
        self.events.append(payload)


@pytest.fixture
def t(monkeypatch):
    monkeypatch.setattr(tracker_module, "_scrub_fn", None)
    tracker = Tracker()
    tracker._client = object()  # type: ignore[assignment]  # configured, but nothing is sent anywhere
    tracker._batch = FakeBatch()  # type: ignore[assignment]  # FakeBatch stands in for the real sender
    return tracker


def runs(tracker):
    return [e for e in tracker._batch.events if e["event_name"] == "agent_end"]


class TestRuns:
    def test_a_successful_run_is_reported(self, t):
        @t.track("my-agent")
        def work(x):
            return x * 2

        assert work(2) == 4
        [run] = runs(t)
        assert run["agent_id"] == "my-agent" and run["status"] == "success"
        assert run["platform"] == "python" and run["trace_id"] and run["sdk_version"]
        assert run["duration_ms"] >= 0

    def test_a_failing_run_is_reported_and_the_error_still_reaches_the_caller(self, t):
        @t.track("my-agent")
        def work():
            raise ValueError("bad input")

        with pytest.raises(ValueError, match="bad input"):
            work()
        [run] = runs(t)
        assert run["status"] == "failed" and run["error"] == "bad input"

    def test_an_async_run_is_reported(self, t):
        @t.track("async-agent")
        async def work():
            return "done"

        assert asyncio.run(work()) == "done"
        [run] = runs(t)
        assert run["agent_id"] == "async-agent" and run["status"] == "success"

    def test_an_async_failure_is_reported(self, t):
        @t.track("async-agent")
        async def work():
            raise RuntimeError("down")

        with pytest.raises(RuntimeError):
            asyncio.run(work())
        assert runs(t)[0]["status"] == "failed"

    def test_metadata_and_environment_are_attached(self, t):
        t._environment = "staging"

        @t.track("my-agent", metadata={"team": "search"})
        def work():
            return 1

        work()
        assert runs(t)[0]["metadata"] == {"environment": "staging", "team": "search"}

    def test_a_run_inside_a_run_names_its_parent(self, t):
        @t.track("inner")
        def inner():
            return t.trace_id

        @t.track("outer")
        def outer():
            return t.trace_id, inner()

        outer_id, inner_id = outer()
        by_agent = {r["agent_id"]: r for r in runs(t)}
        assert by_agent["inner"]["parent_trace_id"] == outer_id
        assert by_agent["inner"]["trace_id"] == inner_id != outer_id
        assert t.trace_id is None

    def test_a_run_sampled_out_still_runs_the_function_and_sends_nothing(self, t, monkeypatch):
        t._sample_rate = 0.5
        monkeypatch.setattr("agentmetrics.tracker.random.random", lambda: 0.99)

        @t.track("my-agent")
        def work():
            return "ran"

        assert work() == "ran"
        assert asyncio.run(t.track("a")(_async_value)()) == "v"
        assert t._batch.events == []

    def test_without_configuration_the_function_runs_and_a_warning_is_logged(
        self, monkeypatch, caplog, tmp_path
    ):
        monkeypatch.delenv("AGENTMETRICS_API_KEY", raising=False)
        monkeypatch.setenv("AGENTMETRICS_CONNECTION_FILE", str(tmp_path / "none.json"))
        bare = Tracker()

        @bare.track("my-agent")
        def work():
            return "ran"

        @bare.track("async-agent")
        async def awork():
            return "ran too"

        with caplog.at_level(logging.WARNING, logger="agentmetrics"):
            assert work() == "ran"
            assert asyncio.run(awork()) == "ran too"
        assert caplog.text.count("configure() was not called") == 2


async def _async_value():
    return "v"


class TestStepsToolsAndScores:
    def test_steps_tools_and_a_failed_tool_are_counted(self, t):
        @t.track("my-agent")
        def work():
            with t.step("plan", step_type="llm", metadata={"k": 1}):
                pass
            with t.tool("search"):
                pass
            with pytest.raises(KeyError), t.tool("lookup", metadata={"q": "x"}):
                raise KeyError("missing")

        work()
        [run] = runs(t)
        assert run["step_count"] == 1 and run["tool_calls"] == 2 and run["tool_errors"] == 1
        assert sorted(run["tool_names"]) == ["lookup", "search"]
        detail = run["metadata"]["tool_calls_detail"]
        assert {d["name"]: d["status"] for d in detail} == {"search": "success", "lookup": "failed"}
        assert next(d for d in detail if d["name"] == "lookup")["metadata"] == {"q": "x"}
        step = run["metadata"]["steps"][0]
        assert step["type"] == "llm" and step["metadata"] == {"k": 1}
        assert any(e["event_name"] == "step" for e in t._batch.events)
        assert any(e["event_name"] == "execute_tool" for e in t._batch.events)

    def test_a_failing_step_records_the_error(self, t):
        @t.track("my-agent")
        def work():
            with pytest.raises(ValueError), t.step("risky"):
                raise ValueError("nope")

        work()
        step = runs(t)[0]["metadata"]["steps"][0]
        assert step["status"] == "failed" and step["error"] == "nope"

    def test_steps_and_tools_work_as_async_context_managers(self, t):
        @t.track("my-agent")
        async def work():
            async with t.step("a"):
                pass
            async with t.tool("b"):
                pass
            with pytest.raises(ValueError):
                async with t.tool("c"):
                    raise ValueError("x")

        asyncio.run(work())
        [run] = runs(t)
        assert run["step_count"] == 1 and run["tool_calls"] == 2 and run["tool_errors"] == 1

    def test_steps_outside_a_run_are_ignored(self, t):
        with t.step("loose"), t.tool("loose"):
            pass
        assert t._batch.events == []

    def test_scores_are_attached_and_a_stray_score_only_warns(self, t, caplog):
        @t.track("my-agent")
        def work():
            t.score("relevance", 0.9)

        work()
        assert runs(t)[0]["metadata"]["scores"] == {"relevance": 0.9}
        with caplog.at_level(logging.WARNING, logger="agentmetrics"):
            t.score("late", 1.0)
        assert "outside a tracked function" in caplog.text

    def test_three_identical_tool_calls_in_a_row_fail_the_run_as_a_loop(self, t):
        @t.track("my-agent")
        def work():
            for _ in range(3):
                with t.tool("search"):
                    pass

        work()
        [run] = runs(t)
        assert run["status"] == "failed" and run["loop_count"] == 1
        assert run["error"] == "Loop detected: repeated tool calls"

    @pytest.mark.parametrize(
        ("names", "expected"),
        [
            ([], 0),
            (["a", "a"], 0),
            (["a", "a", "a"], 1),
            (["a", "b", "a"], 0),
            (["a"] * 6, 2),
            (["b", "a", "a", "a", "c"], 1),
        ],
    )
    def test_count_loops(self, names, expected):
        assert _count_loops([{"name": n} for n in names]) == expected


class TestTokens:
    def test_model_calls_add_up_into_the_run(self, t):
        @t.track("my-agent")
        def work():
            t._on_llm_response("gpt-4o", 100, 20)
            t._on_llm_response("gpt-4o", 50, 10, cache_read=30, cache_write=5)

        work()
        [run] = runs(t)
        assert run["model"] == "gpt-4o" and run["llm_calls"] == 2
        assert run["input_tokens"] == 150 and run["output_tokens"] == 30
        assert run["cache_read_tokens"] == 30 and run["cache_write_tokens"] == 5
        assert "estimated_cost_usd" not in run

    def test_a_model_call_outside_a_run_is_ignored(self, t):
        t._on_llm_response("gpt-4o", 1, 1)
        assert t._batch.events == []

    def test_a_run_with_no_model_calls_has_no_token_fields(self, t):
        @t.track("my-agent")
        def work():
            return 1

        work()
        run = runs(t)[0]
        assert "model" not in run and "estimated_cost_usd" not in run


class TestScrubbing:
    def test_a_scrub_function_sees_every_event_before_it_is_sent(self, t, monkeypatch):
        monkeypatch.setattr(tracker_module, "_scrub_fn", lambda p: {**p, "agent_id": "redacted"})

        @t.track("secret-name")
        def work():
            return 1

        work()
        assert {e["agent_id"] for e in t._batch.events} == {"redacted"}

    def test_a_scrub_function_that_raises_does_not_lose_the_event(self, t, monkeypatch, caplog):
        def broken(payload):
            raise RuntimeError("boom")

        monkeypatch.setattr(tracker_module, "_scrub_fn", broken)
        with caplog.at_level(logging.WARNING, logger="agentmetrics"):
            assert _apply_scrub({"a": 1}) == {"a": 1}
        assert "sending unscrubbed" in caplog.text


class TestConfigure:
    def test_a_patch_that_fails_never_takes_the_program_down(self, t, monkeypatch, caplog):
        # A real case: llama-index's callback handler changed its constructor, and the patch raised
        # a TypeError out of instrument() and crashed the user's program.
        def breaks(on_response):
            raise TypeError("handler needs two more arguments")

        monkeypatch.setattr(tracker_module, "_patch_llamaindex", breaks)
        for lib in ("litellm", "anthropic", "openai", "google", "cohere", "mistralai"):
            monkeypatch.setitem(sys.modules, lib, None)
        monkeypatch.setitem(sys.modules, "langchain_core", None)
        with caplog.at_level(logging.WARNING, logger="agentmetrics"):
            t.instrument()
        assert t._instrumented
        assert "could not instrument llama-index (TypeError" in caplog.text

    def test_configure_sets_up_a_sender_and_clamps_the_sample_rate(self, monkeypatch, caplog):
        # This test is about the built-in sender.
        monkeypatch.setenv("AGENTMETRICS_OTEL", "0")
        monkeypatch.setattr(tracker_module, "_scrub_fn", None)
        tracker = Tracker()
        tracker.configure(
            api_key="k", base_url="http://localhost:8099", sample_rate=7, environment="prod"
        )
        try:
            assert tracker.is_configured and tracker._sample_rate == 1.0
            assert tracker._environment == "prod" and tracker._api_key == "k"
            with caplog.at_level(logging.WARNING, logger="agentmetrics"):
                tracker.configure(api_key="k", base_url="http://localhost:8099", sample_rate=-1)
            assert "more than once" in caplog.text and tracker._sample_rate == 0.0
        finally:
            assert tracker._batch is not None
            tracker._batch.stop()

    def test_instrument_needs_configuration_and_runs_once(self, monkeypatch, caplog, tmp_path):
        monkeypatch.delenv("AGENTMETRICS_API_KEY", raising=False)
        monkeypatch.setenv("AGENTMETRICS_CONNECTION_FILE", str(tmp_path / "none.json"))
        # A module set to None makes `import` fail, as if the library were not installed.
        for lib in ("litellm", "anthropic", "openai", "google", "cohere", "mistralai"):
            monkeypatch.setitem(sys.modules, lib, None)
        for lib in ("langchain_core", "llama_index"):
            monkeypatch.setitem(sys.modules, lib, None)
        bare = Tracker()
        with caplog.at_level(logging.WARNING, logger="agentmetrics"):
            bare.instrument()
        assert "call configure() before instrument()" in caplog.text and not bare._instrumented

        configured = Tracker()
        configured._client = object()  # type: ignore[assignment]  # configured, nothing is sent
        configured.instrument()
        assert configured._instrumented
        configured.instrument()


class TestSender:
    class Client:
        def __init__(self):
            self.single, self.batches, self.flushed = [], [], 0

        def fire_and_forget(self, payload):
            self.single.append(payload)

        def fire_and_forget_batch(self, batch):
            self.batches.append(batch)

        def flush(self, timeout=10.0):
            self.flushed += 1

    def make(self, **kw):
        client = self.Client()
        sender = _BatchSender(client, flush_interval=3600, **kw)  # type: ignore[arg-type]  # the fake client has the sender's methods
        return client, sender

    def test_events_wait_until_the_batch_is_full(self):
        client, sender = self.make(max_size=3)
        try:
            sender.enqueue({"n": 1})
            sender.enqueue({"n": 2})
            assert client.single == [] and client.batches == []
            sender.enqueue({"n": 3})
            assert client.batches == [[{"n": 1}, {"n": 2}, {"n": 3}]]
        finally:
            sender.stop()

    def test_a_lone_event_goes_out_on_its_own_and_flush_empties_the_queue(self):
        client, sender = self.make(max_size=10)
        try:
            sender.enqueue({"n": 1})
            sender.flush()
            sender.flush()
            assert client.single == [{"n": 1}] and client.flushed == 2
        finally:
            sender.stop()

    def test_the_timer_flushes_and_restarts_until_stopped(self):
        client, sender = self.make(max_size=10)
        sender.enqueue({"n": 1})
        sender.enqueue({"n": 2})
        sender._flush_from_timer()
        assert client.batches == [[{"n": 1}, {"n": 2}]] and sender._timer is not None
        sender.stop()
        assert sender._timer is None
        sender._flush_from_timer()
        assert sender._timer is None


class TestStreamsAndPayloads:
    def test_stream_usage_reads_both_naming_styles(self):
        class U:
            input_tokens = 5
            output_tokens = 7

        class P:
            prompt_tokens = 3
            completion_tokens = 4

        class C:
            def __init__(self, usage):
                self.usage = usage

        assert _extract_stream_usage(None) == {}
        assert _extract_stream_usage(C(None)) == {}
        assert _extract_stream_usage(C(U())) == {"input_tokens": 5, "output_tokens": 7}
        assert _extract_stream_usage(C(P())) == {"input_tokens": 3, "output_tokens": 4}

    def test_a_wrapped_stream_reports_the_last_chunk_even_when_the_reader_stops_early(self):
        seen: list[int] = []
        stream = _wrap_sync_stream(iter([1, 2, 3]), seen.append)
        assert next(stream) == 1 and next(stream) == 2
        stream.close()
        assert seen == [2]
        seen.clear()
        assert list(_wrap_sync_stream(iter([1, 2]), seen.append)) == [1, 2] and seen == [2]

    def test_an_async_wrapped_stream_does_the_same(self):
        async def source():
            for i in (1, 2, 3):
                yield i

        seen: list[int] = []

        async def go():
            return [c async for c in _wrap_async_stream(source(), seen.append)]

        assert asyncio.run(go()) == [1, 2, 3] and seen == [3]

    def test_step_payloads_are_stable_and_cut_a_long_error(self):
        entry = {
            "name": "search",
            "status": "failed",
            "duration_ms": 10,
            "started_at_ms": 1000,
            "error": "x" * 5000,
        }
        a = _step_payload("trace", "agent", 0, entry, "execute_tool")
        b = _step_payload("trace", "agent", 0, entry, "execute_tool")
        assert a == b and a["event_id"] == "trace-execute_tool-0"
        assert len(a["error"]) == 2000 and a["tool_names"] == ["search"] and a["tool_calls"] == 1
        assert a["ts"] == 1010 and a["kind"] == "span"
        plain = _step_payload("trace", "agent", 1, {"name": "plan"}, "step")
        assert "ts" not in plain and "tool_names" not in plain and plain["duration_ms"] == 0

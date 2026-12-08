import asyncio
import http.server
import importlib.machinery
import logging
import sys
import threading
import types
from typing import Any

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from agentmetrics import __version__
from agentmetrics import otel as otel_module
from agentmetrics import tracker as tracker_module
from agentmetrics.otel import Otel
from agentmetrics.tracker import Tracker

LIBRARIES = ("litellm", "anthropic", "openai", "cohere", "mistralai", "langchain_core")


@pytest.fixture
def exporter():
    return InMemorySpanExporter()


def build(exporter, **kwargs):
    kwargs.setdefault("environment", None)
    return Otel(
        base_url="http://localhost:8099",
        api_key="k",
        agent_of=tracker_module._current_agent_id.get,
        sdk_version=__version__,
        exporter=exporter,
        **kwargs,
    )


@pytest.fixture
def t(monkeypatch, exporter):
    monkeypatch.setattr(tracker_module, "_scrub_fn", None)
    monkeypatch.delenv("AGENTMETRICS_AGENT_ID", raising=False)
    tracker = Tracker()
    tracker._client = object()  # type: ignore[assignment]  # configured, but nothing is sent anywhere
    tracker._otel = build(exporter)
    return tracker


def finished(exporter):
    return list(exporter.get_finished_spans())


def named(exporter, name):
    return next(s for s in finished(exporter) if s.name == name)


class TestRuns:
    def test_a_run_is_one_root_span_with_the_agent_name(self, t, exporter):
        @t.track("my-agent")
        def work(x):
            return x * 2

        assert work(2) == 4
        [run] = finished(exporter)
        assert run.name == "my-agent" and run.parent is None
        assert run.attributes["agentmetrics.agent_id"] == "my-agent"
        assert run.attributes["openinference.span.kind"] == "AGENT"
        assert run.attributes["agentmetrics.sdk_version"] == __version__
        assert run.status.status_code != StatusCode.ERROR

    def test_a_failure_is_one_line_with_no_traceback(self, t, exporter):
        @t.track("my-agent")
        def work():
            raise ValueError("bad input")

        with pytest.raises(ValueError, match="bad input"):
            work()
        [run] = finished(exporter)
        assert run.status.status_code == StatusCode.ERROR
        assert run.status.description == "bad input"
        assert run.events == ()

    def test_an_error_with_no_message_still_says_what_it_was(self, t, exporter):
        @t.track("my-agent")
        def work():
            raise ValueError()

        with pytest.raises(ValueError):
            work()
        assert finished(exporter)[0].status.description == "ValueError"

    def test_async_runs_work_the_same_way(self, t, exporter):
        @t.track("async-agent")
        async def ok():
            return "done"

        @t.track("async-agent")
        async def broken():
            raise RuntimeError("down")

        assert asyncio.run(ok()) == "done"
        with pytest.raises(RuntimeError):
            asyncio.run(broken())
        good, bad = finished(exporter)
        assert good.status.status_code != StatusCode.ERROR
        assert bad.status.status_code == StatusCode.ERROR

    def test_only_plain_metadata_is_attached(self, t, exporter):
        @t.track("my-agent", metadata={"team": "search", "attempt": 3, "nested": {"a": 1}})
        def work():
            return 1

        work()
        attrs = finished(exporter)[0].attributes
        assert attrs["agentmetrics.metadata.team"] == "search"
        assert attrs["agentmetrics.metadata.attempt"] == 3
        assert not any("nested" in k for k in attrs)

    def test_a_run_inside_a_run_nests_under_it(self, t, exporter):
        @t.track("inner")
        def inner():
            return t.trace_id

        @t.track("outer")
        def outer():
            return t.trace_id, inner()

        outer_id, inner_id = outer()
        assert outer_id == inner_id and len(outer_id) == 32
        assert named(exporter, "inner").parent.span_id == named(exporter, "outer").context.span_id
        assert t.trace_id is None

    def test_a_run_sampled_out_still_runs_the_function(self, t, exporter):
        t._otel = build(exporter, sample_rate=0.0)

        @t.track("my-agent")
        def work():
            return "ran"

        assert work() == "ran"
        assert finished(exporter) == []

    def test_the_environment_is_stamped_on_every_span(self, t, exporter):
        t._otel = build(exporter, environment="staging")

        @t.track("my-agent")
        def work():
            t._on_llm_response("gpt-4o", 1, 1)

        work()
        assert {s.attributes["agentmetrics.environment"] for s in finished(exporter)} == {"staging"}

    def test_a_scrub_function_sees_the_attributes_of_the_run(self, t, exporter, monkeypatch):
        monkeypatch.setattr(
            tracker_module,
            "_scrub_fn",
            lambda a: {**a, "agentmetrics.metadata.team": "hidden"},
        )

        @t.track("my-agent", metadata={"team": "secret"})
        def work():
            return 1

        work()
        assert finished(exporter)[0].attributes["agentmetrics.metadata.team"] == "hidden"


class TestPrivacy:
    def test_a_scrub_function_sees_the_text_of_an_error(self, t, exporter, monkeypatch):
        monkeypatch.setattr(
            tracker_module,
            "_scrub_fn",
            lambda a: {**a, "error": a["error"].replace("sk-123", "***")},
        )
        t._otel = build(exporter, scrub=tracker_module._scrub_error)

        @t.track("my-agent")
        def work():
            raise ValueError("bad key sk-123")

        with pytest.raises(ValueError):
            work()
        assert finished(exporter)[0].status.description == "bad key ***"

    def test_headers_in_the_environment_for_other_exporters_are_not_sent(self, monkeypatch):
        seen: list[dict[str, str | None]] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("content-length", 0)))
                seen.append(
                    {
                        "auth": self.headers.get("authorization"),
                        "key": self.headers.get("x-api-key"),
                    }
                )
                self.send_response(200)
                self.send_header("content-length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=VENDOR-SECRET")
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", "authorization=VENDOR-SECRET")
        try:
            otel = Otel(
                base_url=f"http://127.0.0.1:{server.server_port}",
                api_key="am_key",
                agent_of=tracker_module._current_agent_id.get,
                sdk_version="t",
            )
            otel.tracer.start_span("run").end()
            otel.flush(5)
            otel.provider.shutdown()
        finally:
            server.shutdown()
        assert seen == [{"auth": None, "key": "am_key"}]


class TestStepsToolsAndScores:
    def test_steps_and_tools_are_child_spans(self, t, exporter):
        @t.track("my-agent")
        def work():
            with t.step("plan", step_type="llm"):
                pass
            with t.tool("search"):
                pass
            with pytest.raises(KeyError), t.tool("lookup"):
                raise KeyError("missing")

        work()
        run = named(exporter, "my-agent")
        plan, search, lookup = (named(exporter, n) for n in ("plan", "search", "lookup"))
        for child in (plan, search, lookup):
            assert child.parent.span_id == run.context.span_id
            assert child.attributes["agentmetrics.agent_id"] == "my-agent"
        assert plan.attributes["agentmetrics.step_type"] == "llm"
        assert search.attributes["openinference.span.kind"] == "TOOL"
        assert search.attributes["tool.name"] == "search"
        assert lookup.status.status_code == StatusCode.ERROR

    def test_a_failing_step_is_marked_failed(self, t, exporter):
        @t.track("my-agent")
        def work():
            with pytest.raises(ValueError), t.step("risky"):
                raise ValueError("nope")

        work()
        step = named(exporter, "risky")
        assert step.status.status_code == StatusCode.ERROR and step.status.description == "nope"

    def test_contexts_work_with_async_with(self, t, exporter):
        @t.track("my-agent")
        async def work():
            async with t.step("a"):
                pass
            async with t.tool("b"):
                pass

        asyncio.run(work())
        assert {s.name for s in finished(exporter)} == {"my-agent", "a", "b"}

    def test_a_step_outside_a_run_makes_no_span(self, t, exporter):
        with t.step("loose"), t.tool("loose"):
            pass
        assert finished(exporter) == []

    def test_scores_ride_on_the_run(self, t, exporter):
        @t.track("my-agent")
        def work():
            t.score("relevance", 0.9)

        work()
        assert finished(exporter)[-1].attributes["agentmetrics.score.relevance"] == 0.9

    def test_three_identical_tool_calls_fail_the_run_as_a_loop(self, t, exporter):
        @t.track("my-agent")
        def work():
            for _ in range(3):
                with t.tool("search"):
                    pass

        work()
        run = named(exporter, "my-agent")
        assert run.attributes["agentmetrics.loop_count"] == 1
        assert run.status.status_code == StatusCode.ERROR
        assert run.status.description == "Loop detected: repeated tool calls"

    def test_an_error_beats_the_loop_message(self, t, exporter):
        @t.track("my-agent")
        def work():
            for _ in range(3):
                with t.tool("search"):
                    pass
            raise RuntimeError("real cause")

        with pytest.raises(RuntimeError):
            work()
        assert named(exporter, "my-agent").status.description == "real cause"


class TestStepAndToolMetadata:
    def test_plain_metadata_of_a_step_and_a_tool_is_kept(self, t, exporter):
        @t.track("my-agent")
        def work():
            with t.step("plan", metadata={"doc": 7, "nested": {"a": 1}}):
                pass
            with t.tool("search", metadata={"query": "x"}):
                pass

        work()
        plan, search = named(exporter, "plan"), named(exporter, "search")
        assert plan.attributes["agentmetrics.metadata.doc"] == 7
        assert not any("nested" in k for k in plan.attributes)
        assert search.attributes["agentmetrics.metadata.query"] == "x"


class TestModelCalls:
    def test_a_model_call_from_an_old_patch_becomes_a_span_under_the_run(self, t, exporter):
        @t.track("my-agent")
        def work():
            t._on_llm_response("claude-opus-4", 100, 20, cache_read=30, cache_write=5)

        work()
        call = named(exporter, "llm")
        assert call.parent.span_id == named(exporter, "my-agent").context.span_id
        assert call.attributes["llm.model_name"] == "claude-opus-4"
        assert call.attributes["openinference.span.kind"] == "LLM"
        # the server takes cached tokens out of the input, so they are added on the way in
        assert call.attributes["llm.token_count.prompt"] == 135
        assert call.attributes["llm.token_count.completion"] == 20
        assert call.attributes["llm.token_count.prompt_details.cache_read"] == 30
        assert call.attributes["llm.token_count.prompt_details.cache_write"] == 5
        assert call.attributes["agentmetrics.agent_id"] == "my-agent"

    def test_a_model_call_outside_a_run_is_a_run_of_one_call(self, t, exporter):
        t._on_llm_response(None, 5, 1)
        [call] = finished(exporter)
        assert call.parent is None and call.attributes["agentmetrics.agent_id"] == "python"
        assert "llm.model_name" not in call.attributes


def fake_library(monkeypatch, name):
    module = types.ModuleType(name)
    module.__spec__ = importlib.machinery.ModuleSpec(name, None)
    monkeypatch.setitem(sys.modules, name, module)


def fake_instrumentor(monkeypatch, module_name, class_name, calls, fail=False):
    def instrument(self, **kwargs):
        if fail:
            raise RuntimeError("version clash")
        calls.append(kwargs)

    cls = type(class_name, (), {"instrument": instrument, "__module__": module_name})
    module = types.ModuleType(module_name)
    module.__spec__ = importlib.machinery.ModuleSpec(module_name, None)
    setattr(module, class_name, cls)
    monkeypatch.setitem(sys.modules, module_name, module)


def record(asked: list[str], name: str) -> Any:
    def patch(callback: Any) -> bool:
        asked.append(name)
        return False

    return patch


@pytest.fixture
def libraries(monkeypatch):
    # Nothing is installed, and the old patches only note that they were asked to run.
    asked: list[str] = []
    for lib in LIBRARIES:
        monkeypatch.setitem(sys.modules, lib, None)
    monkeypatch.setitem(sys.modules, "llama_index", None)
    monkeypatch.setitem(sys.modules, "google", None)
    for name in (
        "litellm",
        "anthropic",
        "openai",
        "google",
        "cohere",
        "mistral",
        "langchain",
        "llamaindex",
    ):
        monkeypatch.setattr(tracker_module, f"_patch_{name}", record(asked, name))
    return asked


class TestInstrument:
    def test_a_library_with_an_instrumentor_is_watched_by_opentelemetry_only(
        self, t, libraries, monkeypatch
    ):
        calls: list[dict[str, Any]] = []
        fake_library(monkeypatch, "openai")
        fake_instrumentor(
            monkeypatch, "openinference.instrumentation.openai", "OpenAIInstrumentor", calls
        )
        t.instrument()
        assert t._otel is not None
        assert len(calls) == 1 and calls[0]["tracer_provider"] is t._otel.provider
        # The old patch stayed off, so no call is counted twice.
        assert "openai" not in libraries

    def test_prompts_and_answers_are_hidden_before_they_leave(
        self, t, libraries, monkeypatch, exporter
    ):
        calls: list[dict[str, Any]] = []
        fake_library(monkeypatch, "openai")
        fake_instrumentor(
            monkeypatch, "openinference.instrumentation.openai", "OpenAIInstrumentor", calls
        )
        t.instrument()
        config = calls[0]["config"]
        for hidden in (
            "hide_inputs",
            "hide_outputs",
            "hide_input_messages",
            "hide_output_messages",
        ):
            assert getattr(config, hidden) is True

    def test_without_an_instrumentor_the_old_patch_takes_over(self, t, libraries, monkeypatch):
        fake_library(monkeypatch, "openai")
        monkeypatch.setitem(sys.modules, "openinference.instrumentation.openai", None)
        t.instrument()
        assert "openai" in libraries

    def test_an_instrumentor_that_fails_falls_back_to_the_old_patch(
        self, t, libraries, monkeypatch, caplog
    ):
        fake_library(monkeypatch, "anthropic")
        fake_instrumentor(
            monkeypatch,
            "openinference.instrumentation.anthropic",
            "AnthropicInstrumentor",
            [],
            fail=True,
        )
        with caplog.at_level(logging.WARNING, logger="agentmetrics"):
            t.instrument()
        assert "could not watch anthropic" in caplog.text and "anthropic" in libraries

    def test_cohere_runs_both_because_the_two_clients_are_different_classes(
        self, t, libraries, monkeypatch
    ):
        calls: list[dict[str, Any]] = []
        fake_library(monkeypatch, "cohere")
        fake_instrumentor(
            monkeypatch, "openinference.instrumentation.cohere", "CohereInstrumentor", calls
        )
        t.instrument()
        assert len(calls) == 1 and "cohere" in libraries

    def test_nothing_installed_means_every_old_patch_is_still_asked(self, t, libraries):
        t.instrument()
        assert sorted(libraries) == sorted(
            [
                "litellm",
                "anthropic",
                "openai",
                "google",
                "cohere",
                "mistral",
                "langchain",
                "llamaindex",
            ]
        )

    def test_instrument_runs_once(self, t, libraries, monkeypatch):
        calls: list[dict[str, Any]] = []
        fake_library(monkeypatch, "openai")
        fake_instrumentor(
            monkeypatch, "openinference.instrumentation.openai", "OpenAIInstrumentor", calls
        )
        t.instrument()
        t.instrument()
        assert len(calls) == 1


class TestSwitch:
    def test_on_by_default_and_off_with_the_environment(self, monkeypatch):
        monkeypatch.delenv("AGENTMETRICS_OTEL", raising=False)
        assert otel_module.enabled() is True
        for value in ("0", "false", "OFF", "no"):
            monkeypatch.setenv("AGENTMETRICS_OTEL", value)
            assert otel_module.enabled() is False

    def test_off_when_the_packages_are_missing(self, monkeypatch):
        monkeypatch.delenv("AGENTMETRICS_OTEL", raising=False)
        monkeypatch.setattr(otel_module, "_has", lambda module: False)
        assert otel_module.enabled() is False

    def test_configure_uses_opentelemetry_by_default(self, monkeypatch):
        monkeypatch.delenv("AGENTMETRICS_OTEL", raising=False)
        monkeypatch.setattr(tracker_module, "_scrub_fn", None)
        tracker = Tracker()
        tracker.configure(api_key="k", base_url="http://localhost:8099", sample_rate=5)
        try:
            assert tracker._otel is not None and tracker._batch is None
        finally:
            assert tracker._otel is not None
            tracker._otel.provider.shutdown()

    def test_the_environment_switch_keeps_the_built_in_sender(self, monkeypatch):
        monkeypatch.setenv("AGENTMETRICS_OTEL", "0")
        tracker = Tracker()
        tracker.configure(api_key="k", base_url="http://localhost:8099")
        try:
            assert tracker._otel is None and tracker._batch is not None
        finally:
            assert tracker._batch is not None
            tracker._batch.stop()

    def test_if_opentelemetry_cannot_start_the_built_in_sender_is_used(self, monkeypatch, caplog):
        monkeypatch.delenv("AGENTMETRICS_OTEL", raising=False)

        def broken(**kwargs):
            raise RuntimeError("no exporter")

        monkeypatch.setattr(tracker_module, "Otel", broken)
        tracker = Tracker()
        with caplog.at_level(logging.WARNING, logger="agentmetrics"):
            tracker.configure(api_key="k", base_url="http://localhost:8099")
        try:
            assert tracker._otel is None and tracker._batch is not None
            assert "using the built-in sender" in caplog.text
        finally:
            assert tracker._batch is not None
            tracker._batch.stop()

    def test_flush_sends_what_is_waiting(self, t, monkeypatch):
        waited: list[int] = []
        monkeypatch.setattr(t._otel.provider, "force_flush", waited.append)
        t.flush(timeout=2.5)
        assert waited == [2500]

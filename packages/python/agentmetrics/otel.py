# The SDK's OpenTelemetry path: one private provider that sends runs, steps, tools and model calls
# to the server's /v1/traces. It is never installed as the global provider, so it cannot clash with
# an OpenTelemetry setup the program already has.

from __future__ import annotations

import importlib
import importlib.util
import inspect
import logging
import os
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

logger = logging.getLogger("agentmetrics")

# OpenTelemetry name -> (the library to watch, the OpenInference module that watches it).
INSTRUMENTORS: dict[str, tuple[str, str]] = {
    "openai": ("openai", "openinference.instrumentation.openai"),
    "anthropic": ("anthropic", "openinference.instrumentation.anthropic"),
    "litellm": ("litellm", "openinference.instrumentation.litellm"),
    "mistralai": ("mistralai", "openinference.instrumentation.mistralai"),
    "langchain": ("langchain_core", "openinference.instrumentation.langchain"),
    "llama-index": ("llama_index.core", "openinference.instrumentation.llama_index"),
    "google-genai": ("google.genai", "openinference.instrumentation.google_genai"),
    "cohere": ("cohere", "openinference.instrumentation.cohere"),
}

_OFF = {"0", "false", "off", "no"}

# Newer exporters merge these into what they send. They belong to whatever else the program exports
# to, and their credentials must not reach this server.
_HEADER_VARIABLES = ("OTEL_EXPORTER_OTLP_HEADERS", "OTEL_EXPORTER_OTLP_TRACES_HEADERS")


@contextmanager
def _without_header_variables() -> Iterator[None]:
    saved = {name: os.environ.pop(name) for name in _HEADER_VARIABLES if name in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def _has(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


# True when the SDK should report through OpenTelemetry: its packages are installed and
# AGENTMETRICS_OTEL is not switched off.
def enabled() -> bool:
    if os.environ.get("AGENTMETRICS_OTEL", "1").strip().lower() in _OFF:
        return False
    return _has("opentelemetry.sdk.trace") and _has(
        "opentelemetry.exporter.otlp.proto.http.trace_exporter"
    )


class Otel:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        agent_of: Callable[[], str | None],
        sdk_version: str,
        environment: str | None = None,
        sample_rate: float = 1.0,
        batch_size: int = 20,
        flush_interval: float = 2.0,
        compress: bool = False,
        scrub: Callable[[str], str] | None = None,
        exporter: Any = None,
    ) -> None:
        from opentelemetry.exporter.otlp.proto.http import Compression
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

        self._sdk_version = sdk_version
        self._scrub = scrub
        default_agent = os.environ.get("AGENTMETRICS_AGENT_ID") or "python"

        # Every span gets the agent's name, including the ones a library's instrumentor makes.
        class Stamp(SpanProcessor):
            def on_start(self, span: Any, parent_context: Any = None) -> None:
                have = span.attributes or {}
                if "agentmetrics.agent_id" not in have:
                    span.set_attribute("agentmetrics.agent_id", agent_of() or default_agent)
                if environment and "agentmetrics.environment" not in have:
                    span.set_attribute("agentmetrics.environment", environment)

        self.provider = TracerProvider(
            resource=Resource.create({"service.name": default_agent}),
            sampler=ParentBased(TraceIdRatioBased(max(0.0, min(1.0, sample_rate)))),
        )
        self.provider.add_span_processor(Stamp())
        if exporter is not None:
            self.provider.add_span_processor(SimpleSpanProcessor(exporter))
        else:
            with _without_header_variables():
                sender = OTLPSpanExporter(
                    endpoint=base_url.rstrip("/") + "/v1/traces",
                    headers={"x-api-key": api_key} if api_key else {},
                    compression=Compression.Gzip if compress else None,
                )
            self.provider.add_span_processor(
                BatchSpanProcessor(
                    sender,
                    max_export_batch_size=max(1, batch_size),
                    schedule_delay_millis=max(1, int(flush_interval * 1000)),
                )
            )
        self.tracer = self.provider.get_tracer("agentmetrics")

    # Watch a library with its OpenInference instrumentor. False means this path does not cover it
    # (the library is missing, or no instrumentor is installed), so the old patch should.
    def instrument(self, library: str) -> bool:
        name, module_name = INSTRUMENTORS[library]
        if not _has(name):
            return False
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            return False
        cls = next(
            getattr(module, n)
            for n in dir(module)
            if n.endswith("Instrumentor")
            and getattr(module, n).__module__.startswith("openinference")
        )
        cls().instrument(tracer_provider=self.provider, config=self._trace_config())
        return True

    # Instrumentors put the prompt and the answer on their spans unless told not to. The server
    # never stores either, so everything that carries content is hidden before it leaves.
    def _trace_config(self) -> Any:
        from openinference.instrumentation import TraceConfig

        hide: dict[str, Any] = {
            n: True for n in inspect.signature(TraceConfig).parameters if n.startswith("hide_")
        }
        return TraceConfig(**hide)

    def span(self, name: str, attributes: dict[str, Any]) -> AbstractContextManager[Any]:
        return self.tracer.start_as_current_span(
            name, attributes=attributes, record_exception=False, set_status_on_exception=False
        )

    # A failed span says what went wrong in one line. The traceback stays on the machine.
    def fail(self, span: Any, message: str) -> None:
        from opentelemetry.trace import Status, StatusCode

        if self._scrub is not None:
            message = self._scrub(message)
        span.set_status(Status(StatusCode.ERROR, message[:500]))

    # A model call seen by an old-style patch, as a span of its own under the current run.
    def model_call(
        self,
        model: str | None,
        input_tokens: int,
        output_tokens: int,
        cache_read: int = 0,
        cache_write: int = 0,
    ) -> None:
        # The server takes cached tokens out of the input count, so they go in on the way here.
        attributes: dict[str, Any] = {
            "openinference.span.kind": "LLM",
            "llm.token_count.prompt": (input_tokens or 0) + cache_read + cache_write,
            "llm.token_count.completion": output_tokens or 0,
        }
        if model:
            attributes["llm.model_name"] = model
        if cache_read:
            attributes["llm.token_count.prompt_details.cache_read"] = cache_read
        if cache_write:
            attributes["llm.token_count.prompt_details.cache_write"] = cache_write
        self.tracer.start_span("llm", attributes=attributes).end()

    def current_trace_id(self) -> str | None:
        from opentelemetry import trace

        context = trace.get_current_span().get_span_context()
        return format(context.trace_id, "032x") if context.is_valid else None

    def flush(self, timeout: float) -> None:
        self.provider.force_flush(int(timeout * 1000))

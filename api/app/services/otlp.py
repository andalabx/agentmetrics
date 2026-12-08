from __future__ import annotations

import base64
import json
import math
from collections import Counter
from dataclasses import dataclass
from typing import Any

from google.protobuf import json_format
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.event import Event
from app.schemas.event import EventCreate

# Spans accepted from one export. The exporter's own batch is 512 by default.
MAX_SPANS_PER_REQUEST = 1000

# Names differ between instrumentors, so each value is looked up under every name in use: the
# OpenTelemetry GenAI conventions (current and earlier) and OpenInference.
_MODEL = ("gen_ai.response.model", "gen_ai.request.model", "llm.model_name")
_PROVIDER = ("gen_ai.provider.name", "gen_ai.system", "llm.provider")
_INPUT = ("gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens", "llm.token_count.prompt")
_OUTPUT = (
    "gen_ai.usage.output_tokens",
    "gen_ai.usage.completion_tokens",
    "llm.token_count.completion",
)
_CACHE_READ = (
    "gen_ai.usage.cache_read.input_tokens",
    "gen_ai.usage.cache_read_input_tokens",
    "llm.token_count.prompt_details.cache_read",
)
_CACHE_WRITE = (
    "gen_ai.usage.cache_creation.input_tokens",
    "gen_ai.usage.cache_creation_input_tokens",
    "llm.token_count.prompt_details.cache_write",
)
_TOOL_NAME = ("gen_ai.tool.name", "tool.name")
_AGENT_ID = ("agentmetrics.agent_id", "service.name")

# What the Python SDK adds to its own spans. A span's agent name wins over the process-wide one,
# so several agents in one program stay apart.
_SPAN_ENVIRONMENT = "agentmetrics.environment"
_SCORE_PREFIX = "agentmetrics.score."
_META_PREFIX = "agentmetrics.metadata."
_MAX_DETAILS = 50

_LLM_KINDS = {"LLM"}
_TOOL_KINDS = {"TOOL"}
_AGENT_KINDS = {"AGENT"}
_LLM_OPERATIONS = {"chat", "text_completion", "generate_content", "completion"}
_TOOL_OPERATIONS = {"execute_tool"}
_AGENT_OPERATIONS = {"invoke_agent", "create_agent"}

_STATUS_ERROR = Status.StatusCode.STATUS_CODE_ERROR


# A request body that is not a valid OTLP trace export.
class OtlpError(ValueError):
    pass


def _hex_to_b64(value: Any) -> Any:
    # OTLP/JSON writes ids as hex, while the protobuf JSON mapping expects base64.
    if isinstance(value, str) and value:
        try:
            return base64.b64encode(bytes.fromhex(value)).decode()
        except ValueError:
            return value
    return value


def decode(body: bytes, content_type: str) -> ExportTraceServiceRequest:
    request = ExportTraceServiceRequest()
    try:
        if "json" in content_type:
            raw = json.loads(body)
            for resource in raw.get("resourceSpans", []):
                for scope in resource.get("scopeSpans", []):
                    for span in scope.get("spans", []):
                        for key in ("traceId", "spanId", "parentSpanId"):
                            if key in span:
                                span[key] = _hex_to_b64(span[key])
            json_format.ParseDict(raw, request, ignore_unknown_fields=True)
        else:
            request.ParseFromString(body)
    except (ValueError, TypeError, AttributeError, json_format.ParseError, DecodeError) as exc:
        raise OtlpError("not a valid OTLP trace export") from exc
    return request


def _value(v: AnyValue) -> Any:
    kind = v.WhichOneof("value")
    if kind in ("string_value", "int_value", "double_value", "bool_value"):
        return getattr(v, kind)
    return None


def _attrs(items: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    kv: KeyValue
    for kv in items:
        val = _value(kv.value)
        if val is not None:
            out[kv.key] = val
    return out


def _first(attrs: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if name in attrs and attrs[name] not in (None, ""):
            return attrs[name]
    return None


def _count(attrs: dict[str, Any], names: tuple[str, ...]) -> int | None:
    value = _first(attrs, names)
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = int(float(value))
    except ValueError:
        return None
    return number if number >= 0 else None


def _step_name(attrs: dict[str, Any], span_name: str = "") -> str:
    kind = str(attrs.get("openinference.span.kind", "")).upper()
    operation = str(attrs.get("gen_ai.operation.name", "")).lower()
    if kind in _LLM_KINDS or operation in _LLM_OPERATIONS:
        # LlamaIndex marks the helper that builds the message list as an LLM call too. It never
        # reaches the model, so counting it would double every model call.
        return "" if "prepare" in span_name.lower() else "chat"
    if kind in _TOOL_KINDS or operation in _TOOL_OPERATIONS:
        return "execute_tool"
    if kind in _AGENT_KINDS or operation in _AGENT_OPERATIONS:
        return "invoke_agent"
    # An instrumentor that sets neither marker still reports a model and tokens on a model call.
    if _first(attrs, _MODEL) and _count(attrs, _INPUT) is not None:
        return "chat"
    return ""


def _numbers(attrs: dict[str, Any], prefix: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for key, value in attrs.items():
        if (
            key.startswith(prefix)
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        ):
            out[key.removeprefix(prefix)[:100]] = value
        if len(out) >= _MAX_DETAILS:
            break
    return out


def _words(attrs: dict[str, Any], prefix: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in attrs.items():
        if (
            key.startswith(prefix)
            and isinstance(value, (str, int, float, bool))
            and (not isinstance(value, float) or math.isfinite(value))
        ):
            out[key.removeprefix(prefix)[:100]] = value[:500] if isinstance(value, str) else value
        if len(out) >= _MAX_DETAILS:
            break
    return out


# The details the SDK puts on a run's root span: scores, loop count, its own metadata and version.
def _run_details(attrs: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    details: dict[str, Any] = {}
    loops = _count(attrs, ("agentmetrics.loop_count",))
    if loops:
        details["loop_count"] = loops
    version = attrs.get("agentmetrics.sdk_version")
    if version:
        details["sdk_version"] = str(version)[:32]
    merged = dict(metadata)
    merged.update(_words(attrs, _META_PREFIX))
    scores = _numbers(attrs, _SCORE_PREFIX)
    if scores:
        merged["scores"] = scores
    details["metadata"] = merged
    return details


def _error_text(span: Span) -> str | None:
    if span.status.code != _STATUS_ERROR:
        return None
    text = span.status.message
    if not text:
        for event in span.events:
            if event.name == "exception":
                a = _attrs(event.attributes)
                text = (
                    f"{a.get('exception.type', 'error')}: {a.get('exception.message', '')}".strip(
                        ": "
                    )
                )
                break
    # Instrumentors put the whole traceback in the status message. Its first line says what went
    # wrong; the rest is file paths and local detail that should not be stored.
    first_line = text.strip().splitlines()[0] if text.strip() else ""
    return (first_line or "The span ended with an error")[:500]


@dataclass
class Translated:
    events: list[EventCreate]
    trace_ids: set[str]
    rejected: int


# Spans become steps, and a trace's root span also becomes the run, since that is the unit the
# rest of AgentMetrics counts. Prompts, answers and tool arguments in span attributes are never
# read, so content stays on the client unless a collector chooses to send it another way.
def translate(request: ExportTraceServiceRequest) -> Translated:
    events: list[EventCreate] = []
    trace_ids: set[str] = set()
    rejected = 0
    seen = 0

    tool_span_ids: dict[str, bool] = {
        span.span_id.hex(): _step_name(_attrs(span.attributes), span.name) == "execute_tool"
        for resource_spans in request.resource_spans
        for scope_spans in resource_spans.scope_spans
        for span in scope_spans.spans
    }

    for resource_spans in request.resource_spans:
        resource = _attrs(resource_spans.resource.attributes)
        agent_id = str(_first(resource, _AGENT_ID) or "otel")[:255]
        environment = resource.get("deployment.environment.name") or resource.get(
            "deployment.environment"
        )
        for scope_spans in resource_spans.scope_spans:
            instrumentation = scope_spans.scope.name[:100]
            for span in scope_spans.spans:
                seen += 1
                if seen > MAX_SPANS_PER_REQUEST:
                    rejected += 1
                    continue
                trace_hex = span.trace_id.hex()
                span_hex = span.span_id.hex()
                if not span.trace_id.strip(b"\0") or not span.span_id.strip(b"\0"):
                    rejected += 1
                    continue
                attrs = _attrs(span.attributes)
                span_agent = str(attrs.get("agentmetrics.agent_id") or agent_id)[:255]
                span_environment = attrs.get(_SPAN_ENVIRONMENT) or environment
                # Building an agent is setup, not work. AutoGen reports it as a trace of its
                # own, which would otherwise show up as a run that did nothing.
                if str(attrs.get("gen_ai.operation.name", "")).lower() == "create_agent":
                    continue
                start_ms = span.start_time_unix_nano // 1_000_000
                end_ms = max(span.end_time_unix_nano // 1_000_000, start_ms)
                error = _error_text(span)
                status = "failed" if error else "success"
                parent = span.parent_span_id.hex() if span.parent_span_id.strip(b"\0") else None
                name = _step_name(attrs, span.name)
                # AutoGen wraps a tool call in a second span for the same call; only the
                # outer one counts.
                is_tool = name == "execute_tool" and tool_span_ids.get(parent or "") is not True
                model = _first(attrs, _MODEL)
                tool = _first(attrs, _TOOL_NAME) if name == "execute_tool" else None
                cache_read = _count(attrs, _CACHE_READ)
                cache_write = _count(attrs, _CACHE_WRITE)
                input_tokens = _count(attrs, _INPUT)
                if input_tokens is not None:
                    # The conventions count cached tokens inside the input total; pricing bills
                    # them separately, so take them out to avoid charging them twice.
                    input_tokens = max(input_tokens - (cache_read or 0) - (cache_write or 0), 0)
                output_tokens = _count(attrs, _OUTPUT)
                is_llm = name == "chat"
                common: dict[str, Any] = {
                    "trace_id": trace_hex,
                    "agent_id": span_agent,
                    "platform": "otel",
                    "status": status,
                    "error": error,
                    "environment": str(span_environment)[:100] if span_environment else None,
                    "duration_ms": (span.end_time_unix_nano - span.start_time_unix_nano) / 1e6
                    if span.end_time_unix_nano >= span.start_time_unix_nano
                    else None,
                    "ts": end_ms,
                    "metadata": {
                        **_words(attrs, _META_PREFIX),
                        "started_at_ms": start_ms,
                        "instrumentation": instrumentation,
                        "span_name": span.name[:200],
                    },
                }
                step = dict(
                    common,
                    event_id=f"otel-{trace_hex}-{span_hex}",
                    event_name=(name or span.name)[:128],
                    kind="span",
                    span_id=span_hex,
                    parent_span_id=parent,
                    model=str(model)[:200] if is_llm and model else None,
                    model_provider=str(_first(attrs, _PROVIDER))[:100]
                    if is_llm and _first(attrs, _PROVIDER)
                    else None,
                    input_tokens=input_tokens if is_llm else None,
                    output_tokens=output_tokens if is_llm else None,
                    cache_read_tokens=cache_read if is_llm else None,
                    cache_write_tokens=cache_write if is_llm else None,
                    llm_calls=1 if is_llm else None,
                    tool_calls=1 if is_tool else None,
                    tool_errors=1 if is_tool and error else None,
                    tool_names=[str(tool)[:128]] if tool and is_tool else None,
                )
                trace_ids.add(trace_hex)
                try:
                    events.append(EventCreate.model_validate(step))
                    if parent is None:
                        # Totals are filled in once the trace's steps are stored.
                        run = dict(
                            common,
                            event_id=f"otel-run-{trace_hex}",
                            event_name="agent_end",
                            kind="run",
                        )
                        run.update(_run_details(attrs, common["metadata"]))
                        events.append(EventCreate.model_validate(run))
                except ValidationError:
                    rejected += 1
    return Translated(events, trace_ids, rejected)


# A run's totals are the sum of its steps. Spans of one trace can arrive in separate exports, with
# the root last, so the sum is taken from what is stored rather than from the current request.
def refresh_run_totals(db: Session, org_id: Any, trace_ids: set[str]) -> None:
    for trace_id in trace_ids:
        run_id = db.execute(
            select(Event.id).where(
                Event.org_id == org_id,
                Event.trace_id == trace_id,
                Event.kind == "run",
                Event.event_id == f"otel-run-{trace_id}",
            )
        ).scalar_one_or_none()
        if run_id is None:
            continue
        steps = (Event.org_id == org_id, Event.trace_id == trace_id, Event.kind == "span")
        totals = db.execute(
            select(
                func.coalesce(func.sum(Event.input_tokens), 0),
                func.coalesce(func.sum(Event.output_tokens), 0),
                func.coalesce(func.sum(Event.cache_read_tokens), 0),
                func.coalesce(func.sum(Event.cache_write_tokens), 0),
                func.coalesce(func.sum(Event.cost_usd), 0.0),
                func.coalesce(func.sum(Event.llm_calls), 0),
                func.coalesce(func.sum(Event.tool_calls), 0),
                func.coalesce(func.sum(Event.tool_errors), 0),
                func.count(),
            ).where(*steps)
        ).one()
        models = Counter(
            m
            for (m,) in db.execute(
                select(Event.model).where(*steps, Event.model.is_not(None))
            ).all()
        )
        input_tokens, output_tokens, cache_read, cache_write, llm, tools, tool_errors, count = (
            int(n or 0) for n in (*totals[:4], *totals[5:])
        )
        db.execute(
            update(Event)
            .where(Event.id == run_id)
            .values(
                input_tokens=input_tokens or None,
                output_tokens=output_tokens or None,
                cache_read_tokens=cache_read or None,
                cache_write_tokens=cache_write or None,
                total_tokens=input_tokens + output_tokens + cache_read + cache_write or None,
                cost_usd=float(totals[4] or 0),
                llm_calls=llm or None,
                tool_calls=tools or None,
                tool_errors=tool_errors or None,
                step_count=count,
                model=models.most_common(1)[0][0] if models else None,
            )
        )
    db.commit()

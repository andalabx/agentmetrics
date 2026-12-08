import json

import pytest
from app.main import app
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.trace.v1.trace_pb2 import Status

TRACE = "0af7651916cd43dd8448eb211c80319c"
ROOT, LLM, TOOL = "b7ad6b7169203331", "b9c7c989f97918e1", "c1d2e3f405162738"
T0 = 1_700_000_000_000_000_000


def _kv(key, value):
    v = AnyValue()
    if isinstance(value, bool):
        v.bool_value = value
    elif isinstance(value, int):
        v.int_value = value
    elif isinstance(value, float):
        v.double_value = value
    else:
        v.string_value = str(value)
    return KeyValue(key=key, value=v)


def _export(
    spans,
    service="research-bot",
    extra_resource=None,
    scope_name="openinference.instrumentation.langchain",
):
    req = ExportTraceServiceRequest()
    rs = req.resource_spans.add()
    for k, v in {"service.name": service, **(extra_resource or {})}.items():
        rs.resource.attributes.append(_kv(k, v))
    scope = rs.scope_spans.add()
    scope.scope.name = scope_name
    for s in spans:
        span = scope.spans.add()
        span.trace_id = bytes.fromhex(s.get("trace", TRACE))
        span.span_id = bytes.fromhex(s["id"])
        if s.get("parent"):
            span.parent_span_id = bytes.fromhex(s["parent"])
        span.name = s.get("name", "step")
        span.start_time_unix_nano = T0 + s.get("start", 0)
        span.end_time_unix_nano = T0 + s.get("end", 1_000_000_000)
        for k, v in s.get("attrs", {}).items():
            span.attributes.append(_kv(k, v))
        if s.get("error"):
            span.status.code = Status.StatusCode.STATUS_CODE_ERROR
            span.status.message = s["error"]
    return req


def _post(client, req, **kw):
    return client.post(
        "/v1/traces",
        content=req.SerializeToString(),
        headers={"Content-Type": "application/x-protobuf", **kw.pop("headers", {})},
        **kw,
    )


def _agent_trace():
    return [
        {
            "id": ROOT,
            "name": "AgentExecutor",
            "end": 4_000_000_000,
            "attrs": {"openinference.span.kind": "CHAIN"},
        },
        {
            "id": LLM,
            "parent": ROOT,
            "name": "ChatAnthropic",
            "start": 100_000_000,
            "end": 2_100_000_000,
            "attrs": {
                "openinference.span.kind": "LLM",
                "llm.model_name": "claude-sonnet-4-5",
                "llm.token_count.prompt": 1_000_000,
                "llm.token_count.completion": 100_000,
                "input.value": "my secret prompt about someone's medical history",
            },
        },
        {
            "id": TOOL,
            "parent": ROOT,
            "name": "search",
            "start": 2_200_000_000,
            "end": 2_500_000_000,
            "attrs": {"openinference.span.kind": "TOOL", "tool.name": "web_search"},
        },
    ]


def test_a_trace_becomes_one_run_with_its_steps_and_totals(client):
    res = _post(client, _export(_agent_trace()))
    assert res.status_code == 200

    runs = client.get("/v1/runs").json()["runs"]
    assert len(runs) == 1
    run = runs[0]
    assert run["trace_id"] == TRACE and run["agent_id"] == "research-bot"
    assert run["status"] == "success" and run["model"] == "claude-sonnet-4-5"
    assert run["input_tokens"] == 1_000_000 and run["output_tokens"] == 100_000
    # $3/M in + $15/M out
    assert run["cost_usd"] == pytest.approx(4.5)
    assert run["duration_ms"] == pytest.approx(4000)
    assert run["tool_calls"] == 1 and run["span_count"] == 3

    detail = client.get(f"/v1/runs/{TRACE}?agent_id=research-bot").json()
    steps = {s["span_id"]: s for s in detail["steps"]}
    assert steps[LLM]["name"] == "chat" and steps[LLM]["parent_span_id"] == ROOT
    assert steps[TOOL]["name"] == "execute_tool" and steps[TOOL]["tool_names"] == ["web_search"]


def test_prompt_and_answer_attributes_are_never_stored(client):
    _post(client, _export(_agent_trace()))
    everything = json.dumps(client.get(f"/v1/runs/{TRACE}?agent_id=research-bot").json())
    assert "medical history" not in everything


def test_sending_the_same_export_twice_changes_nothing(client):
    _post(client, _export(_agent_trace()))
    _post(client, _export(_agent_trace()))
    body = client.get("/v1/runs").json()
    assert body["total"] == 1 and body["runs"][0]["cost_usd"] == pytest.approx(4.5)
    assert body["runs"][0]["span_count"] == 3


def test_totals_survive_the_root_arriving_in_a_later_export(client):
    spans = _agent_trace()
    _post(client, _export(spans[1:]))
    assert client.get("/v1/runs").json()["total"] == 0
    _post(client, _export(spans[:1]))
    run = client.get("/v1/runs").json()["runs"][0]
    assert run["cost_usd"] == pytest.approx(4.5) and run["span_count"] == 3


def test_a_lone_model_call_is_its_own_run(client):
    span = {
        "id": LLM,
        "name": "chat gpt-4o-mini",
        "attrs": {
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": "gpt-4o-mini",
            "gen_ai.usage.input_tokens": 1_000_000,
            "gen_ai.usage.output_tokens": 1_000_000,
        },
    }
    _post(client, _export([span], service="plain-openai"))
    run = client.get("/v1/runs").json()["runs"][0]
    assert run["model"] == "gpt-4o-mini" and run["input_tokens"] == 1_000_000
    # $0.15/M in + $0.60/M out
    assert run["cost_usd"] == pytest.approx(0.75)


def test_cached_tokens_are_not_billed_twice(client):
    span = {
        "id": LLM,
        "attrs": {
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": "claude-sonnet-4-5",
            "gen_ai.usage.input_tokens": 1_000_000,
            "gen_ai.usage.cache_read.input_tokens": 400_000,
            "gen_ai.usage.output_tokens": 0,
        },
    }
    _post(client, _export([span]))
    run = client.get("/v1/runs").json()["runs"][0]
    assert run["input_tokens"] == 600_000


def test_an_errored_root_fails_the_run_and_hides_secrets(client):
    root = {"id": ROOT, "error": "401 from provider: Bearer abcdefghijklmnopqrstuvwxyz0123456789"}
    _post(client, _export([root]))
    run = client.get("/v1/runs").json()["runs"][0]
    assert run["status"] == "failed"
    assert "abcdefghijklmnopqrstuvwxyz" not in run["error_message"]


def test_the_agent_id_can_be_set_by_a_resource_attribute(client):
    _post(
        client, _export([{"id": ROOT}], extra_resource={"agentmetrics.agent_id": "billing-agent"})
    )
    assert client.get("/v1/runs").json()["runs"][0]["agent_id"] == "billing-agent"


def test_json_exports_with_hex_ids_are_accepted(client):
    body = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "js-bot"}}]
                },
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": TRACE,
                                "spanId": ROOT,
                                "name": "run",
                                "startTimeUnixNano": str(T0),
                                "endTimeUnixNano": str(T0 + 2_000_000_000),
                            }
                        ]
                    }
                ],
            }
        ]
    }
    res = client.post("/v1/traces", json=body)
    assert res.status_code == 200
    run = client.get("/v1/runs").json()["runs"][0]
    assert run["trace_id"] == TRACE and run["duration_ms"] == pytest.approx(2000)


def test_bad_bodies_are_refused(client):
    assert (
        client.post(
            "/v1/traces",
            content=b"\x00not protobuf",
            headers={"Content-Type": "application/x-protobuf"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/v1/traces", content=b"{", headers={"Content-Type": "application/json"}
        ).status_code
        == 400
    )
    assert (
        client.post("/v1/traces", content=b"x", headers={"Content-Type": "text/plain"}).status_code
        == 415
    )


def test_an_export_needs_the_api_key(db, org):
    with TestClient(app) as anonymous:
        res = anonymous.post(
            "/v1/traces", content=b"", headers={"Content-Type": "application/x-protobuf"}
        )
    assert res.status_code == 401


def test_spans_without_ids_are_counted_as_rejected(client):
    req = _export([{"id": ROOT}])
    req.resource_spans[0].scope_spans[0].spans[0].span_id = b"\0" * 8
    res = _post(client, req)
    assert res.status_code == 200
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse

    reply = ExportTraceServiceResponse()
    reply.ParseFromString(res.content)
    assert reply.partial_success.rejected_spans == 1


def test_a_tool_wrapped_in_a_second_tool_span_counts_once(client):
    outer, inner = "d1d1d1d1d1d1d1d1", "d2d2d2d2d2d2d2d2"
    tool = {"openinference.span.kind": "TOOL", "tool.name": "lookup"}
    spans = [
        {"id": ROOT, "attrs": {"openinference.span.kind": "AGENT"}, "end": 3_000_000_000},
        {"id": outer, "parent": ROOT, "attrs": tool},
        {"id": inner, "parent": outer, "attrs": tool},
    ]
    _post(client, _export(spans))
    assert client.get("/v1/runs").json()["runs"][0]["tool_calls"] == 1


def test_a_helper_marked_as_a_model_call_is_not_counted_as_one(client):
    model = {"openinference.span.kind": "LLM", "llm.model_name": "gpt-4o-mini"}
    spans = [
        {"id": ROOT, "end": 3_000_000_000},
        {"id": LLM, "parent": ROOT, "name": "OpenAI._prepare_chat_with_tools", "attrs": model},
        {
            "id": TOOL,
            "parent": ROOT,
            "name": "OpenAI.achat",
            "attrs": {**model, "llm.token_count.prompt": 100, "llm.token_count.completion": 10},
        },
    ]
    _post(client, _export(spans))
    steps = client.get(f"/v1/runs/{TRACE}?agent_id=research-bot").json()["steps"]
    assert sum(s["name"] == "chat" for s in steps) == 1


def test_only_the_first_line_of_a_traceback_is_kept(client):
    message = "ValueError('bad input')Traceback (most recent call last):\n  File \"/home/someone/app.py\", line 4\nValueError: bad"
    _post(client, _export([{"id": ROOT, "error": message}]))
    stored = client.get("/v1/runs").json()["runs"][0]["error_message"]
    assert stored.startswith("ValueError('bad input')") and "/home/someone" not in stored


def test_creating_an_agent_is_not_a_run(client):
    setup = {
        "id": ROOT,
        "name": "create_agent researcher",
        "attrs": {"gen_ai.operation.name": "create_agent"},
    }
    _post(client, _export([setup], scope_name="autogen-core"))
    assert client.get("/v1/runs").json()["total"] == 0


def _stored_run(db, trace=TRACE):
    from app.models import Event

    return db.query(Event).filter(Event.event_id == f"otel-run-{trace}").one()


def test_a_spans_own_agent_name_beats_the_process_wide_one(client, db):
    # The Python SDK stamps its agent name on every span, so two agents in one program stay apart.
    other = "1af7651916cd43dd8448eb211c80319d"
    spans = [
        {"id": ROOT, "attrs": {"agentmetrics.agent_id": "billing-bot"}},
        {"id": LLM, "parent": ROOT, "attrs": {"agentmetrics.agent_id": "billing-bot"}},
        {"id": TOOL, "trace": other, "attrs": {"agentmetrics.agent_id": "search-bot"}},
    ]
    _post(client, _export(spans, service="python"))
    assert _stored_run(db).agent_id == "billing-bot"
    assert _stored_run(db, other).agent_id == "search-bot"
    assert client.get("/v1/runs?agent_id=python").json()["total"] == 0


def test_a_span_without_an_agent_name_uses_the_service_name(client, db):
    _post(client, _export([{"id": ROOT}], service="orders-agent"))
    assert _stored_run(db).agent_id == "orders-agent"


def test_the_sdks_scores_loops_environment_and_metadata_land_on_the_run(client, db):
    root = {
        "id": ROOT,
        "attrs": {
            "agentmetrics.agent_id": "my-agent",
            "agentmetrics.environment": "staging",
            "agentmetrics.sdk_version": "0.4.0",
            "agentmetrics.loop_count": 2,
            "agentmetrics.score.relevance": 0.9,
            "agentmetrics.score.helpful": 1,
            "agentmetrics.score.note": "not a number",
            "agentmetrics.metadata.team": "search",
            "agentmetrics.metadata.attempt": 3,
        },
        "error": "Loop detected: repeated tool calls",
    }
    _post(client, _export([root]))
    run = _stored_run(db)
    assert run.environment == "staging" and run.loop_count == 2
    assert run.run_metadata["sdk_version"] == "0.4.0"
    assert run.status == "failed" and run.error_message == "Loop detected: repeated tool calls"
    assert run.run_metadata["scores"] == {"relevance": 0.9, "helpful": 1}
    assert run.run_metadata["team"] == "search" and run.run_metadata["attempt"] == 3


def test_details_only_come_from_the_root_span_and_are_capped(client, db):
    attrs = {f"agentmetrics.score.s{i}": i for i in range(200)}
    child = {"id": LLM, "parent": ROOT, "attrs": {"agentmetrics.score.child": 1}}
    _post(client, _export([{"id": ROOT, "attrs": attrs}, child]))
    scores = _stored_run(db).run_metadata["scores"]
    assert len(scores) == 50 and "child" not in scores


def test_scores_and_details_that_are_not_finite_numbers_are_dropped(client, db):
    attrs = {
        "agentmetrics.score.good": 0.5,
        "agentmetrics.score.nan": float("nan"),
        "agentmetrics.score.inf": float("inf"),
        "agentmetrics.metadata.nan": float("nan"),
        "agentmetrics.metadata.team": "search",
    }
    _post(client, _export([{"id": ROOT, "attrs": attrs}]))
    meta = _stored_run(db).run_metadata
    assert meta["scores"] == {"good": 0.5}
    assert meta["team"] == "search" and "nan" not in meta


def test_the_metadata_of_a_step_is_kept_on_that_step(client, db):
    from app.models import Event

    root = {"id": ROOT, "attrs": {"agentmetrics.agent_id": "my-agent"}}
    child = {"id": LLM, "parent": ROOT, "attrs": {"agentmetrics.metadata.doc": 7}}
    _post(client, _export([root, child]))
    steps = db.query(Event).filter(Event.trace_id == TRACE, Event.kind == "span").all()
    assert any(s.run_metadata and s.run_metadata.get("doc") == 7 for s in steps)

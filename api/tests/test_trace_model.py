# Runs, steps and notes: only runs are counted, and a run shows the steps that made it up.

import csv
import io
import json
import sqlite3

import pytest
from app.core.event_kinds import classify, sql_case_for_backfill

_clock = iter(range(1_700_000_000_000, 1_800_000_000_000))


def _ev(client, trace, name=None, **kw):
    body = {
        "trace_id": trace,
        "agent_id": kw.pop("agent_id", "hermes"),
        "status": kw.pop("status", "success"),
        "event_id": f"{trace}-{name or 'plain'}",
        "ts": next(_clock),
    }
    if name:
        body["event_name"] = name
    body.update(kw)
    r = client.post("/v1/events", json=body)
    assert r.status_code == 201, r.text


# The sequence the Hermes plugin sends for one run, tokens repeated like the real data.
def _hermes_run(client, trace, tokens=(1_000_000, 100_000), **kw):
    model = "claude-sonnet-4-5"
    _ev(client, trace, "session_start", **kw)
    _ev(client, trace, "llm_input", model=model, **kw)
    _ev(
        client,
        trace,
        "llm_output",
        model=model,
        input_tokens=tokens[0],
        output_tokens=tokens[1],
        **kw,
    )
    _ev(
        client,
        trace,
        "agent_end",
        model=model,
        input_tokens=tokens[0],
        output_tokens=tokens[1],
        duration_ms=47000,
        step_count=1,
        **kw,
    )
    _ev(
        client,
        trace,
        "session_metrics",
        model=model,
        input_tokens=tokens[0],
        output_tokens=tokens[1],
        duration_ms=49000,
        **kw,
    )


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        (None, "run"),
        ("agent_end", "run"),
        ("run_end", "run"),
        ("llm_input", "span"),
        ("tool_end", "span"),
        ("subagent_spawn", "span"),
        ("session_start", "note"),
        ("session_metrics", "note"),
        ("gateway_reconnect", "note"),
        ("audit_wal_recovery", "note"),
        ("plugin_test", "note"),
        # unknown stays a run, as it was before kinds existed
        ("something_new", "run"),
    ],
)
def test_classification(name, kind):
    assert classify(name) == kind


def test_explicit_kind_wins():
    assert classify("llm_input", "run") == "run"
    assert classify(None, "note") == "note"
    assert classify("agent_end", "bogus") == "run"


def test_one_hermes_run_is_one_run_with_the_right_numbers(client):
    _hermes_run(client, "t1")
    agents = client.get("/v1/agents").json()
    assert [a["agent_id"] for a in agents] == ["hermes"]
    hermes = agents[0]
    assert hermes["total_calls"] == 1 and hermes["successful"] == 1
    # claude-sonnet-4-5: $3/M in, $15/M out -> 3.00 + 1.50. Counted once, not once per event.
    assert hermes["total_cost"] == pytest.approx(4.5, rel=0.01)

    runs = client.get("/v1/agents/hermes/runs").json()["runs"]
    assert len(runs) == 1 and runs[0]["duration_ms"] == 47000 and runs[0]["step_count"] == 1

    slo = client.get("/v1/slo").json()
    assert slo["runs"]["total"] == 1
    assert client.get("/v1/stats/monthly").json()["this_month"]["event_count"] == 1


def test_notes_alone_do_not_create_an_agent_or_a_run(client):
    _ev(client, "n1", "session_start")
    _ev(client, "n2", "audit_wal_recovery", agent_id="other")
    _ev(client, "n3", "plugin_test", agent_id="other")
    assert client.get("/v1/agents").json() == []
    assert client.get("/v1/runs").json() == {"total": 0, "runs": []}


def test_fleet_run_list_has_step_counts_and_filters(client):
    _hermes_run(client, "a")
    _hermes_run(client, "b", status="failed")
    _ev(client, "c", agent_id="solo")
    body = client.get("/v1/runs").json()
    assert body["total"] == 3 and len(body["runs"]) == 3
    by_trace = {r["trace_id"]: r for r in body["runs"]}
    assert by_trace["a"]["span_count"] == 2 and by_trace["c"]["span_count"] == 0
    assert by_trace["a"]["timestamp"].endswith("+00:00")
    assert client.get("/v1/runs?agent_id=solo").json()["total"] == 1
    assert client.get("/v1/runs?status=failed").json()["total"] == 1
    assert client.get("/v1/runs?limit=1&offset=2").json()["runs"][0]["trace_id"] in {"a", "b", "c"}
    assert client.get("/v1/runs?limit=0").status_code == 422
    # An alert's evidence is the runs inside its window.
    assert client.get("/v1/runs?since=2000-01-01T00:00:00Z").json()["total"] == 3
    assert client.get("/v1/runs?since=2999-01-01T00:00:00Z").json()["total"] == 0
    assert client.get("/v1/runs?until=2000-01-01T00:00:00Z").json()["total"] == 0


def test_run_detail_lists_its_steps_in_order(client):
    _hermes_run(client, "d1")
    run = client.get("/v1/runs/d1").json()
    assert run["kind"] == "run" and run["duration_ms"] == 47000
    assert [s["name"] for s in run["steps"]] == [
        "session_start",
        "llm_input",
        "llm_output",
        "session_metrics",
    ]
    assert [s["kind"] for s in run["steps"]] == ["note", "span", "span", "note"]
    assert run["steps"][2]["input_tokens"] == 1_000_000
    assert client.get("/v1/runs/d1?agent_id=nobody").status_code == 404


def test_run_detail_falls_back_to_steps_when_no_run_event_arrived(client):
    _ev(client, "partial", "llm_input", model="claude-sonnet-4-5")
    run = client.get("/v1/runs/partial").json()
    assert run["kind"] == "span" and len(run["steps"]) == 1


def test_collector_can_send_nesting_and_kind(client):
    _ev(client, "tree", span_id="root", kind="run", duration_ms=900)
    _ev(client, "tree", "tool_end", span_id="s1", parent_span_id="root", event_id="tree-s1")
    _ev(client, "tree", "tool_end", span_id="s2", parent_span_id="s1", event_id="tree-s2")
    steps = client.get("/v1/runs/tree").json()["steps"]
    assert [(s["span_id"], s["parent_span_id"]) for s in steps] == [("s1", "root"), ("s2", "s1")]


def test_failed_step_does_not_make_a_failed_run(client):
    _ev(client, "f1", "api_error", status="failed")
    _ev(client, "f1", "agent_end", status="success", duration_ms=10)
    hermes = client.get("/v1/agents").json()[0]
    assert hermes["failed"] == 0 and hermes["total_calls"] == 1


def test_backfill_classifies_old_rows_the_same_way_as_ingest():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE events (name TEXT, run_metadata TEXT)")
    names = [None, "agent_end", "llm_output", "session_start", "audit_dlq_alert", "mystery"]
    for n in names:
        db.execute(
            "INSERT INTO events VALUES (?, ?)", (n, json.dumps({"event_name": n}) if n else None)
        )
    expr = sql_case_for_backfill("json_extract(run_metadata, '$.event_name')")
    got = [r[0] for r in db.execute(f"SELECT {expr} FROM events")]
    assert got == [classify(n) for n in names]


def test_export_gives_runs_with_their_steps(client):
    _hermes_run(client, "a")
    _hermes_run(client, "b", status="failed")
    res = client.get("/v1/runs/export?format=jsonl")
    assert res.status_code == 200 and "attachment" in res.headers["content-disposition"]
    lines = [json.loads(line) for line in res.text.splitlines()]
    by_trace = {r["trace_id"]: r for r in lines}
    steps = by_trace["a"]["steps"]
    assert sum(s["kind"] == "span" for s in steps) == 2
    assert all(s["kind"] != "run" for s in steps)
    only_failed = client.get("/v1/runs/export?format=jsonl&status=failed").text.splitlines()
    assert [json.loads(line)["trace_id"] for line in only_failed] == ["b"]


def test_export_csv_has_one_row_per_run_and_neutralises_formulas(client):
    _ev(client, "c", agent_id="solo", status="failed", error="=HYPERLINK(1)")
    rows = list(csv.DictReader(io.StringIO(client.get("/v1/runs/export?format=csv").text)))
    assert [r["trace_id"] for r in rows] == ["c"]
    assert rows[0]["error_message"] == "'=HYPERLINK(1)"
    assert client.get("/v1/runs/export?format=xml").status_code == 422

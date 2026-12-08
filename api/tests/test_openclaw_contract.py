# The OpenClaw plugin's output, posted to the real API, becomes the trace we expect.
#
# The events come from packages/integrations/openclaw/tests/golden-events.json, which the plugin's
# own tests pin to the collector's exact output. If either side drifts, one of the two fails.

import json
from pathlib import Path

import pytest

GOLDEN = (
    Path(__file__).resolve().parents[2] / "packages/integrations/openclaw/tests/golden-events.json"
)


@pytest.fixture()
def events():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_the_server_accepts_every_event_the_plugin_sends(client, events):
    r = client.post("/v1/events/batch", json={"events": events})
    assert r.status_code == 201, r.text
    assert r.json() == {"status": "accepted", "accepted": len(events), "rejected": 0}


def test_one_run_whose_totals_cover_the_subagent(client, events):
    client.post("/v1/events/batch", json={"events": events})
    agents = client.get("/v1/agents").json()
    assert [a["agent_id"] for a in agents] == ["openclaw-demo"]
    assert agents[0]["total_calls"] == 1 and agents[0]["failed"] == 0
    # 3 model calls (2 own + 1 subagent) x (1M in + 100k out) at $3 / $15 per M = 3 x 4.5
    assert agents[0]["total_cost"] == pytest.approx(13.5, rel=0.01)

    runs = client.get("/v1/runs").json()
    assert runs["total"] == 1
    run = runs["runs"][0]
    assert run["trace_id"] == "run-golden"
    # 3 chat + 1 tool + 1 subagent
    assert run["span_count"] == 5
    assert run["step_count"] == 4 and run["duration_ms"] == 7400.0


def test_the_trace_is_a_nested_tree(client, events):
    client.post("/v1/events/batch", json={"events": events})
    trace = client.get("/v1/runs/run-golden?agent_id=openclaw-demo").json()
    steps = trace["steps"]
    sub = next(s for s in steps if s["name"] == "invoke_agent")
    assert [s["name"] for s in steps if s["parent_span_id"] == sub["span_id"]] == ["chat"]
    assert [s["name"] for s in steps].count("chat") == 3
    assert [s["ts"] for s in steps] == sorted(s["ts"] for s in steps)
    first_chat = steps[0]
    assert first_chat["details"]["first_chunk_ms"] == 500


def test_replaying_changes_nothing(client, events):
    client.post("/v1/events/batch", json={"events": events})
    assert client.post("/v1/events/batch", json={"events": events}).status_code == 201
    assert client.get("/v1/runs").json()["total"] == 1
    assert len(client.get("/v1/runs/run-golden?agent_id=openclaw-demo").json()["steps"]) == 5

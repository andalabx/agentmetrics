# The Hermes plugin's output, posted to the real API, becomes the trace we expect.
#
# This is the contract between a collector and the server: if either side drifts (a renamed
# field, a kind that is no longer recognized), these fail before a real agent notices.

import sys
from pathlib import Path
from typing import Any

import pytest

PLUGIN = Path(__file__).resolve().parents[2] / "packages" / "integrations" / "hermes"
sys.path.insert(0, str(PLUGIN))

from agentmetrics_hermes.collector import Collector  # noqa: E402 — the plugin folder is put on sys.path just above
from agentmetrics_hermes.config import Config  # noqa: E402 — the plugin folder is put on sys.path just above

SESSION, TURN = "sess-9", "sess-9:task-1:cafe0001"
CHILD, CHILD_TURN = "child-9", "child-9:task-2:cafe0002"


class Sink:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)


class Clock:
    now = 1_700_000_000.0

    def __call__(self) -> float:
        return self.now


def _request(
    h: dict[str, Any], clock: Clock, turn: str, session: str, n: int, **usage: int
) -> None:
    base = {
        "session_id": session,
        "turn_id": turn,
        "api_request_id": f"{turn}:api:{n}",
        "model": "claude-sonnet-4-5",
        "provider": "anthropic",
        "platform": "telegram",
    }
    h["pre_api_request"](**base, started_at=clock.now)
    clock.now += 2.0
    h["post_api_request"](
        **base,
        api_duration=2.0,
        started_at=clock.now - 2.0,
        ended_at=clock.now,
        finish_reason="stop",
        usage={"input_tokens": 1_000_000, "output_tokens": 100_000, **usage},
    )


@pytest.fixture()
def events() -> list[dict[str, Any]]:
    sink, clock = Sink(), Clock()
    h = Collector(
        Config(api_key="am_test_key_1234567890", agent_id="aboki"),
        sink,  # type: ignore[arg-type]  # the test sink stands in for the real transport
        clock,
    ).handlers()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    _request(h, clock, TURN, SESSION, 1)
    h["pre_tool_call"](session_id=SESSION, turn_id=TURN, tool_name="web_search", tool_call_id="c1")
    h["post_tool_call"](
        session_id=SESSION,
        turn_id=TURN,
        tool_name="web_search",
        tool_call_id="c1",
        duration_ms=300,
        status="ok",
    )
    h["subagent_start"](
        parent_session_id=SESSION,
        parent_turn_id=TURN,
        child_session_id=CHILD,
        child_role="researcher",
    )
    h["pre_llm_call"](session_id=CHILD, turn_id=CHILD_TURN)
    _request(h, clock, CHILD_TURN, CHILD, 1)
    h["post_llm_call"](session_id=CHILD, turn_id=CHILD_TURN)
    h["subagent_stop"](
        parent_session_id=SESSION, child_session_id=CHILD, status="completed", duration_ms=2500
    )
    _request(h, clock, TURN, SESSION, 2)
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)
    return sink.events


def test_the_server_accepts_every_event_the_plugin_sends(client, events):
    r = client.post("/v1/events/batch", json={"events": events})
    assert r.status_code == 201, r.text
    assert r.json()["rejected"] == 0 and r.json()["accepted"] == len(events)


def test_a_turn_is_one_run_whose_totals_cover_the_subagent_too(client, events):
    client.post("/v1/events/batch", json={"events": events})
    agents = client.get("/v1/agents").json()
    assert [a["agent_id"] for a in agents] == ["aboki"]
    assert agents[0]["total_calls"] == 1 and agents[0]["failed"] == 0
    # 3 requests (own 2 + subagent 1) x (1M in + 100k out) at $3 / $15 per M = 3 x 4.5
    assert agents[0]["total_cost"] == pytest.approx(13.5, rel=0.01)

    runs = client.get("/v1/runs").json()
    assert runs["total"] == 1
    run = runs["runs"][0]
    # 3 chat + 1 tool + 1 subagent
    assert run["trace_id"] == TURN and run["span_count"] == 5
    assert run["step_count"] == 4 and run["input_tokens"] == 3_000_000


def test_the_trace_page_gets_a_nested_tree_in_order(client, events):
    client.post("/v1/events/batch", json={"events": events})
    trace = client.get(f"/v1/runs/{TURN}?agent_id=aboki").json()
    assert trace["kind"] == "run" and trace["duration_ms"] == 6000.0
    steps = trace["steps"]
    assert [s["name"] for s in steps].count("chat") == 3
    sub = next(s for s in steps if s["name"] == "invoke_agent")
    children = [s for s in steps if s["parent_span_id"] == sub["span_id"]]
    assert [c["name"] for c in children] == ["chat"]
    own_ids = {s["span_id"] for s in steps}
    top_level = [s for s in steps if s["parent_span_id"] not in own_ids]
    assert sorted(s["name"] for s in top_level) == ["chat", "chat", "execute_tool", "invoke_agent"]
    assert all(s["started_at_ms"] is not None and s["ts"] is not None for s in steps)
    assert [s["ts"] for s in steps] == sorted(s["ts"] for s in steps)


def test_replaying_the_same_events_changes_nothing(client, events):
    client.post("/v1/events/batch", json={"events": events})
    again = client.post("/v1/events/batch", json={"events": events})
    assert again.status_code == 201
    assert client.get("/v1/runs").json()["total"] == 1
    assert len(client.get(f"/v1/runs/{TURN}?agent_id=aboki").json()["steps"]) == 5

from agentmetrics import tracker as tracker_module
from agentmetrics.tracker import Tracker


class FakeBatch:
    def __init__(self):
        self.events = []

    def enqueue(self, payload):
        self.events.append(payload)


def _tracker():
    t = Tracker()
    t._batch = FakeBatch()  # type: ignore[assignment]  # FakeBatch stands in for the real sender
    return t


def test_steps_and_tool_calls_are_sent_as_steps_of_the_run():
    t = _tracker()
    steps = [
        {
            "name": "plan",
            "type": "custom",
            "status": "success",
            "duration_ms": 120.0,
            "started_at_ms": 1000,
        }
    ]
    tools = [
        {
            "name": "lookup",
            "status": "failed",
            "duration_ms": 30.0,
            "started_at_ms": 1200,
            "error": "503",
        }
    ]
    t._send("trace-1", "my-agent", "success", 500.0, None, steps, tools, {}, None)

    run, step, tool = t._batch.events
    assert run["event_name"] == "agent_end" and run.get("kind") in (None, "run")
    assert step["kind"] == "span" and step["event_name"] == "step" and step["trace_id"] == "trace-1"
    assert step["ts"] == 1120 and step["metadata"]["started_at_ms"] == 1000
    assert tool["event_name"] == "execute_tool" and tool["tool_names"] == ["lookup"]
    assert tool["status"] == "failed" and tool["error"] == "503"


def test_step_ids_are_stable_so_a_retry_is_not_a_second_step():
    t = _tracker()
    steps = [{"name": "a", "status": "success", "duration_ms": 1.0}]
    t._send("trace-1", "x", "success", 1.0, None, steps, [], {}, None)
    t._send("trace-1", "x", "success", 1.0, None, steps, [], {}, None)
    ids = [e["event_id"] for e in t._batch.events if e.get("kind") == "span"]
    assert ids == ["trace-1-step-0", "trace-1-step-0"]


def test_a_step_records_when_it_began():
    token = tracker_module._step_accumulator.set([])
    try:
        with Tracker().step("plan"):
            pass
        recorded = tracker_module._step_accumulator.get()
        assert recorded is not None
        entry = recorded[0]
    finally:
        tracker_module._step_accumulator.reset(token)
    assert entry["name"] == "plan" and entry["started_at_ms"] > 1_700_000_000_000

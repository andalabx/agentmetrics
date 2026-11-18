"""Replays hook payloads shaped like Hermes's observer API (hermes.observer.v1) and checks the
events produced. The kwargs mirror hermes-agent's own call sites."""

from __future__ import annotations

from typing import Any

SESSION = "sess-1"
TURN = "sess-1:task-1:ab12cd34"


def api_kwargs(
    turn: str = TURN, n: int = 1, session: str = SESSION, **extra: Any
) -> dict[str, Any]:
    return {
        "session_id": session,
        "task_id": "task-1",
        "turn_id": turn,
        "api_request_id": f"{turn}:api:{n}",
        "platform": "telegram",
        "model": "claude-sonnet-4-5",
        "provider": "anthropic",
        "api_call_count": n,
        **extra,
    }


def usage(**extra: Any) -> dict[str, Any]:
    return {
        "input_tokens": 1000,
        "output_tokens": 200,
        "cache_read_tokens": 500,
        "cache_write_tokens": 100,
        "reasoning_tokens": 50,
        "prompt_tokens": 1600,
        "total_tokens": 1800,
        **extra,
    }


def one_request(
    h: dict[str, Any], clock: Any, turn: str = TURN, n: int = 1, session: str = SESSION
) -> None:
    h["pre_api_request"](**api_kwargs(turn, n, session, started_at=clock.now))
    clock.advance(2.5)
    h["post_api_request"](
        **api_kwargs(
            turn,
            n,
            session,
            api_duration=2.5,
            started_at=clock.now - 2.5,
            ended_at=clock.now,
            first_chunk_at=clock.now - 2.0,
            finish_reason="stop",
            response_model="claude-sonnet-4-5-20250929",
            usage=usage(),
            assistant_tool_call_count=0,
        )
    )


def test_a_plain_turn_is_one_trace_with_one_step_and_one_run(make, out, clock):
    h = make()
    h["pre_llm_call"](
        session_id=SESSION,
        turn_id=TURN,
        user_message="hi",
        model="claude-sonnet-4-5",
        platform="telegram",
    )
    one_request(h, clock)
    h["post_llm_call"](
        session_id=SESSION, turn_id=TURN, assistant_response="hello", model="claude-sonnet-4-5"
    )

    chat, run = out.events
    assert chat["kind"] == "span" and chat["event_name"] == "chat"
    assert chat["trace_id"] == TURN and run["trace_id"] == TURN
    assert chat["parent_span_id"] == run["span_id"] and "parent_span_id" not in run
    assert chat["duration_ms"] == 2500.0
    assert (chat["input_tokens"], chat["output_tokens"]) == (1000, 200)
    assert (chat["cache_read_tokens"], chat["cache_write_tokens"]) == (500, 100)
    assert chat["metadata"]["finish_reason"] == "stop"
    assert chat["metadata"]["first_chunk_ms"] == 500
    assert chat["metadata"]["reasoning_tokens"] == 50
    assert chat["metadata"]["response_model"] == "claude-sonnet-4-5-20250929"

    assert run["kind"] == "run" and run["event_name"] == "agent_end" and run["status"] == "success"
    assert run["agent_id"] == "aboki" and run["platform"] == "hermes"
    assert (run["input_tokens"], run["output_tokens"], run["llm_calls"], run["step_count"]) == (
        1000,
        200,
        1,
        1,
    )
    assert run["duration_ms"] == 2500.0
    assert run["event_id"] != chat["event_id"]
    # Content is not sent unless asked for.
    assert "input" not in run["metadata"] and "output" not in run["metadata"]


def test_turns_in_one_session_are_separate_traces(make, out, clock):
    h = make()
    for turn in ("s:t:00000001", "s:t:00000002"):
        h["pre_llm_call"](session_id=SESSION, turn_id=turn)
        one_request(h, clock, turn=turn)
        h["post_llm_call"](session_id=SESSION, turn_id=turn)
    runs = out.by_name("agent_end")
    assert [r["trace_id"] for r in runs] == ["s:t:00000001", "s:t:00000002"]
    assert runs[0]["event_id"] != runs[1]["event_id"]


def test_totals_add_up_over_several_requests_and_tools(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    one_request(h, clock, n=1)
    h["pre_tool_call"](
        session_id=SESSION,
        turn_id=TURN,
        tool_name="web_search",
        tool_call_id="call_1",
        args={"q": "x"},
    )
    clock.advance(0.8)
    h["post_tool_call"](
        session_id=SESSION,
        turn_id=TURN,
        tool_name="web_search",
        tool_call_id="call_1",
        duration_ms=800,
        status="ok",
        result="r",
    )
    one_request(h, clock, n=2)
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)

    run = out.by_name("agent_end")[0]
    assert (run["input_tokens"], run["output_tokens"]) == (2000, 400)
    assert (run["llm_calls"], run["tool_calls"], run["step_count"]) == (2, 1, 3)
    tool = out.by_name("execute_tool")[0]
    assert (
        tool["tool_names"] == ["web_search"]
        and tool["duration_ms"] == 800
        and tool["status"] == "success"
    )
    assert tool["parent_span_id"] == run["span_id"]
    assert tool["metadata"]["tool_call_id"] == "call_1"
    assert len({e["span_id"] for e in out.events}) == len(out.events)


def test_tool_outcomes_map_to_statuses(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    for i, outcome in enumerate(("error", "blocked", "cancelled")):
        h["pre_tool_call"](session_id=SESSION, turn_id=TURN, tool_name="t", tool_call_id=f"c{i}")
        h["post_tool_call"](
            session_id=SESSION,
            turn_id=TURN,
            tool_name="t",
            tool_call_id=f"c{i}",
            status=outcome,
            error_type="Boom",
            error_message="it broke",
            duration_ms=5,
        )
    statuses = [e["status"] for e in out.by_name("execute_tool")]
    assert statuses == ["failed", "cancelled", "cancelled"]
    failed = out.by_name("execute_tool")[0]
    assert failed["error"] == "Boom: it broke" and failed["tool_errors"] == 1
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)
    assert out.by_name("agent_end")[0]["tool_errors"] == 1


def test_tools_without_a_call_id_still_pair_up(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    h["pre_tool_call"](session_id=SESSION, turn_id=TURN, tool_name="read")
    clock.advance(1.5)
    h["post_tool_call"](session_id=SESSION, turn_id=TURN, tool_name="read", status="ok")
    assert out.by_name("execute_tool")[0]["duration_ms"] == 1500.0


def test_a_retried_request_shows_both_attempts_and_the_run_still_succeeds(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    h["pre_api_request"](**api_kwargs(n=1))
    clock.advance(1)
    h["api_request_error"](
        **api_kwargs(
            n=1,
            api_duration=1.0,
            status_code=429,
            retry_count=0,
            max_retries=3,
            retryable=True,
            error={"type": "RateLimitError", "message": "slow down, key sk-abcdefghijklmnopqrstuv"},
        )
    )
    one_request(h, clock, n=2)
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)

    failed, ok, run = out.events
    assert failed["status"] == "failed" and failed["metadata"]["status_code"] == 429
    assert (
        "sk-abcdefghijklmnopqrstuv" not in failed["error"] and "RateLimitError" in failed["error"]
    )
    assert ok["status"] == "success" and run["status"] == "success" and "error" not in run
    assert failed["span_id"] != ok["span_id"]


def test_a_turn_where_every_request_failed_is_a_failed_run(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    h["api_request_error"](
        **api_kwargs(n=1, api_duration=0.2, error={"type": "AuthError", "message": "bad key"})
    )
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)
    run = out.by_name("agent_end")[0]
    assert run["status"] == "failed" and run["error"] == "AuthError: bad key"


def test_a_subagent_nests_under_the_turn_and_rolls_its_usage_up(make, out, clock):
    h = make()
    child_session, child_turn = "child-1", "child-1:task-9:ee000001"
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    one_request(h, clock, n=1)
    h["subagent_start"](
        parent_session_id=SESSION,
        parent_turn_id=TURN,
        child_session_id=child_session,
        child_role="researcher",
        child_goal="find x",
    )
    h["pre_llm_call"](session_id=child_session, turn_id=child_turn)
    one_request(h, clock, turn=child_turn, session=child_session)
    h["pre_tool_call"](
        session_id=child_session, turn_id=child_turn, tool_name="grep", tool_call_id="cc1"
    )
    h["post_tool_call"](
        session_id=child_session,
        turn_id=child_turn,
        tool_name="grep",
        tool_call_id="cc1",
        duration_ms=20,
        status="ok",
    )
    h["post_llm_call"](session_id=child_session, turn_id=child_turn)
    clock.advance(1)
    h["subagent_stop"](
        parent_session_id=SESSION,
        child_session_id=child_session,
        child_role="researcher",
        status="completed",
        duration_ms=4000,
        tool_call_history=[{"tool": "grep"}],
    )
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)

    runs = out.by_name("agent_end")
    assert len(runs) == 1, "a subagent's turn must not become a second run"
    run = runs[0]
    sub = out.by_name("invoke_agent")[0]
    assert sub["trace_id"] == TURN and sub["parent_span_id"] == run["span_id"]
    assert (
        sub["duration_ms"] == 4000
        and sub["status"] == "success"
        and sub["metadata"]["tool_call_count"] == 1
    )
    child_steps = [e for e in out.events if e.get("parent_span_id") == sub["span_id"]]
    assert {e["event_name"] for e in child_steps} == {"chat", "execute_tool"}
    assert all(e["trace_id"] == TURN for e in child_steps)
    assert (run["llm_calls"], run["tool_calls"], run["subagents_spawned"]) == (2, 1, 1)
    assert run["input_tokens"] == 2000
    assert "goal" not in sub["metadata"]


def test_an_interrupted_turn_is_a_cancelled_run_and_ends_once(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    one_request(h, clock)
    h["on_session_end"](session_id=SESSION, completed=False, interrupted=True)
    h["on_session_end"](session_id=SESSION, completed=True, interrupted=False)
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)
    runs = out.by_name("agent_end")
    assert len(runs) == 1 and runs[0]["status"] == "cancelled"


def test_agent_loop_stopped_cancels_the_active_turn(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    h["agent_loop_stopped"](session_key=SESSION, reason="/stop")
    run = out.by_name("agent_end")[0]
    assert run["status"] == "cancelled" and run["metadata"]["stop_reason"] == "/stop"


def test_a_finished_turn_is_not_ended_again_by_session_end(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)
    h["on_session_end"](session_id=SESSION, completed=True, interrupted=False)
    assert len(out.by_name("agent_end")) == 1


def test_content_is_sent_scrubbed_and_cut_only_when_enabled(make, out, clock):
    h = make(capture_content=True)
    h["pre_llm_call"](
        session_id=SESSION, turn_id=TURN, user_message="my key is sk-abcdefghijklmnopqrstuvwx ok"
    )
    h["pre_tool_call"](session_id=SESSION, turn_id=TURN, tool_name="t", tool_call_id="c")
    h["post_tool_call"](
        session_id=SESSION,
        turn_id=TURN,
        tool_name="t",
        tool_call_id="c",
        status="ok",
        args={"password": "hunter2hunter2"},
        result="x" * 5000,
        duration_ms=1,
    )
    h["post_llm_call"](session_id=SESSION, turn_id=TURN, assistant_response="done " * 2000)
    run = out.by_name("agent_end")[0]
    tool = out.by_name("execute_tool")[0]
    assert (
        "[REDACTED]" in run["metadata"]["input"] and "sk-abcdefghij" not in run["metadata"]["input"]
    )
    assert len(run["metadata"]["output"]) < 4100 and "more characters" in run["metadata"]["output"]
    assert "hunter2hunter2" not in tool["metadata"]["args"]
    assert len(tool["metadata"]["result"]) < 1100
    assert run["redaction_policy_version"] == "v2-content"


def test_auxiliary_calls_are_steps_marked_with_their_task(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    h["pre_auxiliary_call"](**api_kwargs(n=1, aux_task="title"))
    h["post_auxiliary_call"](
        **api_kwargs(n=1, aux_task="title", api_duration=0.4, usage=usage(), finish_reason="stop")
    )
    chat = out.by_name("chat")[0]
    assert chat["metadata"]["aux_task"] == "title" and chat["status"] == "success"


def test_without_a_turn_id_the_session_groups_the_events(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION)
    h["post_api_request"](
        session_id=SESSION, model="m", provider="p", usage=usage(), api_duration=1.0
    )
    h["post_llm_call"](session_id=SESSION)
    assert {e["trace_id"] for e in out.events} == {"session:sess-1"}
    assert len(out.by_name("agent_end")) == 1


def test_hooks_never_raise_and_always_return_none(make):
    h = make()
    for name, hook in h.items():
        assert hook() is None, name
        assert (
            hook(session_id=None, turn_id=object(), usage="nope", args=object(), error=12) is None
        ), name


def test_replaying_the_same_turn_gives_the_same_event_ids(make, out, clock):
    ids = []
    for _ in range(2):
        out.events.clear()
        clock.now = 1_700_000_000.0
        h = make()
        h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
        one_request(h, clock)
        h["post_llm_call"](session_id=SESSION, turn_id=TURN)
        ids.append([e["event_id"] for e in out.events])
    assert ids[0] == ids[1]


def test_a_turn_that_dies_on_an_api_error_is_closed_as_failed_after_a_pause(
    make, out, clock, timers
):
    """Hermes fires no end hook for a turn that dies on a hard error (seen live with a bad model id)."""
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    h["pre_api_request"](**api_kwargs(n=1))
    h["api_request_error"](
        **api_kwargs(
            n=1,
            api_duration=0.3,
            status_code=404,
            error={"type": "NotFoundError", "message": "Model not found"},
        )
    )
    assert out.by_name("agent_end") == []
    timers.fire()
    run = out.by_name("agent_end")[0]
    assert run["status"] == "failed" and "NotFoundError: Model not found" in run["error"]
    assert run["metadata"]["abandoned_after_error"] is True
    timers.fire()
    assert len(out.by_name("agent_end")) == 1


def test_a_retry_or_fallback_after_an_error_cancels_the_early_close(make, out, clock, timers):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    h["api_request_error"](
        **api_kwargs(n=1, api_duration=0.3, error={"type": "RateLimitError", "message": "slow"})
    )
    one_request(h, clock, n=2)  # the retry (or a fallback model) worked
    timers.fire()
    assert out.by_name("agent_end") == [], "still running: the pause check must not close it"
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)
    run = out.by_name("agent_end")[0]
    assert run["status"] == "success" and "error" not in run
    timers.fire()
    assert len(out.by_name("agent_end")) == 1


def test_a_turn_that_succeeded_then_failed_on_the_last_request_is_failed(make, out, clock):
    h = make()
    h["pre_llm_call"](session_id=SESSION, turn_id=TURN)
    one_request(h, clock, n=1)
    h["api_request_error"](
        **api_kwargs(n=2, api_duration=0.2, error={"type": "Overloaded", "message": "busy"})
    )
    h["post_llm_call"](session_id=SESSION, turn_id=TURN)
    assert out.by_name("agent_end")[0]["status"] == "failed"

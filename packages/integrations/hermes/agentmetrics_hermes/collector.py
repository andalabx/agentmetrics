"""Turns Hermes's observer hooks into AgentMetrics traces.

One user turn is one trace. Inside it, every provider request is a `chat` span and every tool
call an `execute_tool` span; a delegated subagent nests under the turn that started it. When the
turn ends, one `agent_end` event carries the totals and is the only event the server counts as a
run. The hook payloads used here are the ones Hermes documents as its observer API
(`hermes.observer.v1`): turn_id, api_request_id, tool_call_id and the parent/child session ids tie
the pieces together.

Every hook returns None and never raises: Hermes treats some return values as instructions
(`pre_llm_call`, `pre_tool_call`), and a telemetry plugin must never change or break a run.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .config import Config
from .redact import clean
from .transport import Transport

logger = logging.getLogger(__name__)

SDK_VERSION = "agentmetrics-hermes/0.3.0"

_STALE_SECONDS = 3600.0
# After a failed model request, how long to wait for anything further (a retry, a fallback model)
# before deciding the turn is over. Hermes fires no end hook for a turn that dies on an API error.
_FAIL_GRACE_SECONDS = 15.0
_MAX_OPEN_TURNS = 500
_TEXT_LIMIT = 4000
_TOOL_TEXT_LIMIT = 1000

_TOOL_STATUS = {
    "ok": "success",
    "error": "failed",
    "blocked": "cancelled",
    "cancelled": "cancelled",
}
_SUBAGENT_STATUS = {
    "ok": "success",
    "success": "success",
    "completed": "success",
    "error": "failed",
    "failed": "failed",
    "timeout": "timeout",
    "timed_out": "timeout",
    "cancelled": "cancelled",
    "interrupted": "cancelled",
}


def _span_id(*parts: str) -> str:
    return hashlib.sha1(":".join(parts).encode(), usedforsecurity=False).hexdigest()[:16]


def _event_id(trace_id: str, span_id: str) -> str:
    """Stable per span, so a retried or replayed delivery is recognised by the server."""
    return hashlib.sha1(f"{trace_id}:{span_id}".encode(), usedforsecurity=False).hexdigest()[:32]


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


@dataclass
class Turn:
    turn_id: str
    trace_id: str
    session_id: str
    root_span: str
    started: float
    # Set when this turn belongs to a delegated subagent: it has no run of its own, its steps
    # hang under `root_span` (the subagent span) and its usage rolls up into `rollup`.
    rollup: Turn | None = None
    platform: str = ""
    model: str = ""
    provider: str = ""
    user_message: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0
    reasoning: int = 0
    llm_calls: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    subagents: int = 0
    steps: int = 0
    errors: int = 0
    last_error: str = ""
    # The most recent model request failed; cleared by the next one that succeeds.
    last_call_failed: bool = False
    last_activity: float = 0.0
    done: bool = False

    @property
    def is_child(self) -> bool:
        return self.rollup is not None


def _timer(delay: float, fn: Callable[[], None]) -> None:
    """Run `fn` once after `delay` seconds on a daemon thread, so it never holds the process open."""
    timer = threading.Timer(delay, fn)
    timer.daemon = True
    timer.start()


class Collector:
    def __init__(
        self,
        cfg: Config,
        transport: Transport,
        clock: Callable[[], float] = time.time,
        schedule: Callable[[float, Callable[[], None]], None] | None = None,
    ):
        self._cfg = cfg
        self._out = transport
        self._clock = clock
        self._schedule = schedule or _timer
        self._lock = threading.RLock()
        self._turns: dict[str, Turn] = {}
        self._by_session: dict[str, str] = {}
        # child session id -> (parent turn, subagent span id, started)
        self._children: dict[str, tuple[Turn, str, float]] = {}
        # span key -> start times (a stack, because a tool without a call id can repeat)
        self._open: dict[str, list[float]] = {}
        self._warned: set[str] = set()

    # ── plumbing ───────────────────────────────────────────────────────────────────────────

    def handlers(self) -> dict[str, Callable[..., None]]:
        """Hermes hook name -> handler. Each handler is safe to hand straight to Hermes."""
        table = {
            "pre_llm_call": self._pre_llm_call,
            "post_llm_call": self._post_llm_call,
            "pre_api_request": self._pre_api_request,
            "post_api_request": self._post_api_request,
            "api_request_error": self._api_request_error,
            "pre_auxiliary_call": self._pre_api_request,
            "post_auxiliary_call": self._post_auxiliary_call,
            "pre_tool_call": self._pre_tool_call,
            "post_tool_call": self._post_tool_call,
            "subagent_start": self._subagent_start,
            "subagent_stop": self._subagent_stop,
            "on_session_end": self._on_session_end,
            "agent_loop_stopped": self._agent_loop_stopped,
        }
        return {name: self._safe(name, fn) for name, fn in table.items()}

    def _safe(self, name: str, fn: Callable[..., None]) -> Callable[..., None]:
        def run(**kwargs: Any) -> None:
            try:
                fn(**kwargs)
            except Exception:
                if name not in self._warned:
                    self._warned.add(name)
                    logger.exception(
                        "agentmetrics: hook %s failed; further failures are not logged", name
                    )
            return None

        return run

    def _turn(self, kw: dict[str, Any], create: bool = True) -> Turn | None:
        session_id = str(kw.get("session_id") or kw.get("session_key") or "")
        turn_id = str(kw.get("turn_id") or "")
        with self._lock:
            if not turn_id:
                turn_id = self._by_session.get(session_id, "") or (
                    f"session:{session_id}" if session_id else ""
                )
            if not turn_id:
                return None
            turn = self._turns.get(turn_id)
            if turn is None and create:
                parent = self._children.get(session_id)
                if parent is not None:
                    parent_turn, sub_span, _ = parent
                    turn = Turn(
                        turn_id=turn_id,
                        trace_id=parent_turn.trace_id,
                        session_id=session_id,
                        root_span=sub_span,
                        started=self._clock(),
                        rollup=parent_turn,
                    )
                else:
                    turn = Turn(
                        turn_id=turn_id,
                        trace_id=turn_id,
                        session_id=session_id,
                        root_span=_span_id(turn_id, "root"),
                        started=self._clock(),
                    )
                self._turns[turn_id] = turn
                self._by_session[session_id] = turn_id
                self._prune()
            if turn is not None:
                turn.last_activity = self._clock()
                platform = str(kw.get("platform") or "")
                if platform and not turn.platform:
                    turn.platform = platform
            return turn

    def _prune(self) -> None:
        """Forget turns that never ended (a crashed or killed run), so state cannot grow forever."""
        if len(self._turns) <= _MAX_OPEN_TURNS:
            return
        cutoff = self._clock() - _STALE_SECONDS
        for key in [k for k, t in self._turns.items() if t.started < cutoff]:
            turn = self._turns.pop(key)
            if self._by_session.get(turn.session_id) == key:
                del self._by_session[turn.session_id]

    def _close(self, turn: Turn) -> None:
        turn.done = True
        with self._lock:
            self._turns.pop(turn.turn_id, None)
            if self._by_session.get(turn.session_id) == turn.turn_id:
                del self._by_session[turn.session_id]

    def _emit(
        self,
        turn: Turn,
        *,
        kind: str,
        name: str,
        span_id: str,
        parent: str | None,
        status: str,
        started: float,
        ended: float,
        duration_ms: float | None,
        metadata: dict[str, Any] | None = None,
        **fields: Any,
    ) -> None:
        meta = {"operation": name, "started_at_ms": int(started * 1000), **(metadata or {})}
        event = {
            "trace_id": turn.trace_id,
            "agent_id": self._cfg.agent_id,
            "event_id": _event_id(turn.trace_id, span_id),
            "kind": kind,
            "event_name": name,
            "span_id": span_id,
            "parent_span_id": parent,
            "status": status,
            "platform": "hermes",
            "session_id": turn.session_id[:255] or None,
            "run_id": turn.turn_id[:255],
            "ts": int(ended * 1000),
            "duration_ms": duration_ms,
            "environment": self._cfg.environment or None,
            "sdk_version": SDK_VERSION,
            "redaction_policy_version": "v2-content" if self._cfg.capture_content else "v2-strict",
            "metadata": {k: v for k, v in meta.items() if v is not None},
            **fields,
        }
        self._out.emit({k: v for k, v in event.items() if v is not None})

    def _add_usage(self, turn: Turn, usage: dict[str, Any], model: str, provider: str) -> None:
        # Hermes reports input tokens without the cached part; cache is its own bucket.
        chain: Turn | None = turn
        while chain is not None:
            chain.input_tokens += _int(usage.get("input_tokens"))
            chain.output_tokens += _int(usage.get("output_tokens"))
            chain.cache_read += _int(usage.get("cache_read_tokens"))
            chain.cache_write += _int(usage.get("cache_write_tokens"))
            chain.reasoning += _int(usage.get("reasoning_tokens"))
            chain.llm_calls += 1
            chain.steps += 1
            if model:
                chain.model = model
                chain.provider = provider
            chain = chain.rollup

    # ── turn ───────────────────────────────────────────────────────────────────────────────

    def _pre_llm_call(self, **kw: Any) -> None:
        turn = self._turn(kw)
        if turn is None:
            return
        model = str(kw.get("model") or "")
        if model:
            turn.model = model
        if self._cfg.capture_content and kw.get("user_message") and not turn.user_message:
            turn.user_message = clean(kw["user_message"], _TEXT_LIMIT)

    def _post_llm_call(self, **kw: Any) -> None:
        turn = self._turn(kw, create=False)
        if turn is None or turn.done:
            return
        if turn.is_child:
            self._close(turn)  # a subagent's turn is reported through its subagent span
            return
        extra: dict[str, Any] = {}
        if self._cfg.capture_content:
            extra["input"] = turn.user_message or None
            extra["output"] = (
                clean(kw["assistant_response"], _TEXT_LIMIT)
                if kw.get("assistant_response")
                else None
            )
        self._finish_root(turn, status=None, metadata=extra)

    def _on_session_end(self, **kw: Any) -> None:
        turn = self._turn(kw, create=False)
        if turn is None or turn.done or turn.is_child:
            return
        if kw.get("interrupted"):
            status = "cancelled"
        else:
            status = "success" if kw.get("completed", True) else "failed"
        self._finish_root(turn, status=status)

    def _agent_loop_stopped(self, **kw: Any) -> None:
        turn = self._turn(kw, create=False)
        if turn is not None and not turn.done and not turn.is_child:
            self._finish_root(
                turn,
                status="cancelled",
                metadata={"stop_reason": str(kw.get("reason") or "")[:100] or None},
            )

    def _finish_root(
        self, turn: Turn, status: str | None, metadata: dict[str, Any] | None = None
    ) -> None:
        now = self._clock()
        if status is None:
            # A turn where every provider request failed did not produce an answer.
            status = (
                "failed"
                if turn.errors and (not turn.llm_calls or turn.last_call_failed)
                else "success"
            )
        self._emit(
            turn,
            kind="run",
            name="agent_end",
            span_id=turn.root_span,
            parent=None,
            status=status,
            started=turn.started,
            ended=now,
            duration_ms=max(0.0, (now - turn.started) * 1000),
            metadata={"turn_id": turn.turn_id, **(metadata or {})},
            model=turn.model or None,
            model_provider=turn.provider or None,
            input_tokens=turn.input_tokens or None,
            output_tokens=turn.output_tokens or None,
            cache_read_tokens=turn.cache_read or None,
            cache_write_tokens=turn.cache_write or None,
            llm_calls=turn.llm_calls,
            tool_calls=turn.tool_calls,
            tool_errors=turn.tool_errors or None,
            subagents_spawned=turn.subagents or None,
            step_count=turn.steps,
            error=turn.last_error or None if status == "failed" else None,
        )
        self._close(turn)

    # ── model requests ──────────────────────────────────────────────────────────────────────────

    def _request_key(self, turn: Turn, kw: dict[str, Any]) -> str:
        return str(
            kw.get("api_request_id") or f"{turn.turn_id}:api:{kw.get('api_call_count') or 0}"
        )

    def _pre_api_request(self, **kw: Any) -> None:
        turn = self._turn(kw)
        if turn is None:
            return
        started = _float(kw.get("started_at")) or self._clock()
        with self._lock:
            self._open.setdefault(self._request_key(turn, kw), []).append(started)

    def _post_auxiliary_call(self, **kw: Any) -> None:
        # Same payload as a normal request, plus the task and (on failure) an error.
        if kw.get("error"):
            self._api_request_error(**kw)
        else:
            self._post_api_request(**kw)

    def _request_times(self, turn: Turn, kw: dict[str, Any]) -> tuple[float, float, float]:
        key = self._request_key(turn, kw)
        with self._lock:
            starts = self._open.get(key) or []
            opened = starts.pop(0) if starts else None
            if not starts:
                self._open.pop(key, None)
        ended = _float(kw.get("ended_at")) or self._clock()
        duration = _float(kw.get("api_duration"))
        started = _float(kw.get("started_at")) or opened or (ended - (duration or 0.0))
        if duration is None:
            duration = max(0.0, ended - started)
        return started, ended, duration

    def _post_api_request(self, **kw: Any) -> None:
        turn = self._turn(kw)
        if turn is None:
            return
        started, ended, duration = self._request_times(turn, kw)
        raw_usage = kw.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        model = str(kw.get("model") or "")
        provider = str(kw.get("provider") or "")
        turn.last_call_failed = False
        self._add_usage(turn, usage, model, provider)
        first_chunk = _float(kw.get("first_chunk_at"))
        span = _span_id(self._request_key(turn, kw))
        self._emit(
            turn,
            kind="span",
            name="chat",
            span_id=span,
            parent=turn.root_span,
            status="success",
            started=started,
            ended=ended,
            duration_ms=duration * 1000,
            metadata={
                "finish_reason": str(kw.get("finish_reason") or "") or None,
                "response_model": kw.get("response_model"),
                "api_request_id": kw.get("api_request_id"),
                "first_chunk_ms": round((first_chunk - started) * 1000) if first_chunk else None,
                "reasoning_tokens": _int(usage.get("reasoning_tokens")) or None,
                "tool_call_count": kw.get("assistant_tool_call_count"),
                "aux_task": kw.get("aux_task"),
            },
            model=model or None,
            model_provider=provider or None,
            input_tokens=_int(usage.get("input_tokens")),
            output_tokens=_int(usage.get("output_tokens")),
            cache_read_tokens=_int(usage.get("cache_read_tokens")) or None,
            cache_write_tokens=_int(usage.get("cache_write_tokens")) or None,
            llm_calls=1,
        )

    def _api_request_error(self, **kw: Any) -> None:
        turn = self._turn(kw)
        if turn is None:
            return
        started, ended, duration = self._request_times(turn, kw)
        err = kw.get("error")
        if isinstance(err, dict):
            text = f"{err.get('type') or 'Error'}: {err.get('message') or ''}"
        else:
            text = str(err or kw.get("reason") or "request failed")
        text = clean(text, 500)
        turn.errors += 1
        turn.last_error = text
        turn.last_call_failed = True
        self._watch_for_abandoned(turn)
        self._emit(
            turn,
            kind="span",
            name="chat",
            span_id=_span_id(self._request_key(turn, kw)),
            parent=turn.root_span,
            status="failed",
            started=started,
            ended=ended,
            duration_ms=duration * 1000,
            metadata={
                "status_code": kw.get("status_code"),
                "retry_count": kw.get("retry_count"),
                "max_retries": kw.get("max_retries"),
                "retryable": kw.get("retryable"),
                "api_request_id": kw.get("api_request_id"),
                "aux_task": kw.get("aux_task"),
            },
            model=str(kw.get("model") or "") or None,
            model_provider=str(kw.get("provider") or "") or None,
            error=text,
        )

    def _watch_for_abandoned(self, turn: Turn) -> None:
        """If a failed request is followed by nothing, the turn is over: close it as failed."""
        if turn.is_child:
            return
        seen = turn.last_activity

        def check() -> None:
            try:
                with self._lock:
                    abandoned = (
                        not turn.done
                        and turn.last_call_failed
                        and turn.last_activity == seen
                        and self._turns.get(turn.turn_id) is turn
                    )
                if abandoned:
                    self._finish_root(
                        turn, status="failed", metadata={"abandoned_after_error": True}
                    )
            except Exception:
                logger.exception("agentmetrics: closing an abandoned turn failed")

        self._schedule(_FAIL_GRACE_SECONDS, check)

    # ── tools ─────────────────────────────────────────────────────────────────────────────────

    def _tool_key(self, turn: Turn, kw: dict[str, Any]) -> str:
        return str(kw.get("tool_call_id") or f"{turn.turn_id}:{kw.get('tool_name') or 'tool'}")

    def _pre_tool_call(self, **kw: Any) -> None:
        turn = self._turn(kw)
        if turn is None:
            return
        with self._lock:
            self._open.setdefault(self._tool_key(turn, kw), []).append(self._clock())

    def _post_tool_call(self, **kw: Any) -> None:
        turn = self._turn(kw)
        if turn is None:
            return
        key = self._tool_key(turn, kw)
        with self._lock:
            starts = self._open.get(key) or []
            opened = starts.pop(0) if starts else None
            if not starts:
                self._open.pop(key, None)
        ended = self._clock()
        duration = _float(kw.get("duration_ms"))
        if duration is None:
            duration = (ended - opened) * 1000 if opened else 0.0
        started = ended - duration / 1000
        outcome = str(kw.get("status") or "ok")
        status = _TOOL_STATUS.get(outcome, "success")
        name = str(kw.get("tool_name") or "tool")
        error = None
        if status == "failed":
            error = clean(
                f"{kw.get('error_type') or 'Error'}: {kw.get('error_message') or ''}", 500
            )
            turn.tool_errors += 1
            turn.last_error = turn.last_error or error
        turn.tool_calls += 1
        turn.steps += 1
        chain = turn.rollup
        while chain is not None:
            chain.tool_calls += 1
            chain.steps += 1
            chain.tool_errors += 1 if status == "failed" else 0
            chain = chain.rollup
        content: dict[str, Any] = {}
        if self._cfg.capture_content:
            content["args"] = (
                clean(json.dumps(kw.get("args"), default=str), _TOOL_TEXT_LIMIT)
                if kw.get("args") is not None
                else None
            )
            content["result"] = (
                clean(kw.get("result"), _TOOL_TEXT_LIMIT) if kw.get("result") is not None else None
            )
        self._emit(
            turn,
            kind="span",
            name="execute_tool",
            span_id=_span_id(key, str(int(started * 1000))),
            parent=turn.root_span,
            status=status,
            started=started,
            ended=ended,
            duration_ms=duration,
            metadata={
                "tool_name": name,
                "tool_call_id": kw.get("tool_call_id"),
                "outcome": outcome,
                **content,
            },
            tool_names=[name],
            tool_calls=1,
            tool_errors=1 if status == "failed" else None,
            error=error,
        )

    # ── subagents ─────────────────────────────────────────────────────────────────────────────

    def _subagent_start(self, **kw: Any) -> None:
        child = str(kw.get("child_session_id") or "")
        parent_session = str(kw.get("parent_session_id") or "")
        parent_turn_id = str(kw.get("parent_turn_id") or "")
        if not child:
            return
        with self._lock:
            parent = self._turns.get(parent_turn_id) or self._turns.get(
                self._by_session.get(parent_session, "")
            )
            if parent is None:
                return
            parent.subagents += 1
            self._children[child] = (
                parent,
                _span_id("subagent", parent.trace_id, child),
                self._clock(),
            )

    def _subagent_stop(self, **kw: Any) -> None:
        child = str(kw.get("child_session_id") or "")
        with self._lock:
            entry = self._children.pop(child, None)
        if entry is None:
            return
        parent, span, started = entry
        ended = self._clock()
        duration = _float(kw.get("duration_ms"))
        if duration is None:
            duration = (ended - started) * 1000
        status = _SUBAGENT_STATUS.get(
            str(kw.get("status") or kw.get("outcome") or "ok").lower(), "success"
        )
        history = kw.get("tool_call_history")
        content: dict[str, Any] = {}
        if self._cfg.capture_content:
            content["goal"] = clean(kw.get("child_goal"), 500) if kw.get("child_goal") else None
            content["summary"] = (
                clean(kw.get("child_summary"), _TEXT_LIMIT) if kw.get("child_summary") else None
            )
        self._emit(
            parent,
            kind="span",
            name="invoke_agent",
            span_id=span,
            # A subagent started by another subagent nests under that one.
            parent=parent.root_span,
            status=status,
            started=ended - duration / 1000,
            ended=ended,
            duration_ms=duration,
            metadata={
                "child_role": kw.get("child_role"),
                "child_session_id": child,
                "tool_call_count": len(history) if isinstance(history, list) else None,
                **content,
            },
        )

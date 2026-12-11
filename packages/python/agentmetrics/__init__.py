from __future__ import annotations

from typing import Optional

from agentmetrics.tracker import Tracker as _Tracker

_client = _Tracker()

configure = _client.configure
track = _client.track
flush = _client.flush
instrument = _client.instrument
step = _client.step
tool = _client.tool
score = _client.score
heartbeat = _client.heartbeat
stop_heartbeat = _client.stop_heartbeat


def trace_id() -> str | None:
    return _client.trace_id


__version__ = "0.3.1"
__all__ = [
    "configure",
    "flush",
    "heartbeat",
    "instrument",
    "score",
    "step",
    "stop_heartbeat",
    "tool",
    "trace_id",
    "track",
]

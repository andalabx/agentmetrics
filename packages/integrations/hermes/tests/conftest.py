from __future__ import annotations

from typing import Any

import pytest

from agentmetrics_hermes.collector import Collector
from agentmetrics_hermes.config import Config


# Collects what the collector emits, in place of the HTTP sender.
class FakeTransport:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def by_name(self, name: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["event_name"] == name]


class Clock:
    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture()
def out() -> FakeTransport:
    return FakeTransport()


@pytest.fixture()
def clock() -> Clock:
    return Clock()


# Captures what the collector schedules, so a test decides when the delay has passed.
class Timers:
    def __init__(self) -> None:
        self.pending: list[Any] = []

    def __call__(self, delay: float, fn: Any) -> None:
        self.pending.append(fn)

    def fire(self) -> None:
        pending, self.pending = self.pending, []
        for fn in pending:
            fn()


@pytest.fixture()
def timers() -> Timers:
    return Timers()


# Build a collector, optionally with settings changed, and return its hook handlers.
@pytest.fixture()
def make(out: FakeTransport, clock: Clock, timers: Timers):

    def build(**changes: Any) -> dict[str, Any]:
        base = Config(api_key="am_test_key_1234567890", agent_id="aboki")
        cfg = Config(**{**base.__dict__, **changes})
        return Collector(cfg, out, clock, timers).handlers()  # type: ignore[arg-type]  # FakeTransport has the same emit()

    return build


# The collector runs against a stand-in for the HTTP sender, so nothing here needs a server.
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if not any(item.get_closest_marker(name) for name in ("unit", "integration", "e2e")):
            item.add_marker(pytest.mark.unit)

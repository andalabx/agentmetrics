# Heartbeats: the agent tells the server it is alive, and says so when it stops on purpose.

import threading

import pytest

from agentmetrics import http_client
from agentmetrics.tracker import Tracker


class Posts:
    def __init__(self):
        self.calls = []
        self.seen = threading.Event()

    def __call__(self, url, data=None, headers=None, timeout=None, allow_redirects=True):
        import json

        self.calls.append((url, json.loads(data)))
        self.seen.set()

        class R:
            status_code = 204

        return R()


@pytest.fixture
def posts(monkeypatch):
    p = Posts()
    monkeypatch.setattr("agentmetrics.http_client.requests.post", p)
    return p


def make():
    t = Tracker()
    t.configure(api_key="k", base_url="http://localhost:8099")
    return t


def test_first_beat_is_immediate_and_says_running(posts):
    t = make()
    t.heartbeat("bot", interval=60)
    assert posts.seen.wait(3)
    assert posts.calls[0] == (
        "http://localhost:8099/v1/heartbeat",
        {"agent_id": "bot", "state": "running"},
    )
    t.stop_heartbeat()


def test_stop_reports_a_clean_shutdown(posts):
    t = make()
    t.heartbeat("bot", interval=60)
    assert posts.seen.wait(3)
    t.stop_heartbeat("bot")
    assert posts.calls[-1][1] == {"agent_id": "bot", "state": "stopped"}


def test_starting_twice_does_not_double_up(posts):
    t = make()
    t.heartbeat("bot", interval=60)
    t.heartbeat("bot", interval=60)
    assert posts.seen.wait(3)
    t.stop_heartbeat()
    assert [c[1]["state"] for c in posts.calls] == ["running", "stopped"]


def test_interval_too_small_is_refused(posts):
    with pytest.raises(ValueError):
        make().heartbeat("bot", interval=1)


def test_needs_configure_first(posts):
    Tracker().heartbeat("bot")
    assert posts.calls == []


def test_a_dead_server_never_raises(monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("down")

    monkeypatch.setattr("agentmetrics.http_client.requests.post", boom)
    c = http_client.HttpClient("k", "http://localhost:8099")
    assert c.send_heartbeat("bot") is False

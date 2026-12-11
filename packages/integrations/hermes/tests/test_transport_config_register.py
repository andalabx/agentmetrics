from __future__ import annotations

import json
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

import agentmetrics_hermes as plugin
from agentmetrics_hermes import transport as transport_module
from agentmetrics_hermes.config import Config
from agentmetrics_hermes.redact import clean, scrub
from agentmetrics_hermes.transport import Transport


# A throwaway AgentMetrics stand-in that records batches and answers with a scripted status.
class Server:
    def __init__(self, statuses: list[int]) -> None:
        self.statuses = list(statuses)
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(
                    {"path": self.path, "headers": dict(self.headers), "body": body}
                )
                status = outer.statuses.pop(0) if outer.statuses else 201
                reply = json.dumps(
                    {"status": "accepted", "accepted": len(body.get("events", [])), "rejected": 0}
                ).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()


@pytest.fixture()
def server(request):
    statuses = getattr(request, "param", [])
    s = Server(statuses)
    yield s
    s.stop()


def make_transport(url: str, **changes: Any) -> Transport:
    changes.setdefault("heartbeat_interval", 0.0)
    cfg = Config(api_key="am_test_key_1234567890", endpoint=url, flush_interval=0.2, **changes)
    t = Transport(cfg)
    t.start()
    return t


def test_events_are_batched_and_sent_with_the_key(server):
    t = make_transport(server.url, batch_size=10)
    for i in range(25):
        t.emit({"trace_id": f"t{i}", "event_name": "agent_end"})
    assert t.flush(5)
    assert t.sent == 25 and t.dropped == 0
    sizes = [len(r["body"]["events"]) for r in server.requests]
    assert sum(sizes) == 25 and max(sizes) <= 10
    first = server.requests[0]
    assert first["path"] == "/v1/events/batch"
    assert first["headers"]["Authorization"] == "Bearer am_test_key_1234567890"


# A server that answers every request with a redirect to `target`, and counts the requests.
class Redirector:
    def __init__(self, target: str, status: int) -> None:
        self.hits: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.hits.append(self.path)
                self.send_response(status)
                self.send_header("Location", f"{target}{self.path}")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_never_followed_so_the_key_stays_put(server, status):
    hop = Redirector(server.url, status)
    try:
        t = make_transport(hop.url)
        assert t._post(b'{"events": []}') == (status, None)
        t._heartbeat("running")
        assert "/v1/events/batch" in hop.hits and "/v1/heartbeat" in hop.hits
        assert server.requests == []
    finally:
        hop.stop()


@pytest.mark.parametrize("server", [[500, 201]], indirect=True)
def test_a_server_error_is_retried(server, monkeypatch):
    monkeypatch.setattr(transport_module, "_BACKOFF", (0.05, 0.05))
    t = make_transport(server.url)
    t.emit({"trace_id": "t", "event_name": "agent_end"})
    assert t.flush(5)
    assert t.sent == 1 and len(server.requests) == 2


@pytest.mark.parametrize("server", [[401]], indirect=True)
def test_a_rejected_key_drops_the_batch_without_retrying(server):
    t = make_transport(server.url)
    t.emit({"trace_id": "t", "event_name": "agent_end"})
    assert t.flush(5)
    assert t.dropped == 1 and t.sent == 0 and len(server.requests) == 1


def test_an_unreachable_server_never_blocks_and_drops_after_retries(monkeypatch):
    monkeypatch.setattr(transport_module, "_BACKOFF", (0.01, 0.01))
    t = make_transport("http://127.0.0.1:9")
    t.emit({"trace_id": "t", "event_name": "agent_end"})
    assert t.flush(5)
    assert t.dropped == 1


def test_a_full_queue_drops_new_events_instead_of_blocking():
    cfg = Config(api_key="am_test_key_1234567890", queue_size=100)
    # never started, so nothing drains the queue
    t = Transport(cfg)
    for i in range(130):
        t.emit({"n": i})
    assert t.dropped == 30


def test_config_precedence_and_endpoint_checks():
    raw = {
        "endpoint": "http://localhost:8099/",
        "agent_id": "from-file",
    }
    cfg = Config.from_mapping(
        raw,
        env={
            "AGENTMETRICS_AGENT_ID": "from-env",
            "AGENTMETRICS_URL": "https://am.example.com/",
            "AGENTMETRICS_API_KEY": "am_from_env_12345678",
        },
    )
    assert (cfg.agent_id, cfg.endpoint, cfg.api_key) == (
        "from-env",
        "https://am.example.com",
        "am_from_env_12345678",
    )
    assert Config.from_mapping({"endpoint": "ftp://x"}, env={}).endpoint == "http://localhost:8099"
    assert Config.from_mapping({}, env={}).capture_content is False
    assert Config.from_mapping({"capture_content": True}, env={}).capture_content is True
    assert (
        Config.from_mapping({"batch_size": "nope", "flush_interval": -3}, env={}).flush_interval
        == 0.2
    )


class TestApiKeyThroughHermes:
    @pytest.fixture
    def secret_scope(self, monkeypatch):
        # Stands in for Hermes's agent.secret_scope, which only exists inside a running Hermes.
        scope: Any = types.ModuleType("agent.secret_scope")
        scope.calls = []
        scope.value = "key-from-the-profile"

        def get_secret(name, default=None):
            scope.calls.append(name)
            if isinstance(scope.value, Exception):
                raise scope.value
            return scope.value

        scope.get_secret = get_secret
        monkeypatch.setitem(sys.modules, "agent", types.ModuleType("agent"))
        monkeypatch.setitem(sys.modules, "agent.secret_scope", scope)
        monkeypatch.setenv("AGENTMETRICS_API_KEY", "key-from-the-process-environment")
        return scope

    def test_inside_hermes_the_key_comes_from_the_active_profile(self, secret_scope):
        cfg = Config.from_mapping({"api_key": "key-from-the-file"})
        assert cfg.api_key == "key-from-the-profile"
        assert secret_scope.calls == ["AGENTMETRICS_API_KEY"]

    def test_a_key_in_the_config_file_is_never_read(self, secret_scope):
        secret_scope.value = None
        assert Config.from_mapping({"api_key": "key-from-the-file"}).api_key == ""
        assert Config.from_mapping({"api_key": "key-from-the-file"}, env={}).api_key == ""

    def test_several_profiles_without_a_scope_never_fall_back_to_the_process_environment(
        self, secret_scope
    ):
        secret_scope.value = RuntimeError("no profile scope while multiplexing")
        assert Config.from_mapping({}).api_key == ""

    def test_outside_hermes_the_environment_is_used(self, monkeypatch):
        # A None entry makes the import fail, as it does outside Hermes.
        monkeypatch.setitem(sys.modules, "agent.secret_scope", None)
        monkeypatch.setenv("AGENTMETRICS_API_KEY", "key-from-the-process-environment")
        assert Config.from_mapping({}).api_key == "key-from-the-process-environment"

    def test_a_mapping_passed_in_is_read_as_given(self, secret_scope):
        cfg = Config.from_mapping({}, env={"AGENTMETRICS_API_KEY": "key-from-the-mapping"})
        assert cfg.api_key == "key-from-the-mapping"
        assert secret_scope.calls == []


class TestPlainHttp:
    @pytest.mark.parametrize(
        "host",
        [
            "localhost",
            "127.0.0.1",
            "[::1]",
            "192.168.1.20",
            "10.0.0.5",
            "172.16.0.9",
            "100.64.1.2",
            "169.254.3.4",
            "agentmetrics",
            "metrics.local",
            "am.internal",
            "am.svc.cluster.local",
        ],
    )
    def test_plain_http_is_fine_inside_the_local_network(self, host):
        cfg = Config.from_mapping({"endpoint": f"http://{host}:8099", "api_key": "k"}, env={})
        assert cfg.enabled and cfg.endpoint == f"http://{host}:8099"

    @pytest.mark.parametrize(
        "url",
        ["http://am.example.com", "http://8.8.8.8:8099", "http://[2606:4700:4700::1111]:8099"],
    )
    def test_plain_http_to_a_remote_host_is_refused_and_nothing_is_sent(self, url, caplog):
        cfg = Config.from_mapping({"endpoint": url, "api_key": "k"}, env={})
        assert not cfg.enabled
        assert cfg.endpoint == "http://localhost:8099"
        assert "refusing plain HTTP" in caplog.text and "Nothing will be sent" in caplog.text

    def test_https_to_a_remote_host_is_fine(self):
        cfg = Config.from_mapping({"endpoint": "https://am.example.com", "api_key": "k"}, env={})
        assert cfg.enabled and cfg.endpoint == "https://am.example.com"

    @pytest.mark.parametrize(
        "raw,env",
        [
            ({"allow_insecure": True}, {}),
            ({}, {"AGENTMETRICS_ALLOW_INSECURE": "1"}),
        ],
    )
    def test_the_override_allows_it_with_a_warning(self, raw, env, caplog):
        raw = {**raw, "endpoint": "http://am.example.com", "api_key": "k"}
        cfg = Config.from_mapping(raw, env=env)
        assert cfg.enabled and cfg.endpoint == "http://am.example.com"
        assert "over plain HTTP" in caplog.text

    @pytest.mark.parametrize("value", ["yes", 1, "true", None])
    def test_only_a_real_true_counts_as_the_override(self, value):
        raw = {"endpoint": "http://am.example.com", "api_key": "k", "allow_insecure": value}
        assert not Config.from_mapping(raw, env={}).enabled

    def test_only_the_value_1_counts_in_the_environment(self):
        raw = {"endpoint": "http://am.example.com", "api_key": "k"}
        assert not Config.from_mapping(raw, env={"AGENTMETRICS_ALLOW_INSECURE": "true"}).enabled

    def test_a_login_in_the_address_is_refused_even_over_https(self):
        raw = {"endpoint": "https://user:pw@am.example.com", "api_key": "k"}
        assert not Config.from_mapping(raw, env={}).enabled

    def test_the_plugin_stays_off_for_a_refused_address(self, monkeypatch):
        monkeypatch.setenv("AGENTMETRICS_URL", "http://am.example.com")
        monkeypatch.setenv("AGENTMETRICS_API_KEY", "k")
        monkeypatch.delenv("AGENTMETRICS_ALLOW_INSECURE", raising=False)
        assert not Config.from_mapping({}).enabled


def test_scrub_and_clean():
    assert scrub("key sk-abcdefghijklmnopqrstuv here") == "key [REDACTED] here"
    assert "hunter2hunter2" not in scrub("password=hunter2hunter2")
    assert "abcdefghijklmnopqrstuvwxyz" not in scrub(
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz"
    )
    assert clean("x" * 10, 4).startswith("xxxx") and "6 more characters" in clean("x" * 10, 4)
    assert clean(None, 10) == "None"


class Ctx:
    def __init__(self) -> None:
        self.hooks: dict[str, Any] = {}

    def register_hook(self, name: str, fn: Any) -> None:
        self.hooks[name] = fn


def test_register_hooks_up_every_declared_hook(monkeypatch):
    monkeypatch.setattr(
        "agentmetrics_hermes.Config.load",
        classmethod(lambda cls: Config(api_key="am_test_key_1234567890")),
    )
    monkeypatch.setattr("agentmetrics_hermes.Transport.start", lambda self: None)
    ctx = Ctx()
    plugin.register(ctx)
    assert set(ctx.hooks) == set(plugin._HOOKS)
    assert all(fn is not plugin._ignore for fn in ctx.hooks.values())


def test_an_unconfigured_plugin_registers_hooks_that_do_nothing(monkeypatch):
    for cfg in (Config(enabled=False, api_key="am_test_key_1234567890"), Config(api_key="")):
        monkeypatch.setattr("agentmetrics_hermes.Config.load", classmethod(lambda cls, c=cfg: c))
        ctx = Ctx()
        plugin.register(ctx)
        assert set(ctx.hooks) == set(plugin._HOOKS)
        assert all(fn is plugin._ignore for fn in ctx.hooks.values())
        assert ctx.hooks["post_tool_call"](tool_name="x") is None


def test_the_manifest_lists_exactly_the_hooks_the_collector_handles():
    import re
    from pathlib import Path

    from agentmetrics_hermes.collector import Collector

    manifest = (Path(plugin.__file__).parent / "plugin.yaml").read_text()
    declared = set(re.findall(r"^\s+- (\w+)$", manifest, re.M))
    handled = set(Collector(Config(api_key="k"), Transport(Config(api_key="k"))).handlers())
    assert declared == handled


def heartbeats(server, state=None):
    return [
        r["body"]
        for r in server.requests
        if r["path"] == "/v1/heartbeat" and (state is None or r["body"]["state"] == state)
    ]


def wait_for(cond, seconds=3.0):
    import time

    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_heartbeat_starts_at_once_and_a_clean_close_says_stopped(server):
    t = make_transport(server.url, agent_id="aboki", heartbeat_interval=60.0)
    assert wait_for(lambda: heartbeats(server, "running"))
    assert heartbeats(server, "running")[0] == {"agent_id": "aboki", "state": "running"}
    t.close()
    assert wait_for(lambda: heartbeats(server, "stopped"))
    assert heartbeats(server, "stopped")[0]["agent_id"] == "aboki"


def test_heartbeat_off_sends_nothing(server):
    t = make_transport(server.url, heartbeat_interval=0.0)
    t.close()
    assert not wait_for(lambda: heartbeats(server), 0.5)


def test_a_dead_server_never_breaks_close():
    t = make_transport("http://127.0.0.1:9", heartbeat_interval=60.0)
    t.close()


def test_heartbeat_interval_config():
    assert Config.from_mapping({}, {}).heartbeat_interval == 60.0
    assert Config.from_mapping({"heartbeat_interval": 0}, {}).heartbeat_interval == 0.0
    assert Config.from_mapping({"heartbeat_interval": 1}, {}).heartbeat_interval == 5.0
    assert Config.from_mapping({"heartbeat_interval": "x"}, {}).heartbeat_interval == 60.0

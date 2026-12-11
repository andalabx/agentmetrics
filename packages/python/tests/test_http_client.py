import gzip
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from agentmetrics import http_client
from agentmetrics.http_client import HttpClient, _backoff, _sanitize_error, validate_base_url

URL = "http://localhost:8099"


class Posts:
    # Stands in for requests.post: plays back one response per call and records every call.
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, url, data=None, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(
            SimpleNamespace(
                url=url,
                data=data,
                headers=headers,
                timeout=timeout,
                allow_redirects=allow_redirects,
            )
        )
        reply = self.replies.pop(0) if self.replies else 201
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, tuple):
            return SimpleNamespace(status_code=reply[0], headers=reply[1])
        return SimpleNamespace(status_code=reply, headers={})


@pytest.fixture
def sleeps(monkeypatch):
    waited: list[float] = []
    monkeypatch.setattr("agentmetrics.http_client.time.sleep", waited.append)
    return waited


@pytest.fixture
def post(monkeypatch):
    def install(*replies):
        posts = Posts(*replies)
        monkeypatch.setattr("agentmetrics.http_client.requests.post", posts)
        return posts

    return install


class TestAddresses:
    def test_the_address_is_tidied(self):
        assert HttpClient("k", "http://localhost:8099/").base_url == "http://localhost:8099"
        assert HttpClient("k", "https://metrics.example.com/v1").base_url == (
            "https://metrics.example.com"
        )

    @pytest.mark.parametrize(
        ("url", "message"),
        [
            ("ftp://localhost", r"http\(s\) URL"),
            ("localhost:8099", r"http\(s\) URL"),
            ("http://", r"http\(s\) URL"),
            ("https://user:pw@metrics.example.com", "credentials"),
        ],
    )
    def test_bad_addresses_are_refused(self, url, message):
        with pytest.raises(ValueError, match=message):
            validate_base_url(url)

    def test_the_insecure_override_works_from_a_flag_and_from_the_environment(self, monkeypatch):
        assert validate_base_url("http://metrics.example.com", allow_insecure=True)
        monkeypatch.setenv("AGENTMETRICS_ALLOW_INSECURE", "1")
        assert validate_base_url("http://metrics.example.com")


class TestSingleEvents:
    def test_an_event_is_posted_with_the_key(self, post):
        posts = post(201)
        client = HttpClient("secret-key", URL)
        client._post_with_retry({"a": 1})
        call = posts.calls[0]
        assert call.url == f"{URL}/v1/events" and json.loads(call.data) == {"a": 1}
        assert call.headers["Authorization"] == "Bearer secret-key"
        assert client._consecutive_failures == 0

    def test_no_key_means_no_authorization_header(self, post):
        posts = post(201)
        HttpClient("", URL)._post_with_retry({"a": 1})
        assert "Authorization" not in posts.calls[0].headers

    def test_a_rate_limit_waits_as_told_and_then_succeeds(self, post, sleeps):
        posts = post((429, {"Retry-After": "2"}), 201)
        client = HttpClient("k", URL)
        client._post_with_retry({"a": 1})
        assert sleeps == [2.0] and len(posts.calls) == 2 and client._consecutive_failures == 0

    def test_a_rate_limit_without_a_hint_uses_a_short_random_wait(self, post, sleeps, monkeypatch):
        monkeypatch.setattr(http_client, "_backoff", lambda attempt: 0.5)
        post((429, {}), 201)
        HttpClient("k", URL)._post_with_retry({"a": 1})
        assert sleeps == [0.5]

    def test_a_server_error_is_retried_and_then_counted_as_a_failure(self, post, sleeps):
        posts = post(500, 500, 500)
        client = HttpClient("k", URL)
        client._post_with_retry({"a": 1})
        assert len(posts.calls) == 3 and client._consecutive_failures == 1

    def test_a_network_error_is_retried_with_backoff_and_never_raises(self, post, sleeps):
        posts = post(ConnectionError("down"), ConnectionError("down"), 201)
        client = HttpClient("k", URL)
        client._post_with_retry({"a": 1})
        assert len(posts.calls) == 3 and len(sleeps) == 2 and client._consecutive_failures == 0

    def test_a_long_error_is_cut_before_it_leaves_the_machine(self, post):
        posts = post(201)
        client = HttpClient("k", URL)
        client.fire_and_forget({"error": "x" * 900, "n": 1})
        client.flush()
        sent = json.loads(posts.calls[0].data)
        assert len(sent["error"]) == 501 and sent["error"].endswith("…")

    def test_large_bodies_are_compressed_when_asked(self, post):
        posts = post(201, 201)
        big = {"text": "a" * 5000}
        HttpClient("k", URL, compress=True)._post_with_retry(big)
        call = posts.calls[0]
        assert call.headers["Content-Encoding"] == "gzip"
        assert json.loads(gzip.decompress(call.data)) == big
        HttpClient("k", URL, compress=True)._post_with_retry({"small": 1})
        assert "Content-Encoding" not in posts.calls[1].headers


class TestBatches:
    def test_a_batch_goes_in_one_request(self, post):
        posts = post(201)
        HttpClient("k", URL)._post_batch_with_retry([{"n": 1}, {"n": 2}])
        assert posts.calls[0].url == f"{URL}/v1/events/batch"
        assert json.loads(posts.calls[0].data) == {"events": [{"n": 1}, {"n": 2}]}

    def test_an_older_server_without_batches_gets_the_events_one_by_one(self, post, caplog):
        posts = post(404, 201, 201)
        with caplog.at_level(logging.INFO, logger="agentmetrics"):
            HttpClient("k", URL)._post_batch_with_retry([{"n": 1}, {"n": 2}])
        assert [c.url.rsplit("/", 1)[-1] for c in posts.calls] == ["batch", "events", "events"]
        assert "Upgrade the AgentMetrics server" in caplog.text

    def test_a_batch_survives_rate_limits_and_errors_and_counts_a_failure_at_the_end(
        self, post, sleeps
    ):
        client = HttpClient("k", URL)
        post((429, {"Retry-After": "1"}), 201)
        client._post_batch_with_retry([{"n": 1}])
        assert client._consecutive_failures == 0
        post(500, ConnectionError("x"), 500)
        client._post_batch_with_retry([{"n": 1}])
        assert client._consecutive_failures == 1

    def test_errors_in_a_batch_are_cut_too(self, post):
        posts = post(201)
        client = HttpClient("k", URL)
        client.fire_and_forget_batch([{"error": "y" * 900}, {"ok": 1}])
        client.flush()
        events = json.loads(posts.calls[0].data)["events"]
        assert len(events[0]["error"]) == 501 and events[1] == {"ok": 1}


class TestCircuitBreaker:
    def test_ten_failures_in_a_row_pause_delivery_and_a_success_resets_it(self, post, sleeps):
        client = HttpClient("k", URL)
        post(*([500] * 30))
        for _ in range(10):
            client._post_with_retry({"a": 1})
        assert client._circuit_open_until > 0
        posts = post(201)
        client.fire_and_forget({"a": 1})
        client.fire_and_forget_batch([{"a": 1}])
        assert posts.calls == []
        client._circuit_open_until = 0.0
        client._post_with_retry({"a": 1})
        assert client._consecutive_failures == 0 and client._circuit_open_until == 0.0


class TestHeartbeats:
    def test_a_heartbeat_is_sent_once_and_reports_whether_it_arrived(self, post):
        posts = post(204, 200, 500)
        client = HttpClient("k", URL)
        assert client.send_heartbeat("bot") is True
        assert client.send_heartbeat("bot", "stopped") is True
        assert client.send_heartbeat("bot") is False
        assert posts.calls[0].url == f"{URL}/v1/heartbeat"
        assert json.loads(posts.calls[1].data) == {"agent_id": "bot", "state": "stopped"}

    def test_an_older_server_is_noted_and_a_network_error_is_quiet(self, post, caplog):
        post(404, ConnectionError("down"))
        client = HttpClient("k", URL)
        with caplog.at_level(logging.INFO, logger="agentmetrics"):
            assert client.send_heartbeat("bot") is False
            assert client.send_heartbeat("bot") is False
        assert "upgrade it to enable agent-down alerts" in caplog.text

    def test_no_heartbeat_while_the_circuit_is_open(self, post):
        posts = post(204)
        client = HttpClient("k", URL)
        client._circuit_open_until = 10**12
        assert client.send_heartbeat("bot") is False and posts.calls == []


class Redirector:
    # A server that answers every POST with a redirect to `target`, and counts the requests.
    def __init__(self, target, status):
        self.hits: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.hits.append(self.path)
                self.send_response(status)
                self.send_header("Location", f"{target}{self.path}")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()


class TestRedirects:
    def test_no_request_is_allowed_to_follow_a_redirect(self, post):
        posts = post(201, 201, 201, 204)
        client = HttpClient("k", URL)
        client._post_with_retry({"a": 1})
        client._post_batch_with_retry([{"a": 1}])
        client.send_heartbeat("agent")
        assert len(posts.calls) == 3
        assert all(call.allow_redirects is False for call in posts.calls)

    @pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
    def test_the_key_and_the_run_data_never_reach_the_redirect_target(self, status, monkeypatch):
        monkeypatch.setattr("agentmetrics.http_client.time.sleep", lambda _: None)
        landing = []

        class Catcher(BaseHTTPRequestHandler):
            def do_POST(self):
                landing.append(self.path)
                self.send_response(201)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        sink = HTTPServer(("127.0.0.1", 0), Catcher)
        threading.Thread(target=sink.serve_forever, daemon=True).start()
        hop = Redirector(f"http://127.0.0.1:{sink.server_port}", status)
        try:
            client = HttpClient("secret-key", hop.url)
            client._post_with_retry({"a": 1}, retries=1)
            client._post_batch_with_retry([{"a": 1}], retries=1)
            assert client.send_heartbeat("agent") is False
            assert set(hop.hits) == {"/v1/events", "/v1/events/batch", "/v1/heartbeat"}
            assert landing == []
        finally:
            hop.stop()
            sink.shutdown()


class TestFlush:
    def test_flush_waits_for_the_background_sends(self, post):
        posts = post(201, 201)
        client = HttpClient("k", URL)
        client.fire_and_forget({"n": 1})
        client.fire_and_forget({"n": 2})
        client.flush()
        assert len(posts.calls) == 2 and client._pending_threads == []

    def test_flush_warns_when_a_send_is_still_running_after_the_timeout(self, caplog):
        client = HttpClient("k", URL)
        release = threading.Event()
        stuck = threading.Thread(target=release.wait, daemon=True)
        stuck.start()
        client._pending_threads.append(stuck)
        with caplog.at_level(logging.WARNING, logger="agentmetrics"):
            client.flush(timeout=0.05)
        release.set()
        assert "still running after flush timeout" in caplog.text


class TestHelpers:
    def test_errors_are_cut_at_500_characters(self):
        assert _sanitize_error("") == ""
        assert _sanitize_error("short") == "short"
        assert _sanitize_error("z" * 501) == "z" * 500 + "…"

    @pytest.mark.parametrize("attempt", [0, 1, 4, 20])
    def test_the_wait_grows_but_never_passes_the_cap(self, attempt):
        for _ in range(20):
            assert 0 <= _backoff(attempt) <= min(16.0, 2**attempt)

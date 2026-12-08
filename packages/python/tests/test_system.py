import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentmetrics.setup.system import HttpResult, RunResult, SetupError, System, _parse

PY = sys.executable
POSIX = os.name != "nt"


def make(tmp_path, **kw):
    kw.setdefault("env", {"PATH": ""})
    return System(home=tmp_path, cwd=tmp_path, platform="linux", interactive=False, **kw)


class TestPrograms:
    @pytest.mark.skipif(not POSIX, reason="uses an executable bit")
    def test_which_finds_a_program_on_the_path_and_in_the_usual_install_folders(self, tmp_path):
        on_path = tmp_path / "bin1"
        on_path.mkdir()
        tool = on_path / "mytool"
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
        local = tmp_path / ".local" / "bin"
        local.mkdir(parents=True)
        other = local / "othertool"
        other.write_text("#!/bin/sh\n")
        other.chmod(0o755)
        s = make(tmp_path, env={"PATH": str(on_path)})
        assert s.which("mytool") == str(tool)
        # not on PATH, but where installers put it
        assert s.which("othertool") == str(other)
        assert s.which("nothing-like-this") is None
        windows = System(home=tmp_path, platform="win32", env={"PATH": ""})
        # the install-folder fallback is not for Windows
        assert windows.which("othertool") is None

    def test_run_captures_output_the_exit_code_and_the_environment(self, tmp_path):
        s = make(tmp_path)
        done = s.run(
            [
                PY,
                "-c",
                "import os,sys;print(os.environ['X']);print('e',file=sys.stderr);sys.exit(3)",
            ],
            env={"X": "hi"},
        )
        assert (done.code, done.out.strip(), done.err.strip()) == (3, "hi", "e")

    def test_run_runs_in_the_folder_it_is_given(self, tmp_path):
        s = make(tmp_path)
        out = s.run([PY, "-c", "import os;print(os.getcwd())"], cwd=tmp_path).out.strip()
        assert Path(out).resolve() == tmp_path.resolve()

    def test_a_missing_program_and_a_slow_one_are_failed_results_not_errors(self, tmp_path):
        s = make(tmp_path)
        missing = s.run(["no-such-program-anywhere"])
        assert missing.code == 127 and "not found" in missing.err
        slow = s.run([PY, "-c", "import time;time.sleep(5)"], timeout=0.3)
        assert slow.code == 124 and "took longer" in slow.err

    def test_a_program_is_not_given_the_keyboard(self, tmp_path):
        done = make(tmp_path).run([PY, "-c", "import sys;print(repr(sys.stdin.read()))"])
        assert done.out.strip() == "''"


class TestPorts:
    def test_a_busy_port_is_not_free_and_the_next_free_one_is_suggested(self, tmp_path):
        s = make(tmp_path)
        with socket.socket() as holder:
            holder.bind(("127.0.0.1", 0))
            busy = holder.getsockname()[1]
            assert s.port_free(busy) is False
            assert s.next_free_port(busy) > busy
        assert s.port_free(busy) is True

    def test_with_nothing_free_the_start_port_comes_back(self, tmp_path, monkeypatch):
        s = make(tmp_path)
        monkeypatch.setattr(s, "port_free", lambda port: False)
        assert s.next_free_port(9000) == 9000


class TestBackgroundPrograms:
    @pytest.mark.skipif(not POSIX, reason="detaching works differently on Windows")
    def test_a_detached_program_keeps_its_output_in_the_log(self, tmp_path):
        s = make(tmp_path)
        log = tmp_path / "logs" / "server.log"
        s.spawn_detached([PY, "-c", "print('started')"], log)
        for _ in range(50):
            if log.exists() and b"started" in log.read_bytes():
                break
            time.sleep(0.1)
        assert b"started" in log.read_bytes()

    def test_on_windows_the_program_is_started_detached(self, tmp_path, monkeypatch):
        seen: dict[str, Any] = {}
        monkeypatch.setattr(
            "agentmetrics.setup.system.subprocess.Popen", lambda argv, **kw: seen.update(kw) or None
        )
        System(home=tmp_path, platform="win32", env={}).spawn_detached(["x"], tmp_path / "log")
        assert seen["creationflags"] == 0x00000008 | 0x00000200 and "start_new_session" not in seen


class Server(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _reply(self, status, body, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/json":
            self._reply(200, json.dumps({"ok": True}).encode())
        elif self.path == "/text":
            self._reply(200, b"plain words", "text/plain")
        elif self.path == "/empty":
            self._reply(204, b"")
        else:
            self._reply(404, json.dumps({"detail": "nope"}).encode())

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(size) or b"null")
        self._reply(201, json.dumps({"echo": body, "key": self.headers.get("X-API-Key")}).encode())


@pytest.fixture
def server():
    httpd = HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


class TestHttp:
    def test_json_text_empty_and_error_replies_are_all_understood(self, tmp_path, server):
        s = make(tmp_path)
        assert s.http("GET", server + "/json") == HttpResult(200, {"ok": True})
        assert s.http("GET", server + "/text") == HttpResult(200, "plain words")
        assert s.http("GET", server + "/empty").body is None
        missing = s.http("GET", server + "/other")
        assert (missing.status, missing.body) == (404, {"detail": "nope"})

    def test_a_body_and_headers_are_sent(self, tmp_path, server):
        out = make(tmp_path).http("POST", server + "/x", headers={"X-API-Key": "k"}, body={"a": 1})
        assert out.status == 201 and out.body == {"echo": {"a": 1}, "key": "k"}

    def test_a_server_that_is_not_there_is_status_zero_with_a_reason(self, tmp_path):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        out = make(tmp_path).http("GET", f"http://127.0.0.1:{port}/health", timeout=1)
        assert out.status == 0 and out.error

    def test_an_address_that_is_not_one_is_status_zero_too(self, tmp_path):
        assert make(tmp_path).http("GET", "not a url").status == 0

    def test_parse(self):
        assert _parse(b"") is None and _parse(b"  ") is None
        assert _parse(b'{"a": 1}') == {"a": 1} and _parse(b"words") == "words"
        # bad bytes never raise
        assert _parse(b"\xff\xfe") is not None


class TestAsking:
    def talker(self, tmp_path, answers, monkeypatch):
        s = System(home=tmp_path, platform="linux", env={}, interactive=True)
        said: list[str] = []
        s.say = said.append  # type: ignore[method-assign,assignment]  # capture instead of printing
        replies = iter(answers)
        monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
        return s, said

    def test_confirm_uses_the_default_for_an_empty_answer(self, tmp_path, monkeypatch):
        s, _ = self.talker(tmp_path, ["", "", "y", "N", "yes"], monkeypatch)
        assert s.confirm("ok?") is True and s.confirm("ok?", default=False) is False
        assert s.confirm("ok?") is True and s.confirm("ok?") is False and s.confirm("ok?") is True

    def test_ask_takes_a_number_a_name_or_the_default_and_repeats_on_nonsense(
        self, tmp_path, monkeypatch
    ):
        options = [("a", "Alpha"), ("b", "Beta")]
        s, said = self.talker(tmp_path, ["2", "", "a", "9", "x", "1"], monkeypatch)
        assert s.ask("Pick", options, "a") == "b"
        assert s.ask("Pick", options, "a") == "a"
        assert s.ask("Pick", options, "b") == "a"
        assert s.ask("Pick", options, "b") == "a"
        assert said.count("  Pick one of the numbers above.") == 2

    def test_nothing_is_asked_without_a_terminal(self, tmp_path):
        s = make(tmp_path)
        with pytest.raises(SetupError, match="no terminal"):
            s.confirm("ok?")
        with pytest.raises(SetupError, match="--key"):
            s.secret("Key?")

    def test_a_closed_input_is_an_error_not_a_crash(self, tmp_path, monkeypatch):
        s = System(home=tmp_path, platform="linux", env={}, interactive=True)

        def end(prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", end)
        with pytest.raises(SetupError, match="No answer"):
            s.confirm("ok?")

    def test_a_secret_is_read_without_echo_and_trimmed(self, tmp_path, monkeypatch):
        s = System(home=tmp_path, platform="linux", env={}, interactive=True)
        monkeypatch.setattr(
            "agentmetrics.setup.system.getpass.getpass", lambda prompt: "  am_key \n"
        )
        assert s.secret("Key?") == "am_key"

    def test_say_prints_and_sleep_sleeps(self, tmp_path, capsys, monkeypatch):
        s = make(tmp_path)
        s.say("hello")
        assert capsys.readouterr().out == "hello\n"
        waited: list[float] = []
        monkeypatch.setattr("agentmetrics.setup.system.time.sleep", waited.append)
        s.sleep(1.5)
        assert waited == [1.5]


class TestService:
    def test_a_machine_that_cannot_run_a_service_gets_false_and_the_path_is_restored(
        self, tmp_path, monkeypatch
    ):
        from agentmetrics import daemon

        def refuse(**kw):
            raise SystemExit(1)

        monkeypatch.setattr(daemon, "install", refuse)
        before = os.environ.get("PATH")
        s = make(tmp_path, env={"PATH": "/somewhere"})
        assert s.install_service("/opt/x/agentmetrics-server", 8099) is False
        assert os.environ.get("PATH") == before

    def test_a_service_install_sees_the_server_folder_on_the_path(self, tmp_path, monkeypatch):
        from agentmetrics import daemon

        seen: dict[str, Any] = {}
        monkeypatch.setattr(
            daemon,
            "install",
            lambda **kw: seen.update(kw, path=os.environ["PATH"]),
        )
        s = make(tmp_path, env={"PATH": "/somewhere"})
        assert s.install_service("/opt/x/agentmetrics-server", 8123, "sqlite:///db") is True
        assert seen["port"] == 8123 and seen["db_url"] == "sqlite:///db"
        assert seen["path"].startswith(str(Path("/opt/x"))) and "/somewhere" in seen["path"]

    def test_results_are_plain_values(self):
        assert RunResult().code == 0 and HttpResult().status == 0
        assert SimpleNamespace(**RunResult(1, "o", "e").__dict__).out == "o"

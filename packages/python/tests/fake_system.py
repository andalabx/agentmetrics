# A pretend machine for the setup wizard tests: programs, a server, Hermes and the person's answers.

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agentmetrics.setup.system import HttpResult, RunResult, SetupError, System

MAIN_KEY = "am_main_" + "a" * 32


class FakeSystem(System):
    def __init__(
        self,
        home: Path,
        *,
        programs: Sequence[str] = (),
        interactive: bool = False,
        answers: Sequence[Any] = (),
        platform: str = "linux",
        python: tuple[int, int] = (3, 12),
    ) -> None:
        super().__init__(
            home=home, cwd=home / "project", env={}, platform=platform, interactive=interactive
        )
        (home / "project").mkdir(parents=True, exist_ok=True)
        self.python_version = python
        self.python_exe = sys.executable
        self.programs: set[str] = set(programs)
        self.answers: list[Any] = list(answers)
        self.said: list[str] = []
        self.runs: list[list[str]] = []
        self.envs: list[dict[str, str]] = []  # the extra environment of each run, same order
        self.fail: dict[str, RunResult] = {}  # first words of a command -> result
        self.services_ok = True
        # the server
        self.server_up = False
        self.old_server = False  # no /v1/keys
        self.no_mcp = False
        self.keys: dict[str, str] = {}  # key -> scope
        self.events: list[dict[str, Any]] = []
        self.other_service_on_port = False
        self.hermes: dict[str, str] = {}
        self.openclaw_mcp = False
        self.hermes_plugin = False
        self.hermes_enabled = False
        self.requests: list[tuple[str, str]] = []
        self.busy_ports: set[int] = set()
        self.private_python_installed = False

    # ---- the server's key file ----
    def start_server(self) -> None:
        self.server_up = True
        self.keys[MAIN_KEY] = "admin"
        path = self.home / ".config" / "agentmetrics" / "initial_api_key"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(MAIN_KEY, encoding="utf-8")

    def text(self) -> str:
        return "\n".join(self.said)

    # ---- programs ----
    def which(self, name: str) -> str | None:
        return f"/usr/bin/{name}" if name in self.programs else None

    def run(
        self,
        argv: Sequence[str],
        timeout: float = 120,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> RunResult:
        args = [str(a) for a in argv]
        self.runs.append(args)
        self.envs.append(env or {})
        for prefix, result in self.fail.items():
            if " ".join(args).startswith(prefix):
                return result
        if args[:2] == ["-m", "venv"] or (len(args) > 2 and args[1:3] == ["-m", "venv"]):
            venv = Path(args[3])
            (venv / "bin").mkdir(parents=True, exist_ok=True)
            (venv / "bin" / "python").write_text("", encoding="utf-8")
            (venv / "bin" / "agentmetrics-server").write_text("", encoding="utf-8")
            return RunResult()
        if args[1:3] == ["python", "find"]:
            return RunResult(out="/fake/private/python3.12\n")
        if args[1:3] == ["python", "install"]:
            self.private_python_installed = True
            return RunResult()
        if args[0] == "hermes":
            return self._hermes(args[1:])
        if args[0] == "docker" and args[1:3] == ["compose", "up"]:
            self.start_server()
            return RunResult()
        if args[0] == "docker" and args[1:3] == ["compose", "logs"]:
            return RunResult(out=f"api | key {MAIN_KEY}")
        if args[0] == "docker":
            return RunResult()
        if args[0] == "openclaw" and args[1:3] == ["plugins", "list"]:
            return RunResult(out="")
        if args[0] == "openclaw" and args[1:3] == ["mcp", "list"]:
            return RunResult(out="agentmetrics  streamable-http\n" if self.openclaw_mcp else "")
        if args[0] == "openclaw" and args[1:3] == ["mcp", "add"]:
            self.openclaw_mcp = True
            return RunResult()
        return RunResult()

    def port_free(self, port: int) -> bool:
        return port not in self.busy_ports

    def next_free_port(self, start: int) -> int:
        while start in self.busy_ports:
            start += 1
        return start

    def _hermes(self, a: list[str]) -> RunResult:
        if a[:2] == ["plugins", "install"]:
            self.hermes_plugin = self.hermes_enabled = True
            self._write_hermes()
        elif a[:2] == ["plugins", "enable"]:
            self.hermes_enabled = True
            self._write_hermes()
        elif a[:2] == ["config", "set"]:
            self.hermes[a[2]] = a[3]
            self._write_hermes()
        elif a[:2] == ["config", "env-path"]:
            return RunResult(out=str(self.home / ".hermes" / ".env"))
        return RunResult()

    def _write_hermes(self) -> None:
        home = self.home / ".hermes"
        home.mkdir(parents=True, exist_ok=True)
        if self.hermes_plugin:
            (home / "plugins" / "agentmetrics").mkdir(parents=True, exist_ok=True)
            (home / "plugins" / "agentmetrics" / "plugin.yaml").write_text(
                "name: agentmetrics\n", encoding="utf-8"
            )
        lines = ["plugins:"]
        if self.hermes_enabled:
            lines += ["  enabled:", "    - agentmetrics"]
        if "plugins.agentmetrics.api_key" in self.hermes:
            lines += [
                "  agentmetrics:",
                f"    endpoint: {self.hermes['plugins.agentmetrics.endpoint']}",
                f"    api_key: {self.hermes['plugins.agentmetrics.api_key']}",
            ]
        if "mcp_servers.agentmetrics.url" in self.hermes:
            lines += [
                "mcp_servers:",
                "  agentmetrics:",
                f"    url: {self.hermes['mcp_servers.agentmetrics.url']}",
            ]
        (home / "config.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def install_service(self, exe: str, port: int, db_url: str = "") -> bool:
        if not self.services_ok:
            return False
        self.start_server()
        return True

    def spawn_detached(
        self, argv: Sequence[str], log: Path, env: dict[str, str] | None = None
    ) -> None:
        self.runs.append(["spawn", *map(str, argv)])
        self.start_server()

    # ---- the network ----
    def http(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        body: Any = None,
        timeout: float = 3.0,
    ) -> HttpResult:
        headers = headers or {}
        path = "/" + url.split("//", 1)[1].split("/", 1)[1] if url.count("/") > 2 else "/"
        self.requests.append((method, path))
        if self.other_service_on_port:
            return HttpResult(200, {"ok": 1}) if path == "/health" else HttpResult(404)
        if not self.server_up:
            return HttpResult(0, None, "refused")
        key = headers.get("X-API-Key") or headers.get("Authorization", "").replace("Bearer ", "")
        scope = self.keys.get(key)
        if path == "/health":
            return HttpResult(200, {"status": "ok"})
        if path == "/v1/auth/me":
            return HttpResult(200, {"scope": scope}) if scope else HttpResult(401)
        if path == "/v1/keys" and method == "POST":
            if self.old_server:
                return HttpResult(404)
            if scope != "admin":
                return HttpResult(403)
            new = f"am_{body['scope']}_{len(self.keys):032d}"
            self.keys[new] = body["scope"]
            return HttpResult(201, {"api_key": new, "scope": body["scope"]})
        if path == "/v1/events" and method == "POST":
            if scope in ("admin", "ingest"):
                self.events.append(body)
                return HttpResult(201, {"ok": True})
            return HttpResult(403 if scope else 401)
        if path == "/mcp":
            if self.no_mcp:
                return HttpResult(404)
            if scope != "read":
                return HttpResult(403 if scope else 401)
            if body.get("method") == "tools/list":
                return HttpResult(
                    200, {"result": {"tools": [{"name": f"t{i}"} for i in range(27)]}}
                )
            return HttpResult(200, {"result": {}})
        return HttpResult(404)

    # ---- the person ----
    def say(self, text: str = "") -> None:
        self.said.append(text)

    def _next(self) -> Any:
        if not self.answers:
            raise SetupError("test ran out of answers")
        return self.answers.pop(0)

    def confirm(self, question: str, default: bool = True) -> bool:
        return bool(self._next())

    def ask(self, question: str, options: list[tuple[str, str]], default: str) -> str:
        return str(self._next())

    def secret(self, question: str) -> str:
        return str(self._next())

    def sleep(self, seconds: float) -> None:
        pass

    def agent_files(self) -> str:
        return json.dumps(self.hermes)

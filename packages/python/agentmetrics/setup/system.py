# Everything the setup wizard does to the outside world goes through System: running programs,
# talking to a server, and asking questions. Tests swap it for a fake, so no scenario needs a real
# install to be checked.

from __future__ import annotations

import getpass
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class RunResult:
    code: int = 0
    out: str = ""
    err: str = ""


@dataclass
class HttpResult:
    status: int = 0
    body: Any = None
    error: str | None = None


# Something the person can fix. The message says what.
class SetupError(Exception):
    pass


class System:
    def __init__(
        self,
        home: Path | None = None,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        platform: str | None = None,
        interactive: bool | None = None,
    ) -> None:
        self.home = Path(home) if home else Path.home()
        self.cwd = Path(cwd) if cwd else Path.cwd()
        self.env: dict[str, str] = dict(os.environ if env is None else env)
        self.platform = platform or sys.platform
        self.python_version: tuple[int, int] = (sys.version_info[0], sys.version_info[1])
        self.python_exe: str = sys.executable
        if interactive is None:
            interactive = sys.stdin.isatty() and sys.stdout.isatty()
        self.interactive = interactive

    def which(self, name: str) -> str | None:
        found = shutil.which(name, path=self.env.get("PATH"))
        if found or self.platform == "win32":
            return found
        # Where installers usually put programs, for shells that did not read the profile.
        extra = os.pathsep.join(
            str(self.home / d) for d in (".local/bin", ".npm-global/bin", ".cargo/bin", "bin")
        )
        return shutil.which(name, path=extra)

    # Run a program and wait. A program that is missing or too slow is a failed result.
    def run(
        self,
        argv: Sequence[str],
        timeout: float = 120,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> RunResult:
        try:
            program = argv[0] if os.sep in argv[0] else (self.which(argv[0]) or argv[0])
            done = subprocess.run(
                [program, *argv[1:]],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=str(cwd) if cwd else None,
                env={**self.env, **(env or {})},
                stdin=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            return RunResult(127, "", f"{argv[0]}: not found")
        except subprocess.TimeoutExpired:
            return RunResult(124, "", f"{argv[0]}: took longer than {int(timeout)}s")
        return RunResult(done.returncode, done.stdout or "", done.stderr or "")

    # Install the server as a service that starts on boot. False when this machine cannot.
    def install_service(self, exe: str, port: int, db_url: str = "") -> bool:
        from agentmetrics import daemon

        path = os.pathsep.join([str(Path(exe).parent), self.env.get("PATH", "")])
        old = os.environ.get("PATH")
        os.environ["PATH"] = path
        try:
            daemon.install(port=port, db_url=db_url)
            return True
        except SystemExit:
            return False
        finally:
            if old is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = old

    def port_free(self, port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                return False
        return True

    def next_free_port(self, start: int) -> int:
        for port in range(start, start + 100):
            if self.port_free(port):
                return port
        return start

    # Start a program that keeps running after this one exits.
    def spawn_detached(
        self, argv: Sequence[str], log: Path, env: dict[str, str] | None = None
    ) -> None:
        log.parent.mkdir(parents=True, exist_ok=True)
        handle = open(log, "ab")
        kwargs: dict[str, Any] = {}
        if self.platform == "win32":
            kwargs["creationflags"] = (
                0x00000008 | 0x00000200
                # DETACHED_PROCESS | NEW_PROCESS_GROUP
            )
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(
            list(argv),
            stdout=handle,
            stderr=handle,
            stdin=subprocess.DEVNULL,
            env={**self.env, **(env or {})},
            **kwargs,
        )

    def http(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        body: Any = None,
        timeout: float = 3.0,
    ) -> HttpResult:
        data = None if body is None else json.dumps(body).encode("utf-8")
        try:
            # Building the request is inside the try: a mistyped address raises ValueError here.
            request = urllib.request.Request(url, data=data, method=method)
            for k, v in {"Content-Type": "application/json", **(headers or {})}.items():
                request.add_header(k, v)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return HttpResult(response.status, _parse(response.read()))
        except urllib.error.HTTPError as exc:
            return HttpResult(exc.code, _parse(exc.read()))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return HttpResult(0, None, str(getattr(exc, "reason", exc)))

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def confirm(self, question: str, default: bool = True) -> bool:
        hint = "Y/n" if default else "y/N"
        answer = self._read(f"{question} [{hint}] ").strip().lower()
        if not answer:
            return default
        return answer in ("y", "yes")

    def ask(self, question: str, options: list[tuple[str, str]], default: str) -> str:
        self.say(question)
        for i, (_, label) in enumerate(options, 1):
            self.say(f"  {i}. {label}")
        keys = [k for k, _ in options]
        while True:
            answer = self._read(f"Choose 1-{len(options)} [{keys.index(default) + 1}] ").strip()
            if not answer:
                return default
            if answer.isdigit() and 1 <= int(answer) <= len(options):
                return keys[int(answer) - 1]
            if answer in keys:
                return answer
            self.say("  Pick one of the numbers above.")

    def secret(self, question: str) -> str:
        if not self.interactive:
            raise SetupError(f"{question} Run it again with --key, or in a terminal.")
        return getpass.getpass(question + " ").strip()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def _read(self, prompt: str) -> str:
        if not self.interactive:
            raise SetupError(
                "A question needs an answer, and there is no terminal. Use --yes or the flags in `agentmetrics setup --help`."
            )
        try:
            return input(prompt)
        except EOFError:
            raise SetupError("No answer was given.") from None


def _parse(raw: bytes) -> Any:
    text = raw.decode("utf-8", "replace")
    try:
        return json.loads(text) if text.strip() else None
    except ValueError:
        return text

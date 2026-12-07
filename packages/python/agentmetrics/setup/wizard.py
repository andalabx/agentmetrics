# `agentmetrics setup`. It looks at the machine, asks only what it could not tell, shows what it is
# about to do, does it, and ends by checking that it works. Every change to a file keeps a backup.

from __future__ import annotations

import datetime
import json
import re
import shutil
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from agentmetrics.connection import save_connection
from agentmetrics.setup.facts import (
    SERVER_PYTHON,
    Facts,
    connection_file,
    data_dir,
    gather,
    is_local,
    key_file_path,
)
from agentmetrics.setup.system import HttpResult, RunResult, SetupError, System

AGENT_KINDS = ("hermes", "openclaw", "python", "js", "otel")
KEY_PATTERN = re.compile(r"am_[A-Za-z0-9_\-]{20,}")
HERMES_SOURCE = "andalabx/agentmetrics#packages/integrations/hermes/agentmetrics_hermes"
OPENCLAW_SOURCE = "clawhub:@andalabx/agentmetrics"
TEST_AGENT = "agentmetrics-setup"
DEFAULT_PORT = 8099


@dataclass
class Options:
    yes: bool = False
    dry_run: bool = False
    server: bool | None = None
    agents: list[str] = field(default_factory=list)
    mcp: bool | None = None
    url: str | None = None
    key: str | None = None
    port: int = DEFAULT_PORT
    service: bool = True
    docker: bool | None = None
    server_spec: str = "agentmetrics-server"
    sdk_spec: str = "agentmetrics"
    npm_spec: str = "agentmetrics"
    hermes_src: str | None = None
    openclaw_src: str | None = None
    project_dir: str | None = None


@dataclass
class Goals:
    server: bool = False
    agents: list[str] = field(default_factory=list)
    mcp: bool = False


@dataclass
class Step:
    title: str
    details: list[str]
    run: Callable[[Ctx], str | None]
    slow: str = ""  # said before the step starts, so a long wait does not look like a hang


class Ctx:
    def __init__(self, system: System, options: Options, facts: Facts, goals: Goals) -> None:
        self.system = system
        self.options = options
        self.facts = facts
        self.goals = goals
        # A server made here listens on --port, whatever address an old saved connection names.
        self.url = (
            f"http://localhost:{options.port}"
            if goals.server and options.url is None
            else facts.server.url
        )
        self.admin_key: str | None = None
        self.can_mint = False
        self.keys: dict[str, str] = {}
        self.read_key: str | None = None
        self.changed: list[str] = []
        self.notes: list[str] = []
        self.warnings: list[str] = []
        self.minted: list[str] = []
        self.mcp_tools: int | None = None
        self.private_python: str | None = None

    @property
    def server_python(self) -> str | None:
        return self.private_python or self.facts.python_for_server

    def venv(self) -> Path:
        return data_dir(self.system) / "venv"

    def bin(self, name: str) -> Path:
        windows = self.system.platform == "win32"
        return (
            self.venv() / ("Scripts" if windows else "bin") / (name + (".exe" if windows else ""))
        )


# ---- small helpers -------------------------------------------------------------------------


def _backup(ctx: Ctx, path: Path) -> None:
    if not path.exists():
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    target = path.with_name(f"{path.name}.agentmetrics-bak-{stamp}")
    shutil.copy2(path, target)
    ctx.changed.append(f"{path} (backup: {target.name})")


def _record(ctx: Ctx, text: str) -> None:
    if text not in ctx.changed:
        ctx.changed.append(text)


def _api(
    ctx: Ctx, method: str, path: str, key: str, body: object = None, timeout: float = 8.0
) -> HttpResult:
    return ctx.system.http(
        method, ctx.url + path, headers={"X-API-Key": key}, body=body, timeout=timeout
    )


def _wait_for_server(ctx: Ctx, seconds: int = 45) -> bool:
    for _ in range(seconds):
        if ctx.system.http("GET", ctx.url + "/health", timeout=2.0).status == 200:
            return True
        ctx.system.sleep(1)
    return False


def _why(result: RunResult) -> str:
    """The last useful line a program printed, without colours or log noise."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", (result.err or "") + "\n" + (result.out or ""))
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and "[notice]" not in ln]
    quiet = [ln for ln in lines if not re.search(r"slow SQLite|elapsedMs", ln)]
    return (quiet or lines or ["no details"])[-1][:300]


def _same_address(a: str | None, b: str) -> bool:
    """localhost, 127.0.0.1 and a trailing slash all mean the same server."""

    def norm(url: str) -> str:
        url = url.strip().rstrip("/").lower()
        for alias in ("//127.0.0.1", "//[::1]", "//0.0.0.0"):
            url = url.replace(alias, "//localhost", 1)
        return url

    return bool(a) and norm(a or "") == norm(b)


def _hostname() -> str:
    try:
        return socket.gethostname().split(".")[0] or "this machine"
    except OSError:
        return "this machine"


# ---- keys ------------------------------------------------------------------------------------


def _scope_of(ctx: Ctx, key: str) -> str | None:
    me = _api(ctx, "GET", "/v1/auth/me", key)
    if me.status == 200 and isinstance(me.body, dict):
        return str(me.body.get("scope", "admin"))
    if me.status == 403:
        return "limited"  # allowed to send, but not to ask who it is
    return None


def _find_admin_key(ctx: Ctx) -> None:
    """The main key, needed once to make keys that can do less."""
    if ctx.admin_key:
        return
    candidates: list[tuple[str, str]] = []
    if ctx.options.key:
        candidates.append(("the --key flag", ctx.options.key))
    if is_local(ctx.url):
        path = key_file_path(ctx.system)
        if path.is_file():
            candidates.append((f"the key file {path}", path.read_text(encoding="utf-8").strip()))
    for source, key in candidates:
        scope = _scope_of(ctx, key)
        if scope == "admin":
            ctx.admin_key, ctx.can_mint = key, True
            return
        if source == "the --key flag" and scope is not None:
            # A limited key was given on purpose, so it is used as it is.
            ctx.admin_key, ctx.can_mint = key, False
            ctx.notes.append("The key you gave can do only one thing, so no other keys were made.")
            return
    if ctx.system.interactive and not ctx.options.yes:
        for _ in range(3):
            key = ctx.system.secret("Paste your AgentMetrics key (it stays on this machine):")
            if _scope_of(ctx, key) == "admin":
                ctx.admin_key, ctx.can_mint = key, True
                return
            ctx.system.say("  That key was not accepted. Try again.")
    raise SetupError(
        "I need your AgentMetrics key to make keys for the agents. "
        "Run again with --key am_..., or in a terminal where I can ask."
    )


def _mint(ctx: Ctx, name: str, scope: str) -> str:
    """A key that can do only `scope`. An older server cannot make one, so it gets the main key and a warning."""
    if not ctx.admin_key:
        raise SetupError("No key to use.")
    if not ctx.can_mint:
        return ctx.admin_key
    made = _api(ctx, "POST", "/v1/keys", ctx.admin_key, {"name": name, "scope": scope})
    if made.status == 201 and isinstance(made.body, dict) and made.body.get("api_key"):
        ctx.minted.append(f"{name} ({scope})")
        return str(made.body["api_key"])
    if made.status in (404, 405):
        ctx.warnings.append(
            f"This server is too old to make limited keys, so {name} uses the main key. Update the server, then run setup again."
        )
        return ctx.admin_key
    raise SetupError(f"The server would not make a key for {name} (HTTP {made.status}).")


def _send_key(ctx: Ctx, name: str) -> str:
    """The key an agent uses to send runs. One per kind of agent, made when first needed."""
    if name not in ctx.keys:
        _find_admin_key(ctx)
        ctx.keys[name] = _mint(ctx, name, "ingest")
    return ctx.keys[name]


def _key_works(ctx: Ctx, key: str | None) -> bool:
    return bool(key) and _send_test_run(ctx, str(key)).status in (200, 201, 202)


def _send_test_run(ctx: Ctx, key: str) -> HttpResult:
    # datetime.UTC needs Python 3.11, and this wizard also runs on 3.9 and 3.10 (UP017 is wrong here).
    day = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")  # noqa: UP017
    body = {
        "trace_id": f"{TEST_AGENT}-{day}",
        "event_id": f"{TEST_AGENT}-{day}",
        "agent_id": TEST_AGENT,
        "event_name": "agent_end",
        "status": "success",
        "duration_ms": 1,
    }
    return _api(ctx, "POST", "/v1/events", key, body)


# ---- the server --------------------------------------------------------------------------------


def _step_docker(ctx: Ctx) -> str | None:
    root = ctx.facts.compose_file.parent if ctx.facts.compose_file else ctx.system.cwd
    # The compose file reads API_PORT, so --port must reach it or setup would wait on the wrong port.
    env = {"API_PORT": str(ctx.options.port)} if ctx.options.port != DEFAULT_PORT else None
    done = ctx.system.run(["docker", "compose", "up", "-d"], timeout=900, cwd=root, env=env)
    if done.code != 0:
        why = _why(done)
        hint = (
            " Your user may not be allowed to use Docker. On Linux, run"
            " `sudo usermod -aG docker $USER`, log in again, then run setup again."
            if "permission denied" in why.lower()
            else ""
        )
        raise SetupError(f"docker compose up failed: {why}{hint}")
    if not _wait_for_server(ctx, 90):
        raise SetupError(
            "The containers started but the server did not answer. Check `docker compose logs api`."
        )
    if not ctx.options.key:
        logs = ctx.system.run(["docker", "compose", "logs", "api"], timeout=30, cwd=root)
        found = KEY_PATTERN.findall(logs.out + logs.err)
        if found:
            ctx.options.key = found[0]
    _record(ctx, f"Docker Compose is running the server at {ctx.url}")
    return None


def _no_python_message(ctx: Ctx) -> str:
    major, minor = SERVER_PYTHON
    have = f"{ctx.facts.python_current[0]}.{ctx.facts.python_current[1]}"
    return (
        f"The server needs Python {major}.{minor} or newer, and I found {have}. "
        "Install a newer Python (https://python.org) or Docker (https://docs.docker.com/get-docker/), then run setup again. "
        "You can also point setup at a server that already runs with --url."
    )


PRIVATE_PYTHON = "3.12"


def _make_venv(system: System, python: str, venv: Path) -> RunResult | None:
    """Make a virtual environment, or reuse one that works. None means there is a working one.

    A failed attempt can leave a half-made folder behind (no pip). Keeping it would make every
    later run fail the same way even after the cause is fixed, so it is removed.
    """
    folder = venv / ("Scripts" if system.platform == "win32" else "bin")
    exe = folder / ("python.exe" if system.platform == "win32" else "python")
    if exe.exists():
        if system.run([str(exe), "-m", "pip", "--version"], timeout=60).code == 0:
            return None
        shutil.rmtree(venv, ignore_errors=True)
    made = system.run([python, "-m", "venv", str(venv)], timeout=180)
    if made.code != 0:
        shutil.rmtree(venv, ignore_errors=True)
        return made
    return None


def _step_get_python(ctx: Ctx) -> str | None:
    """A Python of our own for the server, in the data folder, so nothing else on the machine changes."""
    system = ctx.system
    root = data_dir(system)
    windows = system.platform == "win32"
    uv = system.which("uv")
    if not uv:
        tool = root / "uv-venv"
        made = _make_venv(system, system.python_exe, tool)
        if made is not None:
            hint = (
                " On Debian or Ubuntu, `sudo apt install python3-venv` fixes this."
                if not windows
                else ""
            )
            raise SetupError(f"Could not set up the Python downloader: {_why(made)}.{hint}")
        folder = tool / ("Scripts" if windows else "bin")
        installed = system.run(
            [
                str(folder / ("python.exe" if windows else "python")),
                "-m",
                "pip",
                "install",
                "--quiet",
                "uv",
            ],
            timeout=600,
        )
        if installed.code != 0:
            raise SetupError(
                f"Could not get the Python downloader (uv): {_why(installed)}. "
                + _no_python_message(ctx)
            )
        uv = str(folder / ("uv.exe" if windows else "uv"))
    env = {"UV_PYTHON_INSTALL_DIR": str(root / "python")}
    done = system.run([uv, "python", "install", "--no-bin", PRIVATE_PYTHON], timeout=900, env=env)
    if done.code != 0:
        raise SetupError(
            f"Could not download Python {PRIVATE_PYTHON}: {_why(done)}. " + _no_python_message(ctx)
        )
    found = system.run([uv, "python", "find", PRIVATE_PYTHON], timeout=60, env=env)
    lines = [ln.strip() for ln in found.out.splitlines() if ln.strip()]
    if found.code != 0 or not lines:
        raise SetupError(
            f"Python {PRIVATE_PYTHON} was downloaded but I could not find it. "
            + _no_python_message(ctx)
        )
    ctx.private_python = lines[-1]
    _record(ctx, f"Python {PRIVATE_PYTHON} for the server in {root / 'python'}")
    return None


def _port_message(ctx: Ctx, port: int) -> str:
    free = ctx.system.next_free_port(port + 1)
    return f"Port {port} is used by another program. Run again with --port {free}, which is free."


def _local_spec(spec: str) -> bool:
    return spec.startswith(("/", ".", "git+", "http")) or Path(spec).exists()


def _step_install_server(ctx: Ctx) -> str | None:
    python = ctx.server_python
    if not python:
        raise SetupError(_no_python_message(ctx))
    venv = ctx.venv()
    if ctx.bin("agentmetrics-server").exists() and not _local_spec(ctx.options.server_spec):
        return "the server is already installed"
    venv.parent.mkdir(parents=True, exist_ok=True)
    made = _make_venv(ctx.system, python, venv)
    if made is not None:
        hint = (
            " On Debian or Ubuntu, `sudo apt install python3-venv` fixes this."
            if ctx.system.platform != "win32"
            else ""
        )
        raise SetupError(f"Could not make a Python environment: {_why(made)}.{hint}")
    spec = ctx.options.server_spec
    installed = ctx.system.run(
        [str(ctx.bin("python")), "-m", "pip", "install", "--quiet", spec], timeout=900
    )
    if installed.code != 0:
        raise SetupError(f"Installing {spec} failed: {_why(installed)}")
    _record(ctx, f"{spec} installed in {venv}")
    return None


def _step_start_server(ctx: Ctx) -> str | None:
    if ctx.system.http("GET", ctx.url + "/health", timeout=2.0).status == 200:
        return "the server is already running"
    exe = str(ctx.bin("agentmetrics-server"))
    started = False
    if ctx.options.service and ctx.system.install_service(exe, ctx.options.port):
        started = _wait_for_server(ctx, 20)
        if started:
            _record(ctx, "the server runs as a service that starts on boot")
    if not started:
        if ctx.options.service:
            ctx.warnings.append(
                "Could not install a service on this machine, so the server was started as a background program. "
                "It will not start again after a reboot."
            )
        log = data_dir(ctx.system) / "server.log"
        ctx.system.spawn_detached(
            [exe, "--host", "127.0.0.1", "--port", str(ctx.options.port)], log
        )
        started = _wait_for_server(ctx, 45)
        if started:
            _record(ctx, f"the server runs in the background (log: {log})")
    if not started:
        raise SetupError(
            "The server did not start. See " + str(data_dir(ctx.system) / "server.log")
        )
    return None


def _step_wait_key(ctx: Ctx) -> str | None:
    path = key_file_path(ctx.system)
    for _ in range(15):
        if path.is_file():
            return None
        ctx.system.sleep(1)
    return None


# ---- agents ------------------------------------------------------------------------------------


def _read_connection(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {k: v for k, v in data.items() if isinstance(v, str)}
    except (OSError, ValueError, AttributeError):
        return {}


def _step_save_connection(ctx: Ctx) -> str | None:
    path = connection_file(ctx.system)
    stored = _read_connection(path)
    if (
        stored.get("url") == ctx.url
        and stored.get("api_key")
        and _key_works(ctx, stored["api_key"])
    ):
        return "the connection is already saved"
    key = _send_key(ctx, f"SDK on {_hostname()}")
    if path.exists():
        _backup(ctx, path)
    save_connection(ctx.url, key, path)
    _record(ctx, f"connection saved to {path}")
    return None


def _step_python_project(ctx: Ctx) -> str | None:
    project = ctx.facts.project
    spec = ctx.options.sdk_spec
    if project.venv:
        windows = ctx.system.platform == "win32"
        exe = (
            project.venv
            / ("Scripts" if windows else "bin")
            / ("python.exe" if windows else "python")
        )
        check = ctx.system.run([str(exe), "-c", "import agentmetrics"], timeout=30)
        if check.code == 0 and not _local_spec(spec):
            ctx.notes.append("The Python SDK is already installed in this project.")
        else:
            done = ctx.system.run([str(exe), "-m", "pip", "install", "--quiet", spec], timeout=600)
            if done.code != 0:
                raise SetupError(f"Installing {spec} failed: {_why(done)}")
            _record(ctx, f"{spec} installed in {project.venv}")
    else:
        ctx.notes.append(
            "Add to your agent:\n      import agentmetrics\n      agentmetrics.configure()\n      agentmetrics.instrument()"
        )
        return f"not installed (no virtual environment here). Run where your agent runs: pip install {spec}"
    ctx.notes.append(
        "Add to your agent:\n      import agentmetrics\n      agentmetrics.configure()\n      agentmetrics.instrument()"
    )
    return None


def _step_js_project(ctx: Ctx) -> str | None:
    project = ctx.facts.project
    manager = project.node_manager or "npm"
    spec = ctx.options.npm_spec
    commands = {
        "npm": ["npm", "install", spec],
        "pnpm": ["pnpm", "add", spec],
        "yarn": ["yarn", "add", spec],
        "bun": ["bun", "add", spec],
    }
    if (project.directory / "node_modules" / "agentmetrics").is_dir() and not _local_spec(spec):
        ctx.notes.append("The JavaScript SDK is already installed in this project.")
    elif ctx.system.which(manager):
        done = ctx.system.run(commands[manager], timeout=600, cwd=project.directory)
        if done.code != 0:
            raise SetupError(f"{' '.join(commands[manager])} failed: {_why(done)}")
        _record(ctx, f"{spec} installed in {project.directory}")
    else:
        ctx.notes.append(
            f"Install the JavaScript SDK in your project:  {' '.join(commands[manager])}"
        )
    ctx.notes.append(
        'Add to your agent:\n      import agentmetrics from "agentmetrics";\n      agentmetrics.configure();\n      agentmetrics.instrument();'
    )
    return None


def _step_otel(ctx: Ctx) -> str | None:
    key = _send_key(ctx, f"OpenTelemetry on {_hostname()}")
    ctx.notes.append(
        "Point your OpenTelemetry exporter at:\n"
        f"      endpoint: {ctx.url}/v1/traces\n"
        f"      header:   X-API-Key: {key}\n"
        "      This key is shown only now."
    )
    return None


def _hermes_set(ctx: Ctx, key: str, value: str) -> None:
    done = ctx.system.run(["hermes", "config", "set", key, value], timeout=180)
    if done.code != 0:
        raise SetupError(f"`hermes config set {key}` failed: {_why(done)}")


def _install_hermes_plugin(ctx: Ctx) -> None:
    source = ctx.options.hermes_src
    if source and Path(source).is_dir():
        target = ctx.facts.hermes.home / "plugins" / "agentmetrics"
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target)
        enabled = ctx.system.run(["hermes", "plugins", "enable", "agentmetrics"], timeout=180)
        if enabled.code != 0:
            raise SetupError("Could not enable the plugin: " + _why(enabled))
        _record(ctx, f"Hermes plugin copied to {target}")
        return
    done = ctx.system.run(
        ["hermes", "plugins", "install", source or HERMES_SOURCE, "--enable"], timeout=300
    )
    if done.code != 0:
        raise SetupError("Installing the Hermes plugin failed: " + _why(done))
    _record(ctx, "Hermes plugin installed")


def _step_hermes(ctx: Ctx) -> str | None:
    h = ctx.facts.hermes
    if not h.cli:
        raise SetupError(
            "Hermes is not on your PATH, so I cannot change its settings. Add it to your PATH and run setup again."
        )
    connected = h.plugin_installed and h.plugin_enabled and h.plugin_has_key
    if connected and _same_address(h.plugin_endpoint, ctx.url) and _key_works(ctx, h.plugin_key):
        return "Hermes is already connected"
    key = _send_key(ctx, "Hermes")
    config = h.home / "config.yaml"
    if config.exists():
        _backup(ctx, config)
    if not h.plugin_installed:
        _install_hermes_plugin(ctx)
    elif not h.plugin_enabled:
        done = ctx.system.run(["hermes", "plugins", "enable", "agentmetrics"], timeout=180)
        if done.code != 0:
            raise SetupError("Could not enable the AgentMetrics plugin in Hermes: " + _why(done))
    _hermes_set(ctx, "plugins.agentmetrics.endpoint", ctx.url)
    _hermes_set(ctx, "plugins.agentmetrics.api_key", key)
    _record(ctx, f"Hermes settings in {config}")
    ctx.notes.append("Restart Hermes (and its gateway) so it loads the plugin.")
    return None


def _step_openclaw(ctx: Ctx) -> str | None:
    o = ctx.facts.openclaw
    if not o.cli:
        raise SetupError(
            "OpenClaw is not on your PATH, so I cannot install its plugin. Add it to your PATH and run setup again."
        )
    if (
        o.entry_has_key
        and _same_address(o.entry_endpoint, ctx.url)
        and _key_works(ctx, o.entry_key)
    ):
        return "OpenClaw is already connected"
    key = _send_key(ctx, "OpenClaw")
    listed = ctx.system.run(["openclaw", "plugins", "list"], timeout=60)
    if "agentmetrics" not in (listed.out or ""):
        done = ctx.system.run(
            [
                "openclaw",
                "plugins",
                "install",
                ctx.options.openclaw_src or OPENCLAW_SOURCE,
                "--accept-capabilities",
                # A package the person pointed at is outside ClawHub, which OpenClaw asks to confirm.
                *(["--force"] if ctx.options.openclaw_src else []),
            ],
            timeout=300,
        )
        if done.code != 0:
            why = _why(done)
            hint = (
                " The plugin is not on ClawHub yet. If you have a copy of it (a folder or a .tgz),"
                " run setup again with --openclaw-src <path>."
                if "not found on clawhub" in why.lower() and not ctx.options.openclaw_src
                else ""
            )
            raise SetupError("Installing the OpenClaw plugin failed: " + why + hint)
        _record(ctx, "OpenClaw plugin installed")
    config = o.config or ctx.system.home / ".openclaw" / "openclaw.json"
    data: dict[str, dict[str, dict[str, dict[str, object]]]] = {}
    if config.is_file():
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
        except ValueError:
            raise SetupError(
                f"{config} is not valid JSON, so I left it alone. Fix it and run setup again."
            ) from None
        _backup(ctx, config)
    entry = data.setdefault("plugins", {}).setdefault("entries", {}).setdefault("agentmetrics", {})
    entry["enabled"] = True
    hooks = entry.setdefault("hooks", {})
    hooks["allowConversationAccess"] = True  # type: ignore[index]
    settings = entry.setdefault("config", {})
    settings.update({"endpoint": ctx.url, "apiKey": key})  # type: ignore[attr-defined]
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    _record(ctx, f"OpenClaw settings in {config}")
    if ctx.system.run(["openclaw", "gateway", "restart"], timeout=120).code != 0:
        ctx.notes.append("Restart the OpenClaw gateway:  openclaw gateway restart")
    return None


# ---- MCP -----------------------------------------------------------------------------------------


def _append_env(ctx: Ctx, env_file: Path, name: str, value: str) -> None:
    lines: list[str] = []
    if env_file.is_file():
        _backup(ctx, env_file)
        lines = [
            ln
            for ln in env_file.read_text(encoding="utf-8").splitlines()
            if not ln.startswith(name + "=")
        ]
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("\n".join([*lines, f"{name}={value}"]) + "\n", encoding="utf-8")
    try:
        env_file.chmod(0o600)
    except OSError:
        pass


def save_connection_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _openclaw_has_mcp(ctx: Ctx) -> bool:
    listed = ctx.system.run(["openclaw", "mcp", "list"], timeout=60)
    return listed.code == 0 and "agentmetrics" in (listed.out or "")


def _step_mcp(ctx: Ctx) -> str | None:
    h = ctx.facts.hermes
    oc = ctx.facts.openclaw
    wire_hermes = bool(h.cli) and (h.present or "hermes" in ctx.goals.agents)
    wire_openclaw = bool(oc.cli) and (oc.present or "openclaw" in ctx.goals.agents)
    openclaw_has = wire_openclaw and _openclaw_has_mcp(ctx)
    if (wire_hermes or wire_openclaw) and (not wire_hermes or h.mcp_configured):
        if not wire_openclaw or openclaw_has:
            names = [n for n, on in (("Hermes", wire_hermes), ("OpenClaw", wire_openclaw)) if on]
            return f"{' and '.join(names)} can already read AgentMetrics through MCP"
    wire_hermes = wire_hermes and not h.mcp_configured
    wire_openclaw = wire_openclaw and not openclaw_has
    # Without Hermes the key is kept in a private file, so running again reuses it.
    kept = connection_file(ctx.system).with_name("mcp_read_key")
    key = ""
    reused = False
    if not wire_hermes and kept.is_file():
        old = kept.read_text(encoding="utf-8").strip()
        if _scope_of(ctx, old) == "read":
            key = old
            reused = True
    if not key:
        _find_admin_key(ctx)
        key = _mint(ctx, f"MCP on {_hostname()}", "read")
        if not wire_hermes and ctx.can_mint:
            save_connection_text(kept, key)
            _record(ctx, f"read key kept in {kept}")
    ctx.read_key = key
    if wire_hermes:
        config = h.home / "config.yaml"
        if config.exists():
            _backup(ctx, config)
        printed = (
            ctx.system.run(["hermes", "config", "env-path"], timeout=120).out.strip().splitlines()
        )
        env_file = Path(printed[-1]) if printed and printed[-1].strip() else h.home / ".env"
        _append_env(ctx, env_file, "AGENTMETRICS_READ_KEY", key)
        _hermes_set(ctx, "mcp_servers.agentmetrics.url", ctx.url + "/mcp")
        _hermes_set(
            ctx, "mcp_servers.agentmetrics.headers.Authorization", "Bearer ${AGENTMETRICS_READ_KEY}"
        )
        _record(ctx, f"Hermes MCP settings in {config} (key in {env_file})")
        ctx.notes.append("Restart the Hermes gateway so it loads the AgentMetrics tools.")
    if wire_openclaw:
        if oc.config and oc.config.is_file():
            _backup(ctx, oc.config)  # OpenClaw rewrites this file itself
        added = ctx.system.run(
            [
                "openclaw",
                "mcp",
                "add",
                "agentmetrics",
                "--url",
                ctx.url + "/mcp",
                "--transport",
                "streamable-http",
                "--header",
                f"Authorization=Bearer {key}",
            ],
            timeout=120,
        )
        if added.code != 0:
            raise SetupError("Adding AgentMetrics to OpenClaw's MCP servers failed: " + _why(added))
        _record(ctx, f"OpenClaw MCP server added (key in {oc.config or 'openclaw.json'})")
        ctx.notes.append("Restart the OpenClaw gateway so it loads the AgentMetrics tools.")
    if not wire_hermes and not wire_openclaw:
        ctx.notes.append(
            "Add this to your agent's MCP settings (Cursor, for example):\n"
            f'      {{ "mcpServers": {{ "agentmetrics": {{ "url": "{ctx.url}/mcp",\n'
            f'          "headers": {{ "Authorization": "Bearer {key}" }} }} }} }}\n'
            + (
                f"      The same key as before, kept in {kept}."
                if reused
                else f"      The key is also kept in {kept}."
                if ctx.can_mint
                else "      This key is shown only now."
            )
        )
    return None


def _step_verify_mcp(ctx: Ctx) -> str | None:
    key = ctx.read_key
    if not key:
        return "already connected"
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"}
    url = ctx.url + "/mcp"
    ping = ctx.system.http(
        "POST", url, headers=headers, body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, timeout=10
    )
    if ping.status != 200:
        raise SetupError(
            f"The MCP address answered {ping.status or 'nothing'}. Check that the server is the version that has MCP."
        )
    listed = ctx.system.http(
        "POST",
        url,
        headers=headers,
        body={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        timeout=10,
    )
    if listed.status == 200 and isinstance(listed.body, dict):
        tools = (listed.body.get("result") or {}).get("tools")
        if isinstance(tools, list):
            ctx.mcp_tools = len(tools)
    return None


def _step_verify_send(ctx: Ctx) -> str | None:
    key = next(iter(ctx.keys.values()), None) or ctx.admin_key
    if not key:
        return "no agent needed a key"
    sent = _send_test_run(ctx, key)
    if sent.status not in (200, 201, 202):
        raise SetupError(
            f"A test run was not accepted (HTTP {sent.status or 'no answer'}). The key may be wrong or the server unreachable."
        )
    ctx.notes.append(f"A test run named {TEST_AGENT} was sent. It should appear under Traces.")
    return None


# ---- deciding and planning ---------------------------------------------------------------------

_LABEL = {
    "hermes": "Hermes",
    "openclaw": "OpenClaw",
    "python": "this Python project",
    "js": "this JavaScript project",
    "otel": "an OpenTelemetry app",
}


def _detected_agents(facts: Facts) -> list[str]:
    found: list[str] = []
    if facts.hermes.present:
        found.append("hermes")
    if facts.openclaw.present:
        found.append("openclaw")
    if facts.project.python:
        found.append("python")
    if facts.project.node:
        found.append("js")
    return found


def _describe(facts: Facts) -> list[str]:
    lines: list[str] = []
    if facts.server.up:
        lines.append(
            f"AgentMetrics is running at {facts.server.url}."
            if facts.server.is_agentmetrics
            else f"Something answers at {facts.server.url}, but it is not AgentMetrics."
        )
    else:
        lines.append(f"No AgentMetrics server answers at {facts.server.url}.")
    version = ".".join(map(str, facts.python_current))
    runner = (
        " (can run the server)" if facts.python_for_server else " (the server needs 3.11 or newer)"
    )
    lines.append(f"Python {version}{runner}" + (", Docker Compose" if facts.docker_compose else ""))
    for kind in _detected_agents(facts):
        libs = (
            f" ({', '.join(facts.project.libs)})"
            if kind in ("python", "js") and facts.project.libs
            else ""
        )
        lines.append(f"Found {_LABEL[kind]}{libs}.")
    if facts.wsl:
        lines.append(
            "This is Windows Subsystem for Linux: localhost reaches Windows programs only while a WSL session is open."
        )
    return lines


def decide(system: System, options: Options, facts: Facts) -> Goals:
    server_ok = facts.server.is_agentmetrics
    if facts.server.up and not server_ok:
        raise SetupError(
            f"Something other than AgentMetrics answers at {facts.server.url}. "
            "Use another address with --url, or another port, for example "
            f"--port {system.next_free_port(options.port + 1)}."
        )
    goals = Goals()
    explicit = options.server is not None or bool(options.agents) or options.mcp is not None
    detected = _detected_agents(facts)
    if explicit or options.yes or not system.interactive:
        if not explicit and not options.yes:
            raise SetupError(
                "There is no terminal to ask in, and nothing was said to do. "
                "Add --yes, or use flags such as --server and --agent hermes."
            )
        if options.server is not None:
            goals.server = options.server and not server_ok
        else:
            goals.server = not server_ok and options.url is None
        if options.agents:
            goals.agents = [a for a in options.agents if a != "none"]
        elif not explicit:
            goals.agents = detected
        goals.mcp = bool(options.mcp)
        return goals
    # The easy path: do the sensible thing and ask only what cannot be seen. The plan that follows
    # ends with one "Go ahead?", which is the person's chance to say no.
    goals.server = not server_ok and options.url is None
    goals.agents = list(detected)
    goals.mcp = bool(options.mcp)
    if not goals.agents:
        system.say()
        other = system.ask(
            "Nothing to connect was found here. What do you want to track?",
            [
                ("python", "A Python program"),
                ("js", "A JavaScript program"),
                ("otel", "Something that already uses OpenTelemetry"),
                ("none", "Nothing yet, just set up AgentMetrics"),
            ],
            "none",
        )
        if other != "none":
            goals.agents.append(other)
    return goals


def build_plan(ctx: Ctx) -> list[Step]:
    o, f, g = ctx.options, ctx.facts, ctx.goals
    plan: list[Step] = []
    if g.server:
        use_docker = o.docker is True or (
            o.docker is None
            and bool(f.compose_file)
            and f.docker_compose
            and not f.python_for_server
        )
        if use_docker:
            if not f.docker_compose:
                raise SetupError(
                    "Docker Compose is not available. Install Docker, or run without --docker."
                )
            plan.append(
                Step("Start the server with Docker Compose", ["docker compose up -d"], _step_docker)
            )
        else:
            if not f.server.up and not ctx.system.port_free(o.port):
                raise SetupError(_port_message(ctx, o.port))
            if not f.python_for_server:
                plan.append(
                    Step(
                        f"Get a private Python {PRIVATE_PYTHON} for the server",
                        [
                            f"download it into {data_dir(ctx.system) / 'python'} (about 30 MB)",
                            "nothing else on this machine changes",
                        ],
                        _step_get_python,
                        slow="downloading, about 30 MB",
                    )
                )
            plan.append(
                Step(
                    "Install the server",
                    [f"python -m venv {ctx.venv()}", f"pip install {o.server_spec}"],
                    _step_install_server,
                    slow="this can take a few minutes the first time",
                )
            )
            plan.append(
                Step(
                    "Start the server",
                    [f"a service on port {o.port}, or a background program"],
                    _step_start_server,
                )
            )
            plan.append(
                Step("Get your first key", [str(key_file_path(ctx.system))], _step_wait_key)
            )
    if any(a in ("python", "js") for a in g.agents):
        plan.append(
            Step(
                "Save the connection",
                [f"{connection_file(ctx.system)} (only you can read it)"],
                _step_save_connection,
            )
        )
    for kind in g.agents:
        if kind == "hermes":
            plan.append(
                Step(
                    "Connect Hermes",
                    [
                        "install the plugin if it is missing",
                        "hermes config set plugins.agentmetrics.endpoint and api_key",
                    ],
                    _step_hermes,
                )
            )
        elif kind == "openclaw":
            plan.append(
                Step(
                    "Connect OpenClaw",
                    ["install the plugin if it is missing", f"edit {f.openclaw.config}"],
                    _step_openclaw,
                )
            )
        elif kind == "python":
            plan.append(
                Step(
                    "Connect the Python project",
                    [f"pip install {o.sdk_spec}"],
                    _step_python_project,
                )
            )
        elif kind == "js":
            plan.append(
                Step(
                    "Connect the JavaScript project",
                    [f"{f.project.node_manager or 'npm'} add {o.npm_spec}"],
                    _step_js_project,
                )
            )
        elif kind == "otel":
            plan.append(
                Step(
                    "Show the OpenTelemetry settings", ["make a key that can only send"], _step_otel
                )
            )
    if g.mcp:
        plan.append(
            Step(
                "Let agents read AgentMetrics (MCP)",
                [
                    "make a key that can only read",
                    "add it to Hermes or OpenClaw, or show the settings",
                ],
                _step_mcp,
            )
        )
    if g.agents or g.server:
        plan.append(Step("Check that runs arrive", ["send one test run"], _step_verify_send))
    if g.mcp:
        plan.append(Step("Check the MCP address", [f"{ctx.url}/mcp"], _step_verify_mcp))
    return plan


# ---- running ---------------------------------------------------------------------------------


def run(options: Options, system: System) -> int:
    try:
        return _run(options, system)
    except SetupError as exc:
        system.say()
        system.say(f"Stopped: {exc}")
        return 2


def _run(options: Options, system: System) -> int:
    directory = Path(options.project_dir) if options.project_dir else None
    facts = gather(system, options.url, options.port, directory)
    system.say("AgentMetrics setup")
    for line in _describe(facts):
        system.say("  " + line)
    goals = decide(system, options, facts)
    ctx = Ctx(system, options, facts, goals)
    plan = build_plan(ctx)
    if not plan:
        system.say()
        system.say("Nothing to do. Everything you asked for is already set up.")
        return 0
    system.say()
    system.say("This would:" if options.dry_run else "This will:")
    for i, step in enumerate(plan, 1):
        system.say(f"  {i}. {step.title}")
        if options.dry_run or not system.interactive or options.yes:
            for detail in step.details:
                system.say(f"       {detail}")
    if options.dry_run:
        return 0
    if system.interactive and not options.yes and not system.confirm("Go ahead?", True):
        system.say("Nothing was changed.")
        return 0
    system.say()
    for step in plan:
        if step.slow:
            system.say(f"  ... {step.title} ({step.slow})")
        result = step.run(ctx)
        system.say(f"  - {step.title}: {result}" if result else f"  ok {step.title}")
    _summary(ctx)
    return 0


def _summary(ctx: Ctx) -> None:
    say = ctx.system.say
    say()
    say("Done.")
    if ctx.changed:
        say("Changed:")
        for line in ctx.changed:
            say(f"  {line}")
    if ctx.minted:
        say("Keys made, each able to do one thing: " + ", ".join(ctx.minted))
    if ctx.mcp_tools is not None:
        say(f"MCP is working: {ctx.mcp_tools} tools found.")
    for warning in ctx.warnings:
        say(f"Note: {warning}")
    for note in ctx.notes:
        say(note if "\n" in note else f"Next: {note}")
    if ctx.goals.server:
        say(f"Dashboard: {ctx.url}")

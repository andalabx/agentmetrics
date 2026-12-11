# What setup can tell about this machine without asking. Each probe is quick and harmless.

from __future__ import annotations

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from agentmetrics.connection import DEFAULT_URL, connection_path, load_connection
from agentmetrics.setup.system import System

# The server needs this Python or newer. The SDK itself runs on older ones.
SERVER_PYTHON = (3, 11)

_LIBS = (
    "openai",
    "anthropic",
    "langchain",
    "llama-index",
    "llama_index",
    "litellm",
    "crewai",
    "autogen",
)


@dataclass
class ServerFacts:
    url: str
    up: bool = False
    is_agentmetrics: bool = False
    local: bool = True


@dataclass
class HermesFacts:
    home: Path
    cli: str | None = None
    present: bool = False
    plugin_installed: bool = False
    plugin_enabled: bool = False
    plugin_has_key: bool = False
    plugin_endpoint: str | None = None
    plugin_key: str | None = None
    mcp_configured: bool = False


@dataclass
class OpenClawFacts:
    cli: str | None = None
    config: Path | None = None
    present: bool = False
    entry_has_key: bool = False
    entry_key: str | None = None
    entry_endpoint: str | None = None


@dataclass
class ProjectFacts:
    directory: Path
    python: bool = False
    node: bool = False
    libs: list[str] = field(default_factory=list)
    venv: Path | None = None
    node_manager: str | None = None


@dataclass
class Facts:
    platform: str
    wsl: bool
    python_current: tuple[int, int]
    python_for_server: str | None
    docker_compose: bool
    compose_file: Path | None
    node: bool
    server: ServerFacts
    connection: dict[str, str]
    connection_source: str | None
    key_file: Path | None
    hermes: HermesFacts
    openclaw: OpenClawFacts
    project: ProjectFacts


def is_local(url: str) -> bool:
    try:
        host = (urlparse(url if "//" in url else "//" + url).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


def data_dir(system: System) -> Path:
    if system.platform == "win32":
        return (
            Path(system.env.get("APPDATA") or system.home / "AppData" / "Roaming") / "agentmetrics"
        )
    if system.platform == "darwin":
        return system.home / "Library" / "Application Support" / "agentmetrics"
    return (
        Path(system.env.get("XDG_DATA_HOME") or system.home / ".local" / "share") / "agentmetrics"
    )


def key_file_path(system: System) -> Path:
    override = system.env.get("AGENTMETRICS_KEY_FILE")
    if override:
        return Path(override).expanduser()
    return system.home / ".config" / "agentmetrics" / "initial_api_key"


def connection_file(system: System) -> Path:
    return connection_path(system.env, system.home, system.platform)


# The address to work with, what is already saved, and where that came from.
def target_url(
    system: System, url: str | None, port: int
) -> tuple[str, dict[str, str], str | None]:
    saved = load_connection(connection_file(system))
    if url:
        return url.rstrip("/"), saved, "the --url flag"
    if system.env.get("AGENTMETRICS_URL"):
        return system.env["AGENTMETRICS_URL"].rstrip("/"), saved, "AGENTMETRICS_URL"
    if saved.get("url"):
        return saved["url"].rstrip("/"), saved, "the saved connection"
    return (DEFAULT_URL if port == 8099 else f"http://localhost:{port}"), saved, None


def probe_server(system: System, url: str) -> ServerFacts:
    health = system.http("GET", url + "/health", timeout=2.0)
    up = health.status == 200
    is_am = False
    if up:
        me = system.http("GET", url + "/v1/auth/me", timeout=2.0)
        is_am = me.status in (200, 401, 403)
    return ServerFacts(url=url, up=up, is_agentmetrics=up and is_am, local=is_local(url))


# A newer Python for the server: this one, or another on the machine.
def find_server_python(system: System) -> str | None:
    if system.python_version >= SERVER_PYTHON:
        return system.python_exe
    names = ["python3.14", "python3.13", "python3.12", "python3.11", "python3", "python"]
    for name in names:
        path = system.which(name)
        if not path:
            continue
        done = system.run(
            [path, "-c", "import sys;print(sys.version_info[0], sys.version_info[1])"], timeout=10
        )
        parts = done.out.split()
        if done.code == 0 and len(parts) == 2 and (int(parts[0]), int(parts[1])) >= SERVER_PYTHON:
            return path
    if system.platform == "win32" and system.which("py"):
        done = system.run(
            ["py", "-3", "-c", "import sys;print(sys.version_info[0], sys.version_info[1])"],
            timeout=10,
        )
        parts = done.out.split()
        if done.code == 0 and len(parts) == 2 and (int(parts[0]), int(parts[1])) >= SERVER_PYTHON:
            return "py"
    return None


def has_docker_compose(system: System) -> bool:
    if not system.which("docker"):
        return False
    return system.run(["docker", "compose", "version"], timeout=8).code == 0


def is_wsl(system: System) -> bool:
    if system.platform != "linux":
        return False
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


# The lines of a top-level YAML section, without the heading.
def _section(text: str, name: str) -> list[str]:
    lines = text.splitlines()
    out: list[str] = []
    inside = False
    for line in lines:
        if re.match(rf"^{re.escape(name)}:\s*$", line):
            inside = True
            continue
        if inside:
            if line and not line[0].isspace() and not line.startswith("#"):
                break
            out.append(line)
    return out


def hermes_facts(system: System) -> HermesFacts:
    home = Path(system.env.get("HERMES_HOME") or system.home / ".hermes")
    facts = HermesFacts(home=home, cli=system.which("hermes"))
    config = home / "config.yaml"
    facts.present = config.is_file() or (facts.cli is not None and home.is_dir())
    facts.plugin_installed = (home / "plugins" / "agentmetrics" / "plugin.yaml").is_file()
    facts.plugin_key = hermes_plugin_key(home)
    facts.plugin_has_key = facts.plugin_key is not None
    if not config.is_file():
        return facts
    try:
        text = config.read_text(encoding="utf-8")
    except OSError:
        return facts
    plugins = _section(text, "plugins")
    facts.plugin_enabled = any(re.match(r"^\s*-\s*agentmetrics\s*$", line) for line in plugins)
    in_block = False
    for line in plugins:
        if re.match(r"^  agentmetrics:\s*$", line):
            in_block = True
            continue
        if in_block:
            if re.match(r"^  \S", line):
                break
            endpoint = re.match(r"^\s+endpoint:\s*(\S+)", line)
            if endpoint:
                facts.plugin_endpoint = endpoint.group(1).strip("\"'")
    mcp = _section(text, "mcp_servers")
    facts.mcp_configured = any(re.match(r"^  agentmetrics:\s*$", line) for line in mcp)
    return facts


# The plugin reads its key only from Hermes's .env, never from config.yaml.
def hermes_plugin_key(home: Path) -> str | None:
    try:
        lines = (home / ".env").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        match = re.match(r"^AGENTMETRICS_API_KEY=(.*)$", line)
        if match and match.group(1).strip().strip("\"'"):
            return match.group(1).strip().strip("\"'")
    return None


def openclaw_facts(system: System) -> OpenClawFacts:
    config = Path(system.env.get("OPENCLAW_CONFIG") or system.home / ".openclaw" / "openclaw.json")
    facts = OpenClawFacts(cli=system.which("openclaw"), config=config)
    facts.present = config.is_file() or facts.cli is not None
    if config.is_file():
        try:
            data: Any = json.loads(config.read_text(encoding="utf-8"))
            entry = data.get("plugins", {}).get("entries", {}).get("agentmetrics", {})
            cfg = entry.get("config", {})
            facts.entry_key = cfg.get("apiKey") or None
            facts.entry_has_key = bool(facts.entry_key)
            facts.entry_endpoint = cfg.get("endpoint") or None
        except (OSError, ValueError, AttributeError):
            pass
    return facts


def project_facts(system: System, directory: Path) -> ProjectFacts:
    facts = ProjectFacts(directory=directory)
    package = directory / "package.json"
    if package.is_file():
        facts.node = True
        try:
            data = json.loads(package.read_text(encoding="utf-8"))
            names = list((data.get("dependencies") or {}).keys()) + list(
                (data.get("devDependencies") or {}).keys()
            )
            facts.libs += [n for n in names if any(lib in n for lib in _LIBS)]
        except (OSError, ValueError, AttributeError):
            pass
        for lock, manager in (
            ("pnpm-lock.yaml", "pnpm"),
            ("yarn.lock", "yarn"),
            ("bun.lockb", "bun"),
            ("package-lock.json", "npm"),
        ):
            if (directory / lock).exists():
                facts.node_manager = manager
                break
        facts.node_manager = facts.node_manager or "npm"
    for name in ("requirements.txt", "pyproject.toml", "Pipfile"):
        file = directory / name
        if file.is_file():
            facts.python = True
            try:
                text = file.read_text(encoding="utf-8").lower()
                facts.libs += [lib for lib in _LIBS if lib in text]
            except OSError:
                pass
    if not facts.python and any(directory.glob("*.py")):
        facts.python = True
    facts.libs = sorted(set(facts.libs))
    venv = system.env.get("VIRTUAL_ENV")
    for candidate in ([Path(venv)] if venv else []) + [directory / ".venv", directory / "venv"]:
        exe = (
            candidate
            / ("Scripts" if system.platform == "win32" else "bin")
            / ("python.exe" if system.platform == "win32" else "python")
        )
        if exe.exists():
            facts.venv = candidate
            break
    return facts


def gather(system: System, url: str | None, port: int, directory: Path | None) -> Facts:
    target, saved, source = target_url(system, url, port)
    project_dir = directory or system.cwd
    jobs: dict[str, Callable[[], Any]] = {
        "server": lambda: probe_server(system, target),
        "python": lambda: find_server_python(system),
        "docker": lambda: has_docker_compose(system),
    }
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {name: pool.submit(job) for name, job in jobs.items()}
        results = {name: f.result() for name, f in futures.items()}
    compose = next(
        (
            p
            for p in (
                project_dir / "docker-compose.yml",
                project_dir / "compose.yml",
                project_dir / "docker-compose.yaml",
            )
            if p.is_file()
        ),
        None,
    )
    key_file = key_file_path(system)
    return Facts(
        platform=system.platform,
        wsl=is_wsl(system),
        python_current=system.python_version,
        python_for_server=results["python"],
        docker_compose=bool(results["docker"]),
        compose_file=compose,
        node=bool(system.which("node")),
        server=results["server"],
        connection=saved,
        connection_source=source,
        key_file=key_file if key_file.is_file() else None,
        hermes=hermes_facts(system),
        openclaw=openclaw_facts(system),
        project=project_facts(system, project_dir),
    )

# agentmetrics CLI

from __future__ import annotations

import shutil
import subprocess
import sys
from typing import TYPE_CHECKING
from urllib.parse import urlparse

if TYPE_CHECKING:
    import argparse


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        prog="agentmetrics",
        description="AgentMetrics - AI agent observability",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    sub.add_parser("dashboard", help="Start the server and open the dashboard")
    sub.add_parser("start", help="Alias for dashboard")

    p_install = sub.add_parser(
        "install",
        help="Install as OS service — auto-starts on boot, restarts on crash",
    )
    p_install.add_argument("--port", default=8099, type=int, help="Port to bind (default: 8099)")
    p_install.add_argument(
        "--db",
        default=None,
        metavar="URL",
        help="Database URL (default: SQLite in user data directory)",
    )

    sub.add_parser("uninstall", help="Remove the installed OS service")
    sub.add_parser("stop", help="Stop the installed service")
    sub.add_parser("restart", help="Restart the installed service")

    p_status = sub.add_parser("status", help="Show service state and HTTP health check")
    p_status.add_argument("--port", default=8099, type=int)

    p_setup = sub.add_parser("setup", help="Set up the server, connect agents, and wire MCP")
    p_setup.add_argument(
        "-y", "--yes", action="store_true", help="Do not ask; use what is detected and the flags"
    )
    p_setup.add_argument("--dry-run", action="store_true", help="Show the plan and change nothing")
    p_setup.add_argument(
        "--server", dest="server", action="store_true", default=None, help="Run the server here"
    )
    p_setup.add_argument(
        "--no-server", dest="server", action="store_false", help="Do not run a server here"
    )
    p_setup.add_argument(
        "--agent",
        action="append",
        default=[],
        choices=["hermes", "openclaw", "python", "js", "otel", "none"],
    )
    p_setup.add_argument(
        "--mcp", dest="mcp", action="store_true", default=None, help="Let agents read AgentMetrics"
    )
    p_setup.add_argument("--no-mcp", dest="mcp", action="store_false")
    p_setup.add_argument("--url", default=None, help="Address of an existing server")
    p_setup.add_argument("--key", default=None, help="Main key of that server")
    p_setup.add_argument("--port", default=8099, type=int)
    p_setup.add_argument(
        "--no-service", action="store_true", help="Run in the background, not as a service"
    )
    p_setup.add_argument("--docker", dest="docker", action="store_true", default=None)
    p_setup.add_argument("--no-docker", dest="docker", action="store_false")
    p_setup.add_argument("--server-spec", default=None, help="What to pip install for the server")
    p_setup.add_argument("--sdk-spec", default=None, help="What to pip install for the Python SDK")
    p_setup.add_argument("--npm-spec", default=None, help="What to npm install for the JS SDK")
    p_setup.add_argument("--hermes-src", default=None, help="Local Hermes plugin folder")
    p_setup.add_argument("--openclaw-src", default=None, help="Local OpenClaw plugin package")
    p_setup.add_argument("--project-dir", default=None, help="The agent project (default: here)")

    args = parser.parse_args()

    if args.command == "setup":
        sys.exit(_run_setup(args))

    if args.command is None:
        parser.print_help()
        return

    if args.command in ("dashboard", "start"):
        _start_dashboard()
        return

    # All service management commands require agentmetrics-server to be installed
    _require_server(args.command)

    from agentmetrics.daemon import install, restart, status, stop, uninstall

    if args.command == "install":
        install(port=args.port, db_url=args.db or "")
    elif args.command == "uninstall":
        uninstall()
    elif args.command == "stop":
        stop()
    elif args.command == "restart":
        restart()
    elif args.command == "status":
        status(port=args.port)


def _run_setup(args: argparse.Namespace) -> int:
    import os

    from agentmetrics.setup.system import System
    from agentmetrics.setup.wizard import Options, run

    def pick(value: str | None, env: str, default: str) -> str:
        return value or os.environ.get(env) or default

    options = Options(
        yes=args.yes,
        dry_run=args.dry_run,
        server=args.server,
        agents=list(args.agent),
        mcp=args.mcp,
        url=args.url,
        key=args.key or os.environ.get("AGENTMETRICS_SETUP_KEY"),
        port=args.port,
        service=not args.no_service,
        docker=args.docker,
        server_spec=pick(args.server_spec, "AGENTMETRICS_SETUP_SERVER_SPEC", "agentmetrics-server"),
        sdk_spec=pick(args.sdk_spec, "AGENTMETRICS_SETUP_SDK_SPEC", "agentmetrics"),
        npm_spec=pick(args.npm_spec, "AGENTMETRICS_SETUP_NPM_SPEC", "agentmetrics"),
        hermes_src=args.hermes_src or os.environ.get("AGENTMETRICS_SETUP_HERMES_SRC"),
        openclaw_src=args.openclaw_src or os.environ.get("AGENTMETRICS_SETUP_OPENCLAW_SRC"),
        project_dir=args.project_dir,
    )
    return run(options, System())


def _has_server() -> bool:
    return shutil.which("agentmetrics-server") is not None


def _require_server(command: str) -> None:
    if not _has_server():
        print(f"'agentmetrics {command}' requires the server package.")
        print("  pip install agentmetrics-server")
        sys.exit(1)


# Try Docker Compose first, then fall back to agentmetrics-server.
def _start_dashboard() -> None:
    if _has_docker_compose():
        root = _repo_root()
        if root:
            print("Starting AgentMetrics with Docker Compose...")
            result = subprocess.run(["docker", "compose", "up"], cwd=root)
            sys.exit(result.returncode)

    if not _has_server():
        print("Installing agentmetrics-server...")
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "agentmetrics-server"],
            check=True,
        )

    print("Starting AgentMetrics...")
    print("  API      : http://localhost:8099")
    print("  Dashboard: http://localhost:8099  (if bundled)")
    print("  Docs     : http://localhost:8099/docs")
    print("  Press Ctrl+C to stop\n")
    result = subprocess.run(["agentmetrics-server", "--open"])
    sys.exit(result.returncode)


def _validate_api_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise SystemExit(f"Invalid API URL: must start with http:// or https://. Got: {url!r}")
    if not parsed.netloc:
        raise SystemExit(f"Invalid API URL: missing host. Got: {url!r}")
    return url


def _has_docker_compose() -> bool:
    try:
        subprocess.run(
            ["docker", "compose", "version"],
            capture_output=True,
            check=True,
        )
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False


def _repo_root() -> str | None:
    import os

    current = os.path.dirname(os.path.abspath(__file__))
    for _ in range(10):
        if os.path.exists(os.path.join(current, "docker-compose.yml")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return None


if __name__ == "__main__":
    main()

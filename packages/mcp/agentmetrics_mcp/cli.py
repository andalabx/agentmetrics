import argparse
import logging
import sys

from agentmetrics_mcp import __version__
from agentmetrics_mcp.client import Client
from agentmetrics_mcp.config import ALL_TOOLSETS, ConfigError, load
from agentmetrics_mcp.errors import CODES
from agentmetrics_mcp.server import build_server, check_key


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="agentmetrics-mcp",
        description="A read-only MCP server for AgentMetrics. Settings also come from "
        "AGENTMETRICS_URL, AGENTMETRICS_API_KEY or AGENTMETRICS_API_KEY_FILE, "
        "AGENTMETRICS_MCP_TOOLSETS, AGENTMETRICS_MCP_MAX_ROWS and AGENTMETRICS_MCP_INCLUDE_CONTENT.",
    )
    p.add_argument("--url", help="AgentMetrics address (default http://localhost:8099)")
    p.add_argument("--toolsets", help=f"comma-separated: {', '.join(ALL_TOOLSETS)}")
    p.add_argument("--max-rows", type=int, help="rows per list result (default 25, at most 100)")
    p.add_argument(
        "--include-content",
        action="store_true",
        help="also return run metadata that may hold captured content",
    )
    p.add_argument(
        "--allow-write-key", action="store_true", help="accept a key that can do more than read"
    )
    p.add_argument(
        "--check", action="store_true", help="test the connection and the key, then exit"
    )
    p.add_argument("--version", action="version", version=f"agentmetrics-mcp {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    # Logs record what ran, not what was asked, so the HTTP library stays quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        settings = load(
            url=args.url,
            toolsets=args.toolsets,
            max_rows=args.max_rows,
            include_content=args.include_content,
            allow_write_key=args.allow_write_key,
        )
        client = Client(settings.url, settings.api_key)
        scope = check_key(client, settings)
    except ConfigError as exc:
        print(f"agentmetrics-mcp: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        # A tool error carries one of our codes and a plain sentence, never the key.
        message = str(exc)
        if not any(message.startswith(code) for code in CODES):
            message = "upstream: could not check the connection."
        print(f"agentmetrics-mcp: {message}", file=sys.stderr)
        return 2
    server = build_server(settings, client)
    if args.check:
        print(
            f"Connected to {settings.url}. Key scope: {scope}. Toolsets: {', '.join(settings.toolsets)}."
        )
        return 0
    server.run("stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

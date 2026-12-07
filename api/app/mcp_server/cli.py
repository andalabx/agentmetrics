import argparse
import logging
import sys

from app.mcp_server import __version__
from app.mcp_server.client import Client
from app.mcp_server.config import ALL_TOOLSETS, DEFAULT_URL, ConfigError, load, load_for_http
from app.mcp_server.errors import CODES
from app.mcp_server.server import build_server, check_key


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
    p.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="stdio (default), or streamable-http to serve at a URL on its own",
    )
    p.add_argument("--host", default="127.0.0.1", help="with streamable-http: address to listen on")
    p.add_argument("--port", type=int, default=8200, help="with streamable-http: port to listen on")
    p.add_argument("--version", action="version", version=f"agentmetrics-mcp {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.transport == "streamable-http":
        return _serve_http(args)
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


# Serve at a URL on its own. Most people do not need this: AgentMetrics serves the same thing at
# /mcp on its own address.
def _serve_http(args: argparse.Namespace) -> int:
    import os

    import uvicorn

    from app.mcp_server.http import McpHttp, standalone_app

    try:
        settings = load_for_http(
            toolsets=args.toolsets, max_rows=args.max_rows, include_content=args.include_content
        )
    except ConfigError as exc:
        print(f"agentmetrics-mcp: {exc}", file=sys.stderr)
        return 2
    base = (args.url or os.environ.get("AGENTMETRICS_URL") or DEFAULT_URL).rstrip("/")
    app = standalone_app(McpHttp(settings, base_url=base))
    print(
        f"Serving MCP at http://{args.host}:{args.port}/mcp for {base}. Send a read-only access key in an Authorization: Bearer header.",
        file=sys.stderr,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0

# What a tool says when it cannot answer. One code and one plain sentence, never a stack trace and
# never the key.

from mcp.server.mcpserver.exceptions import ToolError

CODES = ("invalid_argument", "not_found", "auth", "rate_limited", "upstream")


def fail(code: str, message: str) -> ToolError:
    return ToolError(f"{code}: {message}")

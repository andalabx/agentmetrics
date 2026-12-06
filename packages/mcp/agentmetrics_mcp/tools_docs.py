# The docs toolset: what AgentMetrics is and how to use it, from the docs bundled with the package.

from typing import Any

from mcp.server import MCPServer

from agentmetrics_mcp.context import Context, read_tool
from agentmetrics_mcp.errors import fail
from agentmetrics_mcp.glossary import GLOSSARY
from agentmetrics_mcp.text import as_of


def register(mcp: MCPServer, ctx: Context) -> None:
    tool = read_tool(mcp, untrusted=False)

    @tool
    def search_docs(query: str, limit: int = 5) -> dict[str, Any]:
        """Search the AgentMetrics docs. Returns the pages and passages that match, for questions such as how to add a Slack channel or why an alert did not fire."""
        if not query.strip():
            raise fail("invalid_argument", "Say what to look for.")
        hits = ctx.docs.search(query, max(1, min(limit, 10)))
        return {
            "as_of": as_of(),
            "query": query.strip()[:200],
            "results": hits,
            "note": None if hits else "Nothing matched. Try other words, or call list_docs.",
        }

    @tool
    def get_doc(name: str) -> dict[str, Any]:
        """A whole docs page. Names come from list_docs, for example alerts, self-hosting or integrations/hermes."""
        text = ctx.docs.get(name)
        if text is None:
            raise fail(
                "not_found", "There is no docs page with that name. Call list_docs to see them."
            )
        return {"as_of": as_of(), "name": name.strip().strip("/"), "text": text}

    @tool
    def list_docs() -> dict[str, Any]:
        """The docs pages that exist, with their titles."""
        return {
            "as_of": as_of(),
            "items": [{"name": n, "title": ctx.docs.title(n)} for n in ctx.docs.names()],
        }

    @tool
    def explain_metric(metric: str) -> dict[str, Any]:
        """What a metric means and in what unit, for example error_rate, latency_p95, cost_usd or price_status."""
        key = metric.strip().lower().replace(" ", "_").replace("-", "_")
        entry = GLOSSARY.get(key)
        if entry is None:
            raise fail(
                "not_found", f"No glossary entry for that. Known: {', '.join(sorted(GLOSSARY))}."
            )
        return {"as_of": as_of(), "metric": key, **entry}

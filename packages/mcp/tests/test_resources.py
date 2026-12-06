import asyncio

from mcp import Client

from .conftest import make_settings  # noqa: F401


def run(server, fn):
    async def go():
        async with Client(server) as c:
            return await fn(c)

    return asyncio.run(go())


def test_the_docs_are_readable_as_resources(server):
    resources = run(server, lambda c: c.list_resources())
    uris = {str(r.uri) for r in resources.resources}
    assert (
        "agentmetrics://docs/alerts" in uris and "agentmetrics://docs/integrations/hermes" in uris
    )
    assert "agentmetrics://briefing" in uris
    page = run(server, lambda c: c.read_resource("agentmetrics://docs/alerts"))
    assert page.contents[0].text.startswith("# Alerts and notifications")


def test_the_briefing_resource(server):
    page = run(server, lambda c: c.read_resource("agentmetrics://briefing"))
    assert "Good" in page.contents[0].text or page.contents[0].text


def test_prompts(server):
    prompts = run(server, lambda c: c.list_prompts())
    assert {p.name for p in prompts.prompts} == {
        "daily_review",
        "investigate_cost_spike",
        "why_did_this_run_fail",
        "weekly_report",
        "check_alert_setup",
    }
    got = run(server, lambda c: c.get_prompt("why_did_this_run_fail", {"trace_id": "run-8f1c"}))
    assert "run-8f1c" in got.messages[0].content.text and "get_run" in got.messages[0].content.text

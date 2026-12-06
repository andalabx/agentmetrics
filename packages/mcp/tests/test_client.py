import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from agentmetrics_mcp.client import Client, seg

from .conftest import KEY, FakeApi


def make(api, **kw):
    return Client("http://agentmetrics.test", KEY, transport=httpx.MockTransport(api), **kw)


def test_it_only_ever_sends_get(api):
    client = make(api)
    client.get("/v1/agents")
    client.get("/v1/runs", {"limit": 5})
    assert {r.method for r in api.requests} == {"GET"}


@pytest.mark.parametrize(
    "path",
    [
        "/v1/auth/rotate-key",
        "/v1/keys",
        "/v1/channels/abc/test",
        "/v1/alerts/abc",
        "/v1/events",
        "/v1/heartbeat",
        "/v1/activity/live",
        "/v1/agents/a/b/c",
        "//evil.example/v1/agents",
        "/v1/agents/../keys",
    ],
)
def test_a_path_outside_the_list_is_never_sent(api, path):
    client = make(api)
    with pytest.raises(ToolError):
        client.get(path)
    assert api.requests == []


def test_the_key_is_sent_as_a_header_not_in_the_address(api):
    client = make(api)
    client.get("/v1/agents")
    request = api.requests[0]
    assert request.headers["x-api-key"] == KEY
    assert KEY not in str(request.url)


def test_a_value_is_one_path_segment():
    assert seg("a/b") == "a%2Fb"
    assert seg("../keys") == "..%2Fkeys"


def test_the_same_question_twice_asks_once(api):
    client = make(api)
    client.get("/v1/agents")
    client.get("/v1/agents")
    assert len(api.requests) == 1


def test_a_chatty_caller_is_slowed_down(api):
    client = make(api, per_minute=3)
    for i in range(3):
        client.get("/v1/runs", {"offset": i})
    with pytest.raises(ToolError, match="rate_limited"):
        client.get("/v1/runs", {"offset": 99})


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "auth"),
        (403, "auth"),
        (404, "not_found"),
        (429, "rate_limited"),
        (422, "invalid_argument"),
        (500, "upstream"),
    ],
)
def test_each_failure_has_a_code_and_never_shows_the_key(api, status, code):
    api.status["/v1/agents"] = status
    client = make(api)
    with pytest.raises(ToolError) as caught:
        client.get("/v1/agents")
    assert str(caught.value).startswith(code)
    assert KEY not in str(caught.value)


def test_a_server_that_is_down_is_an_upstream_error():
    def refuse(request):
        raise httpx.ConnectError("boom " + KEY)

    client = Client("http://agentmetrics.test", KEY, transport=httpx.MockTransport(refuse))
    with pytest.raises(ToolError) as caught:
        client.get("/v1/agents")
    assert str(caught.value).startswith("upstream")
    assert KEY not in str(caught.value)


def test_a_refused_key_says_how_to_fix_it(api):
    api.status["/v1/agents"] = 401
    with pytest.raises(ToolError) as caught:
        make(api).get("/v1/agents")
    assert "Create a read-only key in the dashboard" in str(caught.value)


def test_an_unused_fake_is_not_a_fake(api: FakeApi):
    assert api.requests == []

# Serving the MCP server at a URL, such as http://localhost:8099/mcp, so an agent only needs the
# address and a key. Every request carries its own read-only access key, in an
# `Authorization: Bearer am_read_...` or `X-API-Key` header. The key is checked once, then used
# for the reads that request makes, so AgentMetrics still enforces what the key may do.

import contextlib
import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from contextvars import ContextVar
from typing import Any

import anyio
import httpx
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Route

from app.mcp_server.client import Client
from app.mcp_server.config import Settings
from app.mcp_server.docs_store import DocsStore
from app.mcp_server.errors import fail
from app.mcp_server.server import build_server

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]

_key: ContextVar[str | None] = ContextVar("app.mcp_server_key", default=None)
_base: ContextVar[str | None] = ContextVar("app.mcp_server_base", default=None)

_MAX_CLIENTS = 64
_SCOPE_CACHE_SECONDS = 60.0
HELP = (
    "Send a read-only access key in an Authorization: Bearer header. "
    "Make one in the dashboard under Account, Access keys."
)


# Reads for whichever key the current request brought. Each key gets its own client, with its own
# rate limit, and a few are kept for reuse.
class KeyedClient:
    def __init__(self, base_url: str | None = None, transport: httpx.BaseTransport | None = None):
        self._base_url = base_url
        self._transport = transport
        self._clients: OrderedDict[tuple[str, str], Client] = OrderedDict()
        self._lock = threading.Lock()

    def _client(self) -> Client:
        key, base = _key.get(), self._base_url or _base.get()
        if not key or not base:
            raise fail("auth", HELP)
        with self._lock:
            found = self._clients.get((base, key))
            if found is None:
                found = Client(base, key, transport=self._transport)
                self._clients[(base, key)] = found
                while len(self._clients) > _MAX_CLIENTS:
                    self._clients.popitem(last=False)[1].close()
            self._clients.move_to_end((base, key))
            return found

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._client().get(path, params)


def _header(scope: Scope, name: bytes) -> str | None:
    for k, v in scope.get("headers") or []:
        if k.lower() == name:
            return str(v.decode("latin-1")).strip()
    return None


def read_key(scope: Scope) -> str | None:
    auth = _header(scope, b"authorization")
    if auth and auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return _header(scope, b"x-api-key") or None


async def _reply(send: Send, status: int, message: str) -> None:
    body = json.dumps({"error": message}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


# The door in front of the MCP app: no key, or a key that can do more than read, is turned away.
class Gate:
    def __init__(
        self,
        current: Callable[[], Callable[[Scope, Receive, Send], Awaitable[None]] | None],
        base_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self._current = current
        self._base_url = base_url
        self._transport = transport
        self._seen: dict[str, tuple[float, str]] = {}

    def _scope_of(self, base: str, key: str) -> str:
        fingerprint = hashlib.sha256(f"{base}\0{key}".encode()).hexdigest()
        cached = self._seen.get(fingerprint)
        if cached and time.monotonic() - cached[0] < _SCOPE_CACHE_SECONDS:
            return cached[1]
        client = Client(base, key, transport=self._transport)
        try:
            scope = str(client.get("/v1/auth/me").get("scope", "admin"))
        finally:
            client.close()
        if len(self._seen) > 500:
            self._seen.clear()
        self._seen[fingerprint] = (time.monotonic(), scope)
        return scope

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        app = self._current()
        if scope["type"] != "http":
            if app is not None:
                await app(scope, receive, send)
            return
        if app is None:
            await _reply(send, 503, "The MCP server is not running.")
            return
        key = read_key(scope)
        if key is None:
            await _reply(send, 401, f"No key. {HELP}")
            return
        server = scope.get("server")
        base = self._base_url or (f"http://127.0.0.1:{server[1]}" if server and server[1] else None)
        if base is None:
            await _reply(send, 500, "The server cannot tell where AgentMetrics is.")
            return
        try:
            level = await anyio.to_thread.run_sync(self._scope_of, base, key)
        except Exception as exc:
            text = str(exc)
            if text.startswith("auth"):
                await _reply(send, 401, "This key was refused. " + HELP)
            else:
                await _reply(send, 502, "AgentMetrics did not answer.")
            return
        if level != "read":
            await _reply(
                send,
                403,
                f"This key has the {level} scope. Use a read-only access key. "
                "Make one in the dashboard under Account, Access keys.",
            )
            return
        scope = {**scope, "path": (scope.get("path") or "/").rstrip("/") or "/"}
        tokens = (_key.set(key), _base.set(base))
        try:
            await app(scope, receive, send)
        finally:
            _key.reset(tokens[0])
            _base.reset(tokens[1])


class McpHttp:
    """The MCP app behind its gate, and the lifespan whoever hosts it must run."""

    def __init__(
        self,
        settings: Settings,
        base_url: str | None = None,
        docs: DocsStore | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self._settings = settings
        self._docs = docs
        self._keyed = KeyedClient(base_url, transport)
        self._inner: Starlette | None = None
        self.app = Gate(lambda: self._inner, base_url, transport)

    # A fresh MCP app for each run, because its session manager can only be started once.
    def _build(self) -> Starlette:
        server = build_server(self._settings, self._keyed, self._docs)
        # A key is required on every request, so the host check that guards open local servers
        # against DNS rebinding is switched off: it would also refuse any address but localhost.
        return server.streamable_http_app(
            streamable_http_path="/mcp",
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )

    @contextlib.asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        inner = self._build()
        async with inner.router.lifespan_context(inner):
            self._inner = inner
            try:
                yield
            finally:
                self._inner = None


# A small app that serves only /mcp, for running this server on its own.
def standalone_app(mcp_http: McpHttp) -> Starlette:
    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with mcp_http.lifespan():
            yield

    routes = [
        Route("/mcp", mcp_http.app, methods=["GET", "POST", "DELETE", "OPTIONS"]),
        Route("/mcp/", mcp_http.app, methods=["GET", "POST", "DELETE", "OPTIONS"]),
    ]
    return Starlette(routes=routes, lifespan=lifespan)

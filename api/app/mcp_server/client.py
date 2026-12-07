# The only way this server talks to AgentMetrics. It sends GET requests to a fixed list of paths
# and nothing else, so a bug anywhere above cannot turn into a write.

import re
import threading
import time
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from app.mcp_server.errors import fail

_SEG = r"[^/]+"
_ALLOWED = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/health$",
        r"^/v1/auth/me$",
        r"^/v1/fleet/(health|briefing)$",
        r"^/v1/agents$",
        r"^/v1/agents/names$",
        rf"^/v1/agents/{_SEG}$",
        rf"^/v1/agents/{_SEG}/(hourly|runs)$",
        r"^/v1/runs$",
        rf"^/v1/runs/{_SEG}$",
        r"^/v1/stats/(monthly|daily-cost|week-comparison|by-workflow|by-skill|by-toolset|by-host)$",
        r"^/v1/alerts$",
        r"^/v1/alerts/history$",
        r"^/v1/channels$",
        r"^/v1/recommendations$",
        rf"^/v1/recommendations/{_SEG}$",
        r"^/v1/monitoring$",
        r"^/v1/slo$",
        r"^/v1/audit-log$",
        r"^/v1/audit$",
        r"^/v1/infra/(hosts|metrics|correlation)$",
    )
)

_TIMEOUT = 20.0
_CACHE_SECONDS = 10.0
_MAX_CONCURRENT = 4
_MAX_PER_MINUTE = 120

_REFUSED = "This key was refused. Create a read-only key in the dashboard under Account."


class Reader(Protocol):
    """Anything that can read from AgentMetrics. Tools only ever ask this."""

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any: ...


def seg(value: str) -> str:
    """A value as one URL path segment."""
    return quote(str(value), safe="")


class Client:
    def __init__(
        self,
        url: str,
        api_key: str,
        transport: httpx.BaseTransport | None = None,
        per_minute: int = _MAX_PER_MINUTE,
    ) -> None:
        self._http = httpx.Client(
            base_url=url,
            headers={"X-API-Key": api_key, "Accept": "application/json"},
            timeout=_TIMEOUT,
            follow_redirects=False,
            transport=transport,
        )
        self._slots = threading.BoundedSemaphore(_MAX_CONCURRENT)
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, tuple[tuple[str, str], ...]], tuple[float, Any]] = {}
        self._calls: list[float] = []
        self._per_minute = per_minute

    def close(self) -> None:
        self._http.close()

    def _allow(self) -> None:
        now = time.monotonic()
        with self._lock:
            self._calls = [t for t in self._calls if now - t < 60]
            if len(self._calls) >= self._per_minute:
                raise fail(
                    "rate_limited",
                    "Too many calls in the last minute. Wait a little and ask again.",
                )
            self._calls.append(now)

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if not any(p.match(path) for p in _ALLOWED):
            # Only a bug in this package reaches here. It is never sent.
            raise fail("invalid_argument", "That request is not one this server makes.")
        query = {k: str(v) for k, v in (params or {}).items() if v is not None}
        cache_key = (path, tuple(sorted(query.items())))
        with self._lock:
            hit = self._cache.get(cache_key)
        if hit and time.monotonic() - hit[0] < _CACHE_SECONDS:
            return hit[1]
        self._allow()
        with self._slots:
            try:
                response = self._http.request("GET", path, params=query)
            except httpx.TimeoutException:
                raise fail("upstream", "AgentMetrics did not answer in time.") from None
            except httpx.HTTPError:
                raise fail(
                    "upstream", "Could not reach AgentMetrics. Check that the server is running."
                ) from None
        data = self._read(response)
        with self._lock:
            self._cache[cache_key] = (time.monotonic(), data)
            if len(self._cache) > 200:
                self._cache.pop(next(iter(self._cache)))
        return data

    @staticmethod
    def _read(response: httpx.Response) -> Any:
        code = response.status_code
        if code == 401:
            raise fail("auth", _REFUSED)
        if code == 403:
            raise fail("auth", "This key cannot read that. It needs the admin scope.")
        if code == 404:
            raise fail("not_found", "AgentMetrics has nothing with that id.")
        if code == 429:
            raise fail(
                "rate_limited", "AgentMetrics is limiting requests. Wait a little and ask again."
            )
        if code == 422 or code == 400:
            raise fail("invalid_argument", "AgentMetrics did not accept those arguments.")
        if code >= 400:
            raise fail("upstream", f"AgentMetrics answered with an error ({code}).")
        try:
            return response.json()
        except ValueError:
            raise fail(
                "upstream", "AgentMetrics answered with something that is not JSON."
            ) from None

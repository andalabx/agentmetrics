from __future__ import annotations

import gzip
import ipaddress
import json
import logging
import os
import random
import threading
import time
from typing import Any
from urllib.parse import urlparse

import requests

logger = logging.getLogger("agentmetrics")

# Error messages are truncated before transmission to avoid leaking sensitive
# data from exceptions (e.g. connection strings, file paths, API responses).
_MAX_ERROR_LEN = 500


def _sanitize_error(msg: str) -> str:
    if not msg:
        return msg
    return msg[:_MAX_ERROR_LEN] + ("…" if len(msg) > _MAX_ERROR_LEN else "")


_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_PRIVATE_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".lan",
    ".home.arpa",
    ".svc",
    ".cluster.local",
)


# Loopback, private-range and in-network names, where plain HTTP is a normal setup.
def _is_private_host(host: str) -> bool:
    host = host.lower().strip("[]")
    if host == "localhost" or host.endswith(_PRIVATE_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # A bare name such as "agentmetrics" is a docker/compose service or an intranet host.
        return "." not in host
    # 100.64.0.0/10 is the carrier-grade NAT range that Tailscale-style overlay networks use.
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip in _CGNAT


# Return base_url if it is safe to send telemetry and the API key to, else raise ValueError.
#
# Event payloads and the API key would travel in clear text over HTTP to a public host, and
# a mistyped or injected URL would send them anywhere, so only https is accepted for hosts
# outside the local network. AGENTMETRICS_ALLOW_INSECURE=1 or allow_insecure=True opts out.
def validate_base_url(base_url: str, allow_insecure: bool = False) -> str:
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(
            f"agentmetrics: base_url must be an http(s) URL with a host, got {base_url!r}"
        )
    if parsed.username or parsed.password:
        raise ValueError(
            "agentmetrics: base_url must not contain credentials; pass api_key instead"
        )
    insecure_ok = allow_insecure or os.environ.get("AGENTMETRICS_ALLOW_INSECURE") == "1"
    if parsed.scheme == "http" and not _is_private_host(parsed.hostname) and not insecure_ok:
        raise ValueError(
            f"agentmetrics: refusing plain HTTP to {parsed.hostname!r}, which is outside the local network; "
            "use https, or set allow_insecure=True (or AGENTMETRICS_ALLOW_INSECURE=1) to override"
        )
    return base_url


class HttpClient:
    _CB_THRESHOLD = 10
    _CB_RESET_SECONDS = 300

    def __init__(
        self, api_key: str, base_url: str, compress: bool = False, allow_insecure: bool = False
    ) -> None:
        validate_base_url(base_url, allow_insecure)
        self.api_key = api_key
        # Normalise: strip trailing slash and any /v1 suffix - versioned paths
        # are constructed explicitly below so callers can pass either form.
        self.base_url = base_url.rstrip("/").removesuffix("/v1")
        self._compress = compress
        self._pending_threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._consecutive_failures = 0
        self._circuit_open_until: float = 0.0

    def _record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self._CB_THRESHOLD:
            self._circuit_open_until = time.monotonic() + self._CB_RESET_SECONDS
            logger.warning(
                "agentmetrics: %d consecutive send failures — pausing delivery for %ds",
                self._CB_THRESHOLD,
                self._CB_RESET_SECONDS,
            )

    def _record_success(self) -> None:
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0

    # Post event in a background thread. Never blocks. Never raises.
    def fire_and_forget(self, payload: dict[str, Any]) -> None:
        if time.monotonic() < self._circuit_open_until:
            logger.debug("agentmetrics: circuit open, dropping event")
            return
        if payload.get("error"):
            payload = {**payload, "error": _sanitize_error(str(payload["error"]))}
        t = threading.Thread(target=self._post_with_retry, args=(payload,), daemon=True)
        with self._lock:
            self._pending_threads = [x for x in self._pending_threads if x.is_alive()]
            self._pending_threads.append(t)
        t.start()

    def fire_and_forget_batch(self, payloads: list[Any]) -> None:
        if time.monotonic() < self._circuit_open_until:
            logger.debug("agentmetrics: circuit open, dropping event")
            return
        sanitized = [
            {**p, "error": _sanitize_error(str(p["error"]))} if p.get("error") else p
            for p in payloads
        ]
        t = threading.Thread(target=self._post_batch_with_retry, args=(sanitized,), daemon=True)
        with self._lock:
            self._pending_threads = [x for x in self._pending_threads if x.is_alive()]
            self._pending_threads.append(t)
        t.start()

    def _build_request(self, body: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        raw = json.dumps(body).encode()
        headers: dict[str, Any] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self._compress and len(raw) > 1024:
            raw = gzip.compress(raw)
            headers["Content-Encoding"] = "gzip"
        return raw, headers

    def _post_batch_with_retry(self, payloads: list[Any], retries: int = 3) -> None:
        url = f"{self.base_url}/v1/events/batch"
        data, headers = self._build_request({"events": payloads})
        got_404 = False
        for attempt in range(retries):
            try:
                resp = requests.post(
                    url, data=data, headers=headers, timeout=10, allow_redirects=False
                )
                if resp.status_code in (200, 201):
                    self._record_success()
                    return
                if resp.status_code == 429:
                    retry_after = resp.headers.get("Retry-After")
                    wait = float(retry_after) if retry_after else _backoff(attempt)
                    logger.debug("AgentMetrics: rate limited, waiting %.1fs", wait)
                    time.sleep(wait)
                    continue
                if resp.status_code == 404:
                    logger.info(
                        "AgentMetrics: /events/batch not found — falling back to single-event endpoint. "
                        "Upgrade the AgentMetrics server to enable batching."
                    )
                    got_404 = True
                    break
                logger.debug("AgentMetrics batch: non-2xx response %s", resp.status_code)
            except Exception as exc:
                logger.debug("AgentMetrics batch: send failed (attempt %d): %s", attempt + 1, exc)
                if attempt < retries - 1:
                    time.sleep(_backoff(attempt))
        else:
            self._record_failure()
        if got_404:
            for payload in payloads:
                self._post_with_retry(payload)

    def _post_with_retry(self, payload: dict[str, Any], retries: int = 3) -> None:
        url = f"{self.base_url}/v1/events"
        data, headers = self._build_request(payload)
        for attempt in range(retries):
            try:
                resp = requests.post(
                    url, data=data, headers=headers, timeout=5, allow_redirects=False
                )
                if resp.status_code in (200, 201):
                    self._record_success()
                    return
                if resp.status_code == 429:
                    retry_after = resp.headers.get("Retry-After")
                    wait = float(retry_after) if retry_after else _backoff(attempt)
                    logger.debug("AgentMetrics: rate limited, waiting %.1fs", wait)
                    time.sleep(wait)
                    continue
                logger.debug("AgentMetrics: non-2xx response %s", resp.status_code)
            except Exception as exc:
                logger.debug("AgentMetrics: send failed (attempt %d): %s", attempt + 1, exc)
                if attempt < retries - 1:
                    time.sleep(_backoff(attempt))
        self._record_failure()

    # Tell the server this agent is alive ("running") or shutting down on purpose ("stopped").
    # One attempt, never raises: a missed heartbeat is simply followed by the next one.
    def send_heartbeat(self, agent_id: str, state: str = "running") -> bool:
        if time.monotonic() < self._circuit_open_until:
            return False
        data, headers = self._build_request({"agent_id": agent_id, "state": state})
        try:
            resp = requests.post(
                f"{self.base_url}/v1/heartbeat",
                data=data,
                headers=headers,
                timeout=5,
                allow_redirects=False,
            )
        except Exception as exc:
            logger.debug("AgentMetrics: heartbeat failed: %s", exc)
            return False
        if resp.status_code == 404:
            logger.info(
                "AgentMetrics: server has no /heartbeat; upgrade it to enable agent-down alerts."
            )
        return resp.status_code in (200, 204)

    def flush(self, timeout: float = 10.0) -> None:
        with self._lock:
            threads = list(self._pending_threads)
        for t in threads:
            t.join(timeout=timeout)
        with self._lock:
            still_alive = [t for t in self._pending_threads if t.is_alive()]
            if still_alive:
                logger.warning(
                    "agentmetrics: %d background thread(s) still running after flush timeout (%.1fs). "
                    "Events may not have been delivered.",
                    len(still_alive),
                    timeout,
                )
            self._pending_threads = still_alive


def _backoff(attempt: int, base: float = 1.0, cap: float = 16.0) -> float:
    return random.uniform(0, min(cap, base * (2**attempt)))

# Sends events to the AgentMetrics server without ever blocking the agent: hooks put events in a
# bounded queue and a background thread sends them in batches with retries. Standard library only,
# because the plugin runs inside Hermes's environment, where nothing else can be assumed installed.

from __future__ import annotations

import atexit
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from .config import Config

logger = logging.getLogger(__name__)

_BACKOFF = (1.0, 2.0, 5.0, 15.0, 30.0)
_TIMEOUT = 10.0


# A redirect would carry the API key to wherever it points, so a redirect is an error instead.
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class Transport:
    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=cfg.queue_size)
        self._stop = threading.Event()
        self._idle = threading.Condition()
        self._in_flight = 0
        self._thread: threading.Thread | None = None
        self.sent = 0
        self.dropped = 0
        self.rejected = 0

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="agentmetrics-sender", daemon=True)
        self._thread.start()
        if self._cfg.heartbeat_interval > 0:
            threading.Thread(target=self._beat, name="agentmetrics-heartbeat", daemon=True).start()
        atexit.register(self.close)

    # Queue one event without ever blocking the caller.
    def emit(self, event: dict[str, Any]) -> None:
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            self.dropped += 1
            if self.dropped == 1 or self.dropped % 100 == 0:
                logger.warning("agentmetrics: queue full, %d event(s) dropped so far", self.dropped)

    def flush(self, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        with self._idle:
            while self._queue.qsize() or self._in_flight:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._idle.wait(min(left, 0.2))
        return True

    def close(self) -> None:
        self.flush(timeout=5.0)
        already = self._stop.is_set()
        self._stop.set()
        # A clean shutdown says so, which is not an outage. A crash or kill never gets here,
        # and the server notices the silence.
        if not already and self._cfg.heartbeat_interval > 0:
            self._heartbeat("stopped")

    # Tell the server the agent is alive, now and then every heartbeat_interval seconds.
    def _beat(self) -> None:
        while not self._stop.is_set():
            self._heartbeat("running")
            if self._stop.wait(self._cfg.heartbeat_interval):
                return

    # One attempt, never raises: the next beat follows soon enough.
    def _heartbeat(self, state: str) -> None:
        body = json.dumps({"agent_id": self._cfg.agent_id, "state": state}).encode()
        request = urllib.request.Request(
            f"{self._cfg.endpoint}/v1/heartbeat",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._cfg.api_key}",
                "X-API-Key": self._cfg.api_key,
                "User-Agent": "agentmetrics-hermes",
            },
        )
        try:
            # the scheme is checked in Config
            with _OPENER.open(request, timeout=5.0):
                pass
        except (urllib.error.URLError, OSError, TimeoutError):
            logger.debug("agentmetrics: heartbeat not delivered")

    def _take_batch(self) -> list[dict[str, Any]]:
        batch: list[dict[str, Any]] = []
        try:
            batch.append(self._queue.get(timeout=self._cfg.flush_interval))
        except queue.Empty:
            return batch
        while len(batch) < self._cfg.batch_size:
            try:
                batch.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return batch

    def _run(self) -> None:
        while not self._stop.is_set():
            batch = self._take_batch()
            if not batch:
                continue
            with self._idle:
                self._in_flight += 1
            try:
                self._deliver(batch)
            except Exception:
                logger.exception("agentmetrics: unexpected sender error")
                self.dropped += len(batch)
            finally:
                with self._idle:
                    self._in_flight -= 1
                    self._idle.notify_all()

    def _deliver(self, batch: list[dict[str, Any]]) -> None:
        body = json.dumps({"events": batch}, default=str).encode()
        for attempt in range(len(_BACKOFF) + 1):
            status, reply = self._post(body)
            if status == 201 or status == 200:
                self.sent += len(batch)
                rejected = int((reply or {}).get("rejected") or 0)
                if rejected:
                    self.rejected += rejected
                    logger.warning(
                        "agentmetrics: the server rejected %d event(s) as invalid", rejected
                    )
                return
            # A client error other than "slow down" will not succeed on retry.
            if status is not None and 400 <= status < 500 and status != 429:
                self.dropped += len(batch)
                logger.warning(
                    "agentmetrics: server answered %s; dropping %d event(s) (check the API key)",
                    status,
                    len(batch),
                )
                return
            if attempt < len(_BACKOFF) and not self._stop.wait(_BACKOFF[attempt]):
                continue
            break
        self.dropped += len(batch)
        logger.warning("agentmetrics: server unreachable; dropped %d event(s)", len(batch))

    def _post(self, body: bytes) -> tuple[int | None, dict[str, Any] | None]:
        request = urllib.request.Request(
            f"{self._cfg.endpoint}/v1/events/batch",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._cfg.api_key}",
                "X-API-Key": self._cfg.api_key,
                "User-Agent": "agentmetrics-hermes",
            },
        )
        try:
            with _OPENER.open(
                request,
                timeout=_TIMEOUT,
                # the scheme is checked in Config
            ) as response:
                raw = response.read()
                try:
                    return response.status, json.loads(raw) if raw else None
                except ValueError:
                    return response.status, None
        except urllib.error.HTTPError as exc:
            return exc.code, None
        except (urllib.error.URLError, OSError, TimeoutError):
            return None, None

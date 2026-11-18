# Slow down repeated failed API-key attempts from one address.
#
# The key is 256 bits, so guessing is not the worry; this keeps a misbehaving client or a probe
# from hammering the auth path. In memory and per process, like the ingest rate limiter.

import collections
import threading
import time

from fastapi import HTTPException, status

WINDOW_SECONDS = 60
MAX_FAILURES = 10
_MAX_TRACKED_ADDRESSES = 10_000

_failures: dict[str, collections.deque[float]] = {}
_lock = threading.Lock()


def _prune(addr: str, now: float) -> collections.deque[float]:
    dq = _failures.setdefault(addr, collections.deque())
    while dq and dq[0] <= now - WINDOW_SECONDS:
        dq.popleft()
    if not dq:
        _failures.pop(addr, None)
    return dq


def check_not_blocked(addr: str) -> None:
    now = time.monotonic()
    with _lock:
        dq = _prune(addr, now)
        if len(dq) >= MAX_FAILURES:
            retry_after = max(1, int(dq[0] + WINDOW_SECONDS - now) + 1)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed authentication attempts; try again later",
                headers={"Retry-After": str(retry_after)},
            )


def record_failure(addr: str) -> None:
    now = time.monotonic()
    with _lock:
        if len(_failures) >= _MAX_TRACKED_ADDRESSES and addr not in _failures:
            # Bounded memory: forget the oldest-seen address rather than grow without limit.
            _failures.pop(next(iter(_failures)))
        _failures.setdefault(addr, collections.deque()).append(now)


def clear(addr: str) -> None:
    with _lock:
        _failures.pop(addr, None)


def reset_all() -> None:
    with _lock:
        _failures.clear()

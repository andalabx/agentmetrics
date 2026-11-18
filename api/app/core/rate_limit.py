"""
Per-organization sliding window rate limiter (in-memory, per-process).

AgentMetrics is single-tenant: one organization, one API key, so limiting per org is
limiting per key. State lives in this process only: it resets on restart and is not shared
between workers, so with N workers the effective limit is N x the default.

Default: 600 events/minute per org (10/s burst headroom).
Batch endpoint counts each event in the batch separately.
"""

import collections
import threading
import time

from fastapi import HTTPException

_DEFAULT_RPM = 600

_local_windows: dict[str, collections.deque[float]] = {}
_local_lock = threading.Lock()


def check_rate_limit(org_key: str, cost: int = 1, limit: int = _DEFAULT_RPM) -> int:
    """
    Sliding window counter. Raises HTTP 429 if limit exceeded.
    Returns remaining budget.
    """
    now_ms = int(time.time() * 1000)
    cutoff = now_ms - 60_000

    with _local_lock:
        if org_key not in _local_windows:
            _local_windows[org_key] = collections.deque()
        dq = _local_windows[org_key]

        while dq and dq[0] <= cutoff:
            dq.popleft()
        if not dq:
            del _local_windows[org_key]
            dq = _local_windows.setdefault(org_key, collections.deque())

        count = len(dq) + cost
        if count > limit:
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded: {limit} events/minute.",
                headers={
                    "Retry-After": "60",
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

        for _ in range(cost):
            dq.append(now_ms)

        return max(0, limit - count)

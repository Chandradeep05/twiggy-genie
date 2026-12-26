"""In-memory sliding-window IP rate limiter and safe proxy-aware IP extraction.

Limitations:
    State is process-local: it resets on application restart and is NOT shared
    across multiple workers/replicas. This is acceptable for the initial
    single-worker Render modular monolith; multi-worker deployments should back
    rate limiting with a shared store (e.g., PostgreSQL or Redis).
"""

from __future__ import annotations

import threading
import time
from collections import deque

from starlette.requests import Request


def extract_client_ip(request: Request, *, trusted_proxy_hops: int = 0) -> str:
    """Resolve client IP safely without blindly trusting ``X-Forwarded-For``.

    When ``trusted_proxy_hops == 0`` (default), returns ``request.client.host``
    directly. Only when explicitly configured behind a known reverse proxy
    count does it read the corresponding right-most entry from ``X-Forwarded-For``.
    """
    direct_host = request.client.host if request.client else "unknown"
    if trusted_proxy_hops <= 0:
        return direct_host

    xff = request.headers.get("x-forwarded-for")
    if not xff:
        return direct_host
    hops = [h.strip() for h in xff.split(",") if h.strip()]
    if len(hops) < trusted_proxy_hops:
        return direct_host
    return hops[-trusted_proxy_hops]


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window per-key rate limiter with bounded stale-key eviction."""

    def __init__(self, window_seconds: float = 60.0, max_keys: int = 1024) -> None:
        self._window = window_seconds
        self._max_keys = max(1, max_keys)
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, limit: int, now: float | None = None) -> bool:
        ts = now if now is not None else time.monotonic()
        cutoff = ts - self._window
        with self._lock:
            if key not in self._hits and len(self._hits) >= self._max_keys:
                stale_keys = [
                    existing_key
                    for existing_key, existing_bucket in self._hits.items()
                    if not existing_bucket or existing_bucket[-1] <= cutoff
                ]
                for stale_key in stale_keys:
                    del self._hits[stale_key]
                # Fail closed for unseen keys if every slot is occupied by an active bucket
                # so memory remains strictly bounded without evicting active rate limits.
                if len(self._hits) >= self._max_keys:
                    return False

            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(ts)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


eval_token_rate_limiter = SlidingWindowRateLimiter(window_seconds=60.0)

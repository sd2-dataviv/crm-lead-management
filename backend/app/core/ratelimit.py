"""In-process rate limits (sliding window).

The app runs as one API process per deployment (WorkflowHub starts one
container per service), so memory is the right place; a restart forgets the
counts, which only ever errs towards letting someone through.

Limits are keyed on the credential being tried — an intake key, a sign-in
email — not on the client's IP address: behind WorkflowHub's gateway and our
nginx, the address the API sees is not one a caller can be held to.
"""

from __future__ import annotations

import threading
import time
from collections import deque


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float, max_keys: int = 10_000):
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _trim(self, hits: deque[float], now: float) -> None:
        while hits and hits[0] <= now - self.window:
            hits.popleft()

    def retry_after(self, key: str) -> int:
        """Seconds until `key` may try again; 0 if it may now. Does not count a hit."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return 0
            self._trim(hits, now)
            if len(hits) < self.limit:
                return 0
            return max(1, int(hits[0] + self.window - now) + 1)

    def hit(self, key: str) -> int:
        """Count one attempt. Returns the retry-after seconds if this one is over the limit."""
        now = time.monotonic()
        with self._lock:
            if len(self._hits) >= self.max_keys and key not in self._hits:
                # Bounded memory: drop keys whose windows have all expired.
                for k in [k for k, h in self._hits.items() if not h or h[-1] <= now - self.window]:
                    del self._hits[k]
                if len(self._hits) >= self.max_keys:
                    self._hits.clear()
            hits = self._hits.setdefault(key, deque())
            self._trim(hits, now)
            if len(hits) >= self.limit:
                return max(1, int(hits[0] + self.window - now) + 1)
            hits.append(now)
            return 0

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)

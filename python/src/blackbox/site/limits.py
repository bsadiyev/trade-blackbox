"""Attempts per key within a window, in memory: the site is one process. A restart forgets them,
which gives an attacker nothing that waiting would not."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable


class Limited(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__(f"retry after {retry_after:.0f} s")
        self.retry_after = max(1.0, retry_after)


class Limits:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._seen: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, most: int, window: float) -> None:
        """Count one attempt; raise Limited when `most` were made within the last `window` s."""
        now = self.clock()
        with self._lock:
            times = self._seen.setdefault(key, deque())
            while times and times[0] <= now - window:
                times.popleft()
            if len(times) >= most:
                raise Limited(times[0] + window - now)
            times.append(now)
            if len(self._seen) > 100_000:  # an attack from many addresses: drop the oldest keys
                for old in list(self._seen)[:50_000]:
                    del self._seen[old]

    def clear(self, key: str) -> None:
        with self._lock:
            self._seen.pop(key, None)

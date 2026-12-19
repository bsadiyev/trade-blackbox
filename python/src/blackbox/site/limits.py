"""Attempts per key within a window, in memory: the site is one process. A restart forgets them,
which gives an attacker nothing that waiting would not."""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import deque
from collections.abc import Callable


class Limited(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__(f"retry after {retry_after:.0f} s")
        self.retry_after = max(1.0, retry_after)


def visitor(host: str) -> str:
    """The address a visitor is counted by: an IPv6 one by its /64, which one connection usually
    has to itself, an IPv4 one as it is."""
    try:
        ip = ipaddress.ip_address(host.partition("%")[0])
    except ValueError:
        return host
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ipaddress.ip_network((int(ip), 64), strict=False))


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

    def allow(self, key: str, most: int, window: float) -> bool:
        """Count one attempt; False, and not counted, when it is over the limit."""
        try:
            self.hit(key, most, window)
        except Limited:
            return False
        return True

    def clear(self, key: str) -> None:
        with self._lock:
            self._seen.pop(key, None)

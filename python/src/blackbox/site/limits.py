"""Attempts per key within a window, in memory: the site is one process. A restart forgets them,
which gives an attacker nothing that waiting would not."""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

MOST_KEYS = 100_000  # above it, keys are forgotten down to KEEP_KEYS
KEEP_KEYS = 50_000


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


@dataclass
class _Key:
    most: int
    window: float
    times: deque[float] = field(default_factory=deque)

    def forget(self, now: float) -> None:
        while self.times and self.times[0] <= now - self.window:
            self.times.popleft()


class Limits:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._seen: dict[str, _Key] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, most: int, window: float) -> None:
        """Count one attempt; raise Limited when `most` were made within the last `window` s."""
        now = self.clock()
        with self._lock:
            seen = self._seen.setdefault(key, _Key(most, window))
            seen.most, seen.window = most, window
            seen.forget(now)
            if len(seen.times) >= most:
                raise Limited(seen.times[0] + window - now)
            seen.times.append(now)
            if len(self._seen) > MOST_KEYS:
                self._trim(now)

    def _trim(self, now: float) -> None:
        """Attempts from very many addresses: forget the keys whose window is over and, when more
        than KEEP_KEYS are left, those with the fewest attempts, the oldest first. So a key is
        pushed out only by many others with as many attempts each, never by many single ones. At
        least MOST_KEYS - KEEP_KEYS new keys come before the next time."""
        for seen in self._seen.values():
            seen.forget(now)
        live = {key: seen for key, seen in self._seen.items() if seen.times}
        if len(live) > KEEP_KEYS:
            by_use = sorted(live, key=lambda k: len(live[k].times))
            for key in by_use[: len(live) - KEEP_KEYS]:
                del live[key]
        self._seen = live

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

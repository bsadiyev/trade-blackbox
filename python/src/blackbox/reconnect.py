"""Reconnect delays shared by both sockets."""

from __future__ import annotations

import random
from collections.abc import Awaitable, Callable

Sleep = Callable[[float], Awaitable[None]]


# Network errors (no close frame, DNS, connect, watchdog) retry within this cap: the server may
# still hold the stream for a resume (~60 s, api-notes); a 30 s wait used it up (scenario 2).
NETWORK_CAP_S = 5.0


class Backoff:
    """Exponential backoff with jitter: 1, 2, 4 ... up to 30 s, each scaled by 0.5-1.0.

    ``next_delay(cap=...)`` lowers the cap for one call (network errors use ``NETWORK_CAP_S``).
    """

    def __init__(self, base: float = 1.0, cap: float = 30.0, rng: random.Random | None = None):
        self.base = base
        self.cap = cap
        self.rng = rng or random.Random()
        self.attempt = 0

    def next_delay(self, cap: float | None = None) -> float:
        limit = self.cap if cap is None else min(cap, self.cap)
        delay = min(limit, self.base * (2**self.attempt))
        self.attempt += 1
        return round(delay * self.rng.uniform(0.5, 1.0), 3)

    def reset(self) -> None:
        self.attempt = 0

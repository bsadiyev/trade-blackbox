"""Reconnect delays shared by both sockets."""

from __future__ import annotations

import random
from collections.abc import Awaitable, Callable

Sleep = Callable[[float], Awaitable[None]]


class Backoff:
    """Exponential backoff with jitter: 1, 2, 4 ... up to 30 s, each scaled by 0.5-1.0."""

    def __init__(self, base: float = 1.0, cap: float = 30.0, rng: random.Random | None = None):
        self.base = base
        self.cap = cap
        self.rng = rng or random.Random()
        self.attempt = 0

    def next_delay(self) -> float:
        delay = min(self.cap, self.base * (2**self.attempt))
        self.attempt += 1
        return round(delay * self.rng.uniform(0.5, 1.0), 3)

    def reset(self) -> None:
        self.attempt = 0

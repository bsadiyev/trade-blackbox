"""Market data socket: public feed, no authentication, `ticks` channel only.

This module never receives the API key: it has no parameter for it and sends no headers
of its own. Every frame is written to the raw log as received.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from .rawlog import RawLog
from .reconnect import Backoff, Sleep

CHANNEL = "ticks"
_MARKET_RE = re.compile(r"^([A-Za-z0-9_-]+):([A-Za-z0-9._-]+)$")


@dataclass(frozen=True)
class Market:
    provider: str
    symbol: str

    def __str__(self) -> str:
        return f"{self.provider}:{self.symbol}"


def parse_market(text: str) -> Market:
    """Parse ``provider:SYMBOL`` (e.g. ``binance:BTCUSDT``). Spelling is kept as given."""
    match = _MARKET_RE.match(text.strip())
    if not match:
        raise ValueError(f"market must look like provider:SYMBOL, got {text!r}")
    return Market(match.group(1), match.group(2))


def subscribe_messages(markets: list[Market]) -> list[dict]:
    """One `sub` per provider: symbols x providers in one message would be a cross product."""
    by_provider: dict[str, list[str]] = {}
    for m in markets:
        symbols = by_provider.setdefault(m.provider, [])
        if m.symbol not in symbols:
            symbols.append(m.symbol)
    return [
        {
            "op": "sub",
            "id": i,
            "channel": CHANNEL,
            "payload": {"symbols": symbols, "providers": [provider]},
        }
        for i, (provider, symbols) in enumerate(by_provider.items(), start=1)
    ]


class MarketStream:
    def __init__(
        self,
        url: str,
        markets: list[Market],
        log: RawLog,
        *,
        status: Callable[[str], None] | None = None,
        sleep: Sleep = asyncio.sleep,
        backoff: Backoff | None = None,
    ) -> None:
        self.url = url
        self.markets = markets
        self.log = log
        self.status = status or (lambda _msg: None)
        self.sleep = sleep
        self.backoff = backoff or Backoff()

    async def run(self) -> None:
        """Run until cancelled. Reconnects with backoff and subscribes again each time."""
        while True:
            code: int | None = None
            reason = ""
            try:
                async with connect(self.url) as ws:
                    self.log.meta("connect", stream="market", resume=False)
                    self.status("market data: connected")
                    for msg in subscribe_messages(self.markets):
                        text = json.dumps(msg, separators=(",", ":"))
                        await ws.send(text)
                        self.log.meta("subscribe", stream="market", message=msg)
                    while True:
                        raw = await ws.recv()
                        self.log.write_frame("market", raw)
                        self.backoff.reset()
            except ConnectionClosed as exc:
                if exc.rcvd is not None:
                    code, reason = exc.rcvd.code, exc.rcvd.reason
                else:
                    reason = f"{type(exc).__name__}: {exc}"
            except InvalidStatus as exc:
                reason = f"HTTP {exc.response.status_code}"
            except (OSError, TimeoutError, InvalidHandshake) as exc:
                reason = f"{type(exc).__name__}: {exc}"

            delay = self.backoff.next_delay()
            self.log.meta(
                "disconnect",
                stream="market",
                code=code,
                reason=reason,
                next="new",
                delay_s=delay,
            )
            label = f"code {code}" if code is not None else reason
            self.status(f"market data: disconnected ({label}), reconnect in {delay:g} s")
            await self.sleep(delay)

"""Market data socket: `ticks` channel only, every frame written to the raw log as received.

Since 2026-12-01 the socket requires an API key (docs/api-notes.md, D22). The key goes only into
the `Authorization` header of the upgrade request: never into the URL, a message or the log.
A refused key (HTTP 400/401/403, close 4001/4002) stops this stream without retry;
the account stream keeps recording.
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
from .reconnect import NETWORK_CAP_S, Backoff, Sleep

CHANNEL = "ticks"
CLOSE_INVALID_KEY = 4001
CLOSE_KEY_REQUIRED = 4002
FATAL_HTTP = (400, 401, 403)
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
        api_key: str,
        markets: list[Market],
        log: RawLog,
        *,
        status: Callable[[str], None] | None = None,
        sleep: Sleep = asyncio.sleep,
        backoff: Backoff | None = None,
    ) -> None:
        self.url = url
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.markets = markets
        self.log = log
        self.status = status or (lambda _msg: None)
        self.sleep = sleep
        self.backoff = backoff or Backoff()

    async def run(self) -> None:
        """Run until cancelled or the key is refused. Reconnects with backoff, re-subscribes."""
        while True:
            code: int | None = None
            http: int | None = None
            reason = ""
            try:
                async with connect(self.url, additional_headers=self._headers) as ws:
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
                http = exc.response.status_code
                reason = f"HTTP {http}"
                error_code = _error_code(exc.response.body)
                if error_code:
                    reason += f" {error_code}"
            except (OSError, TimeoutError, InvalidHandshake) as exc:
                reason = f"{type(exc).__name__}: {exc}"

            label = f"code {code}" if code is not None else reason
            if code in (CLOSE_INVALID_KEY, CLOSE_KEY_REQUIRED) or http in FATAL_HTTP:
                self.log.meta(
                    "disconnect",
                    stream="market",
                    code=code,
                    http_status=http,
                    reason=reason,
                    next="stop",
                    delay_s=0.0,
                )
                self.status(f"market data: refused ({label}), stopped; account stream continues")
                return
            network = code is None and http is None
            delay = self.backoff.next_delay(NETWORK_CAP_S if network else None)
            self.log.meta(
                "disconnect",
                stream="market",
                code=code,
                http_status=http,
                reason=reason,
                next="new",
                delay_s=delay,
            )
            self.status(f"market data: disconnected ({label}), reconnect in {delay:g} s")
            await self.sleep(delay)


def _error_code(body: bytes | None) -> str | None:
    """`error.code` from a refused upgrade body `{"error": {"code", "message"}}`, if present."""
    if not body:
        return None
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("error"), dict):
        return None
    code = parsed["error"].get("code")
    return code if isinstance(code, str) and len(code) <= 64 else None

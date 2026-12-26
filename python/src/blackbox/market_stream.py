"""Market data socket: `ticks` channel only, every frame written to the raw log as received.

Since 2026-12-01 the socket requires an API key (docs/api-notes.md, D22). The key goes only into
the `Authorization` header of the upgrade request: never into the URL, a message or the log.
A refused key (HTTP 400/401/403, close 4001/4002) stops this stream without retry;
the account stream keeps recording.

Two ways to run (D76):
- fixed (`record --market`, the PC): the markets given at the start, one `sub` per provider, for
  the whole run;
- dynamic (a worker of the hosted version): the markets change while it runs, `want()`. One `sub`
  per market, so each can be dropped alone with `unsub` (seen on the sandbox 2026-12-15: a `sub` on
  an open socket is answered like the first, an `unsub` stops the ticks at once and is not
  answered). Each change is logged as a `subscribe` or `unsubscribe` meta with the market; an
  `unsubscribe` carries `until_ms`, the server time up to which that market was needed. With no
  market wanted the socket is closed (meta `idle`), and opened again when one is.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from .rawlog import RawLog
from .reconnect import NETWORK_CAP_S, Backoff, Sleep, scrub

CHANNEL = "ticks"
MAX_SYMBOLS = 32  # in one `sub` (the firm's docs)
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


def subscribe_messages(markets: list[Market], channel: str = CHANNEL) -> list[dict]:
    """One `sub` per provider and MAX_SYMBOLS symbols: symbols x providers in one message would be
    a cross product."""
    by_provider: dict[str, list[str]] = {}
    for m in markets:
        symbols = by_provider.setdefault(m.provider, [])
        if m.symbol not in symbols:
            symbols.append(m.symbol)
    parts = [
        (provider, symbols[at : at + MAX_SYMBOLS])
        for provider, symbols in by_provider.items()
        for at in range(0, len(symbols), MAX_SYMBOLS)
    ]
    return [
        {
            "op": "sub",
            "id": i,
            "channel": channel,
            "payload": {"symbols": symbols, "providers": [provider]},
        }
        for i, (provider, symbols) in enumerate(parts, start=1)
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
        dynamic: bool = False,
    ) -> None:
        self.url = url
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.markets = markets
        self.log = log
        self.status = status or (lambda _msg: None)
        self.sleep = sleep
        self.backoff = backoff or Backoff()
        self.dynamic = dynamic
        # dynamic: what is wanted, why (market -> reason), and what this connection subscribed
        self.reasons: dict[Market, str] = {m: "start" for m in markets} if dynamic else {}
        self.until_ms: float | None = None
        self.active: dict[Market, int] = {}
        self._next_id = 0
        self._changed = asyncio.Event()

    def want(self, reasons: dict[Market, str], until_ms: float | None = None) -> None:
        """Dynamic: the markets to record from now on, each with the reason it is wanted
        (`session`, `position`). `until_ms`: the server time up to which a market that is dropped
        was needed (the newest account frame)."""
        if reasons == self.reasons:
            return
        self.reasons = dict(reasons)
        self.until_ms = until_ms
        self._changed.set()

    async def _sync(self, ws: Any) -> None:
        """Dynamic: subscribe what is wanted and not active, drop what is active and not wanted."""
        for market in [m for m in self.active if m not in self.reasons]:
            msg = {"op": "unsub", "id": self.active.pop(market)}
            await ws.send(json.dumps(msg, separators=(",", ":")))
            self.log.meta(
                "unsubscribe",
                stream="market",
                market=str(market),
                message=msg,
                until_ms=self.until_ms,
            )
            self.status(f"market data: {market} dropped")
        for market, why in self.reasons.items():
            if market in self.active:
                continue
            self._next_id += 1
            msg = {
                "op": "sub",
                "id": self._next_id,
                "channel": CHANNEL,
                "payload": {"symbols": [market.symbol], "providers": [market.provider]},
            }
            await ws.send(json.dumps(msg, separators=(",", ":")))
            self.active[market] = self._next_id
            self.log.meta("subscribe", stream="market", market=str(market), message=msg, reason=why)
            self.status(f"market data: {market} subscribed ({why})")

    async def _receive(self, ws: Any) -> bool:
        """Frames into the log until the connection ends (raises) or, dynamic, no market is wanted
        any more (returns True)."""
        if not self.dynamic:
            while True:
                raw = await ws.recv()
                self.log.write_frame("market", raw)
                self.backoff.reset()
        while True:
            self._changed.clear()
            await self._sync(ws)
            if not self.active:
                return True
            changed = asyncio.ensure_future(self._changed.wait())
            try:
                while not changed.done():
                    receive = asyncio.ensure_future(ws.recv())
                    done, _ = await asyncio.wait(
                        {receive, changed}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if receive in done:
                        self.log.write_frame("market", receive.result())
                        self.backoff.reset()
                    else:
                        receive.cancel()
                        await asyncio.wait({receive})  # a stop of this task gets through here
                        if not receive.cancelled() and receive.exception() is None:
                            self.log.write_frame("market", receive.result())
            finally:
                changed.cancel()

    async def run(self) -> None:
        """Run until cancelled or the key is refused. Reconnects with backoff, re-subscribes."""
        while True:
            if self.dynamic and not self.reasons:
                self._changed.clear()
                await self._changed.wait()  # nothing to record: no socket
                continue
            code: int | None = None
            http: int | None = None
            reason = ""
            try:
                async with connect(self.url, additional_headers=self._headers) as ws:
                    self.log.meta("connect", stream="market", resume=False)
                    self.status("market data: connected")
                    self.active = {}
                    if not self.dynamic:
                        for msg in subscribe_messages(self.markets):
                            text = json.dumps(msg, separators=(",", ":"))
                            await ws.send(text)
                            self.log.meta("subscribe", stream="market", message=msg)
                    if await self._receive(ws):
                        self.active = {}
                        self.log.meta("idle", stream="market")
                        self.status("market data: no market needed, closed")
                        continue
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

            self.active = {}
            reason = scrub(reason, self._headers)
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

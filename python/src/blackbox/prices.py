"""Which markets a worker of the hosted version records (stage H4 part C3, D76, D125).

Prices are recorded while they are needed, not around the clock:
- the markets of the session (up to three, `session_markets.py`), from "Start session" until
  "End the day" or midnight in New York;
- the market of every open position, whether in the session's list or not.
  A position opened when its market was not recorded has no price in its first moments: the
  rebuild flags that stretch (`tick_gap`), it is never filled in;
- the markets traded today, up to three, the newest first, until midnight in New York, also after
  "End the day": the next trade there has its prices from the first second (D125).

The open positions come from the rebuild's own model of trades, fed with the account frames as
they are written and started from the logs of the days before (`open_trades`), so a position
carried over midnight or across a restart is known at once. The session comes from the trader's
files: the session file and the `close` press. Each change goes to the market socket (`want`),
which logs it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .days import trading_day, trading_day_start_ms
from .logfiles import log_file
from .market_stream import Market, MarketStream, parse_market
from .presses import day_close, press_path, presses_in, read_presses
from .rawlog import now_ms
from .session_markets import MAX_MARKETS, coin_of, read_markets, session_now

STEP_SEC = 0.5
QUIET_MS = 1_500  # an account batch with nothing after it for this long is complete
POSITIONS_LINE = "open positions: "  # read by the supervisor (`site/workers.py`)


class Prices:
    def __init__(
        self,
        data_dir: Path,
        stream: MarketStream,
        *,
        status: Callable[[str], None],
        clock: Callable[[], int] = now_ms,
        env: str = "",
    ) -> None:
        self.data_dir = Path(data_dir)
        self.env = env  # of the key in use: a day closed in the other one goes on here (D114)
        self.stream = stream
        self.status = status
        self.clock = clock
        self.builder: Any = None  # the rebuild's trades, without prices
        self.batch_recv: int | None = None
        self.choices: list[dict[str, Any]] = []
        self.choices_at = 0.0
        self.failing: str | None = None
        self.told: int | None = None  # the number of open positions last reported

    def __repr__(self) -> str:
        return f"Prices(data_dir={str(self.data_dir)!r})"

    def start(self) -> None:
        """The trades open now, from the logs so far. Called once, before the streams start, so
        no frame is missed between the files and the live feed."""
        from .rebuild import _Builder, logs_before, read_log

        builder = _Builder(keep_ticks=False)
        today = log_file(self.data_dir, trading_day(self.clock()).isoformat())
        # a position carried over a restart comes back with the account snapshot, as a trade
        # whose entry is unknown; over midnight it is in the logs joined by the rotation
        for path in [*logs_before(today), today] if today.is_file() else []:
            if path.is_file():
                for rec in read_log(path, market=False):
                    builder.feed(rec)
        builder.flush()
        self.builder = builder

    def on_record(self, rec: dict) -> None:
        """Every record as it is written; only account frames matter, and the change of the day:
        with it the closed trades of the day before go, as when the model starts from the logs."""
        if self.builder is None:
            return
        frame = rec.get("frame")
        if rec.get("src") == "meta" and isinstance(frame, dict) and frame.get("type") == "rotate":
            self.builder.feed(rec)
            return
        if rec.get("src") != "account":
            return
        self.builder.feed(rec)
        if self.builder.batch:
            self.batch_recv = rec.get("recv_ms")

    # ---- what is wanted

    def _session(self, now: int) -> tuple[bool, list[str]]:
        day = trading_day(now).isoformat()
        close = day_close(presses_in(read_presses(press_path(self.data_dir, day)), self.env))
        on, markets, _ = session_now(self.data_dir, day, close["recv_ms"] if close else None)
        return on, markets

    def wanted(self, now: int) -> dict[Market, str]:
        if now / 1000 - self.choices_at > 60:  # the market list changes once a day at most
            self.choices = read_markets(self.data_dir)
            self.choices_at = now / 1000
        out: dict[Market, str] = {}
        on, markets = self._session(now)
        if on:
            for text in markets:
                out[parse_market(text)] = "session"
        if self.builder is None:
            return out
        for trade in list(self.builder.open.values()):
            market = self._market(trade)
            if market is not None:
                out.setdefault(market, "position")
        for market in self._traded(now):
            out.setdefault(market, "traded")
        return out

    def _market(self, trade: Any) -> Market | None:
        provider, symbol = trade.price_key
        if not (isinstance(provider, str) and isinstance(symbol, str)):
            return None
        try:
            return parse_market(f"{provider}:{coin_of(self.choices, provider, symbol)}")
        except ValueError:
            return None

    def _traded(self, now: int) -> list[Market]:
        """The markets of the trades closed on this trading day with the key in use, the newest
        first (D125). At most MAX_MARKETS: a trader who goes through many does not record all."""
        midnight, accounts = trading_day_start_ms(trading_day(now)), self.builder.accounts
        ends = []
        for trade in self.builder.trades:
            end = trade.exit_time or trade.gap_to or trade.gap_from
            if end is None or end < midnight:
                continue
            if accounts.env_of(trade.account_id) == accounts.env:
                ends.append((end, trade))
        found: list[Market] = []
        for _, trade in sorted(ends, key=lambda x: x[0], reverse=True):
            market = self._market(trade)
            if market is not None and market not in found:
                found.append(market)
            if len(found) == MAX_MARKETS:
                break
        return found

    def step(self) -> None:
        now = self.clock()
        if (
            self.builder is not None
            and self.builder.batch
            and self.batch_recv is not None
            and now - self.batch_recv >= QUIET_MS
        ):
            self.builder.flush()
        until = self.builder.last_stream_time if self.builder is not None else None
        self.stream.want(self.wanted(now), until_ms=until)
        self.tell_positions()

    def tell_positions(self) -> None:
        """A status line whenever the number of open positions changes: the supervisor moves a
        worker to a new release only while its trader has none (D82)."""
        if self.builder is None or self.builder.batch:
            return  # an account batch still coming in: wait for it whole
        count = len(self.builder.open)
        if count != self.told:
            self.told = count
            self.status(f"{POSITIONS_LINE}{count}")

    async def run(self) -> None:
        """Until cancelled, after `start`. An error here is reported and the loop goes on."""
        while True:
            try:
                self.step()
                self.failing = None
            except Exception as exc:
                reason = f"{type(exc).__name__}: {exc}"
                if reason != self.failing:
                    self.status(f"prices: {reason}")
                self.failing = reason
            await asyncio.sleep(STEP_SEC)

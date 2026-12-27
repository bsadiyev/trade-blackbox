"""What a day's log says of the New York midnight it began with (D168).

A position held over midnight belongs to two trading days. For the money limits of the new day only
what it made after midnight counts, as the firm's daily loss is counted, so the log has to say what
each market cost at that moment and which positions were open. `RawLog` writes both as one `meta`
line, `midnight`, under the `rotate` line of a new file. A recorder that was stopped over midnight
writes none: what happened meanwhile is not known.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

from .days import trading_day, trading_day_start_ms

META = "midnight"
PRICE_AGE_MS = 60_000  # a price older than this at midnight is not the price at midnight


def _number(x: Any) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float, str)):
        return None
    try:
        return float(x)
    except ValueError:
        return None


def _ticks(frame: Any) -> Iterator[tuple[str, int, float]]:
    """(market as `provider|stream name`, server time, price) of each price of a market frame."""
    if not isinstance(frame, dict) or frame.get("op") != "events":
        return
    for ev in frame.get("events") or []:
        if isinstance(ev, dict) and ev.get("type") == "tick" and type(ev.get("time")) is int:
            price = _number(ev.get("price"))
            if price is not None:
                yield f"{ev.get('provider')}|{ev.get('symbol')}", ev["time"], price


class Watch:
    """The last price of every market and the open positions, from the frames as they are written.
    The clock of this computer decides when the file changes and the server's time which price came
    before midnight, so the prices of the day before are kept for a while beside those of today."""

    def __init__(self) -> None:
        self.last: dict[str, tuple[int, float]] = {}
        self.before: dict[str, tuple[int, float]] = {}  # at the latest midnight in server time
        self.midnight = 0  # the next one
        self.open: set[tuple[str, str]] = set()  # (account id, market id)

    def see(self, src: str, frame: Any) -> None:
        if src == "market":
            for market, t, price in _ticks(frame):
                if t >= self.midnight:
                    self.before = dict(self.last)
                    self.midnight = trading_day_start_ms(trading_day(t) + timedelta(days=1))
                self.last[market] = (t, price)
        elif src == "account" and isinstance(frame, dict):
            self._account(frame)

    def _account(self, frame: dict) -> None:
        account, kind = frame.get("account_id"), frame.get("type")
        if kind == "snapshot":
            self.open = {k for k in self.open if k[0] != account}
            for p in frame.get("positions") or []:
                if isinstance(p, dict) and p.get("market_id") and _number(p.get("size")):
                    self.open.add((account, p["market_id"]))
        elif kind == "fill" and isinstance(f := frame.get("fill"), dict):
            key = (f.get("account_id") or account, f.get("market_id"))
            if frame.get("replay") is True:
                return  # an older one: the snapshot before it already says what is open
            (self.open.add if _number(f.get("position_size_after")) else self.open.discard)(key)

    def line(self, begin: int) -> dict[str, Any]:
        """The `midnight` line of the day that began at `begin`."""
        prices = {}
        for market in sorted({*self.last, *self.before}):
            seen = [x[market] for x in (self.last, self.before) if market in x]
            near = [x for x in seen if begin - PRICE_AGE_MS <= x[0] < begin]
            if near:
                t, price = max(near)
                prices[market] = {"price": price, "time": t}
        return {"type": META, "prices": prices, "open": sorted(map(list, self.open))}

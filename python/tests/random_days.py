"""Random trading days of a made-up firm: the frames its streams would send, and next to them what
really happened, for a calculation that shares no code with the program (`test_random_days`).

Every order is filled at once and whole, a second or more after the one before. The frames have the
fields of the recorded ones that the program reads.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from test_rebuild import T0, heartbeat

S = 1000
SIZES = (0.5, 1.0, 1.5, 2.0, 3.0)
PAUSES = (2, 3, 5, 8, 15, 25, 45, 70)  # seconds between two actions
ACTIONS = {"add": 6, "part": 6, "close": 8, "reverse": 3, "move": 6, "cancel": 2, "place": 6,
           "hit": 4}  # fmt: skip


@dataclass
class State:
    """A position after one action."""

    t: int
    size: float
    avg: float
    stops: list[tuple[float, float]]  # price, size


@dataclass
class Real:
    """One trade as it happened."""

    side: int  # 1 long, -1 short
    opened: int
    closed: int | None = None
    gross: float = 0.0
    fees: float = 0.0
    adds: list[tuple[int, float, float]] = field(default_factory=list)  # time, price, avg before
    exits: list[tuple[float, float]] = field(default_factory=list)  # price, size
    states: list[State] = field(default_factory=list)
    results: list[float] = field(default_factory=list)  # the open result at every price seen


class Firm:
    """One account, one market."""

    def __init__(self, seed: int, actions: int = 40, account: str = "acc_1") -> None:
        self.rnd = random.Random(seed)
        self.account = account
        self.records: list[dict] = []
        self.trades: list[Real] = []
        self.moved: list[int] = []  # server times of moved stops
        self.price = 1000.0
        self.position = 0.0  # signed
        self.avg = 0.0
        self.stops: dict[str, dict] = {}
        self.ids = 0
        self.end = self._run(actions)

    def _run(self, actions: int) -> int:
        t = after = 0
        while actions > 0 or self.position:
            t += S
            self.price = round(self.price + self.rnd.gauss(0, 0.6), 2)
            self._tick(t + 1)
            if t >= after:
                self._act(t + 300)
                actions -= 1
                after = t + self.rnd.choice(PAUSES) * S
        return t

    def _act(self, t: int) -> None:
        rnd, side = self.rnd, 1 if self.position > 0 else -1
        size, held = rnd.choice(SIZES), abs(self.position)
        if not self.position:
            side = rnd.choice((1, -1))
            stop = self._below(side, 3, 9) if rnd.random() < 0.7 else None
            return self.trade(t, side * size, stop)
        what = rnd.choices(list(ACTIONS), list(ACTIONS.values()))[0]
        if what == "add":
            self.trade(t, side * size)
        elif what == "part" and held > 0.5:
            self.trade(t, -side * 0.5)
        elif what == "close":
            self.trade(t, -side * held)
        elif what == "reverse":
            stop = self._below(-side, 3, 9) if rnd.random() < 0.6 else None
            self.trade(t, -side * (held + size), stop)
        elif what == "place" and len(self.stops) < 2:
            self._stop(t, rnd.choice((0.5, held, held + 1)), self._below(side, 2, 10))
            self._note(t)
        elif what in ("move", "cancel", "hit") and self.stops:
            stop = self.stops[rnd.choice(list(self.stops))]
            if what == "hit":
                self.trade(t, -side * min(stop["size"], held), by=stop)
            elif what == "move":
                stop |= {"trigger_price": self._below(side, 1, 12), "size": held}
                self._order(t, "edited", stop)
                self.moved.append(T0 + t)
                self._note(t)
            else:
                self._cancel(t, stop)
                self._note(t)

    def _below(self, side: int, least: float, most: float) -> float:
        """A price on the losing side of now."""
        return round(self.price - side * self.rnd.uniform(least, most), 2)

    # ---- orders

    def trade(self, t: int, change: float, stop: float | None = None, by: dict | None = None):
        """An order for `change` (signed), sent with a stop at `stop`, or the stop order `by`."""
        price, size = round(self.price + self.rnd.uniform(-1, 1), 2), abs(change)
        fee, before = round(size * 0.03, 6), self.position
        after = round(before + change, 6)
        closing = min(abs(before), size) if before * change < 0 else 0.0
        turned = before * after < 0
        trade = self.trades[-1] if before else None
        pnl = closing * (price - self.avg) * trade.side if trade else 0.0
        order = by or {
            "id": self._id("o"), "type": "market", "size": size, "requested_at": float(T0 + t),
        }  # fmt: skip
        order |= {
            **self._names(), "side": "buy" if change > 0 else "sell",
            "status": "filled", "settled_at": float(T0 + t), "reduce_only": closing == size,
            "position_side_after": _side(after), "position_size_after": abs(after),
        }  # fmt: skip
        if stop is not None:
            order |= {"attached_stop_loss_price": stop, "stop_loss_order_id": self._id("s")}
        fill = {
            **self._names(), "id": self._id("f"), "order_id": order["id"], "fee": fee,
            "order_type": order["type"], "side": order["side"], "size": size, "price": price,
            "notional": size * price, "realized_pnl": pnl, "reduce_only": order["reduce_only"],
            "position_side_after": _side(after), "position_size_after": abs(after),
            "time": float(T0 + t),
        }  # fmt: skip
        self._send(t, "fill", fill=fill)
        self._order(t, "filled", order)
        if by is not None:
            del self.stops[by["id"]]
        if trade:
            trade.results.append((price - self.avg) * before)
        if closing:
            trade.gross += pnl
            trade.fees += fee * closing / size
            trade.exits.append((price, closing))
        elif trade:
            trade.adds.append((t, price, self.avg))
            trade.fees += fee
            self.avg = (self.avg * abs(before) + price * size) / abs(after)
        if trade and (turned or not after):
            trade.closed = t
            for working in list(self.stops.values()):
                self._cancel(t, working)
            self._position(t, "closed", "reversal" if turned else "stop_loss" if by else "user")
        self.position = after
        if after and (turned or not before):
            self.avg = price
            opening = size - closing
            self.trades.append(Real(1 if after > 0 else -1, t, fees=fee * opening / size))
            if stop is not None:
                self._stop(t, abs(after), stop, order["stop_loss_order_id"])
            self._position(t, "opened")
        elif after:
            self._position(t, "changed")
        if after:
            self._note(t)

    def _stop(self, t: int, size: float, price: float, oid: str | None = None) -> None:
        order = {
            **self._names(), "id": oid or self._id("s"), "type": "stop_market", "size": size,
            "side": "sell" if self.position > 0 else "buy", "status": "resting",
            "reduce_only": True, "trigger_price": price, "requested_at": float(T0 + t),
        }  # fmt: skip
        self.stops[order["id"]] = order
        self._order(t, "created", order)

    def _cancel(self, t: int, order: dict) -> None:
        del self.stops[order["id"]]
        self._order(t, "canceled", order | {"status": "canceled", "canceled_at": float(T0 + t)})

    # ---- frames

    def _note(self, t: int) -> None:
        stops = [(o["trigger_price"], o["size"]) for o in self.stops.values()]
        self.trades[-1].states.append(State(t, abs(self.position), self.avg, stops))

    def _id(self, kind: str) -> str:
        self.ids += 1
        return f"{self.account}_{kind}{self.ids}"

    def _names(self) -> dict:
        return {"account_id": self.account, "market_id": "p|X", "provider": "p", "symbol": "X"}

    def _send(self, t: int, kind: str, **fields) -> None:
        frame = {"type": kind, "account_id": self.account, "time": T0 + t, **fields}
        self.records.append({"recv_ms": T0 + t, "src": "account", "frame": frame})

    def _order(self, t: int, event: str, order: dict) -> None:
        self._send(t, "order", event=event, order=dict(order))

    def _position(self, t: int, event: str, reason: str | None = None) -> None:
        trade = self.trades[-1]
        position = {
            **self._names(), "id": f"{self.account}_p{len(self.trades)}", "status": "open",
            "side": "long" if trade.side > 0 else "short", "size": abs(self.position),
            "opened_at": float(T0 + trade.opened), "entry_price": self.avg, "fees": trade.fees,
            "realized_pnl": trade.gross,
        }  # fmt: skip
        if event == "closed":
            position |= {"status": "closed", "close_reason": reason, "closed_at": float(T0 + t)}
        self._send(t, "position", event=event, position=position)

    def _tick(self, t: int) -> None:
        tick = {"type": "tick", "provider": "p", "symbol": "X", "kind": "mark", "time": T0 + t}
        frame = {"op": "events", "sub": "s", "events": [tick | {"price": str(self.price)}]}
        self.records.append({"recv_ms": T0 + t, "src": "market", "frame": frame})
        if self.position:
            self.trades[-1].results.append((self.price - self.avg) * self.position)


def _side(position: float) -> str:
    return "flat" if not position else "long" if position > 0 else "short"


def whole_day(*firms: Firm, prices: bool = True) -> list[dict]:
    """The recorded day of these accounts, with a heartbeat every 15 s and some quiet at the end."""
    end = max(f.end for f in firms) + 200 * S
    middle = [r for f in firms for r in f.records if prices or r["src"] == "account"]
    middle += [heartbeat(t) | {"recv_ms": T0 + t} for t in range(600, end, 15 * S)]
    start = [{"type": "hello", "resumed": False, "server_time": T0}]
    for f in firms:
        start.append({"type": "snapshot", "account_id": f.account, "orders": [], "positions": []})
    start.append({"type": "snapshot_end", "time": T0})
    first = [{"recv_ms": T0, "src": "account", "frame": x} for x in start]
    return first + sorted(middle, key=lambda r: r["recv_ms"])

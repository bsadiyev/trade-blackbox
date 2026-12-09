"""Write a synthetic raw log for the sample output: `examples/sample/events_2026-11-16.jsonl`.

Nothing here comes from a real account. Prices follow a made-up path, the account and order ids are
invented, and only the four trades below happen. The frame shapes copy those recorded on the
sandbox (`docs/api-notes.md`, fixtures under `python/tests/fixtures/`), so `rebuild` reads the file
exactly as it reads a real log. The account stream sends a heartbeat every 15 s, as the real one
does, so a live view cut at any moment sees a stream that is alive (`make_demo.py`).

    python examples/make_sample.py              # rewrite the sample log
    python -m blackbox rebuild --file examples/sample/events_2026-11-16.jsonl --out examples/sample

The four trades (times are seconds after 09:30 New York, 14:30 UTC):

1. Long with a bracket (stop and target) at entry; the target fills.
2. Long without a stop for 80 s, one add, then a stop that fills below its trigger.
3. Short with a bracket; the stop is canceled 40 s later; closed by hand at a loss.
4. Short 20 s after that loss, stop placed right after entry, half closed, the rest closed by hand.
"""

from __future__ import annotations

import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path

DAY = "2026-11-16"
BASE_MS = int(datetime(2026, 11, 16, 14, 30, tzinfo=UTC).timestamp() * 1000)
ACCOUNT = "acc_demo"
PROVIDER, SYMBOL = "composite", "XYZ100"
MARKET = f"{PROVIDER}|{SYMBOL}"
FEE_RATE = 0.000025  # fee / notional as seen on sandbox fills
SUB = 'ticks {"symbols":["XYZ100"],"providers":["composite"]}'
RECV_DELAY_MS = 150

WAYPOINTS = [
    (0, 26800), (30, 26805), (90, 26797), (150, 26840), (240, 26825), (380, 26862),
    (420, 26855), (480, 26858), (560, 26845), (640, 26818), (700, 26812), (760, 26806),
    (830, 26832), (850, 26829), (875, 26836), (930, 26808), (990, 26800),
    (1080, 26812), (1200, 26808),
]  # fmt: skip


def price_at(sec: float) -> float:
    for (t0, p0), (t1, p1) in zip(WAYPOINTS, WAYPOINTS[1:], strict=False):
        if t0 <= sec <= t1:
            base = p0 + (p1 - p0) * (sec - t0) / (t1 - t0)
            break
    else:
        base = WAYPOINTS[-1][1]
    return round(base + 1.5 * math.sin(sec / 7) + 1.0 * math.sin(sec / 23), 2)


def ms(sec: float) -> int:
    return BASE_MS + int(round(sec * 1000))


class Sim:
    def __init__(self) -> None:
        self.lines: list[tuple[int, int, dict]] = []  # (recv_ms, order of writing, record)
        self.seq = 0
        self.order_no = 0
        self.pos_no = 0
        self.size = 0.0  # signed
        self.avg = 0.0
        self.pnl = 0.0
        self.fees = 0.0
        self.opened_at = 0.0
        self.resting: dict[str, dict] = {}

    # ---- writing

    def put(self, recv_ms: int, src: str, frame: dict) -> None:
        self.lines.append(
            (recv_ms, len(self.lines), {"recv_ms": recv_ms, "src": src, "frame": frame})
        )

    def account(self, t_ms: int, frame: dict) -> None:
        self.seq += 1
        self.put(t_ms + RECV_DELAY_MS, "account", {"seq": self.seq, "account_id": ACCOUNT, **frame})

    def meta(self, sec: float, **frame) -> None:
        self.put(ms(sec), "meta", frame)

    # ---- orders

    def new_id(self) -> str:
        self.order_no += 1
        return f"ord_{self.order_no}"

    def _order(self, oid: str, **fields) -> dict:
        return {
            "account_id": ACCOUNT, "coin": SYMBOL, "id": oid, "market_id": MARKET,
            "provider": PROVIDER, "symbol": SYMBOL, "leverage": 12.0, "margin_mode": "isolated",
            "time_in_force": "gtc", "filled_size": 0.0, **fields,
        }  # fmt: skip

    def resting_order(self, sec: float, kind: str, trigger: float, *, parent: str | None = None):
        """A reduce-only stop (`stop_market`) or target (`take_profit`) for the whole position."""
        oid = self.new_id()
        size = abs(self.size)
        order = self._order(
            oid, type=kind, mode=kind, side="sell" if self.size > 0 else "buy", size=size,
            initial_size=size, trigger_price=trigger, reduce_only=True, status="resting",
            requested_at=float(ms(sec)), expected_price=trigger,
        )  # fmt: skip
        if parent:
            order["bracket_role"] = "stop_loss" if kind == "stop_market" else "take_profit"
            order["parent_order_id"] = parent
        self.resting[oid] = order
        self.account(
            ms(sec), {"event": "created", "order": dict(order), "time": ms(sec), "type": "order"}
        )
        return oid

    def cancel(self, sec: float, oid: str) -> None:
        order = self.resting.pop(oid)
        order.update(status="canceled", canceled_at=float(ms(sec)), cancel_reason="user")
        self.account(
            ms(sec), {"event": "canceled", "order": order, "time": ms(sec), "type": "order"}
        )

    def resize_resting(self, sec: float) -> None:
        """After an add or a partial exit the firm resizes the resting orders (`edited`)."""
        for order in self.resting.values():
            order["size"] = abs(self.size)
            self.account(
                ms(sec), {"event": "edited", "order": dict(order), "time": ms(sec), "type": "order"}
            )

    # ---- fills

    def fill(
        self, sec: float, side: str, size: float, *, price: float | None = None,
        oid: str | None = None, close_reason: str = "user",
        bracket: tuple[float, float] | None = None,
    ) -> None:  # fmt: skip
        t = ms(sec)
        price = price_at(sec) if price is None else price
        resting = self.resting.pop(oid, None) if oid else None
        oid = oid or self.new_id()
        signed = size if side == "buy" else -size
        before = self.size
        after = round(before + signed, 8)
        fee = round(price * size * FEE_RATE, 6)
        realized = 0.0
        if before and before * signed < 0:  # reducing
            realized = round((price - self.avg) * size * (1 if before > 0 else -1), 6)
        elif after:
            self.avg = (self.avg * abs(before) + price * size) / abs(after)
        self.size = after
        self.pnl += realized
        self.fees += fee
        side_after = "flat" if after == 0 else ("long" if after > 0 else "short")
        order_type = resting["type"] if resting else "market"
        fill = {
            "account_id": ACCOUNT, "coin": SYMBOL, "fee": fee, "id": oid, "market_id": MARKET,
            "notional": round(price * size, 6), "order_id": oid, "order_type": order_type,
            "position_side_after": side_after, "position_size_after": abs(after), "price": price,
            "provider": PROVIDER, "realized_pnl": realized, "reduce_only": bool(resting),
            "side": side, "size": size, "symbol": SYMBOL, "time": float(t),
        }  # fmt: skip
        self.account(t, {"fill": fill, "time": t, "type": "fill"})
        order = resting or self._order(
            oid, type="market", mode="market", side=side, size=size, initial_size=size,
            reduce_only=False, requested_at=float(t), expected_price=price,
        )  # fmt: skip
        order.update(
            status="filled", settled_at=float(t), fill_price=price, fee=fee, realized_pnl=realized,
            notional=round(price * size, 6), position_side_after=side_after,
            position_size_after=abs(after),
        )  # fmt: skip
        self.account(t, {"event": "filled", "order": order, "time": t, "type": "order"})
        if bracket is not None:  # stop and target attached to the entry order
            self.resting_order(sec, "stop_market", bracket[0], parent=oid)
            self.resting_order(sec, "take_profit", bracket[1], parent=oid)
        position = {
            "account_id": ACCOUNT, "coin": SYMBOL, "id": f"pos_{self.pos_no + (before == 0)}",
            "market_id": MARKET, "provider": PROVIDER, "symbol": SYMBOL, "leverage": 12.0,
            "margin_mode": "isolated", "entry_price": round(self.avg, 8),
            "fees": round(self.fees, 6), "funding": 0.0, "realized_pnl": round(self.pnl, 6),
            "side": "long" if (after or before) > 0 else "short",
            "size": abs(after) if after else abs(before),
        }  # fmt: skip
        if before == 0:
            self.pos_no += 1
            self.opened_at = float(t)
            event = "opened"
            position.update(status="open", opened_at=self.opened_at)
        elif after == 0:
            event = "closed"
            position.update(
                status="closed", opened_at=self.opened_at, closed_at=float(t),
                close_reason=close_reason, exit_price=price,
            )  # fmt: skip
        else:
            event = "changed"
            position.update(status="open", opened_at=self.opened_at)
        self.account(t, {"event": event, "position": position, "time": t, "type": "position"})
        if after == 0:
            for rest_id in list(self.resting):  # the rest of the bracket goes with the position
                self.cancel(sec, rest_id)
            self.avg = self.pnl = self.fees = 0.0
        elif before != 0:
            self.resize_resting(sec)


def build() -> list[dict]:
    sim = Sim()
    sim.meta(-5, type="start", version="0.1.0", env="sandbox", markets=[f"{PROVIDER}:{SYMBOL}"],
             channel="ticks")  # fmt: skip
    sim.meta(-4, type="connect", stream="market", resume=False)
    sim.meta(-4, type="connect", stream="account", resume=False)
    sim.put(ms(-3.9), "account", {
        "environment": "test", "heartbeat_interval_ms": 15000, "resumed": False,
        "server_time": ms(-4), "stream_id": "str_demo", "type": "hello",
    })  # fmt: skip
    sim.account(ms(-3.8), {"orders": [], "positions": [], "type": "snapshot"})
    sim.seq += 1
    sim.put(ms(-3.6), "account", {"seq": sim.seq, "accounts": 1, "time": ms(-3.7),
                                  "type": "snapshot_end"})  # fmt: skip
    sim.put(ms(-3.5), "market", {"op": "sub_ok", "id": 1, "sub": SUB, "snapshotBoundary": True})
    for sec in range(11, 1201, 15):  # account stream heartbeat every 15 s after `hello` (no seq)
        sim.put(ms(sec) + RECV_DELAY_MS, "account",
                {"time": ms(sec), "type": "heartbeat", "upstream_connected": True})  # fmt: skip
    for sec in range(0, 1201, 2):
        t = ms(sec)
        tick = {
            "type": "tick", "provider": PROVIDER, "symbol": SYMBOL, "kind": "mark",
            "price": f"{price_at(sec):.3f}", "time": t,
            "receivedAt": datetime.fromtimestamp(t / 1000, UTC).isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
        }  # fmt: skip
        sim.put(t + 120, "market", {"op": "events", "sub": SUB, "events": [tick]})

    # 1. long with a bracket at entry, the target fills
    sim.fill(40, "buy", 2.0, bracket=(26790.0, 26858.0))
    target = next(o for o, v in sim.resting.items() if v["type"] == "take_profit")
    sim.fill(370, "sell", 2.0, price=26858.0, oid=target, close_reason="take_profit")

    # 2. long, no stop for 80 s, one add, a stop that fills below its trigger
    sim.fill(450, "buy", 2.0)
    sim.fill(500, "buy", 1.0)
    stop = sim.resting_order(530, "stop_market", 26835.0)
    sim.fill(590, "sell", 3.0, price=26833.4, oid=stop, close_reason="stop_loss")

    # 3. short with a bracket, the stop is canceled, closed by hand at a loss
    sim.fill(700, "sell", 2.0, bracket=(26830.0, 26780.0))
    stop = next(o for o, v in sim.resting.items() if v["type"] == "stop_market")
    sim.cancel(740, stop)
    sim.fill(825, "buy", 2.0)

    # 4. short 20 s after the loss, stop right after entry, half closed, rest closed by hand
    sim.fill(845, "sell", 2.0)
    sim.resting_order(848, "stop_market", 26845.0)
    sim.fill(920, "buy", 1.0)
    sim.fill(985, "buy", 1.0)

    sim.meta(1205, type="stop", reason="interrupted")
    return [rec for _, _, rec in sorted(sim.lines, key=lambda x: (x[0], x[1]))]


def write(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for rec in build():
            fh.write(json.dumps(rec, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        Path(__file__).parent / "sample" / f"events_{DAY}.jsonl"
    )  # fmt: skip
    write(target)
    print(f"wrote {target}")

"""Orders that can still open or enlarge a position while the trader's rules allow no entry (D186).

One question, asked by the session screen and by the live alerts: which working orders would be an
entry or an add if they filled now. The order itself breaks no rule; what it would be is judged as
its fill would be. Limit and stop orders (D191) as they were recorded: a stop with a limit price was
never seen, and nothing is read from fields nobody has seen (docs/api-notes.md).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from .rebuild import CLOSED_STATUSES, EPS, Trade, _Builder, _num

MOST = 3  # rows on the screen; the rest is a number

# the words for the day or the pause a fill would come after or in
WHEN = {
    "ended": "after you ended the day",
    "limit": "after your daily limit",
    "session": "after the session deadline",
    "alerts": "after too many alerts",
    "pause": "during the pause",
    "break": "during the break",
}
LIMIT_STATES = {"session_deadline": "session", "state_limit": "alerts"}  # by code; else "limit"
PASSING = ("session", "pause", "break")  # these can end today: "now"
# the kinds of entry orders, by `type`: the word for one, and the field with its price
KINDS = {"limit": ("limit", "limit_price"), "stop_market": ("stop", "trigger_price")}


@dataclass(frozen=True)
class Resting:
    account_id: str
    order_id: str
    symbol: str
    side: str  # "buy" or "sell"
    kind: str  # "limit" or "stop"
    price: float  # of a stop: where it triggers
    placed: float | None  # server time, ms
    trade: Trade | None  # the position it would enlarge; None: an entry


def _price(o: dict) -> float | None:
    kind = KINDS.get(str(o.get("type")))
    return None if kind is None else _num(o.get(kind[1]))


def is_entry_order(o: dict) -> bool:
    """A limit or a stop order that is not bound to a position, whatever its status."""
    return (
        o.get("reduce_only") is False and o.get("side") in ("buy", "sell") and _price(o) is not None
    )


def _nearest(o: dict) -> float:
    """Sorts orders of one side and kind by which fills first: a buy limit waits below the market,
    so the highest does; a buy stop waits above it, so the lowest does; a sell is the other way."""
    falling = (o["side"] == "buy") == (o["type"] == "limit")
    return -_price(o) if falling else _price(o)


def can_open(builder: _Builder) -> list[Resting]:
    """The working orders whose fill would be an entry or an add, the oldest first. Orders against a
    position close it first, the ones nearest to the market before the others: only from the one on
    that would turn it around are they entries. Limits and stops are counted apart: they wait on the
    two sides of the market, as a target and a stop do, and once one of them has closed the position
    the other is an entry by itself (D191)."""
    out = []
    for key, orders in builder.orders.items():
        trade = builder.open.get(key)
        trade = trade if trade is not None and trade.size > EPS else None
        working = [
            o for o in orders.values()
            if is_entry_order(o) and o.get("status") not in CLOSED_STATUSES
        ]  # fmt: skip
        working.sort(key=_nearest)
        against: Counter[str] = Counter()  # by kind
        for o in working:
            adds = trade is not None and (o["side"] == "buy") == (trade.direction > 0)
            if trade is not None and not adds:
                left = (_num(o.get("size")) or 0.0) - (_num(o.get("filled_size")) or 0.0)
                against[o["type"]] += max(0.0, left)
                if against[o["type"]] <= trade.size + EPS:
                    continue  # it closes a part of the position, or all of it
            if adds and not trade.entry_known:
                continue  # no rule judges a position whose entry nobody recorded
            out.append(
                Resting(
                    key[0], o["id"], str(o.get("symbol") or key[1]), o["side"],
                    KINDS[o["type"]][0], float(_price(o)), _num(o.get("requested_at")),
                    trade if adds else None,
                )
            )  # fmt: skip
    return sorted(out, key=lambda r: (r.placed or 0.0, r.order_id))


# --------------------------------------------------------------------------- words


def price_text(x: float) -> str:
    """The price of an order in full, with two decimals at least: rounded, it is another price."""
    whole, _, rest = f"{x:.10f}".rstrip("0").partition(".")
    return f"{int(whole):,}".replace(",", " ") + "." + rest.ljust(2, "0")


@dataclass(frozen=True)
class Row:
    text: str  # "XYZ100 buy limit at 26 780.00"
    symbol: str
    count: int  # orders, copies on several accounts counted once
    account_ids: tuple[str, ...]


def rows_of(orders: Iterable[Resting]) -> list[Row]:
    """One row for a market, a side and a kind. An order copied to other accounts at the same price
    is one order; at another price it is its own."""
    groups: dict[tuple[str, str, str], list[Resting]] = {}
    for r in orders:
        groups.setdefault((r.symbol, r.side, r.kind), []).append(r)
    rows = []
    for (symbol, side, kind), group in groups.items():
        most: Counter[float] = Counter()
        for account in {r.account_id for r in group}:
            most |= Counter(r.price for r in group if r.account_id == account)
        count, low, high = most.total(), min(most), max(most)
        at = price_text(low)
        if count == 1:
            text = f"{symbol} {side} {kind} at {at}"
        elif low == high:
            text = f"{count} {symbol} {side} {kind}s at {at}"
        else:
            text = f"{count} {symbol} {side} {kind}s, {at} to {price_text(high)}"
        rows.append(Row(text, symbol, count, tuple(dict.fromkeys(r.account_id for r in group))))
    return rows


def more_orders(n: int) -> str:
    return f"{n} more order{'s' * (n != 1)}"


def _fills(row: str) -> str:
    return f"{row}{',' * (', ' in row)} can still fill."


def follows(orders: Iterable[Resting], state: str) -> str:
    """What a fill would be: "A fill today counts as an entry after you ended the day."."""
    kinds = {r.trade is None for r in orders}
    does = " or ".join(
        ["counts as an entry"] * (True in kinds) + ["adds to your position"] * (False in kinds)
    )
    return f"A fill {'now' if state in PASSING else 'today'} {does} {WHEN[state]}."


def block(
    orders: list[Resting], tail: str, where: Callable[[tuple[str, ...]], str]
) -> dict[str, Any] | None:
    """The orders as the session screen shows them. `where`: " on Sandbox ··4821", or ""."""
    if not orders:
        return None
    rows = rows_of(orders)
    texts = [row.text + where(row.account_ids) for row in rows]
    count, rest = sum(row.count for row in rows), sum(row.count for row in rows[MOST:])
    one = len(texts) == 1
    return {
        "count": count,
        "head": _fills(texts[0]) if one else "These orders can still fill:",
        "rows": [] if one else texts[:MOST] + [f"+ {more_orders(rest)}"] * bool(rest),
        "tail": tail,
    }


def placed_text(orders: list[Resting], state: str) -> str:
    """The alert about orders placed while no entry is allowed: one, for all placed together."""
    rows = rows_of(orders)
    count = sum(row.count for row in rows)
    if count == 1:
        return f"Placed {WHEN[state]}: {rows[0].text}"
    symbols = list(dict.fromkeys(row.symbol for row in rows))
    named, rest = symbols[:2], len(symbols) - 2
    markets = ", ".join(named) + (f" and {rest} more" if rest > 0 else "")
    return f"{count} orders placed {WHEN[state]}: {markets}"


def still_text(orders: list[Resting]) -> str:
    """One line for the message about a limit or a pause that begins while orders wait."""
    if not orders:
        return ""
    rows = rows_of(orders)
    if len(rows) == 1:
        return _fills(rows[0].text)
    return f"{sum(row.count for row in rows)} orders can still fill."

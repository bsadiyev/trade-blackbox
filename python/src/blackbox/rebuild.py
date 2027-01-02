"""Rebuild `fills_<day>.csv` and `trades_<day>.csv` from a raw log. A pure function of the log.

Only frame fields confirmed in sandbox are read (docs/api-notes.md, scenarios of 2026-12-02 and
2026-12-05): account frames `type`, `time`, `event`, `fill{...}`, `order{...}`, `position{...}`,
snapshot `positions[]` (`market_id`, `side`, `size`, and for an entry nobody recorded `provider`,
`symbol`, `opened_at`, `entry_price`, `fees`, `realized_pnl`), hello `server_time`; market
`events[]` ticks `provider`, `symbol`, `price`, `time`; REST `GET /v1/fills` items (`id`,
`account_id`, `market_id`, `side`, `size`, `fill_price`, `fee`, `realized_pnl`,
`position_side_after`, `position_size_after`, `settled_at`, `type`). Meta `start` = a restart of
the recorder.

Closed by the firm (D165): at a Trader Lockout the firm cancels the orders and closes the position,
and the frames say `user`, as for the trader. `account` / `updated` with `locked_out: true` comes
right after; it turns the close into `LOCKOUT` (`_Closing`).

Gaps (D26): a trade whose position is missing from a later snapshot, or that is still open when a
new entry arrives, is closed with `incomplete=gap`. A REST fill the stream never delivered, settled
inside the gap, supplies the exit; without one the exit stays empty. Excursions stop where the
stream stopped. A position in a snapshot with no trade was opened in the gap (D119): the trade
starts from the position, with `incomplete=no_entry`.
Events replayed after a break (`replay: true`, D120) are applied at their own times before the
snapshots of that stream: `fill`, `order` with `attached_stop_loss_price` and `stop_loss_order_id`,
`position`; `snapshot_end` tells in `replay.complete` whether that was all.

Tick gaps: while the market data socket is down (a market `disconnect` meta, or a restart, until the
next tick) MAE/MFE cannot see the price. A trade open during such a gap gets `incomplete=tick_gap`.
On the hosted version markets are subscribed and dropped while recording (D76): each `subscribe`
meta with a `market` opens a window of that market at its first tick after, an `unsubscribe` closes
it at its `until_ms`, a disconnect or a restart at the market's last tick. A trade on such a market
that is not inside one window, as a position opened before its market was recorded, gets
`tick_gap` too. `Trade.no_price` says how long it had no price and where (D125).

Midnight (D62): when the recorder ran across New York midnight, the new day's log opens with a
`rotate` meta. `rebuild_log` then reads the day before as well, as far back as the entry of a trade
that was still open, so a trade closed on the new day carries its whole life. It belongs to the
table of every day in which it had a fill.

Times are the server's (`fill.time`, order times, tick `time`), never `recv_ms`:
the PC clock may be off.
Excursions use `mark` ticks plus fill prices (D23). Formats: docs/data-schema.md.
"""

from __future__ import annotations

import bisect
import copy
import csv
import json
from array import array
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from itertools import groupby
from pathlib import Path
from typing import Any

from .accounts import META as ACCOUNTS_META
from .accounts import Accounts, accounts_before
from .days import trading_day
from .files import is_file
from .logfiles import LOST_META, day_lines, log_file
from .midnight import META as MIDNIGHT_META
from .price_runs import PriceRun, day_runs

EPS = 1e-9
SAME_OPEN_MS = 1000  # `opened_at` of a position is the time of its first fill (api-notes)
PRICE_SOURCE = "mark"
MAX_DAYS_BACK = 14  # how many logs without a `midnight` line are searched for an entry
# between two steps of the firm as it closes an account and locks it: 0.4 s at most was seen
LOCKOUT_STEP_MS = 2000
ORDER_TIMES = {"created": "requested_at", "canceled": "canceled_at", "filled": "settled_at"}
CLOSED_STATUSES = {"filled", "canceled", "cancelled", "rejected", "expired"}
CLOSE_REASON_EXIT = {
    "stop_loss": "STOP",
    "take_profit": "TAKE",
    "liquidation": "LIQUIDATION",
    "reversal": "REVERSAL",
    "system": "SYSTEM",
}

FILL_COLUMNS = [
    "trading_day", "time_utc", "account_id", "market_id", "provider", "symbol",
    "order_id", "fill_id", "trade_no", "kind", "order_fill_no", "side", "size", "price",
    "notional", "fee", "realized_pnl", "position_side_after", "position_size_after", "bracket_role",
    "source",
]  # fmt: skip

TRADE_COLUMNS = [
    "trade_no", "trading_day", "account_id", "market_id", "provider", "symbol", "side",
    "entry_order_id", "exit_order_id", "entry_time_utc", "exit_time_utc", "duration_sec",
    "entry_size", "max_size", "adds", "partial_exits", "entry_fills", "exit_fills",
    "first_entry_price", "avg_entry", "avg_exit", "entry_notional_usd",
    "result_usd_gross", "fees_usd", "swap_usd", "result_usd_net", "firm_realized_pnl", "result_bps",
    "mae_usd", "mae_bps", "mae_time_utc", "size_at_mae",
    "mfe_usd", "mfe_bps", "mfe_time_utc", "price_source",
    "stop_at_entry", "initial_risk_usd", "result_r", "mae_r", "mfe_r",
    "risk_usd_max", "size_at_max_risk", "max_uncovered_size", "no_stop_sec",
    "exit_reason", "close_reason", "incomplete", "sanity", "env",
]  # fmt: skip


# --------------------------------------------------------------------------- reading


def read_log(path: Path, market: bool = True) -> Iterator[dict]:
    """Yield `{"recv_ms", "src", "frame"}` records; `.gz` is read transparently.

    A line that does not parse (e.g. cut off when the process was killed) is skipped.
    The prices come from their own files (D128), each at its place among the other lines.
    `market=False` leaves them out, most of a day's log, without reading them.
    """
    for line in day_lines(path, market):
        rec = parse_line(line)
        if rec is not None:
            yield rec


def read_runs(path: Path) -> Iterator[dict | PriceRun]:
    """`read_log` for the rebuild and the recorder status: the prices come as runs of many lines,
    several times faster (D146)."""
    for item in day_runs(path):
        rec = item if isinstance(item, PriceRun) else parse_line(item)
        if rec is not None:
            yield rec


def parse_line(line: bytes) -> dict | None:
    """The record of one line of a log, None when it is not one."""
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    if isinstance(rec, dict) and isinstance(rec.get("frame"), (dict, list, str)):
        return rec
    return None


# --------------------------------------------------------------------------- model


def _rotate_to(rec: dict, back: bool = False) -> str | None:
    """The day a `rotate` record opens, when it is a later one (`back`: an earlier one)."""
    frame = rec.get("frame")
    if rec.get("src") != "meta" or not isinstance(frame, dict) or frame.get("type") != "rotate":
        return None
    old, new = str(frame.get("from_day")), str(frame.get("to_day"))
    return new if (new < old if back else new > old) else None


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _signed(side: str | None, size: float) -> float:
    if side == "long":
        return size
    if side == "short":
        return -size
    return 0.0


@dataclass
class FillRow:
    time_ms: float
    account_id: str
    market_id: str
    provider: str
    symbol: str
    order_id: str
    fill_id: str
    side: str
    size: float
    price: float
    notional: float | None
    fee: float
    realized_pnl: float
    side_after: str
    size_after: float
    kind: str = ""
    order_fill_no: int = 1
    trade_no: int | None = None
    bracket_role: str | None = None
    source: str = "stream"  # "rest": a fill the stream never delivered (D26)


@dataclass
class _Window:
    """A market subscribed while recording (D76): from its first tick until it was dropped."""

    since: float
    until: float = float("inf")
    cut: bool = False  # ended by a lost connection or a restart, not because nobody needed it


@dataclass(frozen=True)
class NoPrice:
    """How long a trade had no price of its market (D125)."""

    ms: float
    first: bool  # all of it right after the entry
    late: bool  # nobody had asked for the market's prices at the entry: no session, or not in it


@dataclass
class Trade:
    no: int
    account_id: str
    market_id: str
    provider: str
    symbol: str
    direction: int  # +1 long, -1 short
    entry_order_id: str
    entry_time: float
    first_entry_price: float | None
    incomplete: set[str] = field(default_factory=set)
    # position state
    size: float = 0.0
    avg_entry: float = 0.0
    max_size: float = 0.0
    entry_size: float = 0.0
    entry_notional: float = 0.0
    add_orders: dict[str, float] = field(default_factory=dict)  # order -> its first fill, ms
    reduce_orders: set[str] = field(default_factory=set)
    entry_fills: int = 0
    exit_fills: int = 0
    exit_qty: float = 0.0
    exit_value: float = 0.0
    gross: float = 0.0
    fees: float = 0.0
    # (time, price, size_before, avg_before, size_after, avg_after) per fill, for excursions
    path: list[tuple[float, float, float, float, float, float]] = field(default_factory=list)
    # exit
    exit_order_id: str | None = None
    exit_time: float | None = None
    exit_order_type: str | None = None
    close_reason: str | None = None
    firm_realized_pnl: float | None = None
    # stops and risk
    waiting: bool = False  # carried over midnight, without a fill in the new day yet
    initial_pending: bool = True
    stop_at_entry: float | None = None
    # the first stop, at the entry or later: (price, average entry then, time)
    first_stop: tuple[float, float, float] | None = None
    initial_risk: float | None = None
    risk_max: float | None = None
    # now and at the observation before: the risk, and the stop farthest from the entry (the last
    # one known, when there is none now)
    risk_now: float | None = None
    risk_before: float | None = None
    stop_far: float | None = None
    stop_far_before: float | None = None
    size_at_max_risk: float | None = None
    max_uncovered: float = 0.0
    stop_short: float = 0.0  # the size its stops left uncovered, when it last had any
    # since when some of its size has had no stop, all of it or a part; None: a stop covers it all
    uncovered_since: float | None = None
    no_stop_ms: float = 0.0
    last_t: float | None = None
    last_has_stop: bool = False
    stop_at_exit: bool = False
    by_lockout: bool = False  # closed by the firm as a Trader Lockout began (D165)
    # excursions
    mae: tuple[float, float, float, float] | None = None  # (usd, bps, time, size)
    mfe: tuple[float, float, float, float] | None = None
    # gap (D26): last time the stream was known to be live, and when the gap was noticed
    gap_from: float | None = None
    gap_to: float | None = None
    no_price: NoPrice | None = None  # what `tick_gap` stands for (D125), set with it
    env: str = ""  # the environment of its account (D114), set when the tables are made
    carried: bool = False  # opened before the New York midnight that starts this day's log
    # opened while nobody watched: its time, price, size and costs come from the firm's position
    # in the next snapshot, its stop at the entry is not known (D119)
    from_position: bool = False
    # held over the midnight this day's log began with, and the log says so (D168): the trade is in
    # the day's table from the start, and its stop, size and adds go on being judged
    over_midnight: bool = False
    # its net result at midnight, the open part at the price then; None: that price is not known
    day_base: float | None = None
    key: int = 0  # its own in one builder and kept over midnight, unlike `no`

    @property
    def after_midnight(self) -> float | None:
        """The part of a closed trade's net result that belongs to the day it closed on; None for a
        trade of that day alone, and when the part is not known."""
        if self.day_base is None or self.incomplete & {"gap", "restart"}:
            return None
        return self.gross - self.fees - self.day_base

    @property
    def entry_known(self) -> bool:
        """When and at which price the trade was opened: from its first fill or the position."""
        return self.entry_order_id is not None or self.from_position

    @property
    def price_key(self) -> tuple[str | None, str | None]:
        """Where this trade's prices are: ticks carry the stream name of a market (`BTCUSDT`), a
        fill its short name (`BTC`); `market_id` is `provider|stream name` (D95)."""
        provider, _, coin = (self.market_id or "").partition("|")
        return (provider, coin) if provider and coin else (self.provider, self.symbol)

    @property
    def open(self) -> bool:
        return self.exit_time is None

    def advance(self, t: float) -> None:
        """Account the time since the last observation with the stop state seen then."""
        if self.last_t is not None and t > self.last_t:
            if not self.last_has_stop:
                self.no_stop_ms += t - self.last_t
            self.last_t = t

    def observe(self, t: float, stops: list[tuple[float, float]]) -> None:
        """Record risk for the current size, average entry and active stops `(trigger, size)`."""
        risk, covered, weighted = _risk(self.direction, self.size, self.avg_entry, stops)
        if self.initial_pending:
            self.initial_pending = False
            if risk is not None:
                self.initial_risk = risk
                self.stop_at_entry = weighted
        self.risk_before, self.risk_now = self.risk_now, risk
        self.stop_far_before = self.stop_far
        if risk is not None:
            self.stop_far = (min if self.direction > 0 else max)(s[0] for s in stops)
        if self.first_stop is None and weighted is not None:
            self.first_stop = (weighted, self.avg_entry, t)
        if risk is not None and (self.risk_max is None or risk > self.risk_max + EPS):
            self.risk_max = risk
            self.size_at_max_risk = self.size
        self.max_uncovered = max(self.max_uncovered, self.size - covered)
        if stops:
            self.stop_short = self.size - covered
        if self.size - covered <= EPS:
            self.uncovered_since = None
        elif self.uncovered_since is None:
            self.uncovered_since = t
        self.last_has_stop = bool(stops)
        self.last_t = t if self.last_t is None else max(self.last_t, t)


def _risk(
    direction: int, size: float, avg: float, stops: list[tuple[float, float]]
) -> tuple[float | None, float, float | None]:
    """Size x distance from average entry to the stops, farthest stop first (conservative).

    Returns (risk_usd, covered_size, quantity-weighted stop price); risk is None without stops.
    """
    if not stops or size <= EPS:
        return None, 0.0, None
    remaining, risk, covered, value = size, 0.0, 0.0, 0.0
    for trigger, qty in sorted(stops, key=lambda s: -(avg - s[0]) * direction):
        take = min(qty, remaining)
        if take <= EPS:
            break
        risk += take * (avg - trigger) * direction
        covered += take
        value += take * trigger
        remaining -= take
    return risk, covered, value / covered if covered > EPS else None


# --------------------------------------------------------------------------- rebuild


class Ticks:
    """The prices of one market in arrival order: server times and prices in two flat arrays,
    16 bytes a tick instead of a tuple of two Python numbers (a day of prices stays small)."""

    __slots__ = ("times", "prices")

    def __init__(self) -> None:
        self.times = array("q")
        self.prices = array("d")

    def append(self, t: int, price: float) -> None:
        self.times.append(t)
        self.prices.append(price)

    def extend(self, times: array, prices: array) -> None:
        self.times.extend(times)
        self.prices.extend(prices)

    def __len__(self) -> int:
        return len(self.times)

    def __getitem__(self, i: int) -> tuple[int, float]:
        return self.times[i], self.prices[i]

    def __iter__(self) -> Iterator[tuple[int, float]]:
        return zip(self.times, self.prices, strict=True)

    @property
    def last(self) -> float | None:
        return self.prices[-1] if self.prices else None

    def since(self, t0: float) -> Ticks:
        """The ticks at or after `t0`, in the same order."""
        out = Ticks()
        for t, price in self:
            if t >= t0:
                out.append(t, price)
        return out


@dataclass
class Result:
    fills: list[FillRow]
    trades: list[Trade]
    skipped_replays: int = 0
    accounts: Accounts = field(default_factory=Accounts)


@dataclass
class TradeEvent:
    """One change to a trade, in the order the rebuild applied it (input of the alert engine).

    `kind`: "entry", "add", "reduce", "exit" or "stop" (stop state observed after a batch).
    `has_stop`: an active stop covers the position after the batch (for exits: before the exit).
    `reversal`: the exit and the next entry came from one order.
    `gap`: the exit was seen only as a gap (D26).
    `seen`: for an entry nobody watched (D119), when the position was first seen; whether it had a
    stop before that is not known.
    `after`: for a stop found moved after a break (D120), when the break began: it was moved at some
    time between then and `time`.
    """

    kind: str
    time: float
    trade: Trade
    fill: FillRow | None = None
    has_stop: bool = False
    reversal: bool = False
    gap: bool = False
    seen: float | None = None
    after: float | None = None


Listener = Callable[[TradeEvent], None]


@dataclass
class _Excursions:
    """MAE and MFE of a trade, and what they were computed from."""

    path: tuple[tuple[float, ...], ...]
    places: list[tuple[int, int]]  # of the prices between the fills
    mae: tuple[float, float, float, float] | None
    mfe: tuple[float, float, float, float] | None


@dataclass
class _Snapshot:
    """What a new stream says of one account."""

    account_id: str
    held: dict[str, dict]  # positions by market
    orders: list[dict]
    gap_from: float | None  # last time heard before this stream
    seen: float | None  # its start


@dataclass
class _Before:
    """An open trade as it was before the firm may have begun to close it."""

    trade: Trade
    has_stop: bool
    no_stop_ms: float
    max_uncovered: float
    stop_short: float


@dataclass
class _Closing:
    """Orders canceled and positions closed at the market, each soon after the one before (D165).
    When the account is locked right after them, it was the firm: one by one it cancels the orders,
    closes the positions and locks. The trader needs longer from a close to a lockout."""

    last: float  # time of the latest step
    before: dict[tuple[str, str], _Before]
    closed: list[Trade] = field(default_factory=list)
    # markets where a close canceled what was left (`reduce_only`): the firm cancels first
    by_hand: set[tuple[str, str]] = field(default_factory=set)


def _replayed(frame: dict) -> bool:
    """An event sent again after a break. The frame's `time` and `seq` are those of the replay; the
    times inside the event are its own."""
    return frame.get("replay") is True


def _missed_time(frame: dict) -> float | None:
    """When a replayed event happened: events of one action have the same time."""
    kind = frame.get("type")
    inner = frame.get(kind) if isinstance(frame.get(kind), dict) else {}
    name = {"fill": "time", "position": "closed_at"}.get(kind)
    if kind == "order":
        name = ORDER_TIMES.get(frame.get("event"))
    return _num(inner.get(name)) if name else None


def _actions(missed: list[dict]) -> Iterator[list[dict]]:
    """Replayed events by action, in the order they happened. One without a time of its own belongs
    to the event before it."""
    timed, last = [], float("-inf")
    for frame in missed:
        t = _missed_time(frame)
        last = last if t is None else t
        timed.append((last, frame))
    timed.sort(key=lambda x: x[0])
    for _, action in groupby(timed, key=lambda x: x[0]):
        yield [frame for _, frame in action]


class _Builder:
    """`keep_ticks=False`: trade events only, no prices stored (live alerts). MAE/MFE need them,
    so `finish` must not be used then."""

    def __init__(self, listener: Listener | None = None, keep_ticks: bool = True) -> None:
        self.listener = listener
        self.keep_ticks = keep_ticks
        self.events: list[TradeEvent] = []  # queued until the end of the batch
        self.fills: list[FillRow] = []
        self.trades: list[Trade] = []
        self.open: dict[tuple[str, str], Trade] = {}
        self.pending_close: dict[tuple[str, str], Trade] = {}
        self.orders: dict[tuple[str, str], dict[str, dict]] = {}
        self.order_index: dict[str, dict] = {}
        self.made = 0  # trades so far: `Trade.key`
        self.fill_ids: set[str] = set()
        self.order_fill_count: dict[str, int] = {}
        self.ticks: dict[tuple[str, str], Ticks] = {}
        # MAE and MFE by trade number, with what they were computed from: a view made again while
        # the log grows does not read the prices of a closed trade again
        self.excursions: dict[int, _Excursions] = {}
        # the lowest and the highest price of an open trade (`view._price_range`), kept likewise
        self.price_ranges: dict[tuple, tuple[int, int, float, float]] = {}
        self.batch: list[dict] = []
        self.batch_time: Any = None
        self.skipped_replays = 0
        self.last_stream_time: float | None = None  # newest server `time` on the account stream
        self.gap_from: float | None = None  # last stream `time` before the current stream began
        self.stream_start: float | None = None  # `hello.server_time` of the current stream
        # snapshots of a new stream, used once the events replayed after them are applied, and those
        # events (D120)
        self.snapshots: list[_Snapshot] = []
        self.missed: list[dict] = []
        self.missed_roles: dict[str, str | None] = {}  # `bracket_role` of replayed orders
        self.asked: float | None = None  # `since` of the latest `resume`
        self.cut: list[Trade] = []  # open at the last restart, flagged until the replay is complete
        self.rest_fills: dict[str, dict] = {}  # REST fill items by id
        self.last_tick: float | None = None  # newest tick server `time`, any market
        self.market_down = False  # a market disconnect was logged and no tick came since
        self.tick_gaps: list[tuple[float, float]] = []  # (last tick before, first tick after)
        # markets subscribed while recording (D76), by (provider, symbol)
        self.windows: dict[tuple[str, str], list[_Window]] = {}
        self.window_wait: set[tuple[str, str]] = set()  # subscribed, no tick yet
        self.market_tick: dict[tuple[str, str], float] = {}  # newest tick by market
        self.gap_trades: list[tuple[tuple[str, str], Trade]] = []
        # (account id, market id) open at midnight by the log, their trades in no log here (D177)
        self.unfollowed: set[tuple[str, str]] = set()
        self.rotated: str | None = None  # day of a `rotate` just read: the next record opens it
        self.day = ""  # the day begun with the last `rotate`
        self.days = 0  # how many times a new day began
        self.accounts = Accounts()  # the environment and the number of each account (D114)
        self.closing: _Closing | None = None  # what a Trader Lockout may end (D165)

    # ---- input

    def feed(self, rec: dict | PriceRun) -> None:
        run = rec if isinstance(rec, PriceRun) else None
        if self.rotated:  # only now: the same line also ends the old day's log
            if run is None and _rotate_to(rec, back=True):  # the PC clock set back over midnight
                self.rotated = None
            elif self.rotated > self.day:
                self.start_day(self.rotated)
            else:
                self.rotated = None
        if run is not None:
            if self.keep_ticks:
                self._price_run(run)
            return
        src, frame = rec.get("src"), rec.get("frame")
        if not isinstance(frame, dict):
            return
        if src != "meta":  # a `start` closes the batch before it first
            self.accounts.feed(rec)
        if src == "account":
            t = frame.get("time")
            if self.batch and t != self.batch_time:
                self.flush()
            self.batch.append(frame)
            self.batch_time = t
            if frame.get("type") == "snapshot_end":
                self.flush()  # the missed events are out before anything else happens (D120)
            if isinstance(t, int) and frame.get("type") != "hello" and not _replayed(frame):
                self.last_stream_time = t
        elif src == "market":
            if self.keep_ticks:
                self._ticks(frame)
        elif src == "rest":
            self._rest(frame)
        elif src == "meta" and frame.get("type") == "start":
            self.flush()
            for trade in self.open.values():
                if "restart" not in trade.incomplete:
                    trade.incomplete.add("restart")
                    self.cut.append(trade)
            self.asked = None
            self.market_down = True  # no ticks while the recorder was not running
            self._close_windows()
            self.accounts.feed(rec)
            self._leave_env()
        elif src == "meta" and frame.get("type") == "resume":
            self.asked = _num(frame.get("since"))
        elif src == "meta" and frame.get("type") == ACCOUNTS_META:
            self.accounts.feed(rec)
        elif src == "meta" and frame.get("type") == "disconnect":
            if frame.get("stream") == "market":
                self.market_down = True
                self._close_windows()
        elif src == "meta" and frame.get("type") == LOST_META:
            # an hour of prices cannot be read (D128): a gap from the last tick to the next one
            self.market_down = True
            if self.last_tick is None:
                self.last_tick = 0.0
        elif src == "meta" and frame.get("type") in ("subscribe", "unsubscribe", "idle"):
            self._window(frame)
        elif src == "meta" and frame.get("type") == "rotate":
            self.rotated = _rotate_to(rec)
        elif src == "meta" and frame.get("type") == MIDNIGHT_META:
            self._midnight(frame.get("prices"))
            opened = {(x[0], x[1]) for x in frame.get("open") or []}
            self.unfollowed = opened - set(self.open)

    def start_day(self, day: str) -> None:
        """New York midnight: the tables start empty, the open trades, orders and gaps go on.
        Trades are numbered from 1 again, in the order of their first fill in the new day."""
        self.flush()
        self.rotated, self.day = None, day
        self.unfollowed = set()
        self.days += 1
        self.fills, self.trades, self.gap_trades = [], [], []
        self.skipped_replays = 0
        first: dict[tuple[str, str], float] = {}  # earliest entry still open, by market
        for trade in self.open.values():
            trade.carried = trade.waiting = True
            trade.over_midnight, trade.day_base = False, None
            key = trade.price_key
            first[key] = min(first.get(key, trade.entry_time), trade.entry_time)
        self.ticks = {k: v.since(first[k]) for k, v in self.ticks.items() if k in first}
        # the numbers start again, and so do the places of the prices
        self.excursions, self.price_ranges = {}, {}

    def _midnight(self, prices: Any) -> None:
        """The trades open at midnight enter the new day at once, each with its result by then
        (D168). A log without this line is older: there they enter with their first change."""
        self.flush()
        prices = prices if isinstance(prices, dict) else {}
        for trade in self.open.values():
            if not trade.carried or trade.over_midnight:
                continue  # the clock was set back over midnight: the line came before
            self._into_day(trade)
            trade.over_midnight = True
            found = prices.get("|".join(map(str, trade.price_key)))
            price = _num(found.get("price")) if isinstance(found, dict) else None
            if price is not None and trade.entry_known:
                open_part = (price - trade.avg_entry) * trade.direction * trade.size
                trade.day_base = trade.gross - trade.fees + open_part

    def _key(self) -> int:
        self.made += 1
        return self.made

    def _into_day(self, trade: Trade) -> None:
        """A trade open since an earlier day enters this day's table with its first change."""
        if trade.waiting:
            trade.waiting = False
            trade.no = len(self.trades) + 1
            self.trades.append(trade)

    def snapshot(self) -> _Builder:
        """A copy to `flush` and `finish` while this builder goes on reading the log: the day view
        of a growing log (`dashboard.LiveView`). The prices are shared, not copied: `finish` only
        reads them, and they are the bulk of the memory. `excursions` and `price_ranges` are shared
        too, so what one copy computed serves the next."""
        shared = (self.ticks, self.excursions, self.price_ranges)
        memo = {id(self.listener): None} | {id(x): x for x in shared}
        snap = copy.deepcopy(self, memo)
        snap.listener = None
        return snap

    def finish(self) -> Result:
        if not self.keep_ticks:
            raise RuntimeError("built without price ticks: no MAE/MFE")
        self.flush()
        self._settle()
        self.listener = None  # REST exits applied below come after the stream: no events
        for key, trade in self.gap_trades:
            self._rest_exit(key, trade)
        for trade in self.open.values():
            self._into_day(trade)  # held since an earlier day, nothing happened to it: still open
            trade.incomplete.add("open")
        if self.market_down and self.last_tick is not None:
            self.tick_gaps.append((self.last_tick, float("inf")))  # down until the log ends
        for trade in self.trades:
            trade.env = self.accounts.env_of(trade.account_id)
            _excursions(trade, self.ticks.get(trade.price_key), self.excursions)
            if trade.entry_order_id is not None and (
                _overlaps(trade, self.tick_gaps) or self._outside_windows(trade)
            ):
                trade.incomplete.add("tick_gap")
                trade.no_price = self._no_price(trade)
        self.fills.sort(key=lambda f: f.time_ms)
        return Result(self.fills, self.trades, self.skipped_replays, self.accounts)

    # ---- markets subscribed while recording (D76)

    def _window(self, frame: dict) -> None:
        if frame.get("stream") != "market":
            return
        if frame["type"] == "idle":
            self._close_windows()
            return
        text = frame.get("market")
        provider, _, symbol = text.partition(":") if isinstance(text, str) else ("", "", "")
        if not provider or not symbol:
            return  # the fixed subscriptions of `record --market`: nothing to track
        key = (provider, symbol)
        windows = self.windows.setdefault(key, [])
        is_open = bool(windows) and windows[-1].until == float("inf")
        if frame["type"] == "subscribe":
            if not is_open:
                self.window_wait.add(key)
            return
        self.window_wait.discard(key)
        if is_open:
            until = frame.get("until_ms")
            if not isinstance(until, (int, float)) or isinstance(until, bool):
                until = self.market_tick.get(key, windows[-1].since)
            windows[-1].until = max(float(until), windows[-1].since)

    def _close_windows(self) -> None:
        """The socket is gone: every open window ends at its market's last tick."""
        self.window_wait.clear()
        for key, windows in self.windows.items():
            if windows and windows[-1].until == float("inf"):
                windows[-1].until = self.market_tick.get(key, windows[-1].since)
                windows[-1].cut = True

    def _outside_windows(self, trade: Trade) -> bool:
        """True for a trade on a market subscribed while recording that no window covers whole."""
        windows = self.windows.get(trade.price_key)
        if windows is None:
            return False
        start, end = trade.entry_time, _watched_until(trade)
        return not any(w.since <= start and end <= w.until for w in windows)

    def _no_price(self, trade: Trade) -> NoPrice:
        """How long a trade flagged `tick_gap` had no price of its market (D125)."""
        start, end = trade.entry_time, _watched_until(trade)
        if end == float("inf"):  # still open: up to the newest time in the log
            end = max(start, self.last_stream_time or start, self.last_tick or start)
        gaps, at = list(self.tick_gaps), start
        windows = self.windows.get(trade.price_key)
        for w in windows or []:
            if w.until > at:
                gaps.append((at, w.since))  # empty when the window began before
                at = w.until
        if windows is not None:
            gaps.append((at, end))
        missed, first, at = 0.0, False, start
        for lo, hi in sorted(gaps):
            lo, hi = max(lo, at), min(hi, end)
            if hi > lo:
                first = first or lo <= start
                missed += hi - lo
                at = hi
        only_first = first and missed >= at - start - EPS
        # not asked for at the entry: no window before it, or one that ended by itself
        before = [w for w in windows or [] if w.since <= start]
        late = windows is not None and (
            not before or (before[-1].until <= start and not before[-1].cut)
        )
        return NoPrice(missed, only_first, late)

    def _leave_env(self) -> None:
        """The key of another environment was connected (D114): the positions of the one before are
        not watched any more. Their trades end here for the screens, flagged `gap`."""
        left = False
        for key, trade in list(self.open.items()):
            if self.accounts.env_of(key[0]) != self.accounts.env:
                self._gap_close(key, trade, self.last_stream_time, None)
                left = True
        if left:
            self.flush()  # hands the events on

    # ---- gaps (D26)

    def _rest(self, frame: dict) -> None:
        path, body = frame.get("path"), frame.get("body")
        # the firm may serve it with or without `/v1` (`RestReader.startup_accounts`)
        if not str(path).partition("?")[0].endswith("/fills") or not isinstance(body, dict):
            return
        for item in body.get("data") or []:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                self.rest_fills[item["id"]] = item

    def _gap_close(self, key, trade: Trade, gap_from: float | None, gap_to: float | None) -> None:
        """Close a trade whose position vanished while the stream was not watching."""
        self._into_day(trade)
        trade.incomplete.add("gap")
        trade.gap_from = gap_from if gap_from is not None else trade.last_t
        trade.gap_to = gap_to
        trade.size = 0.0
        self.open.pop(key, None)
        self.gap_trades.append((key, trade))
        t = gap_to if gap_to is not None else trade.gap_from
        self._event("exit", t if t is not None else trade.entry_time, trade, gap=True)

    def _rest_exit(self, key, trade: Trade) -> None:
        """Apply REST fills the stream never delivered, settled inside the trade's gap."""
        lo = trade.gap_from if trade.gap_from is not None else trade.entry_time
        hi = trade.gap_to if trade.gap_to is not None else float("inf")
        rows = []
        for item in self.rest_fills.values():
            t = _num(item.get("settled_at"))
            if (
                item["id"] in self.fill_ids
                or (item.get("account_id"), item.get("market_id")) != key
                or t is None
                or not lo < t <= hi
            ):
                continue
            rows.append((t, item))
        if not rows:
            return
        saved = self.open.get(key)
        self.open[key] = trade
        trade.size = abs(trade.path[-1][4]) if trade.path else trade.size
        for t, item in sorted(rows, key=lambda r: r[0]):
            row = self._rest_row(item, t)
            if row is None:
                break
            after = _signed(row.side_after, row.size_after)
            before = after - (row.size if row.side == "buy" else -row.size)
            before = 0.0 if abs(before) <= EPS else before
            after = 0.0 if abs(after) <= EPS else after
            if before == 0.0 or before * after < 0:
                break  # a new entry or a reversal inside the gap: leave it to the flags
            self.fill_ids.add(row.fill_id)
            self._apply(key, row, before, after, item.get("type"))
            self.fills.append(row)
            if self.open.get(key) is not trade:
                break
        self.pending_close.pop(key, None)
        if saved is not None:
            self.open[key] = saved
        elif self.open.get(key) is trade:
            del self.open[key]
        trade.size = 0.0

    def _rest_row(self, item: dict, t: float) -> FillRow | None:
        size, price = _num(item.get("size")), _num(item.get("fill_price"))
        if size is None or price is None or size <= EPS:
            return None
        return FillRow(
            time_ms=t,
            account_id=item.get("account_id"),
            market_id=item.get("market_id"),
            provider=item.get("provider"),
            symbol=item.get("symbol"),
            order_id=item["id"],
            fill_id=item["id"],
            side=item.get("side"),
            size=size,
            price=price,
            notional=_num(item.get("notional")),
            fee=_num(item.get("fee")) or 0.0,
            realized_pnl=_num(item.get("realized_pnl")) or 0.0,
            side_after=item.get("position_side_after"),
            size_after=_num(item.get("position_size_after")) or 0.0,
            bracket_role=item.get("bracket_role"),
            source="rest",
        )

    def _ticks(self, frame: dict) -> None:
        if frame.get("op") != "events":
            return
        for ev in frame.get("events") or []:
            if not isinstance(ev, dict) or ev.get("type") != "tick":
                continue
            price, t = _num_str(ev.get("price")), ev.get("time")
            if price is None or not isinstance(t, int):
                continue
            key = (ev.get("provider"), ev.get("symbol"))
            series = self.ticks.get(key)
            if series is None:
                series = self.ticks[key] = Ticks()
            series.append(t, price)
            if key in self.window_wait:
                self.window_wait.discard(key)
                self.windows.setdefault(key, []).append(_Window(t))
            self.market_tick[key] = max(t, self.market_tick.get(key, t))
            if self.market_down:
                if self.last_tick is not None:
                    self.tick_gaps.append((self.last_tick, t))
                self.market_down = False
            self.last_tick = t if self.last_tick is None else max(self.last_tick, t)

    def _price_run(self, run: PriceRun) -> None:
        """What `_ticks` does with each line of the run, at once: no other line is between them, so
        only its first price can end a gap or open the window of a market."""
        for key, (times, prices) in run.ticks.items():
            series = self.ticks.get(key)
            if series is None:
                series = self.ticks[key] = Ticks()
            series.extend(times, prices)
            if key in self.window_wait:
                self.window_wait.discard(key)
                self.windows.setdefault(key, []).append(_Window(times[0]))
            newest = max(times)
            self.market_tick[key] = max(newest, self.market_tick.get(key, newest))
        if self.market_down:
            if self.last_tick is not None:
                self.tick_gaps.append((self.last_tick, run.first))
            self.market_down = False
        self.last_tick = run.newest if self.last_tick is None else max(self.last_tick, run.newest)

    # ---- batches: frames with the same server `time` belong to one action

    def flush(self) -> None:
        batch, self.batch, self.batch_time = self.batch, [], None
        self._frames(batch)

    def _frames(self, frames: list[dict]) -> None:
        touched: dict[tuple[str, str], float] = {}
        for frame in frames:
            kind = frame.get("type")
            if self.unfollowed:
                self._seen_again(frame)
            if self.snapshots and kind != "snapshot":
                if _replayed(frame):
                    self.missed.append(frame)
                    continue
                self._settle(frame)  # nothing more is replayed
            if kind == "fill":
                self._fill(frame, touched)
            elif kind == "order":
                self._order(frame, touched)
            elif kind == "position":
                self._position(frame)
            elif kind == "account":
                self._locked(frame)
            elif kind == "hello":
                self.stream_start = _num(frame.get("server_time"))
                self.gap_from = self.last_stream_time
            elif kind == "snapshot":
                self._snapshot(frame)
        for key, t in touched.items():
            trade = self.open.get(key)
            if trade is not None:
                trade.advance(t)
                trade.observe(t, self._active_stops(key, trade.direction))
                self._event("stop", t, trade)
        self._tell()

    def _seen_again(self, frame: dict) -> None:
        """A fill or a snapshot says itself what is open."""
        account, fill = frame.get("account_id"), frame.get("fill")
        if frame.get("type") == "snapshot":
            self.unfollowed = {k for k in self.unfollowed if k[0] != account}
        elif frame.get("type") == "fill" and isinstance(fill, dict):
            self.unfollowed.discard((fill.get("account_id") or account, fill.get("market_id")))

    def _tell(self) -> None:
        """Hand the events of one action to the listener, fills before stops."""
        if self.listener is not None:
            events, self.events = self.events, []
            fills_first = sorted(events, key=lambda e: e.kind == "stop")  # stable
            for ev in fills_first:
                if ev.kind != "exit":
                    ev.has_stop = ev.trade.last_has_stop
                self.listener(ev)

    def _event(self, kind: str, t: float, trade: Trade, row: FillRow | None = None, **kw) -> None:
        if self.listener is not None:
            has_stop = trade.last_has_stop if kind == "exit" else False
            self.events.append(TradeEvent(kind, t, trade, row, has_stop, **kw))

    def _fill(self, frame: dict, touched: dict) -> None:
        f = frame.get("fill")
        if not isinstance(f, dict):
            return
        fill_id = f.get("id")
        if fill_id in self.fill_ids:
            self.skipped_replays += 1
            return
        self.fill_ids.add(fill_id)
        size, price, t = _num(f.get("size")), _num(f.get("price")), _num(f.get("time"))
        if size is None or price is None or t is None or size <= EPS:
            return  # a fill of nothing changes no position
        row = FillRow(
            time_ms=t,
            account_id=f.get("account_id") or frame.get("account_id"),
            market_id=f.get("market_id"),
            provider=f.get("provider"),
            symbol=f.get("symbol"),
            order_id=f.get("order_id"),
            fill_id=fill_id,
            side=f.get("side"),
            size=size,
            price=price,
            notional=_num(f.get("notional")),
            fee=_num(f.get("fee")) or 0.0,
            realized_pnl=_num(f.get("realized_pnl")) or 0.0,
            side_after=f.get("position_side_after"),
            size_after=_num(f.get("position_size_after")) or 0.0,
        )
        self.order_fill_count[row.order_id] = self.order_fill_count.get(row.order_id, 0) + 1
        row.order_fill_no = self.order_fill_count[row.order_id]
        order = self.order_index.get(row.order_id)
        row.bracket_role = (
            order.get("bracket_role") if order else self.missed_roles.get(row.order_id)
        )
        key = (row.account_id, row.market_id)
        after = _signed(row.side_after, row.size_after)
        before = after - (size if row.side == "buy" else -size)
        if abs(before) <= EPS:
            before = 0.0
        if abs(after) <= EPS:
            after = 0.0
        smaller = abs(after) < abs(before) and before * after >= 0
        steps = self._closing_step(t) if smaller and f.get("order_type") == "market" else None
        self._apply(key, row, before, after, f.get("order_type"))
        if steps is not None and after == 0.0:
            steps.closed.append(self.pending_close[key])
        touched[key] = min(touched.get(key, t), t)
        self.fills.append(row)

    def _apply(self, key, row: FillRow, before: float, after: float, order_type) -> None:
        trade = self.open.get(key)
        if trade is not None:
            self._into_day(trade)
            trade.advance(row.time_ms)
        if before == 0.0:
            if trade is not None:  # still open here, yet the firm says flat: its exit was missed
                self._gap_close(key, trade, trade.last_t, row.time_ms)
            row.kind = "ENTRY"
            new = self._open_trade(key, row, after, known_entry=True)
            self._event("entry", row.time_ms, new, row)
            return
        if trade is None:  # position opened before this log: entry unknown
            trade = self._open_trade(key, row, before, known_entry=False)
        same_side = before * after > 0
        if same_side and abs(after) > abs(before) + EPS:
            row.kind = "ADD"
            self._add(trade, row, abs(after) - abs(before), abs(before))
            self._event("add", row.time_ms, trade, row)
        elif same_side:
            row.kind = "REDUCE"
            self._reduce(
                trade, row, abs(before) - abs(after), abs(before), row.fee, row.realized_pnl
            )
            trade.reduce_orders.add(row.order_id)
            self._event("reduce", row.time_ms, trade, row)
        elif after == 0.0:
            row.kind = "EXIT"
            self._reduce(trade, row, abs(before), abs(before), row.fee, row.realized_pnl)
            self._close(key, trade, row, order_type)
            self._event("exit", row.time_ms, trade, row)
        else:
            row.kind = "REVERSE"
            closing, opening = abs(before), abs(after)
            fee_close = row.fee * closing / row.size
            self._reduce(trade, row, closing, closing, fee_close, row.realized_pnl)
            self._close(key, trade, row, order_type)
            self._event("exit", row.time_ms, trade, row, reversal=True)
            new = self._open_trade(key, row, after, known_entry=True, qty=opening)  # fee share
            self._event("entry", row.time_ms, new, row, reversal=True)
        row.trade_no = trade.no

    def _open_trade(self, key, row, signed_size, *, known_entry, qty=None) -> Trade:
        qty = abs(signed_size) if qty is None else qty
        trade = Trade(
            no=len(self.trades) + 1,
            account_id=row.account_id,
            market_id=row.market_id,
            provider=row.provider,
            symbol=row.symbol,
            direction=1 if signed_size > 0 else -1,
            entry_order_id=row.order_id if known_entry else None,
            entry_time=row.time_ms,
            first_entry_price=row.price if known_entry else None,
            key=self._key(),
        )
        trade.last_t = row.time_ms
        if known_entry:
            trade.size = qty
            trade.avg_entry = row.price
            trade.entry_size = qty
            trade.entry_notional = qty * row.price
            trade.entry_fills = 1
            trade.fees = row.fee * qty / row.size
            trade.path.append((row.time_ms, row.price, 0.0, 0.0, qty, row.price))
            row.trade_no = trade.no
        else:
            trade.incomplete.add("restart")
            trade.size = qty
            trade.avg_entry = row.price  # unknown; replaced by nothing better
            trade.initial_pending = False
        trade.max_size = trade.size
        self.trades.append(trade)
        self.open[key] = trade
        return trade

    def _add(self, trade: Trade, row: FillRow, qty: float, size_before: float) -> None:
        avg_before = trade.avg_entry
        trade.avg_entry = (trade.avg_entry * size_before + row.price * qty) / (size_before + qty)
        trade.size = size_before + qty
        trade.max_size = max(trade.max_size, trade.size)
        trade.entry_notional += qty * row.price
        trade.entry_fills += 1
        trade.fees += row.fee
        if row.order_id == trade.entry_order_id:
            trade.entry_size += qty
        else:
            trade.add_orders.setdefault(row.order_id, row.time_ms)
        trade.path.append(
            (row.time_ms, row.price, size_before, avg_before, trade.size, trade.avg_entry)
        )

    def _reduce(self, trade, row, qty, size_before, fee, pnl) -> None:
        trade.path.append(
            (
                row.time_ms,
                row.price,
                size_before,
                trade.avg_entry,
                size_before - qty,
                trade.avg_entry,
            )
        )
        trade.size = size_before - qty
        trade.exit_fills += 1
        trade.exit_qty += qty
        trade.exit_value += qty * row.price
        trade.fees += fee
        trade.gross += pnl

    def _close(self, key, trade: Trade, row: FillRow, order_type) -> None:
        trade.exit_order_id = row.order_id
        trade.exit_time = row.time_ms
        trade.exit_order_type = order_type
        trade.stop_at_exit = trade.last_has_stop
        trade.size = 0.0
        self.open.pop(key, None)
        self.pending_close[key] = trade

    def _order(self, frame: dict, touched: dict) -> None:
        o = frame.get("order")
        if not isinstance(o, dict) or not o.get("id"):
            return
        key = (o.get("account_id") or frame.get("account_id"), o.get("market_id"))
        self.orders.setdefault(key, {})[o["id"]] = o
        self.order_index[o["id"]] = o
        t = _num(o.get(ORDER_TIMES.get(frame.get("event"), "")))
        if t is None:
            t = _num(frame.get("time"))
        if t is not None and frame.get("event") == "canceled":
            if o.get("cancel_reason") == "user":
                self._closing_step(t)
            elif o.get("cancel_reason") == "reduce_only" and self.closing is not None:
                self.closing.by_hand.add(key)
        if t is not None and _is_stop(o):
            touched[key] = min(touched.get(key, t), t)
        if _replayed(frame):
            self._stop_of_missed(key, o)

    def _stop_of_missed(self, key, entry: dict) -> None:
        """The stop sent with a missed entry (D120). The replay has no `created` order: a working
        one is in the snapshot, at the price it has now. The entry order keeps the price it was
        sent with, also after the stop was moved (docs/api-notes.md). A reversal is larger than the
        position it opens, and the stop is for the position."""
        stop_id, price = entry.get("stop_loss_order_id"), entry.get("attached_stop_loss_price")
        if entry.get("status") != "filled" or not stop_id or stop_id in self.order_index:
            return
        if _num(price) is None:
            return
        self.orders[key][stop_id] = self.order_index[stop_id] = {
            "id": stop_id,
            "type": "stop_market",
            "bracket_role": "stop_loss",
            "status": "resting",
            "reduce_only": True,
            "side": "sell" if entry.get("side") == "buy" else "buy",
            "size": entry.get("position_size_after") or entry.get("size"),
            "trigger_price": price,
        }

    def _snapshot(self, frame: dict) -> None:
        """A snapshot waits for `_settle`: it is the state after the missed events, and those are
        replayed after it."""
        held = {
            p["market_id"]: p
            for p in frame.get("positions") or []
            if isinstance(p, dict) and p.get("market_id")
        }
        orders = [o for o in frame.get("orders") or [] if isinstance(o, dict) and o.get("id")]
        self.snapshots.append(
            _Snapshot(frame.get("account_id"), held, orders, self.gap_from, self.stream_start)
        )

    def _settle(self, end: dict | None = None) -> None:
        """A new stream has told what it begins with: apply the missed events, then the snapshots.
        `end`: the first frame after them, `snapshot_end`."""
        snapshots, self.snapshots = self.snapshots, []
        missed, self.missed = self.missed, []
        self._uncut(snapshots, end)
        for f in missed:
            if isinstance(o := f.get("order"), dict):
                self.missed_roles[o.get("id")] = o.get("bracket_role")
        for action in _actions(missed + self._new_stops(snapshots, missed)):
            self._frames(action)
        for snap in snapshots:
            self._working_orders(snap)
            self._compare(snap)
        self._tell()

    def _uncut(self, snapshots: list[_Snapshot], end: dict | None) -> None:
        """Trades open at a restart are whole when the firm replayed everything since the last
        time heard before it."""
        if end is None or end.get("type") != "snapshot_end":
            return
        cut, self.cut = self.cut, []
        state = end.get("replay")
        if not isinstance(state, dict) or state.get("complete") is not True or self.asked is None:
            return
        if state.get("incomplete_accounts"):
            return
        whole = {
            s.account_id for s in snapshots if s.gap_from is not None and self.asked <= s.gap_from
        }
        for trade in cut:
            if trade.account_id in whole:
                trade.incomplete.discard("restart")

    def _new_stops(self, snapshots: list[_Snapshot], missed: list[dict]) -> list[dict]:
        """The replay has no `created` order. A stop placed in the break is in the snapshot, or it
        was filled or canceled in the break too; either way it carries the time it was placed, and
        it counts from then. One sent with a missed entry is left to `_stop_of_missed`."""
        ended = [f["order"] for f in missed if isinstance(f.get("order"), dict)]
        sent = {o.get("stop_loss_order_id") for o in ended}
        gap_from = min((s.gap_from for s in snapshots if s.gap_from is not None), default=None)
        if gap_from is None:
            return []
        return [
            {
                "type": "order",
                "event": "created",
                "replay": True,
                "order": o | {"status": "resting"},
            }
            for o in [o for snap in snapshots for o in snap.orders] + ended
            if _is_stop(o)
            and o.get("id") not in self.order_index
            and o.get("id") not in sent
            and (_num(o.get("requested_at")) or 0.0) > gap_from
        ]

    def _working_orders(self, snap: _Snapshot) -> None:
        """The snapshot's working orders replace those of the account. A stop moved in the break
        counts from here on: when it was moved is not told."""
        before = {k: self._active_stops(k, t.direction) for k, t in self.open.items()}
        for key in [k for k in self.orders if k[0] == snap.account_id]:
            del self.orders[key]
        for o in snap.orders:
            self.orders.setdefault((snap.account_id, o.get("market_id")), {})[o["id"]] = o
            self.order_index[o["id"]] = o
        for key, trade in self.open.items():
            stops = self._active_stops(key, trade.direction)
            held = key[1] in snap.held and key[0] == snap.account_id
            if held and snap.seen is not None and sorted(stops) != sorted(before[key]):
                trade.advance(snap.seen)
                trade.observe(snap.seen, stops)
                self._event("stop", snap.seen, trade, after=snap.gap_from)

    def _compare(self, snap: _Snapshot) -> None:
        """Compare the open trades with the positions a new stream began with.

        An open trade whose market has no position there was closed unseen (D26), and so was one
        whose market has a position opened later. A position of another size or side is flagged
        `gap` and stays open. A position with no trade was opened unseen (D119).
        """
        for key, trade in list(self.open.items()):
            if key[0] != snap.account_id:
                continue
            p = snap.held.get(key[1])
            opened = _num(p.get("opened_at")) if p is not None else None
            if p is None or (opened is not None and opened > trade.entry_time + SAME_OPEN_MS):
                self._gap_close(key, trade, snap.gap_from, snap.seen)
                continue
            size = _signed(p.get("side"), _num(p.get("size")) or 0.0)
            if abs(size - trade.direction * trade.size) > EPS:
                trade.incomplete.add("gap")
        for market_id, p in snap.held.items():
            key = (snap.account_id, market_id)
            trade = self.open.get(key)
            if trade is None or not trade.entry_known:
                self._opened_unseen(key, p, trade, snap.seen)

    def _opened_unseen(self, key, p: dict, trade: Trade | None, seen: float | None) -> None:
        """A trade from a position whose entry nobody recorded (D119): `opened_at` is the time of
        its first fill, `entry_price` the average so far, `fees` and `realized_pnl` cover every
        fill so far (docs/api-notes.md). The stop at the entry, the size then and the path of the
        price stay unknown. `trade`: one met before in a replayed fill of the same position."""
        opened, price = _num(p.get("opened_at")), _num(p.get("entry_price"))
        fees, gross = _num(p.get("fees")), _num(p.get("realized_pnl"))
        signed = _signed(p.get("side"), _num(p.get("size")) or 0.0)
        if opened is None or price is None or fees is None or gross is None or abs(signed) <= EPS:
            return  # not the fields seen in the recordings: nothing is guessed
        seen = max(opened, seen or self.last_stream_time or opened)
        carried = trading_day(int(opened)) < trading_day(int(seen))
        if trade is None:
            trade = Trade(
                no=0 if carried else len(self.trades) + 1,
                account_id=key[0],
                market_id=key[1],
                provider=p.get("provider"),
                symbol=p.get("symbol"),
                direction=1 if signed > 0 else -1,
                entry_order_id=None,
                entry_time=opened,
                first_entry_price=None,
                key=self._key(),
            )
            self.open[key] = trade
            if carried:  # enters this day's table with its first fill, as one held over midnight
                trade.waiting = True
            else:
                self.trades.append(trade)
        trade.from_position, trade.carried = True, carried
        trade.incomplete = (trade.incomplete - {"restart"}) | {"no_entry"}
        trade.entry_time = opened
        trade.size, trade.avg_entry = abs(signed), price
        trade.max_size = max(trade.max_size, trade.size)
        trade.fees, trade.gross = fees, gross
        trade.initial_pending = False  # the stop seen now may not be the one at the entry
        trade.observe(seen, self._active_stops(key, trade.direction))
        self._event("entry", opened, trade, seen=seen)
        self._event("stop", seen, trade)

    def _position(self, frame: dict) -> None:
        p = frame.get("position")
        if not isinstance(p, dict) or frame.get("event") != "closed":
            return
        key = (p.get("account_id") or frame.get("account_id"), p.get("market_id"))
        trade = self.pending_close.pop(key, None)
        if trade is not None:
            trade.close_reason = p.get("close_reason")
            trade.firm_realized_pnl = _num(p.get("realized_pnl"))

    # ---- closed by the firm at a Trader Lockout (D165)

    def _closing_step(self, t: float) -> _Closing:
        """An order canceled or a position closed at the market, by the trader or by the firm. Soon
        after the one before it goes on with those steps, later it begins new ones."""
        steps = self.closing
        if steps is None or t - steps.last > LOCKOUT_STEP_MS:
            before = {
                key: _Before(x, x.last_has_stop, x.no_stop_ms, x.max_uncovered, x.stop_short)
                for key, x in self.open.items()
            }
            steps = self.closing = _Closing(t, before)
        steps.last = max(steps.last, t)
        return steps

    def _locked(self, frame: dict) -> None:
        """The trades closed in the steps just before a Trader Lockout were closed by the firm. A
        stop it canceled was there until then: the time and the size without it are its own. A trade
        that had no stop before keeps both."""
        account, changes, t = frame.get("account"), frame.get("changes"), _num(frame.get("time"))
        if not isinstance(account, dict) or account.get("locked_out") is not True:
            return
        if not isinstance(changes, list) or "trader_lockout" not in changes or t is None:
            return
        steps = self.closing
        if steps is None or t - steps.last > LOCKOUT_STEP_MS:
            return
        steps.last = max(steps.last, t)  # the next account is locked after this one
        for trade in steps.closed:
            key = (trade.account_id, trade.market_id)
            if key[0] != frame.get("account_id") or key in steps.by_hand:
                continue
            if trade.stop_at_exit or trade.close_reason != "user":
                continue
            trade.by_lockout = True
            was = steps.before.get(key)
            if was is not None and was.trade is trade and was.has_stop:
                trade.stop_at_exit = True
                trade.no_stop_ms, trade.max_uncovered = was.no_stop_ms, was.max_uncovered
                trade.stop_short = was.stop_short

    def _active_stops(self, key, direction: int) -> list[tuple[float, float]]:
        closing_side = "sell" if direction > 0 else "buy"
        stops = []
        for o in self.orders.get(key, {}).values():
            trigger, size = _num(o.get("trigger_price")), _num(o.get("size"))
            if (
                _is_stop(o)
                and o.get("status") not in CLOSED_STATUSES
                and o.get("side") == closing_side
                and trigger is not None
                and size
            ):
                stops.append((trigger, size))
        return stops


def _is_stop(order: dict) -> bool:
    return bool(order.get("reduce_only")) and "stop" in str(order.get("type", ""))


def _num_str(x: Any) -> float | None:
    if isinstance(x, str):
        try:
            return float(x)
        except ValueError:
            return None
    return _num(x)


def _watched_until(trade: Trade) -> float:
    """The exit, or where the stream stopped watching (D26); infinity while the trade is open."""
    end = trade.exit_time if trade.exit_time is not None else trade.gap_from
    return float("inf") if end is None else end


def _overlaps(trade: Trade, gaps: list[tuple[float, float]]) -> bool:
    """True if a tick gap falls inside the time the trade was open and watched."""
    end = _watched_until(trade)
    return any(lo < end and hi > trade.entry_time for lo, hi in gaps)


def _excursions(trade: Trade, ticks: Ticks | None, known: dict[int, _Excursions]) -> None:
    """Worst and best unrealized P&L over the trade, on mark ticks and fill prices.

    `known`: results of an earlier call for the same log. One is used only when the fills and the
    places of the prices are the same: prices are only added, so the same places hold the same
    prices, and one that comes late moves them. When there are only more prices after the last
    fill, the count goes on from them: an open trade is not read from its entry at every view."""
    if not trade.path or trade.entry_order_id is None:
        return
    ticks = ticks if ticks is not None else Ticks()
    times, prices = ticks.times, ticks.prices
    if trade.exit_time is not None:
        end = trade.exit_time
    elif trade.gap_from is not None:
        end = trade.gap_from  # the stream stopped watching here (D26)
    else:
        end = float("inf")
    path = tuple(trade.path)
    places: list[tuple[int, int]] = []  # the prices from each fill to the next: first, after last
    for i, (t, _, _, _, size_after, _) in enumerate(path):
        seg_end = path[i + 1][0] if i + 1 < len(path) else end
        held = size_after > EPS
        lo, hi = (bisect.bisect_left(times, x) for x in (t, seg_end)) if held else (0, 0)
        places.append((lo, hi))
    if sum(hi - lo for lo, hi in places) == 0:
        trade.incomplete.add("no_ticks")
    before = known.get(trade.no)
    read = None  # of the prices after the last fill: the place read up to
    if (
        before is not None
        and before.path == path
        and before.places[:-1] == places[:-1]
        and before.places[-1][0] == places[-1][0]
        and before.places[-1][1] <= places[-1][1]
    ):
        trade.mae, trade.mfe = before.mae, before.mfe
        if before.places == places:
            return
        read = before.places[-1][1]

    def points() -> Iterator[tuple[float, float, float, float]]:  # (time, price, size, avg)
        last = len(path) - 1
        for i in range(last if read is not None else 0, last + 1):
            t, price, size_before, avg_before, size_after, avg_after = path[i]
            lo, hi = places[i]
            if read is not None:
                lo = read
            elif size_before > EPS:
                yield t, price, size_before, avg_before
            for j in range(lo, hi):
                yield times[j], prices[j], size_after, avg_after

    for t, price, size, avg in points():
        usd = (price - avg) * trade.direction * size
        bps = (price - avg) / avg * 1e4 * trade.direction if avg else 0.0
        if trade.mae is None or usd < trade.mae[0] - EPS:
            trade.mae = (usd, bps, t, size)
        if trade.mfe is None or usd > trade.mfe[0] + EPS:
            trade.mfe = (usd, bps, t, size)
    known[trade.no] = _Excursions(path, places, trade.mae, trade.mfe)


def rebuild(records: Iterable[dict]) -> Result:
    builder = _Builder()
    for rec in records:
        builder.feed(rec)
    return builder.finish()


# --------------------------------------------------------------------------- across midnight (D62)


def _day_before(log_path: Path) -> Path | None:
    """The log `record` was writing until midnight, when this one is its continuation. None when
    the recorder was started later: what happened in between is unknown, so nothing is joined."""
    for rec in read_log(log_path, market=False):
        frame = rec["frame"]
        if rec.get("src") != "meta" or not isinstance(frame, dict):
            return None
        if frame.get("type") != "rotate" or log_path.name.split(".")[0] != (
            f"events_{frame.get('to_day')}"
        ):
            return None
        try:
            day = date.fromisoformat(str(frame.get("from_day")))
        except ValueError:
            return None
        before = log_file(log_path.parent, day)
        return before if is_file(before) else None
    return None


def opened_with(log_path: Path) -> set[tuple[str, str]] | None:
    """(account, market) of the positions open as this log began (D168); None: it does not say."""
    for rec in read_log(log_path, market=False):
        frame = rec["frame"]
        if rec.get("src") != "meta" or not isinstance(frame, dict):
            return None
        if frame.get("type") == MIDNIGHT_META:
            return {(x[0], x[1]) for x in frame.get("open") or []}
    return None


def _without_prices(path: Path) -> _Builder:
    builder = _Builder(keep_ticks=False)
    for rec in read_log(path, market=False):
        builder.feed(rec)
    builder.flush()
    return builder


def logs_before(log_path: Path) -> list[Path]:
    """The earlier logs needed for the trades open when this day began, oldest first: back to the
    day of their entry, as long as the recorder ran through every midnight in between. The
    `midnight` lines say how long a position was held, so it may be any number of days."""
    path = _day_before(log_path)
    if path is None:
        return []
    held = opened_with(log_path)
    wanted = held or set()
    if held is None:  # an older log: from what became of the positions
        first: dict[tuple[str, str], Trade] = {}
        for t in _without_prices(log_path).trades:
            first.setdefault((t.account_id, t.market_id), t)
        wanted = {key for key, t in first.items() if not t.entry_known or t.carried}
    elif not held:
        return []
    logs: list[Path] = []
    needed = silent = 0
    while path is not None and silent < MAX_DAYS_BACK:
        still_open = _without_prices(path).open
        if not logs and held is None:  # also one closed unseen on the new day: no fill of it there
            wanted |= set(still_open)
        logs.append(path)
        found = {k for k in wanted if k in still_open and still_open[k].entry_known}
        opened, before = opened_with(path), _day_before(path)
        silent += opened is None
        if held is not None and (opened is not None or before is None):
            # not open as this log began, or no log before it: no earlier one says more
            ended = wanted - (opened or set())
            found |= ended & set(still_open)
            wanted -= ended - found
        if found:
            needed = len(logs)
            wanted -= found
        if not wanted:
            break
        path = before
    return logs[:needed][::-1]


def open_trades(log_path: Path) -> list[Trade]:
    """Trades still open at the end of the log, also those opened on an earlier day (no prices)."""
    builder = _Builder(keep_ticks=False)
    for path in [*logs_before(log_path), log_path]:
        for rec in read_log(path, market=False):
            builder.feed(rec)
    builder.flush()
    return list(builder.open.values())


def builder_for(log_path: Path) -> _Builder:
    """A builder that already knows the trades open when the day of `log_path` began."""
    builder = _Builder()
    before = logs_before(log_path)
    builder.accounts = accounts_before(before[0] if before else log_path)
    for path in before:
        for rec in read_runs(path):
            builder.feed(rec)
    return builder


def rebuild_log(log_path: Path) -> Result:
    """Fills and trades of one day's log, with trades open across midnight in one piece."""
    builder = builder_for(log_path)
    for rec in read_runs(log_path):
        builder.feed(rec)
    return builder.finish()


# --------------------------------------------------------------------------- output


def _fmt(x: Any) -> str:
    if x is None:
        return ""
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, float):
        text = f"{round(x, 8):.8f}".rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text
    return str(x)


def _iso(ms: float | None) -> str:
    if ms is None:
        return ""
    stamp = datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="milliseconds")
    return stamp.replace("+00:00", "Z")


def fill_row(f: FillRow) -> dict[str, str]:
    values = {
        "trading_day": trading_day(int(f.time_ms)).isoformat(),
        "time_utc": _iso(f.time_ms),
        "account_id": f.account_id,
        "market_id": f.market_id,
        "provider": f.provider,
        "symbol": f.symbol,
        "order_id": f.order_id,
        "fill_id": f.fill_id,
        "trade_no": f.trade_no,
        "kind": f.kind,
        "order_fill_no": f.order_fill_no,
        "side": f.side,
        "size": f.size,
        "price": f.price,
        "notional": f.notional,
        "fee": f.fee,
        "realized_pnl": f.realized_pnl,
        "position_side_after": f.side_after,
        "position_size_after": f.size_after,
        "bracket_role": f.bracket_role,
        "source": f.source,
    }
    return {k: _fmt(v) for k, v in values.items()}


def exit_reason(trade: Trade) -> str | None:
    if trade.exit_time is None:
        return None
    if trade.close_reason in CLOSE_REASON_EXIT:
        return CLOSE_REASON_EXIT[trade.close_reason]
    if trade.close_reason is None and trade.exit_order_type:
        if "stop" in trade.exit_order_type:
            return "STOP"
        if "take_profit" in trade.exit_order_type:
            return "TAKE"
    if trade.by_lockout:
        return "LOCKOUT"
    return "MANUAL" if trade.stop_at_exit else "MANUAL_NO_STOP"


RISK_GREW = 1.05  # less than that is rounding or slippage, as for a moved stop (D98)


def risk_grew(at_entry: float | None, largest: float | None) -> float | None:
    """How many times the trade's largest risk at the stop was the risk at its entry, when it grew;
    else None. Its R is still of the entry risk, so it does not say how much was at stake (D103)."""
    if not at_entry or not largest or at_entry <= EPS or largest <= at_entry * RISK_GREW:
        return None
    return largest / at_entry


def loss_parts(t: Trade) -> dict[str, float] | None:
    """What a closed trade lost beyond its risk at the entry, in USD (D118): `past_stop_usd`, the
    exits worse than the stop, and `fees_usd`, which that risk leaves out. None when it lost no
    more than the risk, when the risk grew or the stop was gone at the exit (the screens name both),
    and when the stop was for a part of the size or the exit was not recorded: then the split is
    not known."""
    risk = t.initial_risk
    if t.exit_time is None or not risk or risk <= EPS or t.incomplete & {"gap", "restart"}:
        return None
    if t.fees - t.gross <= risk * RISK_GREW or risk_grew(risk, t.risk_max):
        return None
    if t.stop_short > EPS or exit_reason(t) == "MANUAL_NO_STOP":
        return None
    if t.by_lockout and not t.stop_at_exit:
        return None
    parts = {"past_stop_usd": -t.gross - risk, "fees_usd": t.fees}
    return {k: v if v >= risk * 0.01 else 0.0 for k, v in parts.items()}  # less is rounding


def trade_row(t: Trade) -> dict[str, str]:
    net = t.gross - t.fees
    avg_exit = t.exit_value / t.exit_qty if t.exit_qty > EPS else None
    result_bps = None
    if avg_exit is not None and t.avg_entry and t.entry_known:
        result_bps = (avg_exit - t.avg_entry) / t.avg_entry * 1e4 * t.direction
    risk = t.initial_risk if t.initial_risk and t.initial_risk > EPS else None
    mae_usd = -t.mae[0] if t.mae and t.mae[0] < 0 else 0.0 if t.mae else None
    mfe_usd = t.mfe[0] if t.mfe and t.mfe[0] > 0 else 0.0 if t.mfe else None
    sanity = []
    if t.firm_realized_pnl is not None and abs(t.firm_realized_pnl - t.gross) > 1e-6:
        sanity.append("firm_pnl_mismatch")
    if mae_usd is not None and t.gross < 0 and mae_usd + 1e-6 < -t.gross and not t.reduce_orders:
        sanity.append("mae_lt_loss")
    values = {
        "trade_no": t.no,
        "trading_day": trading_day(int(t.entry_time)).isoformat(),
        "account_id": t.account_id,
        "market_id": t.market_id,
        "provider": t.provider,
        "symbol": t.symbol,
        "side": "long" if t.direction > 0 else "short",
        "entry_order_id": t.entry_order_id,
        "exit_order_id": t.exit_order_id,
        "entry_time_utc": _iso(t.entry_time),
        "exit_time_utc": _iso(t.exit_time),
        "duration_sec": (t.exit_time - t.entry_time) / 1000 if t.exit_time else None,
        "entry_size": t.entry_size or None,
        "max_size": t.max_size,
        "adds": len(t.add_orders),
        "partial_exits": len(t.reduce_orders),
        "entry_fills": t.entry_fills,
        "exit_fills": t.exit_fills,
        "first_entry_price": t.first_entry_price,
        "avg_entry": t.avg_entry if t.entry_known else None,
        "avg_exit": avg_exit,
        "entry_notional_usd": t.entry_notional or None,
        "result_usd_gross": t.gross,
        "fees_usd": t.fees,
        "swap_usd": None,
        "result_usd_net": net,
        "firm_realized_pnl": t.firm_realized_pnl,
        "result_bps": result_bps,
        "mae_usd": mae_usd,
        "mae_bps": abs(t.mae[1]) if t.mae and t.mae[0] < 0 else 0.0 if t.mae else None,
        "mae_time_utc": _iso(t.mae[2]) if t.mae else "",
        "size_at_mae": t.mae[3] if t.mae else None,
        "mfe_usd": mfe_usd,
        "mfe_bps": t.mfe[1] if t.mfe and t.mfe[0] > 0 else 0.0 if t.mfe else None,
        "mfe_time_utc": _iso(t.mfe[2]) if t.mfe else "",
        "price_source": PRICE_SOURCE,
        "stop_at_entry": t.stop_at_entry,
        "initial_risk_usd": t.initial_risk,
        "result_r": net / risk if risk else None,
        "mae_r": mae_usd / risk if risk and mae_usd is not None else None,
        "mfe_r": mfe_usd / risk if risk and mfe_usd is not None else None,
        "risk_usd_max": t.risk_max,
        "size_at_max_risk": t.size_at_max_risk,
        "max_uncovered_size": t.max_uncovered,
        "no_stop_sec": t.no_stop_ms / 1000,
        "exit_reason": exit_reason(t),
        "close_reason": t.close_reason,
        "incomplete": ",".join(sorted(t.incomplete)),
        "sanity": ",".join(sanity) or "ok",
        "env": t.env,
    }
    return {k: _fmt(v) for k, v in values.items()}


def write_csv(path: Path, columns: list[str], rows: Iterable[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def rebuild_file(log_path: Path, out_dir: Path, day: str) -> tuple[Path, Path, Result]:
    result = rebuild_log(log_path)
    fills_path = out_dir / f"fills_{day}.csv"
    trades_path = out_dir / f"trades_{day}.csv"
    write_csv(fills_path, FILL_COLUMNS, (fill_row(f) for f in result.fills))
    write_csv(trades_path, TRADE_COLUMNS, (trade_row(t) for t in result.trades))
    return fills_path, trades_path, result

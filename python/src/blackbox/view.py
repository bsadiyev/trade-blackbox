"""Day view for the dashboard and the HTML report: one JSON-ready dict built from a raw log.

The numbers come from the same `rebuild` code and the same `trade_row` values that go into
`trades_<day>.csv`, so the page, the CSV and the console summary agree (D29).

Nothing that identifies an account leaves this module but the last digits of its number, which the
trader can hide (`accounts.py`, D114): accounts are numbered in the order of their first trade, and
order, fill and account ids are dropped. The report can be shared as a file.

A view shows one environment: the one of the key in use, or the one asked for (D114).

Times are server times (epoch ms). "Now" for open positions is the newest server time in the log,
moved forward by the PC time passed since that frame arrived (`recv_ms`): the PC clock may be off
against the server, but the time passed on one clock is fine (D24).
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Collection, Iterable
from typing import Any

from .accounts import ENV_NAMES, AccountNo, Accounts, with_names
from .alerts.engine import OUTCOME_PARAMS, classify
from .alerts.lock import LOCK_META, OFF_META
from .alerts.words import change_text
from .price_runs import PriceRun
from .rebuild import EPS, _Builder, _risk, loss_parts, risk_grew, trade_row
from .resting import Resting, can_open
from .session import mark_pause_entries, pauses, session_view
from .watch import said

ACCOUNT_SILENT_MS = 45_000  # the account stream sends a heartbeat every 15 s (api-notes)

TRADE_FIELDS = (
    "trade_no", "symbol", "side", "entry_size", "max_size", "adds", "avg_entry", "avg_exit",
    "duration_sec", "result_usd_net", "result_r", "mae_usd", "mae_r", "mfe_usd", "mfe_r",
    "initial_risk_usd", "risk_usd_max", "no_stop_sec", "exit_reason",
)  # fmt: skip


def _f(text: str) -> float | None:
    return float(text) if text else None


class _Status:
    """Recorder and stream state, read from `meta` frames and arrival times."""

    def __init__(self) -> None:
        self.running = False  # a `start` without a later `stop`
        self.last_recv: int | None = None
        self.last_account_recv: int | None = None
        self.replay = False
        self.last_tick_recv: int | None = None
        self.market_down = False
        self.markets: list[str] = []
        self.server_time: float | None = None  # newest server time seen
        self.server_time_recv: int | None = None  # `recv_ms` of the frame that carried it
        # by the PC clock, as the two lists after it; `view_of` gives them the server time
        self.settings_changes: list[dict[str, Any]] = []  # settings lock (D38)
        self.alerts_off: list[int] = []  # starts with --no-alerts
        self.second_unreachable: list[int] = []  # stage 8: second recipient on, not reachable

    def feed(self, rec: dict | PriceRun) -> None:
        if isinstance(rec, PriceRun):
            self.last_recv = self.last_tick_recv = rec.recv
            self.market_down = False
            if self.server_time is None or rec.newest >= self.server_time:
                self.server_time, self.server_time_recv = rec.newest, rec.newest_recv
            return
        recv, src, frame = rec.get("recv_ms"), rec.get("src"), rec.get("frame")
        if not isinstance(recv, int) or not isinstance(frame, dict):
            return
        self.last_recv = recv
        t = None
        if src == "account":
            self.last_account_recv = recv
            t = frame.get("time") if frame.get("type") != "hello" else frame.get("server_time")
        elif src == "market" and frame.get("op") == "events":
            times = [e.get("time") for e in frame.get("events") or [] if isinstance(e, dict)]
            times = [x for x in times if isinstance(x, int)]
            if times:
                t = max(times)
                self.last_tick_recv = recv
                self.market_down = False
        elif src == "meta":
            kind = frame.get("type")
            if kind == "start":
                self.running = True
                self.market_down = False
                self.markets = [str(m) for m in frame.get("markets") or []]
            elif kind == "stop":
                self.running = False
            elif kind == "rotate":
                # a day file opened at New York midnight by a recorder that keeps running:
                # it carries no `start`, the recording goes on
                self.running = True
            elif kind == "disconnect" and frame.get("stream") == "market":
                self.market_down = True
            elif kind in ("subscribe", "unsubscribe") and isinstance(frame.get("market"), str):
                market = frame["market"]  # the markets change while recording (D76)
                if market in self.markets:
                    self.markets.remove(market)
                if kind == "subscribe":
                    self.markets.append(market)
            elif kind == "idle" and frame.get("stream") == "market":
                self.markets = []
            elif kind == LOCK_META and not frame.get("carried"):
                for change in frame.get("changes") or []:
                    if isinstance(change, dict) and not self._held_again(change):
                        self.settings_changes.append(
                            {"time_ms": recv, "text": change_text(change), **change}
                        )
            elif kind == OFF_META:
                self.alerts_off.append(recv)
            elif (
                kind == "telegram"
                and frame.get("second_recipient")
                and not frame.get("second_reachable")
            ):
                self.second_unreachable.append(recv)
        if isinstance(t, int) and (self.server_time is None or t >= self.server_time):
            self.server_time, self.server_time_recv = t, recv

    def _held_again(self, change: dict) -> bool:
        """A waiting change that every later start of the day writes again: listed once."""
        if change.get("applied"):
            return False
        place = (change.get("section"), change.get("rule"), change.get("param"))
        last = next(
            (
                c
                for c in reversed(self.settings_changes)
                if (c.get("section"), c.get("rule"), c.get("param")) == place
            ),
            None,
        )
        return (
            last is not None
            and not last.get("applied")
            and (last.get("old"), last.get("new")) == (change.get("old"), change.get("new"))
        )

    def now(self, pc_now_ms: int | None) -> float | None:
        if self.server_time is None:
            return None
        if pc_now_ms is None or self.server_time_recv is None:
            return self.server_time
        return self.server_time + max(0, pc_now_ms - self.server_time_recv)

    def offset(self) -> float:
        """PC time -> server time, for presses written without a server time (D24)."""
        if self.server_time is None or self.server_time_recv is None:
            return 0.0
        return self.server_time - self.server_time_recv

    def as_dict(self, pc_now_ms: int | None) -> dict[str, Any]:
        live = pc_now_ms is not None

        def age(recv: int | None) -> float | None:
            return None if recv is None or not live else max(0, pc_now_ms - recv) / 1000

        account_age = age(self.last_account_recv)
        recording = live and self.running and account_age is not None
        recording = recording and account_age * 1000 < ACCOUNT_SILENT_MS
        return {
            "mode": "live" if live else "report",
            "recording": bool(recording),
            "stopped": not self.running,
            "account_age_sec": account_age,
            "tick_age_sec": age(self.last_tick_recv),
            "market_down": self.market_down,
            "markets": self.markets,
            "clock_offset_ms": self.offset(),
            **({"replay": True} if self.replay else {}),
        }


def _trade_dict(row: dict[str, str], account_no: int, t, outcome: dict) -> dict[str, Any]:
    out: dict[str, Any] = {"account": account_no}
    for key in TRADE_FIELDS:
        value = row[key]
        out[key] = value if key in ("symbol", "side", "exit_reason") else _f(value)
    out["risk_grew"] = risk_grew(out["initial_risk_usd"], out["risk_usd_max"])
    out["loss_parts"] = loss_parts(t)
    gap = t.no_price if "tick_gap" in t.incomplete else None  # how long it had no price (D125)
    out["no_price"] = gap and {
        "sec": max(1, math.ceil(gap.ms / 1000)), "first": gap.first, "late": gap.late,
    }  # fmt: skip
    out["trade_no"] = t.no
    out["entry_ms"] = t.entry_time
    out["exit_ms"] = t.exit_time
    out["add_ms"] = sorted(t.add_orders.values())  # the first fill of every adding order
    out["first_stop_sec"] = _first_stop_sec(t)
    out["open"] = t.exit_time is None
    # closed while nobody watched: an outage (D26) or the key of another environment (D114)
    out["unseen"] = t.exit_time is None and "gap" in t.incomplete and t.size <= EPS
    out["incomplete"] = [x for x in row["incomplete"].split(",") if x and x != "open"]
    out["entry_known"] = t.entry_order_id is not None
    out["carried"] = t.carried  # opened on an earlier trading day (D62)
    # what the money limit of the day counts of it (D168): the part made since midnight
    counted = t.over_midnight and not out["open"]
    out["since_midnight"] = {"usd": t.after_midnight} if counted else None
    # win / loss / scratch with the bands of the alert settings (D30, D33); "unknown" when flagged
    out["outcome"] = None if out["open"] else classify(t, outcome).kind
    return out


def _first_stop_sec(t) -> int | None:
    """How long after the entry the first stop came, as the alerts say it; None without one."""
    return None if t.first_stop is None else max(0, round((t.first_stop[2] - t.entry_time) / 1000))


def _price_range(b: _Builder, key, t, ticks) -> tuple[float, float] | None:
    """The lowest and highest price since the entry: fill prices and the market's prices. Kept on
    the builder (first index, index read up to, lowest, highest) and read on from where the last
    view stopped, so a long trade with prices is not read again every 2 s. A price that comes late
    can move the first index: then all are read again."""
    fills = [step[1] for step in t.path]
    if not fills:
        return None
    lo, hi = min(fills), max(fills)
    if ticks is None:
        return lo, hi
    ranges = b.price_ranges
    k = (key, t.no, t.entry_time)
    seen = ranges.get(k)
    times, prices = ticks.times, ticks.prices
    first = read = bisect.bisect_left(times, int(t.entry_time))
    plo, phi = lo, hi
    if seen is not None and seen[0] == first and seen[1] <= len(prices):
        _, read, plo, phi = seen
    if read < len(prices):
        part = prices[read:]
        plo, phi = min(plo, min(part)), max(phi, max(part))
    ranges[k] = (first, len(prices), plo, phi)
    return min(lo, plo), max(hi, phi)


def _price_r(
    b: _Builder, key, t, ticks, mark: float | None, stop_price: float | None
) -> dict[str, Any] | None:
    """The position in price R (D90): the distance from the average entry in units of the
    distance from the entry to the stop at entry. The size plays no part: a partial exit changes
    nothing. With no stop at entry the first stop gives the unit (D97), and `late_sec` says how
    long after the entry it came; one at the entry or past it bounds no risk and gives none."""
    if t.first_entry_price is None or not t.avg_entry:
        return None
    late_sec = None
    if t.stop_at_entry is not None:
        base_stop = t.stop_at_entry
        unit = abs(t.first_entry_price - base_stop)
    elif t.first_stop is not None:
        base_stop, avg, _ = t.first_stop
        unit = (avg - base_stop) * t.direction
        late_sec = _first_stop_sec(t)
    else:
        return None
    if unit <= EPS:
        return None

    return {
        "unit": unit,
        **_along(b, key, t, ticks, mark, stop_price, unit),
        "late_sec": late_sec,
        # the stop itself is further away than at entry, not only the average entry
        "stop_moved": stop_price is not None and (base_stop - stop_price) * t.direction > EPS,
    }


def _along(b, key, t, ticks, mark, stop_price: float | None, unit: float) -> dict[str, Any]:
    """The points of a position on its scale: distances from the average entry with the trade's
    sign, in units of `unit`. The range and the partial exits need the entry itself."""

    def r(price: float) -> float:
        return (price - t.avg_entry) * t.direction / unit

    known = t.entry_order_id is not None
    seen = _price_range(b, key, t, ticks) if known else None
    ends = sorted((r(seen[0]), r(seen[1]))) if seen else (None, None)
    return {
        "now": r(mark) if mark is not None else None,
        "stop": r(stop_price) if stop_price is not None else None,
        "low": ends[0],
        "high": ends[1],
        "cuts": [
            {"r": r(price), "left": after / t.max_size}
            for _, price, before, _, after, _ in t.path
            if known and after < before - EPS and after > EPS and t.max_size > EPS
        ],
    }


def _net_at_stop(t, covered: float, risk: float | None, stop_price: float | None) -> float | None:
    """What the open part brings when its stops fill at their price, after the commission of its
    entry and of its exit (D204). The rate is the trade's own: the fees of its fills over their
    notional. None when the entry was not recorded: then the fills do not explain the fees."""
    notional = t.entry_notional + t.exit_value
    if risk is None or stop_price is None or not t.entry_order_id or notional <= EPS:
        return None
    return -risk - covered * (t.avg_entry + stop_price) * t.fees / notional


def _position(b: _Builder, key, t, now: float | None, account_no: int) -> dict[str, Any]:
    stops = b._active_stops(key, t.direction)
    risk, covered, stop_price = _risk(t.direction, t.size, t.avg_entry, stops)
    ticks = b.ticks.get(t.price_key)
    mark = ticks.last if ticks is not None else None
    no_stop = t.no_stop_ms
    if not t.last_has_stop and now is not None and t.last_t is not None and now > t.last_t:
        no_stop += now - t.last_t
    since_stop = None  # how long the current stretch without a stop has lasted
    if not t.last_has_stop and now is not None and t.last_t is not None:
        since_stop = max(0.0, now - t.last_t) / 1000
    price_r = _price_r(b, key, t, ticks, mark, stop_price) if t.entry_order_id else None
    price_d = None  # with a stop and no R: the same scale as a distance in price (D204)
    if price_r is None and stop_price is not None and t.entry_known and t.avg_entry:
        price_d = _along(b, key, t, ticks, mark, stop_price, 1.0)
    return {
        "account": account_no,
        "trade_no": t.no,
        "symbol": t.symbol,
        "side": "long" if t.direction > 0 else "short",
        "size": t.size,
        "avg_entry": t.avg_entry if t.entry_known else None,
        "entry_ms": t.entry_time,
        "mark": mark,
        "unrealized_usd": (mark - t.avg_entry) * t.direction * t.size
        if mark is not None and t.entry_known
        else None,
        "has_stop": bool(stops),
        "had_stop": t.first_stop is not None,
        "stop_price": stop_price,
        "risk_usd": risk,
        "stop_net_usd": _net_at_stop(t, covered, risk, stop_price),
        "uncovered_size": max(0.0, t.size - covered) if stops else t.size,
        # how long some of the size, or all of it, has been without a stop in one stretch
        "uncovered_now_sec": max(0.0, now - t.uncovered_since) / 1000
        if now is not None and t.uncovered_since is not None
        else None,
        "no_stop_sec": no_stop / 1000,
        "no_stop_now_sec": since_stop if not stops else None,
        "entry_known": t.entry_order_id is not None,
        "initial_risk_usd": t.initial_risk if t.initial_risk and t.initial_risk > EPS else None,
        # what the trade has taken so far, net of all its fees; with the open part, its net result
        "realized_usd": t.gross - t.fees,
        "fees_usd": t.fees,
        "partly_closed": t.exit_qty > EPS,
        "price_r": price_r,
        "price_d": price_d,
    }


def _summary(trades: list[dict[str, Any]]) -> dict[str, Any]:
    closed = [t for t in trades if not t["open"]]
    nets = [t["result_usd_net"] or 0.0 for t in closed]
    with_r = [t["result_r"] for t in closed if t["result_r"] is not None]
    grew = [t["risk_grew"] for t in closed if t["result_r"] is not None and t["risk_grew"]]
    worst = None
    for t in trades:
        if t["mae_usd"] and (worst is None or t["mae_usd"] > worst["mae_usd"]):
            worst = t
    no_stop = [t for t in trades if t["no_stop_sec"]]
    held = [t for t in closed if t["since_midnight"]]  # opened before midnight, closed today
    parts = [t["since_midnight"]["usd"] for t in held]
    today = sum(n for t, n in zip(closed, nets, strict=True) if not t["since_midnight"])
    return {
        "closed": len(closed),
        "carried": sum(1 for t in trades if t["carried"]),
        # the day since midnight, which its money limit goes by (D168): only when it is another sum
        "since_midnight": {"usd": None if None in parts else today + sum(parts)} if held else None,
        "open": len(trades) - len(closed),
        "won": sum(1 for n in nets if n > 0),
        "lost": sum(1 for n in nets if n < 0),
        "outcomes": {
            k: sum(1 for t in closed if t["outcome"] == k) for k in ("win", "loss", "scratch")
        },
        "net_usd": sum(nets),
        "net_r": sum(with_r) if with_r else None,
        "trades_with_r": len(with_r),
        "risk_grew": max(grew) if grew else None,  # dollars first then (D103)
        "entries_known": all(t["entry_known"] for t in closed),
        "worst_mae_usd": worst["mae_usd"] if worst else None,
        "worst_mae_r": worst["mae_r"] if worst else None,
        "worst_mae_trade": worst["trade_no"] if worst else None,
        "no_stop_sec": sum(t["no_stop_sec"] for t in no_stop),
        "no_stop_trades": len(no_stop),
        "flagged": sum(1 for t in trades if t["incomplete"]),
    }


def feed_of(feed: list[dict], accounts: Iterable[int], others: Iterable[int] = ()) -> list[dict]:
    """The alerts on `accounts` (`AccountNo`), named as the screens name those accounts. Those on
    `others`, the accounts of another environment, are left out."""
    names, others = {int(no): no for no in accounts}, set(others)
    return [
        {**a, "account": names[a["account"]], "message": with_names(a.get("message"), names)}
        if a.get("account") in names
        else a
        for a in feed
        if a.get("account") not in others
    ]


def _orders_of(feed: list[dict], names: dict[int, AccountNo], env: str) -> list[dict]:
    """An alert about orders is of several accounts, or of one without a trade (D186): it names them
    all, and is of the environment it was recorded in."""
    out = []
    for a in feed:
        data = a.get("data") or {}
        if a.get("code") == "resting_order":
            if data.get("env", env) != env:
                continue
            nos = [names[no] for no in data.get("accounts") or [] if no in names]
            a = {**a, "data": {**data, "accounts": nos}}
        out.append(a)
    return out


def _waiting(
    builder: _Builder, known: Accounts, env: str, traded: list[str], hide: bool
) -> list[tuple[AccountNo, Resting]]:
    """The orders that can still open or enlarge a position, with their account. One without a trade
    today is numbered after the others, as its first trade would do."""
    orders = [r for r in can_open(builder) if known.env_of(r.account_id) == env]
    names = known.names([*traded, *(r.account_id for r in orders)], hide)
    return [(names[r.account_id], r) for r in orders]


def day_view(
    records: Iterable[dict | PriceRun],
    day: str,
    pc_now_ms: int | None = None,
    alerts: dict[str, Any] | None = None,
    presses: list[dict] | None = None,
    process_mode: bool = True,
    builder: _Builder | None = None,
    hide_accounts: bool = False,
    replay: bool = False,
) -> dict[str, Any]:
    """Build the day view. `pc_now_ms` set = live dashboard; None = a report of a finished log.
    `alerts`: `read_alert_file` of `alerts_<day>.jsonl` (stage 7); None = no alert file that day.
    `presses`: `read_presses` of `presses_<day>.jsonl` (stage 10a); None = no presses file.
    `builder`: `builder_for` the day's log, with the trades open across midnight (D62).
    `replay`: the website's demo, where the end of the log is no recorder that stopped."""
    builder, status = _read(records, builder)
    status.replay = replay
    return view_of(builder, status, day, pc_now_ms, alerts, presses, process_mode, hide_accounts)


def _read(records: Iterable[dict | PriceRun], builder: _Builder | None) -> tuple[_Builder, _Status]:
    builder, status = builder or _Builder(), _Status()
    for rec in records:
        builder.feed(rec)
        status.feed(rec)
    return builder, status


def day_views(
    records: Iterable[dict | PriceRun],
    day: str,
    alerts: dict[str, Any] | None = None,
    presses: list[dict] | None = None,
    builder: _Builder | None = None,
    hide_accounts: bool = False,
) -> list[dict[str, Any]]:
    """A finished day, one view for each environment that was traded in it, the last one connected
    first (D114). A day without a trade has the view of the last one."""
    builder, status = _read(records, builder)
    builder.flush()
    known = builder.accounts
    order = [env for _, env in reversed(known.starts)] + [known.env]
    traded = {known.env_of(t.account_id) for t in builder.trades}
    envs = [env for env in dict.fromkeys(order) if env in traded] or [known.env]
    return [
        view_of(
            builder.snapshot(), status, day, None, alerts, presses,
            hide_accounts=hide_accounts, env=env,
        )
        for env in envs
    ]  # fmt: skip


def view_of(
    builder: _Builder,
    status: _Status,
    day: str,
    pc_now_ms: int | None = None,
    alerts: dict[str, Any] | None = None,
    presses: list[dict] | None = None,
    process_mode: bool = True,
    hide_accounts: bool = False,
    env: str | None = None,
    held: Collection[tuple] = (),
) -> dict[str, Any]:
    """The day view from a builder and a status that have read the day's records. The builder is
    finished here: pass `builder.snapshot()` to keep reading a growing log into the original.
    `env`: the environment to show; None = the one of the key in use. `held`: the alerts, as
    (account, trade, code), that stay on the screen while their sound repeats (D134)."""
    outcome = {p.name: p.default for p in OUTCOME_PARAMS}
    if alerts and alerts.get("outcome"):
        outcome.update(alerts["outcome"])
    result = builder.finish()
    open_keys = {id(t): key for key, t in builder.open.items()}
    now = status.now(pc_now_ms)

    known = result.accounts
    env = known.env if env is None else env
    unfollowed = sorted(k for k in builder.unfollowed if known.env_of(k[0]) == env)
    there = [*(t.account_id for t in result.trades), *(k[0] for k in unfollowed)]
    names = known.names(there, hide_accounts)
    shown = [t for t in result.trades if known.env_of(t.account_id) == env]
    trades, positions = [], []
    waits: list[float] = []  # seconds without a price, by open position
    for t in shown:
        account_no = names[t.account_id]
        trades.append(_trade_dict(trade_row(t), account_no, t, outcome))
        key = open_keys.get(id(t))
        if key is not None and t.size > EPS:
            pos = _position(builder, key, t, now, account_no) | {"market_id": t.market_id}
            # no rule watches a position the recorder did not see through midnight (D168)
            pos["unwatched"] = t.carried and not (t.over_midnight and t.entry_known)
            positions.append(pos)
            trades[-1]["no_stop_sec"] = pos["no_stop_sec"]  # includes the stretch still running
            if now is not None:
                ticks = builder.ticks.get(t.price_key)
                since = max(t.entry_time, ticks.times[-1] if ticks else t.entry_time)
                waits.append(max(0.0, now - since) / 1000)

    mine = {no for account_id, no in names.items() if known.env_of(account_id) == env}
    feed = feed_of(alerts["feed"], mine, set(names.values()) - mine) if alerts else None
    if feed:
        feed = _orders_of(feed, {int(no): no for no in mine}, env)
    rows = {k: [r for r in (alerts or {}).get(k) or [] if r.get("env", env) == env]
            for k in ("sessions", "marks")}  # fmt: skip
    presses = known.presses(presses, env)
    offset = status.offset()
    pause_list = pauses(feed, presses, offset)
    mark_pause_entries(trades, pause_list, presses is not None)

    accounts = []
    for no in sorted(mine):
        own = [t for t in trades if t["account"] == no]
        accounts.append({"no": no, "name": no.text(), "summary": _summary(own)})
    view = {
        "day": day,
        "env": ENV_NAMES.get(env, env.capitalize()),
        "now_ms": now,
        # `price_age_sec`: how long an open position has been without a price, from its entry at the
        # earliest: a market is subscribed only after the entry when no session runs (D95)
        "status": status.as_dict(pc_now_ms)
        | {"price_age_sec": max(waits) if waits and pc_now_ms is not None else None},
        "accounts": accounts,
        "trades": trades,
        "positions": positions,
        # open at midnight, but the log of the entry is not here (D177)
        "unfollowed": [
            {"account": names[account_id], "symbol": market.partition("|")[2] or market}
            for account_id, market in unfollowed
        ],
        "fills": sum(1 for f in result.fills if known.env_of(f.account_id) == env),
        "alerts": feed,
        "presses": presses,  # those of this environment
        "settings": {
            # by the server clock, as every other time of the day
            "changes": [{**c, "time_ms": c["time_ms"] + offset} for c in status.settings_changes],
            "alerts_off": [ms + offset for ms in status.alerts_off],
            "second_unreachable": [ms + offset for ms in status.second_unreachable],
            # limits made looser during the day, by the settings or the plan (D105)
            "loosened": [
                {"time_ms": c["recv_ms"] + offset, "by": c["by"], "text": c["text"]}
                for c in (alerts.get("loosened") or [] if alerts else [])
            ],
            "locked": bool(alerts.get("locked", True)) if alerts else True,
        },
        "rules": {
            "trade_limit": alerts["trade_limit"] if alerts else None,
            "stop_within_sec": alerts["stop_within_sec"] if alerts else None,
            "break_limit": alerts.get("break_limit") if alerts else None,
            "no_stop_alert_sec": alerts.get("no_stop_alert_sec") if alerts else None,
            "base_risk_usd": alerts.get("base_risk_usd") if alerts else None,
            "risk_limit_usd": alerts.get("risk_limit_usd") if alerts else None,
            "day_closed": bool(alerts and alerts.get("day_closed")),
            "reentry_sec": alerts.get("reentry_sec") if alerts else None,
            # when something could be broken; None: not known (D161)
            "watch": said(alerts.get("watch"), offset) if alerts else None,
            "on": alerts.get("on", 0) if alerts else 0,
            "marked": rows["marks"][-1] if rows["marks"] else None,
            "cross_account": bool(alerts and alerts.get("cross_account")),
            "session_minutes": alerts.get("session_minutes") if alerts else None,
            "sessions": rows["sessions"],
        },
        "plan": (alerts.get("plan") or []) if alerts else [],
    }
    judged = alerts.get("judged_since") if alerts else None
    if judged:  # from when the rules on one trade judge as they are, if not all day (D156)
        view["rules"]["judged_since"] = {key: at + offset for key, at in judged.items()}
    # known only while the day is recorded (D186)
    live = view["status"]["recording"] if pc_now_ms is not None else status.replay
    orders = _waiting(builder, known, env, there, hide_accounts) if live else []
    view["session"] = session_view(view, pause_list, presses, offset, process_mode, held, orders)
    return view

"""The rules. Behavior patterns are ported from `quantower/BehaviorAlerter.cs` (build 15);
own-rule templates are what a trader sets up in `alerts.toml` (D31, D33).

Adding a rule: subclass `Rule`, declare `template`, `title`, `description`, `codes`, `params`,
decorate with `@register`. Read the shared `Context`, keep only the rule's own state.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from ..breaks import COPY_MS
from ..days import trading_day
from ..rebuild import EPS, Trade, TradeEvent
from ..sessions import Session, next_session, ny_time
from .engine import Alert, Context, Rule, register
from .params import Param

# =========================================================================== behavior patterns


class _LateAdds:
    """The orders that add to a position, to report each one once after a limit (D133). The rest of
    an order that began before the limit is no new add, nor are more fills of a reported one."""

    def __init__(self) -> None:
        self.orders: set[str] = set()

    def new(self, ev: TradeEvent, late: bool) -> bool:
        """Whether this event is a new add after the limit. Called for every event of the day."""
        if ev.kind != "add" or ev.fill is None:
            return False
        order = ev.fill.order_id
        known = order == ev.trade.entry_order_id or order in self.orders
        self.orders.add(order)
        return late and not known


def _reached(value: float, limit: float) -> bool:
    """A sum of money or R at the limit or past it. Results added up are off by a rounding error,
    and a sum of exactly the limit has reached it."""
    return value >= limit - EPS


@register
class FastReentry(Rule):
    template = "fast_reentry"
    default_severity = "pause"
    title = "Fast re-entry after a loss"
    description = (
        "An entry soon after a losing trade closed. An entry within the first seconds reads"
        " as one action (a reversal or a split order) and is not reported; a reversal in "
        "one order never is."
    )
    codes = ("fast_reentry",)
    builtin = True
    params = (
        Param(
            "window_sec",
            "int",
            60,
            "Entries this soon after a loss are reported.",
            1,
            600,
            tighter="higher",
        ),
        Param(
            "min_sec",
            "float",
            5.0,
            "Entries faster than this are not reported.",
            0,
            30,
            tighter="lower",
        ),
    )

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        last = ctx.last_closed
        if ev.kind != "entry" or ev.reversal or last is None or last.outcome.kind != "loss":
            return
        dt = (ev.time - last.exit_time) / 1000
        if self.p["min_sec"] <= dt < self.p["window_sec"]:
            self.alert(
                ctx,
                ev.time,
                "fast_reentry",
                f"Entry {dt:.0f} s after a loss",
                ev.trade,
                after_sec=dt,
                loss_trade_no=last.no,
                loss_usd=last.outcome.net,
            )


@register
class LossStreak(Rule):
    template = "loss_streak"
    default_severity = "pause"
    title = "Losing streak"
    description = (
        "Losses in a row start a countdown; an entry inside it is reported. A win ends the "
        "streak, a scratch leaves it as it is."
    )
    codes = ("loss_streak", "entry_in_countdown")
    builtin = True
    params = (
        Param(
            "losses", "int", 2, "Losses in a row that start the countdown.", 2, 20, tighter="lower"
        ),
        Param("countdown_sec", "int", 120, "Length of the countdown.", 10, 900, tighter="higher"),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.until: float | None = None

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind == "exit":
            last = ctx.last_closed
            if last and last.outcome.kind == "loss" and ctx.loss_streak >= self.p["losses"]:
                self.until = ev.time + self.p["countdown_sec"] * 1000
                self.alert(
                    ctx,
                    ev.time,
                    "loss_streak",
                    f"Loss {ctx.loss_streak} in a row. Pause {self.p['countdown_sec']} s",
                    ev.trade,
                    streak=ctx.loss_streak,
                    countdown_sec=self.p["countdown_sec"],
                )
        elif ev.kind == "entry" and _in_pause(self, ev, ctx):  # reversals too, as in C#
            left = (self.until - ev.time) / 1000
            self.alert(
                ctx,
                ev.time,
                "entry_in_countdown",
                f"Entry during the pause, {left:.0f} s before it ended",
                ev.trade,
                severity="info" if self.p["severity"] == "info" else "violation",
                left_sec=left,
                streak=ctx.loss_streak,
            )


@register
class NoStop(Rule):
    template = "no_stop"
    title = "Position without a stop"
    description = (
        "A very short stretch without a stop is ignored; a longer one that ends before the "
        "alert gives a quiet note; at the time you set the main alert fires."
    )
    codes = ("no_stop", "no_stop_short")
    builtin = True
    params = (
        Param("quiet_sec", "int", 15, "Shorter stretches are ignored.", 1, 300, tighter="lower"),
        Param(
            "alert_sec", "int", 60, "The main alert fires at this length.", 2, 900, tighter="lower"
        ),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.since: dict[int, float] = {}  # trade no -> start of the stretch without a stop
        self.fired: set[int] = set()

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        no = ev.trade.no
        if ev.kind == "exit":
            self._end(no, ev, ctx)
        elif ev.has_stop:
            self._end(no, ev, ctx)
        elif no not in self.since:
            self.since[no] = ev.seen or ev.time  # before it was seen it may have had a stop (D119)

    def _end(self, no: int, ev: TradeEvent, ctx: Context) -> None:
        since = self.since.pop(no, None)
        fired = no in self.fired
        self.fired.discard(no)
        if since is None or fired:
            return
        sec = (ev.time - since) / 1000
        if self.p["quiet_sec"] <= sec < self.p["alert_sec"]:
            self.alert(
                ctx, ev.time, "no_stop_short", f"{sec:.0f} s without a stop", ev.trade,
                severity="info", no_stop_sec=sec,
            )  # fmt: skip

    def next_due(self, ctx: Context) -> float | None:
        times = [t for no, t in self.since.items() if no not in self.fired]
        return min(times) + self.p["alert_sec"] * 1000 if times else None

    def on_due(self, t: float, ctx: Context) -> None:
        for no, since in self.since.items():
            if no not in self.fired and since + self.p["alert_sec"] * 1000 <= t:
                self.fired.add(no)
                trade = ctx.open.get(no)
                self.alert(
                    ctx, t, "no_stop", f"Position without a stop for {self.p['alert_sec']} s",
                    trade, no_stop_sec=float(self.p["alert_sec"]),
                )  # fmt: skip

    def stands(self, no: int, alert: Alert) -> float | None:
        return self.since.get(no) if no in self.fired else None


@register
class StopWidened(Rule):
    template = "stop_widened"
    title = "Stop moved away"
    description = (
        "A stop further from the entry than the trade's first one, by more than a small "
        "share of its distance. Moves in the first seconds after the entry still set the "
        "first stop. The price of the stop counts, not the risk: an add alone is not a "
        "move, and a stop that goes back to the first one is not either. Reported once per "
        "trade."
    )
    codes = ("stop_widened",)
    builtin = True
    params = (
        Param(
            "window_sec", "float", 5.0, "The first stop is set within this time.", 0, 600,
            tighter="lower",
        ),
        Param(
            "tolerance_pct", "float", 5.0, "Moves up to this share of the distance are ignored.",
            0, 100, tighter="lower",
        ),
    )  # fmt: skip

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.first: dict[int, tuple[float, float]] = {}  # trade no -> first stop, distance
        self.fired: set[int] = set()
        self.away: dict[int, float] = {}  # reported trade no -> since when its stop is away

    def stands(self, no: int, alert: Alert) -> float | None:
        return self.away.get(no)

    def _moved(self, trade: Trade, stop: float, first: tuple[float, float]) -> float | None:
        """How far the stop is past the first one, None within the tolerance."""
        moved = (first[0] - stop) * trade.direction
        return moved if moved > first[1] * self.p["tolerance_pct"] / 100 + EPS else None

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        trade, stop = ev.trade, ev.trade.stop_far
        if ev.kind == "exit":
            self.first.pop(trade.no, None)
            self.away.pop(trade.no, None)
            return
        if not ev.has_stop or stop is None or not trade.avg_entry:
            return
        if trade.no in self.fired:  # reported once; its sound follows the stop (D134)
            if self._moved(trade, stop, self.first[trade.no]) is None:
                self.away.pop(trade.no, None)
            else:
                self.away.setdefault(trade.no, ev.time)
            return
        after_sec = (ev.time - trade.entry_time) / 1000
        # moved during a break in the recording: it may have been right after the entry (D120)
        earliest = ev.time if ev.after is None else ev.after
        settling = (earliest - trade.entry_time) / 1000 <= self.p["window_sec"]
        first = self.first.get(trade.no)
        if first is None and not settling:  # a trade held over midnight had its stop before
            first = self._first(trade, trade.stop_far_before)
        if first is None or (settling and (first[0] - stop) * trade.direction > 0):
            first = self._first(trade, stop)
        if first is None:
            return  # at the entry or past it: no distance to compare with
        self.first[trade.no] = first
        moved = self._moved(trade, stop, first)
        if settling or moved is None:
            return
        self.fired.add(trade.no)
        self.away[trade.no] = ev.time
        times = (first[1] + moved) / first[1]
        self.alert(
            ctx, ev.time, "stop_widened",
            f"Stop moved away {after_sec:.0f} s after entry: {times:.2f}x the first distance",
            trade, first_stop=first[0], stop=stop, times=times, after_sec=after_sec,
        )  # fmt: skip

    @staticmethod
    def _first(trade: Trade, stop: float | None) -> tuple[float, float] | None:
        if stop is None:
            return None
        distance = (trade.avg_entry - stop) * trade.direction
        return (stop, distance) if distance > EPS else None


@register
class SizeIncrease(Rule):
    template = "size_increase"
    title = "Size increase after the entry window"
    description = "Fills that add to the position after the entry window are an add, not the entry."
    codes = ("size_increase",)
    builtin = True
    params = (
        Param(
            "entry_window_sec",
            "float",
            5.0,
            "The entry is built within this time.",
            0,
            600,
            tighter="lower",
        ),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.orders: set[tuple[int, str]] = set()  # (trade, order) already told

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "add" or ev.fill is None:
            return
        after_sec = (ev.time - ev.trade.entry_time) / 1000
        if after_sec <= self.p["entry_window_sec"]:
            return
        # one alert per order: the partial fills of one order are one add (adds count by order)
        order = ev.fill.order_id
        if order:
            if (ev.trade.no, order) in self.orders:
                return
            self.orders.add((ev.trade.no, order))
        size_after = ev.trade.path[-1][4]
        size_before = ev.trade.path[-1][2]
        self.alert(
            ctx, ev.time, "size_increase",
            f"Size raised {after_sec:.0f} s after entry: {size_before:g} -> {size_after:g}",
            ev.trade, size_before=size_before, size_after=size_after, after_sec=after_sec,
        )  # fmt: skip


@register
class StateCounter(Rule):
    template = "state_counter"
    title = "State counter"
    description = (
        "Counts chosen alerts over the day and reports once when the threshold is met. As a "
        "limit it ends the day: every entry and every add after that is reported."
    )
    codes = ("state_limit", "entry_after_state_limit", "add_after_state_limit")
    builtin = True
    default_severity = "limit"
    params = (
        Param(
            "threshold",
            "int",
            20,
            "Count at which the alert fires (once a day).",
            1,
            500,
            tighter="lower",
        ),
        Param(
            "counts",
            "choices",
            ["fast_reentry", "entry_in_countdown", "no_stop", "size_increase"],
            "Alert codes that count.",
            tighter="more",
            choices=(
                "fast_reentry",
                "entry_in_countdown",
                "loss_streak",
                "no_stop",
                "no_stop_short",
                "size_increase",
                "stop_widened",
                "stop_late",
                "add_to_loser",
                "outside_hours",
                "entry_over_limit",
                "add_over_limit",
                "entry_after_deadline",
                "add_after_deadline",
                "size_vs_base",
                "peak_giveback",
                "tilt_burst",
                "same_side_chain",
                "warmup",
                "cross_account",
            ),
        ),  # fmt: skip
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.count = 0
        self.ended: tuple[float, int] | None = None  # when, and at which count, the day ended
        self.adds = _LateAdds()

    def reached(self, ctx: Context, at: float) -> bool:
        return self.ended is not None

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        over = self.ended is not None and ev.time > self.ended[0]  # not the one that reached it
        added = self.adds.new(ev, over)
        if not added and not (over and ev.kind == "entry"):
            return
        what = "Added to a position" if added else "Entry"
        self.alert(
            ctx, ev.time, "add_after_state_limit" if added else "entry_after_state_limit",
            f"{what} after the state counter reached {self.ended[1]}", ev.trade,
            severity="violation",
        )  # fmt: skip

    def on_alert(self, alert: Alert, ctx: Context) -> None:
        if alert.code not in self.p["counts"]:
            return
        self.count += 1
        if self.count == self.p["threshold"]:
            self.alert(
                ctx, alert.time, "state_limit", f"State counter reached {self.count}",
                count=self.count, last_code=alert.code,
            )  # fmt: skip
            if self.p["severity"] == "limit":  # made quieter, it is a note and ends nothing
                self.ended = (alert.time, self.count)


@register
class SessionDeadline(Rule):
    """Deadline from the session start: the day's first fill, or a fixed time (the day plan's
    start, D55). Planned (not built): an extension earned by the day's closed result
    (`ctx.closed_net_usd` or `ctx.closed_r`), as in BehaviorAlerter."""

    template = "session_deadline"
    title = "Session deadline"
    description = (
        "A deadline counted from the session start: the first fill of the trading day or a "
        "fixed time of day. Counted from the first fill, a session that runs past midnight "
        "NY keeps its deadline; a new session starts 4 hours after your last trade closes. "
        "Every entry and every add after the deadline is reported."
    )
    codes = ("session_deadline", "entry_after_deadline", "add_after_deadline")
    builtin = True
    day_timer = True
    default_severity = "limit"
    params = (
        Param("minutes", "int", 120, "Minutes from the session start.", 10, 1440, tighter="lower"),
        Param(
            "mode", "choice", "first_fill", "Session start: first fill or a fixed time.",
            choices=("first_fill", "time"),
        ),
        Param("start", "time", "09:30", "Session start, when it is a fixed time."),
        Param("timezone", "timezone", "local", "Time zone of start."),
    )  # fmt: skip

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.fired = False
        self.seen: Session | None = None  # the session `fired` is about
        self.adds = _LateAdds()

    def _deadline(self, ctx: Context) -> float | None:
        if ctx.first_fill is None:
            return None  # an account that has not traded today has no session to end
        start = session_start(self.p, ctx.first_fill, ctx)
        return None if start is None else start + self.p["minutes"] * 60_000

    def extension_earned(self, ctx: Context) -> bool:
        return False  # extension settings come later (D33)

    def _carried(self, ctx: Context) -> bool:
        return self.p["mode"] == "first_fill" and ctx.carried_session

    def next_due(self, ctx: Context) -> float | None:
        due = self._deadline(ctx)
        if due is not None and self.p["mode"] == "first_fill" and ctx.session is not self.seen:
            self.seen = ctx.session
            # a deadline passed before the account traded today is not told late (D93)
            self.fired = ctx.carried_session and due <= ctx.began
        return None if self.fired else due

    def on_due(self, t: float, ctx: Context) -> None:
        self.fired = True
        if self.extension_earned(ctx) or trading_day(int(t)).isoformat() < ctx.day:
            return
        since, data = "session start", {}
        if self._carried(ctx):
            since = f"session start at {ny_time(ctx.session.start)}"
            data = {"carried": True, "start_ms": ctx.session.start}
            if ctx.session.free_at is not None:
                data["new_session_ms"] = ctx.session.free_at
        elif self.p["mode"] == "first_fill":
            since = "first fill"
            data = {"next_session_ms": next_session(t, ctx.session)}
        self.alert(
            ctx, t, "session_deadline",
            f"{self.p['minutes']} min since the {since}: session deadline",
            minutes=self.p["minutes"], **data,
        )  # fmt: skip

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        deadline = self._deadline(ctx)
        over = deadline is not None and ev.time >= deadline and not self.extension_earned(ctx)
        added = self.adds.new(ev, over)
        if not added and not (over and ev.kind == "entry"):
            return
        late = (ev.time - deadline) / 60_000
        data: dict[str, Any] = {}
        if self._carried(ctx):  # why this is not a new session
            data["carried"] = True
            if not ctx.session.open and ctx.session.last_exit is not None:
                data["since_exit_sec"] = (ev.time - ctx.session.last_exit) / 1000
        what = "Added to a position" if added else "Entry"
        self.alert(
            ctx, ev.time, "add_after_deadline" if added else "entry_after_deadline",
            f"{what} {late:.0f} min after the session deadline", ev.trade,
            severity="violation", after_min=late, **data,
        )  # fmt: skip


# =========================================================================== beyond the loss branch
# Stage 7b (D37): habits the ported patterns miss, on any side of the day.


def _in_pause(rule: LossStreak | SizeVsBase, ev: TradeEvent, ctx: Context) -> bool:
    """An entry inside the rule's countdown that is this rule's to report: of two pauses that
    overlap on an account, the one that ends later reports it, so it is told once (D104)."""
    if rule.until is None or ev.time >= rule.until:
        return False
    until, name = ctx.shared.pauses.get(ctx.account, (0.0, rule.name))
    return name == rule.name or until < rule.until


@register
class SizeVsBase(Rule):
    template = "size_vs_base"
    default_severity = "pause"
    title = "Risk above the base"
    description = (
        "The risk of a trade at its stop is above your base risk times the number you set, "
        "whatever the day's result. Checked whenever the risk grows: at the entry, at the "
        "first stop, after an add and when the stop moves away. Reported once per trade; a "
        "trade that never has a stop is left to the rule about a missing stop. A base risk "
        "of 0 keeps the rule silent. When such a trade closes, a pause starts; an entry "
        "inside it is reported."
    )
    codes = ("size_vs_base", "risk_pause", "entry_in_countdown")
    builtin = True
    params = (
        Param(
            "base_usd",
            "float",
            0.0,
            "Base risk per trade in USD; 0 = off.",
            0,
            1e9,
            tighter="lower",
            off=0,
        ),
        Param(
            "k",
            "float",
            1.5,
            "Report when the risk is above the base times this.",
            1,
            100,
            tighter="lower",
        ),
        Param(
            "pause_sec",
            "int",
            120,
            "Length of the pause after such a trade closes; 0 = no pause.",
            0,
            900,
            tighter="higher",
            off=0,
        ),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.fired: dict[int, tuple[float, float]] = {}  # trade -> (largest risk, base then)
        self.until: float | None = None

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        trade = ev.trade
        if ev.kind == "exit":
            self._closed(ev, ctx)
            return
        if ev.kind == "entry" and _in_pause(self, ev, ctx):
            left = (self.until - ev.time) / 1000
            self.alert(
                ctx, ev.time, "entry_in_countdown",
                f"Entry during the pause, {left:.0f} s before it ended", trade,
                severity="pause", left_sec=left,
            )  # fmt: skip
        if ev.seen is not None:
            return  # the risk is known from the moment the position was seen, not at its entry
        risk, before = trade.risk_now, trade.risk_before
        if trade.no in self.fired:
            most, base = self.fired[trade.no]
            self.fired[trade.no] = (max(most, risk or 0.0), base)
            return
        if self.p["base_usd"] <= 0:
            return
        if risk is None or (before is not None and risk <= before + EPS):
            return  # no stop, or the risk did not grow: a cut or a tighter stop is no news
        limit = self.p["base_usd"] * self.p["k"]
        if risk > limit:
            self.fired[trade.no] = (risk, self.p["base_usd"])
            ratio = risk / self.p["base_usd"]
            self.alert(
                ctx, ev.time, "size_vs_base",
                f"Risk ${risk:.0f}, {ratio:.1f}x your base of ${self.p['base_usd']:g}",
                trade, risk_usd=risk, base_usd=self.p["base_usd"], ratio=ratio,
                at_entry=ev.kind == "entry", day_net_usd=ctx.closed_net_usd,
                below_peak_usd=ctx.peak_net_usd - ctx.closed_net_usd,
            )  # fmt: skip

    def _closed(self, ev: TradeEvent, ctx: Context) -> None:
        """The pause runs from the close: from the alert on it would pass in the trade (D104)."""
        over, sec = self.fired.get(ev.trade.no), self.p["pause_sec"]
        if over is None or not sec or self.p["severity"] == "info":
            return
        self.until = ev.time + sec * 1000
        self.alert(
            ctx, ev.time, "risk_pause", f"Risk was above the base. Pause {sec} s", ev.trade,
            severity="pause", countdown_sec=sec, risk_usd=over[0], base_usd=over[1],
        )  # fmt: skip


@register
class PeakGiveback(Rule):
    template = "peak_giveback"
    default_severity = "pause"
    title = "Giveback from the day's peak"
    description = (
        "The day's closed result fell by more than the share you set below its peak, once "
        "the peak was large enough. Reported once a day. Counted in R, only trades with a "
        "known R count."
    )
    codes = ("peak_giveback",)
    builtin = True
    params = (
        Param("unit", "choice", "r", "The result in R or in USD.", choices=("r", "usd")),
        Param(
            "min_peak",
            "float",
            2.0,
            "The peak must reach this (in the unit) first.",
            0,
            1e9,
            tighter="lower",
        ),
        Param(
            "giveback_pct", "float", 50.0, "Share of the peak given back.", 1, 100, tighter="lower"
        ),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.fired = False

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "exit" or self.fired:
            return
        usd = self.p["unit"] == "usd"
        peak, now = (ctx.peak_net_usd, ctx.closed_net_usd) if usd else (ctx.peak_r, ctx.closed_r)
        if peak <= 0 or not _reached(peak, self.p["min_peak"]):
            return
        given = (peak - now) / peak * 100
        if _reached(given, self.p["giveback_pct"]):
            self.fired = True
            unit = "USD" if usd else "R"
            self.alert(
                ctx, ev.time, "peak_giveback",
                f"Gave back {given:.0f}% of the day's peak: {now:.1f} of {peak:.1f} {unit}",
                ev.trade, unit=self.p["unit"], peak=peak, result=now, giveback_pct=given,
            )  # fmt: skip


@register
class TiltBurst(Rule):
    template = "tilt_burst"
    default_severity = "pause"
    title = "Burst of entries or losses"
    description = (
        "Too many entries, or too large a loss in R, within a rolling window of minutes. "
        "One burst is reported once; the rule re-arms when the window falls below both "
        "limits."
    )
    codes = ("tilt_burst",)
    builtin = True
    params = (
        Param(
            "entries",
            "int",
            4,
            "Entries within the window; 0 = not counted.",
            0,
            100,
            tighter="lower",
            off=0,
        ),
        Param(
            "loss_r",
            "float",
            2.0,
            "Loss in R within the window; 0 = not counted.",
            0,
            100,
            tighter="lower",
            off=0,
        ),
        Param("window_min", "float", 10.0, "The rolling window.", 1, 240, tighter="higher"),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.entry_times: list[float] = []
        self.armed = True

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind not in ("entry", "exit"):
            return
        since = ev.time - self.p["window_min"] * 60_000
        if ev.kind == "entry":
            self.entry_times.append(ev.time)
        self.entry_times = [t for t in self.entry_times if t > since]
        loss = -sum(
            c.outcome.r
            for c in ctx.closed
            if c.exit_time > since and c.outcome.kind == "loss" and c.outcome.r is not None
        )
        by_entries = self.p["entries"] > 0 and len(self.entry_times) >= self.p["entries"]
        by_loss = self.p["loss_r"] > 0 and _reached(loss, self.p["loss_r"])
        if not (by_entries or by_loss):
            self.armed = True
            return
        if not self.armed:
            return
        self.armed = False
        what = f"{len(self.entry_times)} entries" if by_entries else f"a loss of {loss:.1f} R"
        self.alert(
            ctx, ev.time, "tilt_burst", f"{what} within {self.p['window_min']:g} min", ev.trade,
            kind="entries" if by_entries else "loss_r", entries=len(self.entry_times),
            loss_r=loss, window_min=self.p["window_min"],
        )  # fmt: skip


@register
class SameSideChain(Rule):
    template = "same_side_chain"
    default_severity = "pause"
    title = "Same-side chain after a loss"
    description = (
        "After a losing trade, new trades on the same symbol and side, each entered at a "
        "worse price than the one before (higher for a long, lower for a short), each "
        "within the window after the previous exit. Reported from the number of re-entries "
        "you set. A win, a better price or the other side ends the chain."
    )
    codes = ("same_side_chain",)
    builtin = True
    params = (
        Param(
            "reentries",
            "int",
            2,
            "Worse re-entries in a chain that are reported.",
            1,
            20,
            tighter="lower",
        ),
        Param(
            "window_min",
            "float",
            30.0,
            "Longest gap from an exit to the re-entry.",
            1,
            480,
            tighter="higher",
        ),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        # symbol -> [direction, last entry price, re-entries so far, last exit time or None]
        self.chains: dict[str, list] = {}
        self.prices: dict[int, float] = {}  # trade no -> entry price

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        trade = ev.trade
        sym = trade.symbol
        if ev.kind == "entry":
            price = trade.first_entry_price
            if price is None:
                return
            self.prices[trade.no] = price
            chain = self.chains.get(sym)
            if chain is None:
                return
            direction, last_price, count, last_exit = chain
            fresh = last_exit is not None and ev.time - last_exit <= self.p["window_min"] * 60_000
            worse = (price - last_price) * direction > 0
            if trade.direction != direction or not fresh or not worse:
                del self.chains[sym]
                return
            chain[1:] = [price, count + 1, None]
            if count + 1 >= self.p["reentries"]:
                side = "long" if direction > 0 else "short"
                self.alert(
                    ctx, ev.time, "same_side_chain",
                    f"Re-entry {count + 1} {side} after a loss, each at a worse price", trade,
                    reentries=count + 1, price=price, previous_price=last_price,
                )  # fmt: skip
        elif ev.kind == "exit":
            last = ctx.last_closed
            price = self.prices.pop(trade.no, None)
            chain = self.chains.get(sym)
            if last is None or last.no != trade.no or price is None:
                return
            if last.outcome.kind == "win":
                self.chains.pop(sym, None)
            elif chain is not None and chain[0] == trade.direction and chain[3] is None:
                chain[3] = ev.time  # the chain goes on from this exit
            elif last.outcome.kind == "loss":
                self.chains[sym] = [trade.direction, price, 0, ev.time]


def session_start(p: dict, t: float, ctx: Context) -> float | None:
    """Session start for `session_deadline`, `warmup` and `scheduled_break`: the day's first
    fill, or with mode = "time" the time `start` on the local date of `t` in `timezone`. The
    day plan's start time sets mode = "time" on all three at once (D55)."""
    if p["mode"] == "first_fill":  # yesterday's first fill while its session goes on (D93)
        return ctx.session.start if ctx.session is not None else ctx.first_fill
    moment = datetime.fromtimestamp(t / 1000, UTC)
    tz = p["timezone"]
    local = moment.astimezone() if tz == "local" else moment.astimezone(ZoneInfo(tz))
    start = datetime.combine(local.date(), time.fromisoformat(p["start"]), local.tzinfo)
    return start.timestamp() * 1000


@register
class Warmup(Rule):
    template = "warmup"
    default_severity = "info"
    title = "Entry in the warm-up window"
    description = (
        "An entry within minutes of the session start. Start: the day's first fill (the "
        "first entry itself is not reported) or a fixed time of day."
    )
    codes = ("warmup",)
    builtin = True
    default_enabled = False  # every early entry would be reported: the trader turns it on
    params = (
        Param("minutes", "int", 15, "Length of the warm-up window.", 1, 240, tighter="higher"),
        Param(
            "mode", "choice", "first_fill", "Session start: first fill or a fixed time.",
            choices=("first_fill", "time"),
        ),
        Param("start", "time", "09:30", "Session start, when it is a fixed time."),
        Param("timezone", "timezone", "local", "Time zone of start."),
    )  # fmt: skip

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "entry" or ev.reversal:
            return
        start = session_start(self.p, ev.time, ctx)
        if start is None or (self.p["mode"] == "first_fill" and ev.time <= start):
            return
        after = (ev.time - start) / 60_000
        if 0 <= after < self.p["minutes"]:
            self.alert(
                ctx, ev.time, "warmup",
                f"Entry {after:.0f} min into the session (warm-up {self.p['minutes']} min)",
                ev.trade, after_min=after, minutes=self.p["minutes"],
            )  # fmt: skip


@register
class CrossAccount(Rule):
    template = "cross_account"
    title = "Entry on another account during a pause or after a limit"
    description = (
        "A pause (a countdown) running or a limit reached on one account today, and an entry "
        "on another account. Uses the one day context across accounts (D37)."
    )
    codes = ("cross_account",)
    builtin = True

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "entry":
            return
        shared = ctx.shared
        for other, (_, rule) in sorted(shared.limits.items()):
            if other != ctx.account:
                self.alert(
                    ctx, ev.time, "cross_account",
                    f"Entry on account {ctx.account} after a limit on account {other}",
                    ev.trade, other_account=other, state="limit", other_rule=rule,
                )  # fmt: skip
                return
        for other, (session, rule) in sorted(shared.sessions_over.items(), key=lambda x: x[0]):
            if other != ctx.account and not session.rested(ev.time):
                self.alert(
                    ctx, ev.time, "cross_account",
                    f"Entry on account {ctx.account} after the session deadline on account {other}",
                    ev.trade, other_account=other, state="limit", other_rule=rule,
                )  # fmt: skip
                return
        for other, (until, rule) in sorted(shared.pauses.items()):
            if other != ctx.account and ev.time < until:
                left = (until - ev.time) / 1000
                self.alert(
                    ctx, ev.time, "cross_account",
                    f"Entry on account {ctx.account} during a pause on account {other}, "
                    f"{left:.0f} s left",
                    ev.trade, other_account=other, state="pause", other_rule=rule, left_sec=left,
                )  # fmt: skip
                return


# =========================================================================== day rules
# Stage 10b (D55): rules about the shape of the day, set in alerts.toml and in the day plan.


def _usd(x: float) -> str:
    return f"${x:,.0f}".replace(",", " ") if x == int(x) else f"${x:,.2f}".replace(",", " ")


@register
class RiskZone(Rule):
    template = "risk_zone"
    default_severity = "info"
    title = "Risk zone after a good day"
    description = (
        "The account's closed result for the day reached your typical good day (in USD, "
        "entered by hand). Worded as a risk, never as congratulations: from here the day is"
        " more often given back than built on. Reported once a day per account."
    )
    codes = ("risk_zone",)
    builtin = True
    default_enabled = False  # the threshold is the trader's own number: they turn it on
    params = (
        Param(
            "threshold", "float", 300.0, "A typical good day, USD per account.", 1, 1e9,
            tighter="lower",
        ),
    )  # fmt: skip

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.fired = False

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "exit" or self.fired:
            return
        result = ctx.closed_net_usd
        if _reached(result, self.p["threshold"]):
            self.fired = True
            self.alert(
                ctx, ev.time, "risk_zone",
                f"Past your typical good day ({_usd(self.p['threshold'])}). Risk zone",
                ev.trade, result=result, threshold=self.p["threshold"],
            )  # fmt: skip


@register
class ScheduledBreak(Rule):
    template = "scheduled_break"
    default_severity = "pause"
    title = "Break on schedule"
    description = (
        "A break some minutes after the session start: a pause on the session screen with "
        'its countdown, held until "I\'m back". An entry during the countdown is reported. '
        "Start: the day's first fill or a fixed time of day."
    )
    codes = ("scheduled_break", "entry_in_break")
    builtin = True
    day_timer = True
    default_enabled = False  # a break is the trader's own schedule: they turn it on
    params = (
        Param(
            "after_min", "int", 60, "Minutes from the session start to the break.", 1, 720,
            tighter="lower",
        ),
        Param("minutes", "int", 10, "Length of the break.", 1, 120, tighter="higher"),
        Param(
            "mode", "choice", "first_fill", "Session start: first fill or a fixed time.",
            choices=("first_fill", "time"),
        ),
        Param("start", "time", "09:30", "Session start, when it is a fixed time."),
        Param("timezone", "timezone", "local", "Time zone of start."),
    )  # fmt: skip

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.fired = False
        self.seen: Session | None = None
        self.window: tuple[float, float] | None = None  # (start, end) of the break, once due

    def _due(self, ctx: Context) -> float | None:
        start = session_start(self.p, ctx.now, ctx)
        return None if start is None else start + self.p["after_min"] * 60_000

    def next_due(self, ctx: Context) -> float | None:
        if self.p["mode"] == "first_fill" and ctx.session is not self.seen:
            self.seen, self.fired, self.window = ctx.session, False, None
        return None if self.fired else self._due(ctx)

    def on_due(self, t: float, ctx: Context) -> None:
        self.fired = True
        end = t + self.p["minutes"] * 60_000
        self.window = (t, end)
        if ctx.now >= end or trading_day(int(t)).isoformat() < ctx.day:
            return  # the account's day began after this break ended: nothing to hold
        self.alert(
            ctx, t, "scheduled_break",
            f"Break on schedule · countdown {self.p['minutes']}:00",
            countdown_sec=self.p["minutes"] * 60, after_min=self.p["after_min"],
        )  # fmt: skip

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "entry" or self.window is None:
            return
        start, end = self.window
        if start <= ev.time < end:
            left = (end - ev.time) / 1000
            self.alert(
                ctx, ev.time, "entry_in_break",
                f"Entry during the scheduled break, {left:.0f} s before it ended", ev.trade,
                severity="pause", left_sec=left,
            )  # fmt: skip


@register
class NoPlan(Rule):
    template = "no_plan"
    default_severity = "pause"
    title = "Entry without a day plan"
    description = (
        "The day's first entry, made before a day plan is saved, is reported once. A reminder: it "
        "is not a rule break and counts towards no limit. Silent when the day plan is turned off."
    )
    codes = ("no_plan",)
    builtin = True

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        shared = ctx.shared
        if ev.kind == "entry" and shared.plan_missing and len(shared.entries) == 1:
            self.alert(ctx, ev.time, "no_plan", "Entry without a day plan", ev.trade)


@register
class DayClosed(Rule):
    template = "day_closed"
    title = "Entry after closing the day"
    description = (
        'After "Close the day" on the session screen every new entry that trading day, on any '
        "account, is reported, and so is every order that adds to an open position. Managing and "
        "closing a position is not. The limit on rule breaks closes the day too."
    )
    codes = ("entry_after_close", "add_after_close")
    builtin = True

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.orders: set[str] = set()  # adding orders already reported: one alert per order

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        closed = ctx.shared.closed_at
        if closed is None or ev.time < closed:
            return
        after = (ev.time - closed) / 1000
        by_limit = ctx.shared.closed_by_limit
        if ev.kind == "entry":
            if by_limit:
                return  # the limit itself reports it: one entry, one rule break
            self.alert(
                ctx, ev.time, "entry_after_close", "Entry after you closed the day", ev.trade,
                after_sec=after,
            )  # fmt: skip
        elif ev.kind == "add" and ev.fill is not None:
            order = ev.fill.order_id
            if order == ev.trade.entry_order_id or order in self.orders:
                return  # the rest of an entry order sent before, or more fills of one add
            self.orders.add(order)
            if by_limit and ev.time - closed <= COPY_MS:
                return  # the add that reached the limit, or its copy on another account
            who = "the day was closed" if by_limit else "you closed the day"
            self.alert(
                ctx, ev.time, "add_after_close", f"Added to a position after {who}",
                ev.trade, after_sec=after,
            )  # fmt: skip


@register
class AfterViolations(Rule):
    template = "after_violations"
    title = "The day after a day of rule breaks"
    description = (
        "Marks a trading day when the day before it had an entry after a daily limit, or this many "
        'rule breaks. A limit you kept marks nothing. The count is the one of "Rule breaks today": '
        "one rule in one trade is one break, however often it fires. You "
        "choose how far it goes; off by default. "
        "Turning it off or down takes effect after the marked day."
    )
    codes = ("entry_on_marked_day",)
    builtin = True
    default_enabled = False
    params = (
        Param(
            "violations", "int", 3,
            "Rule breaks in a day that mark the next one. An entry after a daily limit marks it by "
            "itself.",
            1, 50, tighter="lower",
        ),
        Param(
            "action", "choice", "reminder",
            "reminder: the day plan says so and offers \"No session today\" first. alert: every "
            "entry on the marked day, on any account, is a rule break. message: the same, and the "
            "second recipient gets one message at the first entry (needs the second recipient on).",
            choices=("reminder", "alert", "message"), tighter="higher",
        ),
    )  # fmt: skip

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "entry" or self.p["action"] == "reminder":
            return
        mark = ctx.shared.mark(self.p["violations"])
        if mark is not None:
            self.alert(
                ctx, ev.time, "entry_on_marked_day", "Entry on a marked day", ev.trade,
                violations_before=mark["violations"], after_limit=mark["after_limit"],
            )  # fmt: skip


# =========================================================================== own-rule templates


@register
class DailyLimit(Rule):
    template = "daily_limit"
    title = "Daily limit"
    description = (
        "A limit per trading day on trades, losses, net loss in USD, loss in R or rule breaks. "
        "Reaching it is reported once; every entry and every add after that is reported too. "
        "Adding to the last trade a limit on trades allows is not. Rule breaks are counted over "
        'all accounts, as "Rule breaks today" on the session screen; their limit also closes the '
        'day, as "End the day" does.'
    )
    codes = ("daily_limit", "entry_over_limit", "add_over_limit")
    default_severity = "limit"
    params = (
        Param(
            "count", "choice", "trades", "What is limited.",
            choices=("trades", "losses", "loss_usd", "loss_r", "breaks"),
        ),
        Param("max", "float", 5, "The limit.", 0, 1e9, tighter="lower"),
    )  # fmt: skip

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.hit = False  # the limit was reached: it holds for the rest of the day
        self.last_allowed: int | None = None  # the trade that reached a limit on trades
        self.adds = _LateAdds()

    def reached(self, ctx: Context, at: float) -> bool:
        return self.hit or self.name in ctx.shared.breaks_over

    def _value(self, ctx: Context) -> float:
        kind = self.p["count"]
        if kind == "trades":
            return ctx.entries
        if kind == "losses":
            return ctx.losses
        if kind == "breaks":
            return ctx.shared.breaks
        if kind == "loss_usd":
            return -ctx.closed_net_usd
        return -ctx.closed_r

    def _text(self) -> str:
        unit = {
            "trades": "trades", "losses": "losses", "loss_usd": "USD loss", "loss_r": "R loss",
            "breaks": "rule break" if self.p["max"] == 1 else "rule breaks",
        }  # fmt: skip
        return f"{self.p['max']:g} {unit[self.p['count']]}"

    def on_alert(self, alert: Alert, ctx: Context) -> None:
        if self.p["count"] == "breaks":
            self._breaks(alert.time, ctx, alert.trade_no)

    def _breaks(self, t: float, ctx: Context, trade_no: int | None) -> None:
        """Rule breaks (D99): one count and one limit for all accounts together."""
        shared = ctx.shared
        if self.name in shared.breaks_over or shared.breaks < max(1, self.p["max"]):
            return
        shared.breaks_over[self.name] = (t, ctx.account, trade_no)
        self.alert(
            ctx, t, "daily_limit", f"Daily limit reached: {self._text()}", ctx.open.get(trade_no),
            value=float(shared.breaks), max=float(self.p["max"]), count="breaks",
        )  # fmt: skip
        if shared.closed_at is None:  # as "End the day" does
            shared.closed_at, shared.closed_by_limit = t, True

    def _entry_after_breaks(self, ev: TradeEvent, ctx: Context) -> bool:
        over = ctx.shared.breaks_over.get(self.name)
        if over is None:  # the day plan lowered the limit to what was already there
            self._breaks(ev.time, ctx, None)
            return self.name in ctx.shared.breaks_over
        at, account, trade_no = over
        if (account, trade_no) == (ctx.account, ev.trade.no):
            return False  # this entry was the break that reached the limit
        return not ctx.shared.copies_entry_before(at, ev.time, ctx.account, ev.trade)

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        over = False
        if ev.kind == "entry":
            if self.p["count"] == "breaks":
                over = self._entry_after_breaks(ev, ctx)
            else:
                over = ctx.entries > self.p["max"] if self.p["count"] == "trades" else self.hit
            if over:
                self.alert(
                    ctx, ev.time, "entry_over_limit",
                    f"Entry over the daily limit of {self._text()}", ev.trade,
                    severity="violation", value=float(self._value(ctx)),
                )  # fmt: skip
        if self.p["count"] == "breaks":
            return  # it closes the day: `day_closed` reports the adds
        if self.adds.new(ev, self.hit and ev.trade.no != self.last_allowed):
            self.alert(
                ctx, ev.time, "add_over_limit",
                f"Added to a position over the daily limit of {self._text()}", ev.trade,
                severity="violation", value=float(self._value(ctx)),
            )  # fmt: skip
        if self.hit:
            return
        hit = (
            self.p["count"] == "trades" and ev.kind == "entry" and ctx.entries >= self.p["max"]
        ) or (
            self.p["count"] != "trades"
            and ev.kind == "exit"
            and _reached(self._value(ctx), self.p["max"])
        )
        if hit:
            self.hit = True
            if ev.kind == "entry" and not over:
                self.last_allowed = ev.trade.no
            self.alert(
                ctx, ev.time, "daily_limit", f"Daily limit reached: {self._text()}", ev.trade,
                value=float(self._value(ctx)), max=float(self.p["max"]), count=self.p["count"],
            )  # fmt: skip


@register
class StopWithin(Rule):
    template = "stop_within"
    title = "Stop within N seconds"
    description = "A stop must cover the position within N seconds of the entry."
    codes = ("stop_late",)
    params = (
        Param("seconds", "int", 30, "Seconds allowed after the entry.", 1, 3600, tighter="lower"),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.waiting: dict[int, float] = {}  # trade no -> entry time
        self.late: set[int] = set()  # reported, and still without a stop

    def stands(self, no: int, alert: Alert) -> float | None:
        return alert.time if no in self.late else None

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        no = ev.trade.no
        if ev.kind == "exit" or ev.has_stop:
            self.late.discard(no)
        if ev.kind == "entry" and not ev.has_stop:
            # seen later than that (D119): a stop may have been there in time
            if ev.seen is None or ev.seen <= ev.time + self.p["seconds"] * 1000:
                self.waiting[no] = ev.time
        elif ev.kind == "exit" or ev.has_stop:
            self.waiting.pop(no, None)

    def next_due(self, ctx: Context) -> float | None:
        return min(self.waiting.values()) + self.p["seconds"] * 1000 if self.waiting else None

    def on_due(self, t: float, ctx: Context) -> None:
        for no, entry in list(self.waiting.items()):
            if entry + self.p["seconds"] * 1000 <= t:
                del self.waiting[no]
                self.late.add(no)
                self.alert(
                    ctx, t, "stop_late", f"No stop {self.p['seconds']} s after the entry",
                    ctx.open.get(no), seconds=self.p["seconds"],
                )  # fmt: skip


@register
class NoAddToLoser(Rule):
    template = "no_add_to_loser"
    title = "No adding to a losing position"
    description = "An add (not a fill of the entry order) at a price worse than the average entry."
    codes = ("add_to_loser",)

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        trade, fill = ev.trade, ev.fill
        if ev.kind != "add" or fill is None or fill.order_id == trade.entry_order_id:
            return
        avg_before = trade.path[-1][3]
        if (fill.price - avg_before) * trade.direction < 0:
            self.alert(
                ctx, ev.time, "add_to_loser",
                f"Added to a losing position at {fill.price:g}, average {avg_before:g}", trade,
                price=fill.price, avg_before=avg_before,
            )  # fmt: skip


@register
class TradingHours(Rule):
    template = "trading_hours"
    title = "Trading hours"
    description = "Entries outside the trader's hours. An end before the start spans midnight."
    codes = ("outside_hours",)
    params = (
        Param("start", "time", "09:30", "First minute of the trading hours."),
        Param("end", "time", "16:00", "End of the trading hours (not included)."),
        Param("timezone", "timezone", "local", "Time zone of start and end."),
    )

    def _local(self, t: float) -> time:
        moment = datetime.fromtimestamp(t / 1000, UTC)
        tz = self.p["timezone"]
        moment = moment.astimezone() if tz == "local" else moment.astimezone(ZoneInfo(tz))
        return moment.time()

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "entry" or ev.reversal:
            return
        start, end = (time.fromisoformat(self.p[k]) for k in ("start", "end"))
        now = self._local(ev.time)
        inside = start <= now < end if start <= end else (now >= start or now < end)
        if not inside:
            self.alert(
                ctx, ev.time, "outside_hours",
                f"Entry at {now:%H:%M}, outside {self.p['start']}–{self.p['end']}", ev.trade,
                local_time=f"{now:%H:%M}",
            )  # fmt: skip

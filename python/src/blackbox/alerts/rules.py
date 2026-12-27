"""The rules. Behavior patterns are ported from `quantower/BehaviorAlerter.cs` (build 15);
own-rule templates are what a trader sets up in `alerts.toml` (D31, D33).

Adding a rule: subclass `Rule`, declare `template`, `title`, `description`, `codes`, `params`,
decorate with `@register`. Read the shared `Context`, keep only the rule's own state.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from ..breaks import COPY_MS
from ..days import in_words, trading_day
from ..rebuild import EPS, Trade, TradeEvent
from ..sessions import Session, next_session, ny_time
from .engine import Alert, Context, FirmLimit, Pause, Rule, register
from .params import Param

# =========================================================================== behavior patterns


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
                f"Entry {in_words(dt)} after a loss",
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
        self.pauses: list[Pause] = []

    def take(self, old: LossStreak) -> None:
        self.pauses = old.pauses

    def own_pauses(self) -> list[Pause]:
        return self.pauses

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        self.held(ev, ctx)
        last = ctx.last_closed
        if ev.kind != "exit" or last is None or last.outcome.kind != "loss":
            return
        if ctx.loss_streak >= self.p["losses"]:
            sec, quiet = self.p["countdown_sec"], self.p["severity"] == "info"
            severity = "info" if quiet else "violation"
            self.pauses.append(Pause(ev.time + sec * 1000, severity, self.params_id, ev.time))
            self.alert(
                ctx, ev.time, "loss_streak",
                f"Loss {ctx.loss_streak} in a row. Pause {in_words(sec)}", ev.trade,
                streak=ctx.loss_streak, countdown_sec=sec,
            )  # fmt: skip

    def held(self, ev: TradeEvent, ctx: Context) -> None:
        pause = _entry_in_pause(self, ev, ctx)  # reversals too, as in C#
        if pause is not None:
            left = (pause.until - ev.time) / 1000
            self.alert(
                ctx, ev.time, "entry_in_countdown",
                f"Entry during the pause, {in_words(left)} before it ended", ev.trade,
                severity=pause.severity, params_id=pause.params_id,
                left_sec=left, streak=ctx.loss_streak,
            )  # fmt: skip


@register
class NoStop(Rule):
    template = "no_stop"
    title = "Position without a stop"
    description = (
        "A very short stretch without a stop is ignored; a longer one that ends before the "
        "alert gives a quiet note; at the time you set the main alert fires."
    )
    codes = ("no_stop", "no_stop_short")
    after_midnight = ("add", "reduce", "stop", "exit")
    builtin = True
    params = (
        Param("quiet_sec", "int", 15, "Shorter stretches are ignored.", 1, 300, tighter="lower"),
        Param(
            "alert_sec", "int", 60, "The main alert fires at this length.", 2, 900, tighter="lower"
        ),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.bare: dict[int, float] = {}  # trade key -> start of the stretch without a stop
        self.fired: set[int] = set()

    def look(self, t: float, ctx: Context) -> None:
        for no, has_stop in ctx.has_stop.items():  # without a stop before the rule was on
            if not has_stop:
                self.bare.setdefault(no, t)
        for no in [n for n, start in self.bare.items() if start == t]:
            if ctx.has_stop.get(no, True):
                del self.bare[no]  # it got one before that, learned only now

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        no = ev.trade.key
        if ev.kind == "exit" or ev.has_stop:
            self._end(no, ev, ctx)
        elif no not in self.bare:
            self.bare[no] = ev.seen or ev.time  # before it was seen it may have had a stop (D119)

    def _end(self, no: int, ev: TradeEvent, ctx: Context) -> None:
        since = self.bare.pop(no, None)
        fired = no in self.fired
        self.fired.discard(no)
        if since is None or fired:
            return
        sec = (ev.time - since) / 1000
        if sec >= self.p["quiet_sec"]:
            self.alert(
                ctx, ev.time, "no_stop_short", f"{in_words(sec)} without a stop", ev.trade,
                severity="info", no_stop_sec=sec,
            )  # fmt: skip

    def _times(self) -> dict[int, float]:
        """When the alert is due, by trade."""
        due = {n: self.runs_out(t, "alert_sec") for n, t in self.bare.items()}
        return {n: t for n, t in due.items() if t is not None and n not in self.fired}

    def next_due(self, ctx: Context) -> float | None:
        return min(self._times().values(), default=None)

    def on_due(self, t: float, ctx: Context) -> None:
        for no, due in self._times().items():
            if due <= t:
                self.fired.add(no)
                sec = (due - self.bare[no]) / 1000
                self.alert(
                    ctx, t, "no_stop", f"Position without a stop for {in_words(sec)}",
                    ctx.open.get(no), no_stop_sec=sec,
                )  # fmt: skip

    def stands(self, no: int, alert: Alert) -> float | None:
        return self.bare.get(no) if no in self.fired else None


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
    after_midnight = ("add", "reduce", "stop", "exit")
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
        self.first: dict[int, tuple[float, float]] = {}  # trade key -> first stop, distance
        self.fired: set[int] = set()
        self.away: dict[int, float] = {}  # reported trade key -> since when its stop is away
        self.stood: dict[int, float] = {}  # trade key -> its stop when the settings changed

    def look(self, t: float, ctx: Context) -> None:
        for no, trade in ctx.open.items():
            if trade.stop_far is not None:
                self.stood[no] = trade.stop_far

    def stands(self, no: int, alert: Alert) -> float | None:
        return self.away.get(no)

    def _moved(self, trade: Trade, stop: float, first: tuple[float, float]) -> float | None:
        """How far the stop is past the first one, None within the tolerance."""
        moved = (first[0] - stop) * trade.direction
        return moved if moved > first[1] * self.p["tolerance_pct"] / 100 + EPS else None

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        trade, stop = ev.trade, ev.trade.stop_far
        if ev.kind == "exit":
            for known in (self.first, self.away, self.stood):
                known.pop(trade.key, None)
            return
        if not ev.has_stop or stop is None or not trade.avg_entry:
            return
        if trade.key in self.fired:  # reported once; its sound follows the stop (D134)
            if self._moved(trade, stop, self.first[trade.key]) is None:
                self.away.pop(trade.key, None)
            else:
                self.away.setdefault(trade.key, ev.time)
            return
        after_sec = (ev.time - trade.entry_time) / 1000
        # moved during a break in the recording: it may have been right after the entry (D120)
        earliest = ev.time if ev.after is None else ev.after
        settling = (earliest - trade.entry_time) / 1000 <= self.p["window_sec"]
        first = self.first.get(trade.key)
        if first is None and not settling:  # a trade held over midnight had its stop before
            first = self._first(trade, trade.stop_far_before)
        if first is None or (settling and (first[0] - stop) * trade.direction > 0):
            first = self._first(trade, stop)
        if first is None:
            return  # at the entry or past it: no distance to compare with
        self.first[trade.key] = first
        moved = self._moved(trade, stop, first)
        if moved is None:
            self.stood.pop(trade.key, None)
        if settling or moved is None:
            return
        stood = self.stood.get(trade.key)
        if stood is not None and (stood - stop) * trade.direction <= EPS:
            return  # no further than under the settings before
        self.fired.add(trade.key)
        self.away[trade.key] = ev.time
        times = (first[1] + moved) / first[1]
        self.alert(
            ctx, ev.time, "stop_widened",
            f"Stop moved away {in_words(after_sec)} after entry: {times:.2f}x the first distance",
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
    title = "Adding after the entry"
    description = "Fills that add to the position after the entry window are an add, not the entry."
    codes = ("size_increase",)
    after_midnight = ("add",)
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
        self.begun: set[str] = set()  # orders that added before the settings changed

    def look(self, t: float, ctx: Context) -> None:
        self.begun = set(ctx.adding)

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "add" or ev.fill is None:
            return
        after_sec = (ev.time - ev.trade.entry_time) / 1000
        if after_sec <= self.p["entry_window_sec"]:
            return
        # one alert per order: the partial fills of one order are one add (adds count by order)
        order = ev.fill.order_id
        if order:
            if (ev.trade.key, order) in self.orders or order in self.begun:
                return
            self.orders.add((ev.trade.key, order))
        size_after = ev.trade.path[-1][4]
        size_before = ev.trade.path[-1][2]
        self.alert(
            ctx, ev.time, "size_increase",
            f"Size raised {in_words(after_sec)} after entry: {size_before:g} -> {size_after:g}",
            ev.trade, size_before=size_before, size_after=size_after, after_sec=after_sec,
        )  # fmt: skip


@register
class StateCounter(Rule):
    template = "state_counter"
    title = "Too many alerts"
    description = (
        "Counts chosen alerts over the day and reports once when the threshold is met. As a "
        "limit it ends the day: every entry and every add after that is reported."
    )
    codes = ("state_limit", "entry_after_state_limit", "add_after_state_limit")
    after_midnight = ("add",)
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
        self.told = 0  # the threshold last reported as met
        self.ended: tuple[float, int] | None = None  # when, and at which count, the day ended

    def take(self, old: StateCounter) -> None:
        self.told = old.told

    def reached(self, ctx: Context, at: float) -> bool:
        return self.ended is not None and self.ended[0] <= at

    def bars(self, t: float, ctx: Context, trade: Trade | None) -> tuple[float, str] | None:
        return (self.ended[0], "alerts") if self.reached(ctx, t) else None

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if self.ended is None or ev.time <= self.ended[0]:  # not the one that reached it
            return
        if not ctx.new_add and ev.kind != "entry":
            return
        what = "Added to a position" if ctx.new_add else "Entry"
        self.alert(
            ctx, ev.time, "add_after_state_limit" if ctx.new_add else "entry_after_state_limit",
            f"{what} after too many alerts ({self.ended[1]})", ev.trade,
            severity="violation",
        )  # fmt: skip

    def on_alert(self, alert: Alert, ctx: Context) -> None:
        if alert.code in self.p["counts"]:
            self._count(alert.time, ctx, last_code=alert.code)

    def look(self, t: float, ctx: Context) -> None:
        if self.p["severity"] == "limit" and self.ended is None:
            self.told = 0  # met as a note before, it ends the day now
        self._count(t, ctx)

    def _count(self, t: float, ctx: Context, **data: Any) -> None:
        count = sum(ctx.told[code] for code in self.p["counts"])
        if count < self.p["threshold"] or self.told >= self.p["threshold"]:
            return
        self.told = self.p["threshold"]
        self.alert(ctx, t, "state_limit", f"Too many alerts: {count}", count=count, **data)
        if self.p["severity"] == "limit":  # made quieter, it is a note and ends nothing
            self.ended = (t, count)


@register
class SessionDeadline(Rule):
    """Deadline from the session start: the day's first fill, or a fixed time (the day plan's
    start, D55). Planned (not built): an extension earned by the day's closed result
    (`ctx.closed_net_usd` or `ctx.closed_r`), as in BehaviorAlerter."""

    template = "session_deadline"
    title = "Session length"
    description = (
        "A deadline counted from the session start: the first fill of the trading day or a "
        "fixed time of day. Counted from the first fill, a session that runs past midnight "
        "in New York keeps its deadline; there is one session a day, and the next one starts "
        "after midnight in New York, at least 4 hours after your last trade closes. "
        "Every entry and every add after the deadline is reported."
    )
    codes = ("session_deadline", "entry_after_deadline", "add_after_deadline")
    after_midnight = ("add",)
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

    def take(self, old: SessionDeadline) -> None:
        self.fired, self.seen = old.fired, old.seen

    def _ended(self, ctx: Context) -> float | None:
        """When the session ran out or will: at its deadline, or, when that had passed before the
        settings were saved, with them."""
        if ctx.first_fill is None:
            return None  # an account that has not traded today has no session to end

        def when(p: dict, since: float) -> float | None:
            start = session_start(p, ctx.first_fill, ctx)
            if start is None:
                return None
            deadline = start + p["minutes"] * 60_000
            if deadline < since and self._carried(ctx, p) and ctx.session.rested(since):
                return None  # yesterday's session was over by its rest: the next one is free
            return max(deadline, since)

        return self.comes(when)

    def reached(self, ctx: Context, at: float) -> bool:
        ended = self._ended(ctx)
        if ended is None or ended > at or self.extension_earned(ctx):
            return False
        return not (self._carried(ctx, self.p) and ctx.session.rested(at))

    def bars(self, t: float, ctx: Context, trade: Trade | None) -> tuple[float, str] | None:
        return (self._ended(ctx), "session") if self.reached(ctx, t) else None

    def extension_earned(self, ctx: Context) -> bool:
        return False  # extension settings come later (D33)

    @staticmethod
    def _carried(ctx: Context, p: dict) -> bool:
        return p["mode"] == "first_fill" and ctx.carried_session

    def next_due(self, ctx: Context) -> float | None:
        due = self._ended(ctx)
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
        if self._carried(ctx, self.p):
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
        ended = self._ended(ctx)
        if ended is None or ev.time < ended or self.extension_earned(ctx):
            return
        if not ctx.new_add and ev.kind != "entry":
            return
        late = (ev.time - ended) / 60_000
        data: dict[str, Any] = {}
        if self._carried(ctx, self.p):  # why this is not a new session
            data["carried"] = True
            if not ctx.session.open and ctx.session.last_exit is not None:
                data["since_exit_sec"] = (ev.time - ctx.session.last_exit) / 1000
        what = "Added to a position" if ctx.new_add else "Entry"
        self.alert(
            ctx, ev.time, "add_after_deadline" if ctx.new_add else "entry_after_deadline",
            f"{what} {late:.0f} min after the session deadline", ev.trade,
            severity="violation", after_min=late, **data,
        )  # fmt: skip


# =========================================================================== beyond the loss branch
# Stage 7b (D37): habits the ported patterns miss, on any side of the day.


def _entry_in_pause(rule: LossStreak | SizeVsBase, ev: TradeEvent, ctx: Context) -> Pause | None:
    """The pause of `rule` that this entry is in and that is this rule's to report: of two pauses
    that overlap on an account, the one that ends later reports it, so it is told once (D104)."""
    inside = [p for p in rule.pauses if p.holds(ev.time)] if ev.kind == "entry" else []
    if not inside:
        return None
    pause = max(inside, key=lambda p: (p.severity != "info", p.until))
    until, name = ctx.shared.pauses.get(ctx.account, (0.0, rule.name))
    return pause if name == rule.name or until < pause.until else None


@register
class SizeVsBase(Rule):
    template = "size_vs_base"
    default_severity = "pause"
    title = "Risk per trade"
    description = (
        "The risk of a trade at its stop is above your usual risk times the number you set, "
        "whatever the day's result. Checked whenever the risk grows: at the entry, at the "
        "first stop, after an add and when the stop moves away. Reported once per trade; a "
        "trade that never has a stop is left to the rule about a missing stop. A usual risk "
        "of 0 keeps the rule silent. When such a trade closes, a pause starts; an entry "
        "inside it is reported."
    )
    codes = ("size_vs_base", "risk_pause", "entry_in_countdown")
    after_midnight = ("add", "reduce", "stop")
    builtin = True
    params = (
        Param(
            "base_usd",
            "float",
            0.0,
            "Usual risk per trade in USD; 0 = off.",
            0,
            1e9,
            tighter="lower",
            off=0,
        ),
        Param(
            "k",
            "float",
            1.5,
            "Report when the risk is above the usual risk times this.",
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
        self.pauses: list[Pause] = []

    def take(self, old: SizeVsBase) -> None:
        self.fired, self.pauses = old.fired, old.pauses

    def own_pauses(self) -> list[Pause]:
        return self.pauses

    def held(self, ev: TradeEvent, ctx: Context) -> None:
        pause = _entry_in_pause(self, ev, ctx)
        if pause is not None:
            left = (pause.until - ev.time) / 1000
            self.alert(
                ctx, ev.time, "entry_in_countdown",
                f"Entry during the pause, {in_words(left)} before it ended", ev.trade,
                severity=pause.severity, params_id=pause.params_id, left_sec=left,
            )  # fmt: skip

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        trade = ev.trade
        if ev.kind == "exit":
            self._closed(ev, ctx)
            return
        self.held(ev, ctx)
        if ev.seen is not None:
            return  # the risk is known from the moment the position was seen, not at its entry
        risk, before = trade.risk_now, trade.risk_before
        if trade.key in self.fired:
            most, base = self.fired[trade.key]
            self.fired[trade.key] = (max(most, risk or 0.0), base)
            return
        if self.p["base_usd"] <= 0:
            return
        if risk is None or (before is not None and risk <= before + EPS):
            return  # no stop, or the risk did not grow: a cut or a tighter stop is no news
        limit = self.p["base_usd"] * self.p["k"]
        if risk > limit:
            self.fired[trade.key] = (risk, self.p["base_usd"])
            ratio = risk / self.p["base_usd"]
            self.alert(
                ctx, ev.time, "size_vs_base",
                f"Risk ${risk:.0f}, {ratio:.1f}x your usual ${self.p['base_usd']:g}",
                trade, risk_usd=risk, base_usd=self.p["base_usd"], ratio=ratio,
                at_entry=ev.kind == "entry", day_net_usd=ctx.closed_net_usd,
                below_peak_usd=ctx.peak_net_usd - ctx.closed_net_usd,
            )  # fmt: skip

    def _closed(self, ev: TradeEvent, ctx: Context) -> None:
        """The pause runs from the close: from the alert on it would pass in the trade (D104)."""
        over, sec = self.fired.get(ev.trade.key), self.p["pause_sec"]
        if over is None or not sec or not self.p["base_usd"] or self.p["severity"] == "info":
            return
        self.pauses.append(Pause(ev.time + sec * 1000, "pause", self.params_id, ev.time))
        self.alert(
            ctx, ev.time, "risk_pause", f"Above your usual risk. Pause {in_words(sec)}", ev.trade,
            severity="pause", countdown_sec=sec, risk_usd=over[0], base_usd=over[1],
        )  # fmt: skip


@register
class PeakGiveback(Rule):
    template = "peak_giveback"
    default_severity = "pause"
    title = "Giving back a good day"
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

    def take(self, old: PeakGiveback) -> None:
        self.fired = old.fired

    def look(self, t: float, ctx: Context) -> None:
        self._check(t, ctx, None)

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind == "exit":
            self._check(ev.time, ctx, ev.trade)

    def on_result(self, t: float, ctx: Context, trade: Trade) -> None:
        self._check(t, ctx, trade)

    def _check(self, t: float, ctx: Context, trade: Trade | None) -> None:
        if self.fired:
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
                ctx, t, "peak_giveback",
                f"Gave back {given:.0f}% of the day's peak: {now:.1f} of {peak:.1f} {unit}",
                trade, unit=self.p["unit"], peak=peak, result=now, giveback_pct=given,
            )  # fmt: skip


@register
class TiltBurst(Rule):
    template = "tilt_burst"
    default_severity = "pause"
    title = "Too much at once"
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
        # the entry or the loss that made it too much, not whatever comes after stricter settings
        by_loss = by_loss and ev.kind == "exit" and ctx.last_closed.outcome.kind == "loss"
        by_entries = by_entries and ev.kind == "entry"
        if not self.armed or not (by_entries or by_loss):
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
    title = "Same side again at a worse price"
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
        self.prices: dict[int, float] = {}  # trade key -> entry price

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        trade = ev.trade
        sym = trade.symbol
        if ev.kind == "entry":
            price = trade.first_entry_price
            if price is None:
                return
            self.prices[trade.key] = price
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
            price = self.prices.pop(trade.key, None)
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
    at = time.fromisoformat(p["start"])
    if tz == "local":  # the clock of this computer at that time, also on a day the clocks change
        return datetime.combine(moment.astimezone().date(), at).astimezone().timestamp() * 1000
    zone = ZoneInfo(tz)
    return datetime.combine(moment.astimezone(zone).date(), at, zone).timestamp() * 1000


@register
class Warmup(Rule):
    template = "warmup"
    default_severity = "info"
    title = "Warm-up"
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
    title = "Entry on another account"
    description = (
        "A pause (a countdown) running or a limit reached on one account today, and an entry "
        "on another account. Uses the one day context across accounts (D37)."
    )
    codes = ("cross_account",)
    builtin = True

    def bars(self, t: float, ctx: Context, trade: Trade | None) -> tuple[float, str] | None:
        if trade is not None or self.p["severity"] == "info":
            return None  # only entries, and a quiet note holds nobody back
        shared, out = ctx.shared, []
        for other, (at, _) in shared.limits.items():
            if other != ctx.account:
                out.append((at, shared.limit_states[other]))
        for other, (session, _) in shared.sessions_over.items():
            if other != ctx.account and not session.rested(t):
                out.append((shared.over_since[other], "session"))
        for other, (until, _) in shared.pauses.items():
            if other != ctx.account and t < until:
                out.append(shared.pause_states[other])
        return min(out, default=None)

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
                    f"{in_words(left)} left",
                    ev.trade, other_account=other, state="pause", other_rule=rule, left_sec=left,
                )  # fmt: skip
                return


# =========================================================================== day rules
# Stage 10b (D55): rules about the shape of the day, set in alerts.toml and in the day plan.


def _usd(x: float) -> str:
    return f"${x:,.0f}".replace(",", " ") if x == int(x) else f"${x:,.2f}".replace(",", " ")


def _whole(x: float) -> str:
    return _usd(round(x))


@register
class RiskZone(Rule):
    template = "risk_zone"
    default_severity = "info"
    title = "Good-day mark reached"
    description = (
        "The account's closed result for the day reached your good-day mark (in USD, "
        "entered by hand). Worded as a risk, never as congratulations: from here the day is"
        " more often given back than built on. Reported once a day per account."
    )
    codes = ("risk_zone",)
    builtin = True
    default_enabled = False  # the threshold is the trader's own number: they turn it on
    params = (
        Param(
            "threshold", "float", 300.0, "Your good-day mark, USD per account.", 1, 1e9,
            tighter="lower",
        ),
    )  # fmt: skip

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.fired = False

    def take(self, old: RiskZone) -> None:
        self.fired = old.fired

    def look(self, t: float, ctx: Context) -> None:
        self._check(t, ctx, None)

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind == "exit":
            self._check(ev.time, ctx, ev.trade)

    def on_result(self, t: float, ctx: Context, trade: Trade) -> None:
        self._check(t, ctx, trade)

    def _check(self, t: float, ctx: Context, trade: Trade | None) -> None:
        result = ctx.closed_net_usd
        if not self.fired and _reached(result, self.p["threshold"]):
            self.fired = True
            self.alert(
                ctx, t, "risk_zone",
                f"Past your good-day mark ({_usd(self.p['threshold'])}). Risk zone",
                trade, result=result, threshold=self.p["threshold"],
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
        self.breaks: list[Pause] = []  # begun, by the timetable of the time

    def take(self, old: ScheduledBreak) -> None:
        self.fired, self.seen, self.breaks = old.fired, old.seen, old.breaks

    def own_pauses(self) -> list[Pause]:
        return self.breaks

    def _begins(self, p: dict, since: float, ctx: Context) -> float | None:
        """Turned on or moved into the middle of its time, the break begins with that, and what is
        left of it is held; none begins whose time is over."""
        start = session_start(p, ctx.now, ctx)
        if start is None:
            return None
        begin = start + p["after_min"] * 60_000
        if begin >= since:
            return begin
        return since if since < begin + p["minutes"] * 60_000 else None

    def next_due(self, ctx: Context) -> float | None:
        if ctx.session is not self.seen:
            self.seen = ctx.session
            if self.p["mode"] == "first_fill":
                self.fired = False
        return None if self.fired else self.comes(lambda p, since: self._begins(p, since, ctx))

    def on_due(self, t: float, ctx: Context) -> None:
        self.fired = True
        sec: float = self.p["minutes"] * 60
        if t == self.since:  # with the settings, in the middle of its time
            begin = session_start(self.p, ctx.now, ctx) + self.p["after_min"] * 60_000
            sec -= (t - begin) / 1000
        end = t + sec * 1000
        level = "info" if self.p["severity"] == "info" else "pause"  # of an entry in it (D169)
        self.breaks.append(Pause(end, level, self.params_id, start=t, state="break"))
        if ctx.now >= end or trading_day(int(t)).isoformat() < ctx.day:
            return  # the account's day began after this break ended: nothing to hold
        self.alert(
            ctx, t, "scheduled_break",
            f"Break on schedule · countdown {int(sec // 60)}:{int(sec % 60):02d}",
            countdown_sec=sec, after_min=self.p["after_min"],
        )  # fmt: skip

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        self.held(ev, ctx)

    def held(self, ev: TradeEvent, ctx: Context) -> None:
        inside = [b for b in self.breaks if b.holds(ev.time)] if ev.kind == "entry" else []
        if inside:
            pause = max(inside, key=lambda b: b.until)
            left = (pause.until - ev.time) / 1000
            self.alert(
                ctx, ev.time, "entry_in_break",
                f"Entry during the scheduled break, {in_words(left)} before it ended", ev.trade,
                severity=pause.severity, params_id=pause.params_id, left_sec=left,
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

    @classmethod
    def schema(cls) -> tuple[Param, ...]:
        return tuple(
            replace(p, choices=("info", "pause")) if p.name == "severity" else p
            for p in super().schema()
        )

    @classmethod
    def read(cls, table: dict) -> dict:
        """Red, or a limit, as it could be before D169: amber, as nothing is broken."""
        loud = table.get("severity") in ("violation", "limit")
        return {**table, "severity": "pause"} if loud else table

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        shared = ctx.shared
        if ev.kind == "entry" and shared.plan_missing and len(shared.entries) == 1:
            self.alert(ctx, ev.time, "no_plan", "Entry without a day plan", ev.trade)


@register
class FirmLimitNote(Rule):
    template = "firm_limit"
    default_severity = "info"
    title = "Position held into a new day"
    description = (
        "The firm counts its daily loss limit anew from the equity at midnight in New York, with "
        "open positions in it. When one is held over midnight, a note says how much room there is "
        "and what is left of it at your stops: once a day per account, when the firm sends the new "
        "limit. Amber when the stops are past it. Never a rule break. Always on."
    )
    codes = ("firm_limit",)
    builtin = True
    always = True

    @classmethod
    def schema(cls) -> tuple[Param, ...]:
        return tuple(
            replace(p, help="Always on.") if p.name == "enabled"
            else replace(p, choices=("info",)) if p.name == "severity"
            else p
            for p in super().schema()
        )  # fmt: skip

    @classmethod
    def read(cls, table: dict) -> dict:
        return {**table, "enabled": True, "severity": "info"}

    def on_floor(self, t: float, ctx: Context, limit: FirmLimit, trades: list[Trade]) -> None:
        if ctx.told["firm_limit"]:
            return
        text = (
            "New trading day, position still open. Room to the firm's daily loss limit at "
            f"midnight: {_whole(limit.allowance)}. "
        )
        data = {"floor": limit.floor, "allowance": limit.allowance}
        bare = [x for x in trades if x.risk_now is None or x.stop_short > EPS]
        if bare:
            part = any(x.risk_now is not None for x in trades)
            self.alert(
                ctx, t, "firm_limit",
                text + ("Not all of it has a stop" if part else "No stop")
                + ": nothing bounds the loss before the firm's limit",
                **data,
            )  # fmt: skip
            return
        left = limit.balance - sum(x.risk_now for x in trades) - limit.floor
        past = left <= EPS
        self.alert(
            ctx, t, "firm_limit",
            text + (
                "Your stop is past the firm's daily loss limit: the account would fail before it "
                "fills" if past else f"At your stop: about {_whole(left)} left"
            ),
            severity="pause" if past else "info", left_at_stop=left, **data,
        )  # fmt: skip


@register
class RestingOrder(Rule):
    """Settings only: the engine looks at the orders of all accounts together
    (`Engine._look_at_orders`)."""

    template = "resting_order"
    default_severity = "pause"
    title = "Order placed when no entry is allowed"
    description = (
        "A limit or stop order that can open or enlarge a position, placed after the day was over "
        "or during a pause, and still there 5 seconds later. Orders placed together are one alert, "
        "and the next one comes 5 minutes later at the earliest. Never a rule break: only an entry "
        "is. Always on."
    )
    codes = ("resting_order",)
    builtin = True
    always = True

    @classmethod
    def schema(cls) -> tuple[Param, ...]:
        return tuple(
            replace(p, help="Always on.") if p.name == "enabled"
            else replace(p, choices=("pause",)) if p.name == "severity"
            else p
            for p in super().schema()
        )  # fmt: skip

    @classmethod
    def read(cls, table: dict) -> dict:
        return {**table, "enabled": True, "severity": "pause"}


@register
class DayClosed(Rule):
    template = "day_closed"
    title = "Entry after you ended the day"
    description = (
        'After "End the day" on the session screen every new entry that trading day, on any '
        "account, is reported, and so is every order that adds to an open position. Managing and "
        "closing a position is not. The limit on rule breaks ends the day too. Always on: the "
        "press is the trader's own word for the day."
    )
    codes = ("entry_after_close", "add_after_close")
    after_midnight = ("add",)
    ends_day = True
    builtin = True
    always = True

    @classmethod
    def schema(cls) -> tuple[Param, ...]:
        return tuple(
            replace(p, help="Always on.") if p.name == "enabled"
            else replace(p, choices=("violation",)) if p.name == "severity"
            else p
            for p in super().schema()
        )  # fmt: skip

    @classmethod
    def read(cls, table: dict) -> dict:
        """On and red, whatever could be chosen before (D161, D168)."""
        return {**table, "enabled": True, "severity": "violation"}

    @classmethod
    def recorded(cls, table: dict) -> dict:
        """Amber on the days it was: chosen so, or turned off or down before D161."""
        quiet = table.get("enabled") is False or table.get("severity") in ("info", "pause")
        return {"severity": "pause"} if quiet else {}

    def bars(self, t: float, ctx: Context, trade: Trade | None) -> tuple[float, str] | None:
        closed = ctx.shared.closed_at
        if closed is None or t < closed:
            return None
        return closed, "limit" if ctx.shared.closed_by_limit else "ended"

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
                ctx, ev.time, "entry_after_close", "Entry after you ended the day", ev.trade,
                after_sec=after,
            )  # fmt: skip
        elif ev.kind == "add" and ev.fill is not None:
            order = ev.fill.order_id
            if order == ev.trade.entry_order_id or order in self.orders:
                return  # the rest of an entry order sent before, or more fills of one add
            self.orders.add(order)
            if by_limit and ev.time - closed <= COPY_MS:
                return  # the add that reached the limit, or its copy on another account
            who = "the day ended" if by_limit else "you ended the day"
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
        'all accounts, as "Rule breaks today" on the session screen; their limit also ends the '
        'day, as "End the day" does.'
    )
    codes = ("daily_limit", "entry_over_limit", "add_over_limit")
    after_midnight = ("add",)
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
        self.hit: float | None = (
            None  # when the limit was reached: it holds for the rest of the day
        )
        self.last_allowed: int | None = None  # the trade that reached a limit on trades

    def reached(self, ctx: Context, at: float) -> bool:
        over = ctx.shared.breaks_over.get(self.name)
        hit = self.hit if over is None else over[0]
        return hit is not None and hit <= at

    def bars(self, t: float, ctx: Context, trade: Trade | None) -> tuple[float, str] | None:
        if self.p["count"] == "breaks":
            over = ctx.shared.breaks_over.get(self.name)  # the adds are `day_closed`'s
            return (over[0], "limit") if over is not None and trade is None else None
        if self.hit is None or (trade is not None and trade.key == self.last_allowed):
            return None
        return self.hit, "limit"

    def look(self, t: float, ctx: Context) -> None:
        """What the day already has counts: passed, the limit is reached now."""
        if self.p["count"] == "breaks":
            self._breaks(t, ctx, None)
        elif self.p["count"] == "trades":
            if ctx.entries and ctx.entries >= self.p["max"]:
                last = ctx.last_entry if ctx.entries <= self.p["max"] else None
                self._hit(t, ctx, None, last)
        elif ctx.results and _reached(self._value(ctx), self.p["max"]):
            self._hit(t, ctx, None, None)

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
            self._breaks(alert.time, ctx, alert)

    def _breaks(self, t: float, ctx: Context, last: Alert | None) -> None:
        """Rule breaks (D99): one count and one limit for all accounts together."""
        shared = ctx.shared
        if self.name in shared.breaks_over or shared.breaks < max(1, self.p["max"]):
            return
        shared.breaks_over[self.name] = (t, ctx.account, last and last.trade_no)
        trade = last.trade if last is not None else None
        if trade is not None and trade.key not in ctx.open:  # closed, or held over midnight
            trade = trade if trade.over_midnight and trade.size > EPS else None
        self.alert(
            ctx, t, "daily_limit", f"Daily limit reached: {self._text()}", trade,
            value=float(shared.breaks), max=float(self.p["max"]), count="breaks",
        )  # fmt: skip
        if shared.closed_at is None:  # as "End the day" does
            shared.closed_at, shared.closed_by_limit = t, True

    def _entry_after_breaks(self, ev: TradeEvent, ctx: Context) -> bool:
        over = ctx.shared.breaks_over.get(self.name)
        if over is None:
            return False
        at, account, trade_no = over
        if (account, trade_no) == (ctx.account, ev.trade.no):
            return False  # this entry was the break that reached the limit
        return not ctx.shared.copies_entry_before(at, ev.time, ctx.account, ev.trade)

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        count = self.p["count"]
        over = False
        if ev.kind == "entry":
            if count == "breaks":
                over = self._entry_after_breaks(ev, ctx)
            else:
                over = ctx.entries > self.p["max"] if count == "trades" else self.hit is not None
            if over:
                self.alert(
                    ctx, ev.time, "entry_over_limit",
                    f"Entry over the daily limit of {self._text()}", ev.trade,
                    severity="violation", value=float(self._value(ctx)),
                )  # fmt: skip
        if count == "breaks":
            return  # it closes the day: `day_closed` reports the adds
        if ctx.new_add and self.hit is not None and ev.trade.key != self.last_allowed:
            self.alert(
                ctx, ev.time, "add_over_limit",
                f"Added to a position over the daily limit of {self._text()}", ev.trade,
                severity="violation", value=float(self._value(ctx)),
            )  # fmt: skip
        if count == "trades":
            if ev.kind == "entry" and ctx.entries >= self.p["max"]:
                self._hit(ev.time, ctx, ev.trade, None if over else ev.trade.key)
        elif ev.kind == "exit" and _reached(self._value(ctx), self.p["max"]):
            self._hit(ev.time, ctx, ev.trade, None)

    def on_result(self, t: float, ctx: Context, trade: Trade) -> None:
        if self.p["count"] in ("loss_usd", "loss_r") and _reached(self._value(ctx), self.p["max"]):
            self._hit(t, ctx, trade, None)

    def _hit(self, t: float, ctx: Context, trade: Trade | None, last_allowed: int | None) -> None:
        if self.hit is not None:
            return
        self.hit, self.last_allowed = t, last_allowed
        self.alert(
            ctx, t, "daily_limit", f"Daily limit reached: {self._text()}", trade,
            value=float(self._value(ctx)), max=float(self.p["max"]), count=self.p["count"],
        )  # fmt: skip


@register
class StopWithin(Rule):
    template = "stop_within"
    title = "Stop after the entry"
    description = "A stop must cover the position within N seconds of the entry."
    codes = ("stop_late",)
    after_midnight = ("add", "reduce", "stop", "exit")
    params = (
        Param("seconds", "int", 30, "Seconds allowed after the entry.", 1, 3600, tighter="lower"),
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.waiting: dict[int, float] = {}  # trade key -> entry time
        self.late: set[int] = set()  # reported, and still without a stop

    def stands(self, no: int, alert: Alert) -> float | None:
        return alert.time if no in self.late else None

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        no = ev.trade.key
        if ev.kind == "exit" or ev.has_stop:
            self.late.discard(no)
        if ev.kind == "entry" and not ev.has_stop:
            # seen later than that (D119): a stop may have been there in time
            if ev.seen is None or ev.seen <= ev.time + self.p["seconds"] * 1000:
                self.waiting[no] = ev.time
        elif ev.kind == "exit" or ev.has_stop:
            self.waiting.pop(no, None)

    def _times(self) -> dict[int, float]:
        """When the alert is due, by trade."""
        due = {n: self.runs_out(t, "seconds") for n, t in self.waiting.items()}
        return {n: t for n, t in due.items() if t is not None}

    def next_due(self, ctx: Context) -> float | None:
        return min(self._times().values(), default=None)

    def on_due(self, t: float, ctx: Context) -> None:
        for no, due in self._times().items():
            if due <= t:
                sec = round((due - self.waiting.pop(no)) / 1000)
                self.late.add(no)
                self.alert(
                    ctx, t, "stop_late", f"No stop {in_words(sec)} after the entry",
                    ctx.open.get(no), seconds=sec,
                )  # fmt: skip


@register
class NoAddToLoser(Rule):
    template = "no_add_to_loser"
    title = "Adding to a losing position"
    description = "An add (not a fill of the entry order) at a price worse than the average entry."
    codes = ("add_to_loser",)
    after_midnight = ("add",)

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.begun: set[str] = set()  # orders that added before the settings changed

    def look(self, t: float, ctx: Context) -> None:
        self.begun = set(ctx.adding)

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        trade, fill = ev.trade, ev.fill
        if ev.kind != "add" or fill is None or fill.order_id == trade.entry_order_id:
            return
        if fill.order_id in self.begun:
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

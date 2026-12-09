"""The rules. Behavior patterns are ported from `quantower/BehaviorAlerter.cs` (build 15);
own-rule templates are what a trader sets up in `alerts.toml` (D31, D33).

Adding a rule: subclass `Rule`, declare `template`, `title`, `description`, `codes`, `params`,
decorate with `@register`. Read the shared `Context`, keep only the rule's own state.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

from ..rebuild import TradeEvent
from .engine import Alert, Context, Rule, register
from .params import Param

# =========================================================================== behavior patterns


@register
class FastReentry(Rule):
    template = "fast_reentry"
    default_severity = "pause"
    title = "Fast re-entry after a loss"
    description = (
        "An entry soon after a losing trade closed. Faster than min_sec reads as one action "
        "(a reversal or a split order) and is not reported; a reversal in one order never is."
    )
    codes = ("fast_reentry",)
    builtin = True
    params = (
        Param("window_sec", "int", 60, "Entries this soon after a loss are reported.", 1, 600),
        Param("min_sec", "float", 5.0, "Entries faster than this are not reported.", 0, 30),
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
        Param("losses", "int", 2, "Losses in a row that start the countdown.", 2, 20),
        Param("countdown_sec", "int", 120, "Length of the countdown.", 10, 900),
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
        elif ev.kind == "entry" and self.until and ev.time < self.until:  # reversals too, as in C#
            left = (self.until - ev.time) / 1000
            self.alert(
                ctx,
                ev.time,
                "entry_in_countdown",
                f"Entry during the pause, {left:.0f} s before it ended",
                ev.trade,
                left_sec=left,
                streak=ctx.loss_streak,
            )


@register
class NoStop(Rule):
    template = "no_stop"
    title = "Position without a stop"
    description = (
        "A stretch without a stop shorter than quiet_sec is ignored; one that ends between "
        "quiet_sec and alert_sec gives an info alert; at alert_sec the main alert fires."
    )
    codes = ("no_stop", "no_stop_short")
    builtin = True
    params = (
        Param("quiet_sec", "int", 15, "Shorter stretches are ignored.", 1, 300),
        Param("alert_sec", "int", 60, "The main alert fires at this length.", 2, 900),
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
            self.since[no] = ev.time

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


@register
class SizeIncrease(Rule):
    template = "size_increase"
    title = "Size increase after the entry window"
    description = "Fills that add to the position after the entry window are an add, not the entry."
    codes = ("size_increase",)
    builtin = True
    params = (
        Param("entry_window_sec", "float", 5.0, "The entry is built within this time.", 0, 600),
    )

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind != "add" or ev.fill is None:
            return
        after_sec = (ev.time - ev.trade.entry_time) / 1000
        if after_sec <= self.p["entry_window_sec"]:
            return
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
    description = "Counts chosen alerts over the day and reports once when the threshold is met."
    codes = ("state_limit",)
    builtin = True
    default_severity = "limit"
    params = (
        Param("threshold", "int", 20, "Count at which the alert fires (once a day).", 1, 500),
        Param(
            "counts",
            "choices",
            ["fast_reentry", "entry_in_countdown", "no_stop", "size_increase"],
            "Alert codes that count.",
            choices=(
                "fast_reentry",
                "entry_in_countdown",
                "loss_streak",
                "no_stop",
                "no_stop_short",
                "size_increase",
                "stop_late",
                "add_to_loser",
                "outside_hours",
                "entry_over_limit",
                "entry_after_deadline",
            ),
        ),  # fmt: skip
    )

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.count = 0

    def on_alert(self, alert: Alert, ctx: Context) -> None:
        if alert.code not in self.p["counts"]:
            return
        self.count += 1
        if self.count == self.p["threshold"]:
            self.alert(
                ctx, alert.time, "state_limit", f"State counter reached {self.count}",
                count=self.count, last_code=alert.code,
            )  # fmt: skip


@register
class SessionDeadline(Rule):
    """Deadline from the day's first fill. Planned (not built): an extension earned by the
    day's closed result (`ctx.closed_net_usd` or `ctx.closed_r`), as in BehaviorAlerter."""

    template = "session_deadline"
    title = "Session deadline"
    description = "A deadline counted from the first fill of the trading day."
    codes = ("session_deadline", "entry_after_deadline")
    builtin = True
    default_severity = "limit"
    params = (Param("minutes", "int", 120, "Minutes from the first fill.", 10, 1440),)

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.fired = False

    def _deadline(self, ctx: Context) -> float | None:
        if ctx.first_fill is None:
            return None
        return ctx.first_fill + self.p["minutes"] * 60_000

    def extension_earned(self, ctx: Context) -> bool:
        return False  # extension settings come later (D33)

    def next_due(self, ctx: Context) -> float | None:
        return None if self.fired else self._deadline(ctx)

    def on_due(self, t: float, ctx: Context) -> None:
        self.fired = True
        if not self.extension_earned(ctx):
            self.alert(
                ctx, t, "session_deadline",
                f"{self.p['minutes']} min since the first fill: session deadline",
                minutes=self.p["minutes"],
            )  # fmt: skip

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        deadline = self._deadline(ctx)
        if ev.kind == "entry" and deadline is not None and ev.time >= deadline:
            if not self.extension_earned(ctx):
                late = (ev.time - deadline) / 60_000
                self.alert(
                    ctx, ev.time, "entry_after_deadline",
                    f"Entry {late:.0f} min after the session deadline", ev.trade,
                    severity="violation", after_min=late,
                )  # fmt: skip


# =========================================================================== own-rule templates


@register
class DailyLimit(Rule):
    template = "daily_limit"
    title = "Daily limit"
    description = (
        "A limit per trading day on trades, losses, net loss in USD or loss in R. "
        "Reaching it is reported once; every entry after that is reported too."
    )
    codes = ("daily_limit", "entry_over_limit")
    default_severity = "limit"
    params = (
        Param(
            "count", "choice", "trades", "What is limited.",
            choices=("trades", "losses", "loss_usd", "loss_r"),
        ),
        Param("max", "float", 5, "The limit.", 0, 1e9),
    )  # fmt: skip

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.reached = False

    def _value(self, ctx: Context) -> float:
        kind = self.p["count"]
        if kind == "trades":
            return ctx.entries
        if kind == "losses":
            return ctx.losses
        if kind == "loss_usd":
            return -ctx.closed_net_usd
        return -ctx.closed_r

    def _text(self) -> str:
        unit = {"trades": "trades", "losses": "losses", "loss_usd": "USD loss", "loss_r": "R loss"}
        return f"{self.p['max']:g} {unit[self.p['count']]}"

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        if ev.kind == "entry":
            over = ctx.entries > self.p["max"] if self.p["count"] == "trades" else self.reached
            if over:
                self.alert(
                    ctx, ev.time, "entry_over_limit",
                    f"Entry over the daily limit of {self._text()}", ev.trade,
                    severity="violation", value=float(self._value(ctx)),
                )  # fmt: skip
        if self.reached:
            return
        hit = (
            self.p["count"] == "trades" and ev.kind == "entry" and ctx.entries >= self.p["max"]
        ) or (
            self.p["count"] != "trades" and ev.kind == "exit" and self._value(ctx) >= self.p["max"]
        )
        if hit:
            self.reached = True
            self.alert(
                ctx, ev.time, "daily_limit", f"Daily limit reached: {self._text()}", ev.trade,
                value=float(self._value(ctx)), max=float(self.p["max"]),
            )  # fmt: skip


@register
class StopWithin(Rule):
    template = "stop_within"
    title = "Stop within N seconds"
    description = "A stop must cover the position within N seconds of the entry."
    codes = ("stop_late",)
    params = (Param("seconds", "int", 30, "Seconds allowed after the entry.", 1, 3600),)

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.waiting: dict[int, float] = {}  # trade no -> entry time

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        no = ev.trade.no
        if ev.kind == "entry" and not ev.has_stop:
            self.waiting[no] = ev.time
        elif ev.kind == "exit" or ev.has_stop:
            self.waiting.pop(no, None)

    def next_due(self, ctx: Context) -> float | None:
        return min(self.waiting.values()) + self.p["seconds"] * 1000 if self.waiting else None

    def on_due(self, t: float, ctx: Context) -> None:
        for no, entry in list(self.waiting.items()):
            if entry + self.p["seconds"] * 1000 <= t:
                del self.waiting[no]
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

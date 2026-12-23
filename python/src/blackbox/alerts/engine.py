"""Alert engine: rules over the trade events of the rebuild model (D33).

The engine never reads frames itself. `AlertSession` feeds raw-log records to the same `_Builder`
that writes the CSV, receives its `TradeEvent`s and keeps a clock in server time, so a replay of a
finished log and a live run (stage 7) produce the same alerts.

Per account and trading day there is one `Context` (shared state: streak, closed result, open
positions) and one instance of every enabled rule. A rule reads the context, never changes it,
and keeps only its own state. Timed rules say when they next need to look (`next_due`).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar

from ..accounts import AccountNo, Accounts
from ..breaks import COPY_MS, is_break, rule_breaks
from ..days import trading_day
from ..rebuild import EPS, Trade, TradeEvent, _Builder
from ..sessions import Session
from .params import Param, common_params
from .signals import kind_of, repeats

if TYPE_CHECKING:
    from .settings import Settings

# --------------------------------------------------------------------------- outcome


@dataclass(frozen=True)
class Outcome:
    """Loss / scratch / win of one closed trade (D30, D33)."""

    kind: str  # "loss", "scratch", "win" or "unknown" (result not fully known: gap, restart)
    net: float
    r: float | None
    basis: str  # "r", "fees" or "usd": which band decided


OUTCOME_PARAMS = (
    Param("r_band", "float", 0.1, "Scratch band in R when the entry had a stop.", 0, 5),
    Param(
        "scratch_mode",
        "choice",
        "fees",
        "Without a stop at entry: by fees, the result before fees is within a multiple of them; by "
        "USD, the net result is within an amount.",
        choices=("fees", "usd"),
    ),
    Param("fee_multiple", "float", 1.0, "Scratch band as a multiple of the trade's fees.", 0, 100),
    Param("usd_band", "float", 5.0, "Scratch band in USD, when counted by USD.", 0, 1e9),
)


def classify(trade: Trade, settings: dict) -> Outcome:
    net = trade.gross - trade.fees
    risk = trade.initial_risk if trade.initial_risk and trade.initial_risk > EPS else None
    r = net / risk if risk else None
    if trade.incomplete & {"gap", "restart"}:
        return Outcome("unknown", net, r, "none")
    if r is not None:
        band, value, basis = settings["r_band"], r, "r"
    elif settings["scratch_mode"] == "fees":
        band, value, basis = settings["fee_multiple"] * trade.fees, trade.gross, "fees"
    else:
        band, value, basis = settings["usd_band"], net, "usd"
    if abs(value) <= band + EPS:
        kind = "scratch"
    else:
        kind = "win" if value > 0 else "loss"
    return Outcome(kind, net, r, basis)


# --------------------------------------------------------------------------- alerts


@dataclass
class Alert:
    time: float  # server time, ms
    account: int  # numbered in order of first trade, never the account id
    rule: str  # instance name from alerts.toml
    template: str
    code: str
    severity: str
    message: str
    params_id: str
    trade_no: int | None = None
    symbol: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    env: str = ""  # the environment of the account (D114); "" = not known
    # server time at which an entry nobody watched was found (D119): it is announced then
    seen: float | None = None

    def as_dict(self) -> dict[str, Any]:
        stamp = datetime.fromtimestamp(self.time / 1000, UTC).isoformat(timespec="milliseconds")
        return {
            "type": "alert",
            "time_utc": stamp.replace("+00:00", "Z"),
            "trading_day": trading_day(int(self.time)).isoformat(),
            **({"env": self.env} if self.env else {}),
            "account": self.account,
            "rule": self.rule,
            "template": self.template,
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "trade_no": self.trade_no,
            "symbol": self.symbol,
            "params_id": self.params_id,
            "data": self.data,
        }


@dataclass(frozen=True)
class Cause:
    """An alert whose cause is still there while its position is open, so that the trader can
    remove it: its sound may repeat until then (D134). `kind`: a row of `signals.KINDS`."""

    kind: str
    alert: Alert
    since: float  # server time, ms: a cause that went away and came back begins again

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.alert.account}:{self.alert.trade_no}:{int(self.since)}"


# --------------------------------------------------------------------------- shared context


@dataclass
class ClosedTrade:
    no: int
    symbol: str
    entry_time: float
    exit_time: float
    outcome: Outcome


# (trading day, the trader's number of violations, environment) -> why the day is marked, or None
# (`marked.mark`)
Marks = Callable[[str, int, str], "dict[str, Any] | None"]

ANY = None  # in place of an environment: every one without its own entry
PLAN_META = "day_plan"  # raw log: whether the trader plans the day before the session (D133)
HOLD_MS = 30_000  # PC time the timers wait for a new stream (D120)


@dataclass
class DayShared:
    """One trading day across all accounts of one environment (D37, D114): the `pause` and `limit`
    states, and the count of rule breaks with its limit (D99). Every other piece of rule state
    stays per account. Sandbox and live share nothing."""

    day: str
    env: str = ""
    pauses: dict[int, tuple[float, str]] = field(default_factory=dict)  # account -> (until, rule)
    limits: dict[int, tuple[float, str]] = field(default_factory=dict)  # account -> (time, rule)
    # account -> (session past midnight whose deadline was reached, rule): ends with its rest (D93)
    sessions_over: dict[int, tuple[Session, str]] = field(default_factory=dict)
    closed_at: float | None = None  # the day was closed (stage 10c), server time
    closed_by_limit: bool = False  # by the limit on rule breaks (D99), not by the trader
    marks: Marks | None = None  # why the day is marked after the day before it (stage 10c)
    plan_missing: bool = False  # the trader plans the day first, and has not yet (D133)

    broken: list[dict[str, Any]] = field(default_factory=list)  # the alerts that are rule breaks
    breaks: int = 0  # the day's rule breaks, the number the session screen shows
    # rule -> (time, account, trade) of the break that reached the limit on rule breaks
    breaks_over: dict[str, tuple[float, int, int | None]] = field(default_factory=dict)
    entries: list[tuple[float, int, str, int]] = field(default_factory=list)  # ..., side

    def add_break(self, alert: Alert) -> None:
        row = {
            "time_ms": alert.time,
            "account": alert.account,
            "code": alert.code,
            "severity": alert.severity,
            "trade_no": alert.trade_no,
        }
        if is_break(row):
            self.broken.append(row)
            self.breaks = len(rule_breaks(self.broken))

    def copies_entry_before(self, limit: float, t: float, account: int, trade: Trade) -> bool:
        """Whether this entry copies one that another account made at or before `limit`."""
        return any(
            at <= limit and t - at <= COPY_MS and other != account
            and (symbol, side) == (trade.symbol, trade.direction)
            for at, other, symbol, side in self.entries
        )  # fmt: skip

    def mark(self, threshold: int) -> dict[str, Any] | None:
        return self.marks(self.day, threshold, self.env) if self.marks is not None else None

    def note(self, alert: Alert, session: Session | None = None) -> None:
        if alert.template == "cross_account":
            return  # reports the state of other accounts; never a state of its own
        if alert.code == "daily_limit" and alert.data.get("count") == "breaks":
            return  # holds on every account by itself: `cross_account` has nothing to add
        if session is not None and alert.code == "session_deadline" and alert.data.get("carried"):
            self.sessions_over[alert.account] = (session, alert.rule)
        elif alert.severity == "limit" and alert.account not in self.limits:
            self.limits[alert.account] = (alert.time, alert.rule)
        countdown = alert.data.get("countdown_sec")
        if alert.severity == "pause" and isinstance(countdown, (int, float)):
            until = alert.time + countdown * 1000
            if until > self.pauses.get(alert.account, (0.0, ""))[0]:
                self.pauses[alert.account] = (until, alert.rule)


@dataclass
class Context:
    """What every rule may read about one account's trading day. Only the engine writes it."""

    account: int
    day: str
    shared: DayShared
    now: float = 0.0
    began: float = 0.0  # the account's first judged event of the day
    session: Session | None = None  # the session of the latest entry, maybe yesterday's (D93)
    first_fill: float | None = None
    entries: int = 0  # known entries today, reversals included
    closed: list[ClosedTrade] = field(default_factory=list)
    loss_streak: int = 0
    losses: int = 0
    closed_net_usd: float = 0.0
    closed_r: float = 0.0  # sum over trades with a known R
    peak_net_usd: float = 0.0  # highest closed result of the day so far (0 before any trade)
    peak_r: float = 0.0
    open: dict[int, Trade] = field(default_factory=dict)  # by trade no
    has_stop: dict[int, bool] = field(default_factory=dict)  # by trade no, last observed

    @property
    def carried_session(self) -> bool:
        return self.session is not None and self.session.day < self.day

    @property
    def last_closed(self) -> ClosedTrade | None:
        return self.closed[-1] if self.closed else None

    def update(self, ev: TradeEvent, outcome: Outcome | None) -> None:
        trade = ev.trade
        if (ev.fill is not None or ev.kind == "entry") and self.first_fill is None:
            self.first_fill = ev.time
        if ev.kind == "entry":
            self.entries += 1
            self.open[trade.no] = trade
            self.shared.entries.append((ev.time, self.account, trade.symbol, trade.direction))
        if ev.kind in ("entry", "add", "reduce", "stop"):
            self.has_stop[trade.no] = ev.has_stop
        if ev.kind == "exit":
            self.open.pop(trade.no, None)
            self.has_stop.pop(trade.no, None)
            assert outcome is not None
            self.closed.append(
                ClosedTrade(trade.no, trade.symbol, trade.entry_time, ev.time, outcome)
            )
            self.closed_net_usd += outcome.net
            if outcome.r is not None:
                self.closed_r += outcome.r
            self.peak_net_usd = max(self.peak_net_usd, self.closed_net_usd)
            self.peak_r = max(self.peak_r, self.closed_r)
            if outcome.kind == "loss":
                self.loss_streak += 1
                self.losses += 1
            elif outcome.kind == "win":
                self.loss_streak = 0


# --------------------------------------------------------------------------- rules


TEMPLATES: dict[str, type[Rule]] = {}


def register(cls: type[Rule]) -> type[Rule]:
    if cls.template in TEMPLATES:
        raise AssertionError(f"template {cls.template} registered twice")
    TEMPLATES[cls.template] = cls
    return cls


class Rule:
    """Base of every rule. A new pattern or template = a subclass with `@register`.

    Class attributes describe it; `params` are its own settings (the common ones are added).
    `builtin = True`: an instance named after the template exists even without alerts.toml
    (behavior patterns). Own-rule templates (`builtin = False`) exist only where the trader
    adds a `[rules.<name>]` table with `template = "<template>"`.
    """

    template: ClassVar[str]
    title: ClassVar[str]
    description: ClassVar[str]
    codes: ClassVar[tuple[str, ...]]  # alert codes this rule can emit
    params: ClassVar[tuple[Param, ...]] = ()
    builtin: ClassVar[bool] = False
    default_severity: ClassVar[str] = "violation"
    default_enabled: ClassVar[bool] = True
    day_timer: ClassVar[bool] = False  # counted from the session start: ends at midnight (D92)

    def __init__(self, name: str, settings: dict, params_id: str) -> None:
        self.name = name
        self.p = settings
        self.params_id = params_id
        self.out: list[Alert] = []

    @classmethod
    def schema(cls) -> tuple[Param, ...]:
        return common_params(cls.default_severity, cls.default_enabled) + cls.params

    # ---- hooks: override what the rule needs

    def on_event(self, ev: TradeEvent, ctx: Context) -> None:
        """A trade event, after the context was updated with it."""

    def next_due(self, ctx: Context) -> float | None:
        """Server time (ms) at which `on_due` must run, or None."""
        return None

    def on_due(self, t: float, ctx: Context) -> None:
        """Called once the clock reaches `next_due`; must move `next_due` past `t`."""

    def on_alert(self, alert: Alert, ctx: Context) -> None:
        """Another rule's alert on the same account and day."""

    def reached(self, ctx: Context, at: float) -> bool:
        """Whether the rule ended the day by `at`: then it stays as it is until midnight, whatever
        the settings or the plan become (D105)."""
        return False

    def stands(self, no: int, alert: Alert) -> float | None:
        """Since when the cause of `alert`, on the open trade `no`, is there; None while it is
        gone (D134). Asked only for alerts whose sound may repeat (`signals.repeats`)."""
        return alert.time

    # ---- helper

    def alert(
        self,
        ctx: Context,
        t: float,
        code: str,
        message: str,
        trade: Trade | None = None,
        severity: str | None = None,
        **data: Any,
    ) -> None:
        self.out.append(
            Alert(
                time=t,
                account=ctx.account,
                rule=self.name,
                template=self.template,
                code=code,
                severity=severity or self.p["severity"],
                message=message,
                params_id=self.params_id,
                trade_no=trade.no if trade is not None else None,
                symbol=trade.symbol if trade is not None else None,
                data={k: _round(v) for k, v in data.items()},
            )
        )


def _round(v: Any) -> Any:
    return round(v, 6) if isinstance(v, float) else v


def params_id(template: str, settings: dict) -> str:
    """Short stable id of a rule's effective settings, so a review can tell versions apart."""
    text = json.dumps({"template": template, "params": settings}, sort_keys=True)
    return hashlib.sha1(text.encode()).hexdigest()[:8]


@dataclass(frozen=True)
class RuleSpec:
    name: str
    template: str
    settings: dict
    params_id: str


# --------------------------------------------------------------------------- engine


class _Day:
    def __init__(self, ctx: Context, rules: list[Rule]) -> None:
        self.ctx = ctx
        self.rules = rules


class Engine:
    """Receives trade events and clock advances; collects alerts in time order."""

    def __init__(
        self,
        outcome: dict,
        specs: Iterable[RuleSpec],
        sink: Callable[[Alert], None] | None = None,
        marks: Marks | None = None,
        sessions: dict[str, Session] | None = None,
    ) -> None:
        self.outcome = outcome
        self.sessions = dict(sessions or {})  # by account id, kept across midnight (D93)
        # (trading day, account number, session): an account trades on in yesterday's session
        self.on_session: Callable[[str, int, Session], None] | None = None
        self.accounts = Accounts()  # the builder's, when an `AlertSession` feeds it
        self.marks = marks
        self.specs = [s for s in specs if s.settings["enabled"]]
        self.sink = sink
        self.alerts: list[Alert] = []
        # the alerts that may repeat, by (kind, account, trade): the day and the rule they are of
        self.raised: dict[tuple[str, int, int], tuple[_Day, Rule, Alert]] = {}
        self.now = 0.0
        self.numbers: dict[str, int] = {}
        self.days: dict[str, _Day] = {}  # by account id: the current trading day
        self.shared: dict[tuple[str, str], DayShared] = {}  # by trading day and environment
        self.closes: dict[tuple[str, str | None], float] = {}  # days closed by the trader
        self.day_plan = False  # the trader plans the day before the session (D133)
        self.planned: dict[str, float] = {}  # trading day -> when its first plan was saved
        # by trading day and environment: with the day plan
        self.day_specs: dict[tuple[str, str | None], list[RuleSpec]] = {}

    def envs(self, day: str) -> list[str]:
        """The environments traded or connected on trading day `day`."""
        return sorted({env for d, env in self.shared if d == day} | {self.accounts.env})

    def _shared(self, day: str, env: str) -> DayShared:
        shared = self.shared.get((day, env))
        if shared is None:
            shared = self.shared[day, env] = DayShared(day, env, marks=self.marks)
            shared.closed_at = self._closed(day, env)
        return shared

    def _closed(self, day: str, env: str | None) -> float | None:
        return self.closes.get((day, env), self.closes.get((day, ANY)))

    def names(self, hide: bool = False) -> dict[int, AccountNo]:
        """The day's accounts as the screens call them, by number."""
        order = sorted(self.numbers, key=self.numbers.__getitem__)
        return {int(n): n for n in self.accounts.names(order, hide).values()}

    def apply_plan(self, day: str, specs: list[RuleSpec], env: str | None = ANY) -> None:
        """The day plan (stage 10b, D55): `specs` replace the settings for trading day `day`.
        Rules already running that day keep their state and read the new settings from now on;
        one no longer in `specs` stops, a new one begins (settings changed during the day, D105)."""
        self.day_specs[day, env] = specs
        for current in self.days.values():
            own = current.ctx.shared.env
            if current.ctx.day != day or (own != env if (day, own) in self.day_specs else env):
                continue
            running = {rule.name: rule for rule in current.rules}
            rules = []
            for spec in (s for s in specs if s.settings["enabled"]):
                rule = running.get(spec.name)
                if rule is None or rule.template != spec.template:
                    rule = TEMPLATES[spec.template](spec.name, spec.settings, spec.params_id)
                rule.p = spec.settings
                rule.params_id = spec.params_id
                rules.append(rule)
            current.rules = rules

    def reached(self, day: str, at: float, env: str | None) -> set[str]:
        """The rules that ended trading day `day` by `at`, on any account of `env`
        (`Rule.reached`)."""
        shared = self.shared.get((day, env))
        closed_at = shared.closed_at if shared is not None else self._closed(day, env)
        out = set()
        if closed_at is not None and closed_at <= at:
            out = {s.name for s in self.in_force(day, env) if s.template == "day_closed"}
        for current in self.days.values():
            if current.ctx.day == day and current.ctx.shared.env == env:
                out |= {r.name for r in current.rules if r.reached(current.ctx, at)}
        return out

    def in_force(self, day: str, env: str | None) -> list[RuleSpec]:
        return self.day_specs.get((day, env), self.day_specs.get((day, ANY), self.specs))

    def close_day(self, day: str, at: float, env: str | None = ANY) -> None:
        """The trader closed trading day `day` at server time `at` (stage 10c): all accounts of
        `env`."""
        self.closes.setdefault((day, env), at)
        for (d, e), shared in self.shared.items():
            if d == day and env in (e, ANY) and shared.closed_at is None:
                shared.closed_at = at

    def _day(self, account_id: str, t: float) -> _Day:
        day = trading_day(int(t)).isoformat()
        current = self.days.get(account_id)
        if current is None or current.ctx.day != day:
            no = self.numbers.setdefault(account_id, len(self.numbers) + 1)
            env = self.accounts.env_of(account_id)
            specs = self.in_force(day, env)
            rules = [TEMPLATES[s.template](s.name, s.settings, s.params_id) for s in specs]
            shared = self._shared(day, env)
            session = self.sessions.get(account_id)
            current = _Day(Context(no, day, shared, now=t, began=t, session=session), rules)
            self.days[account_id] = current
            if current.ctx.carried_session and self.on_session is not None:
                self.on_session(day, no, session)
        return current

    def handle(self, ev: TradeEvent) -> None:
        trade = ev.trade
        known = not trade.carried and trade.entry_known
        session = self.sessions.get(trade.account_id)
        if ev.kind == "entry" and known and (session is None or not session.goes_on(ev.time)):
            env = self.accounts.env_of(trade.account_id)
            self.sessions[trade.account_id] = session = Session(ev.time, env=env)
        self._judge(ev)
        if session is not None:
            session.touch(ev)  # after the rules: they see the rest before this entry

    def _judge(self, ev: TradeEvent) -> None:
        trade = ev.trade
        if trade.carried:  # opened on an earlier trading day: numbered, never judged
            if ev.fill is not None or ev.gap:
                self.numbers.setdefault(trade.account_id, len(self.numbers) + 1)
            self.advance(ev.time)
            current = self.days.get(trade.account_id)
            if current is not None and current.ctx.day != trading_day(int(ev.time)).isoformat():
                del self.days[trade.account_id]  # its timers end here: the trade has changed
            return
        # numbered by first trade, as the dashboard numbers them, even when nothing is judged
        self.numbers.setdefault(trade.account_id, len(self.numbers) + 1)
        if not trade.entry_known:
            return  # entry before this log (restart): nothing is known to judge
        self.advance(ev.time)
        self._run_due(ev.time)  # an event replayed late (D120): the timers due before it come first
        day = self._day(trade.account_id, ev.time)
        if ev.kind != "entry" and trade.no not in day.ctx.open:
            return  # opened on an earlier trading day or before a reset
        outcome = classify(trade, self.outcome) if ev.kind == "exit" else None
        day.ctx.now = max(day.ctx.now, ev.time)
        day.ctx.session = self.sessions.get(trade.account_id)
        # by its time: a replay sees an entry only with the next frame, maybe after a later plan
        planned = self.planned.get(day.ctx.day, float("inf")) <= ev.time
        day.ctx.shared.plan_missing = self.day_plan and not planned
        day.ctx.update(ev, outcome)
        for rule in day.rules:
            rule.on_event(ev, day.ctx)
            self._drain(day, rule, ev.seen)

    def advance(self, now: float) -> None:
        """Move the clock to `now`, running every due timer in time order. An account keeps its
        last day until it trades again; a timer of that day's session ends at New York midnight
        (D92), while one of a position (no stop) runs on with the position."""
        if now <= self.now:
            return
        self._run_due(now)
        self.now = now
        for day in self.days.values():
            day.ctx.now = max(day.ctx.now, now)

    def _run_due(self, now: float) -> None:
        while True:
            best = None
            for day in self.days.values():
                for rule in day.rules:
                    due = rule.next_due(day.ctx)
                    if due is None or due > now or (best is not None and due >= best[0]):
                        continue
                    if rule.day_timer and trading_day(int(due)).isoformat() > day.ctx.day:
                        continue
                    best = (due, day, rule)
            if best is None:
                break
            due, day, rule = best
            day.ctx.now = max(day.ctx.now, due)
            rule.on_due(due, day.ctx)
            after = rule.next_due(day.ctx)
            if after is not None and after <= due:
                raise AssertionError(f"rule {rule.name} did not move its timer past {due}")
            self._drain(day, rule)

    def _drain(self, day: _Day, source: Rule, seen: float | None = None) -> None:
        pending = [(a, source) for a in source.out]
        source.out.clear()
        while pending:
            alert, origin = pending.pop(0)
            alert.env, alert.seen = day.ctx.shared.env, seen
            self.alerts.append(alert)
            day.ctx.shared.note(alert, day.ctx.session)
            if "dashboard" in origin.p["channels"]:  # what the session screen shows and counts
                day.ctx.shared.add_break(alert)
            if self.sink is not None:
                self.sink(alert)
            self._raise(day, origin, alert)
            for rule in day.rules:
                if rule is not origin:
                    rule.on_alert(alert, day.ctx)
                    pending.extend((a, rule) for a in rule.out)
                    rule.out.clear()

    # ---- what the trader can still put right (D134)

    def _raise(self, day: _Day, rule: Rule, alert: Alert) -> None:
        kind = kind_of(alert.code, alert.severity, alert.data)
        self.causes()  # forgets the closed trades: their numbers are given again after midnight
        # by its number when the day began: after midnight the trade may have a new one
        no = next((n for n, t in day.ctx.open.items() if t.no == alert.trade_no), None)
        if no is None or not repeats(kind):
            return
        key = (kind, alert.account, no)
        if key not in self.raised or self._since(key) is None:  # an add is no new cause
            self.raised[key] = (day, rule, alert)

    def _since(self, key: tuple[str, int, int]) -> float | None:
        day, rule, alert = self.raised[key]
        if key[0] == "no_plan" and (day.ctx.day in self.planned or not self.day_plan):
            return None
        return rule.stands(key[2], alert)

    def causes(self) -> list[Cause]:
        """What still needs a hand in the environment of the key in use, as things are now."""
        out = []
        for key, (day, rule, alert) in list(self.raised.items()):
            known = any(day is d for d in self.days.values())
            if not known or key[2] not in day.ctx.open or rule not in day.rules:
                del self.raised[key]  # closed, or its rule was turned off
                continue
            since = self._since(key)
            if since is not None and alert.env == self.accounts.env:
                out.append(Cause(key[0], alert, since))
        return out


class AlertSession:
    """Raw-log records in, alerts out: the rebuild builder plus the engine and its clock."""

    def __init__(
        self,
        outcome: dict,
        specs: Iterable[RuleSpec],
        sink: Callable[[Alert], None] | None = None,
        plans: Iterable[dict] = (),
        on_plan: Callable[[dict, dict, list[dict]], None] | None = None,
        marks: Marks | None = None,
        sessions: dict[str, Session] | None = None,
        locked: bool = True,
        versions: Iterable[tuple[int, Settings]] = (),
        on_settings: Callable[[Settings, dict], None] | None = None,
    ) -> None:
        self.engine = Engine(outcome, specs, sink, marks, sessions)
        # No rule reads a price tick. Kept, they grew by about 175 MB a day for one market.
        self.builder = _Builder(listener=self.engine.handle, keep_ticks=False)
        self.engine.accounts = self.builder.accounts
        self.plans: list[dict] = []  # day plan versions not applied yet (`plan.read_plans`)
        self.on_plan = on_plan
        self.locked = locked  # the settings lock: the day plan may only tighten (D105)
        # settings that take effect during the day, not applied yet (`lock.day_versions`)
        self.versions = sorted(versions, key=lambda v: v[0])
        self.on_settings = on_settings  # with the line for the alert file
        # by trading day and environment (`ANY`: one that comes later in the day): sandbox and live
        # reach their limits apart, and a limit that was reached stays (D105, D114)
        self.base: dict[tuple[str, str | None], list[RuleSpec]] = {}  # the rules without the plan
        self.plan: dict[str, dict] = {}  # by trading day: the plan version in force
        self.applied: dict[tuple[str, str | None], dict] = {}  # the plan's values in force
        self.hold_until: float | None = None  # PC time until which the clock stands still
        self.connected = False  # the account stream tells what happens now, nothing is missed
        self.add_plans(plans)

    def know(self, accounts: Accounts) -> None:
        """What is known of the accounts before the first record (`accounts.accounts_before`)."""
        self.engine.accounts = self.builder.accounts = accounts

    def add_plans(self, versions: Iterable[dict]) -> None:
        self.plans = sorted([*self.plans, *versions], key=lambda v: v["recv_ms"])

    def apply_plans(self, upto_recv_ms: float) -> None:
        """Apply every plan version and every change of the settings saved at or before
        `upto_recv_ms` (PC time, as `recv_ms`), in the order they were saved."""
        while self.plans or self.versions:
            plan_at = self.plans[0]["recv_ms"] if self.plans else float("inf")
            settings_at = self.versions[0][0] if self.versions else float("inf")
            if min(plan_at, settings_at) > upto_recv_ms:
                return
            if settings_at <= plan_at:
                self._apply_settings(*self.versions.pop(0))
            else:
                self._apply_plan(self.plans.pop(0))

    def _apply_plan(self, version: dict) -> None:
        from .plan import plan_marks

        day, at = version["day"], version["recv_ms"]
        now = self.engine.accounts.env
        before = self._in_force(day)
        self.plan[day] = version
        self.engine.planned.setdefault(day, at)
        for env, specs in before.items():
            self._put(day, env, specs, self.engine.reached(day, at, env))
        if self.on_plan is not None:
            entered = any(s.entries for (d, _), s in self.engine.shared.items() if d == day)
            marks = plan_marks(
                before[now], self.engine.in_force(day, now), self._base(day, now), entered
            )
            self.on_plan(version, self.applied[day, now], marks)

    def _apply_settings(self, recv_ms: int, settings: Settings) -> None:
        """Settings changed during the day (D105): they count from here on. A rule that already
        ended the day stays as it was, the plan included."""
        from .lock import loosened, settings_row

        day = trading_day(int(recv_ms)).isoformat()
        now = self.engine.accounts.env
        before = self._in_force(day)
        new = [s for s in settings.rules if s.settings["enabled"]]
        self.locked = settings.locked
        for env, specs in before.items():
            reached = self.engine.reached(day, recv_ms, env)
            kept = {s.name: s for s in specs if s.name in reached}
            base = [kept.pop(s.name, s) for s in new]
            self.base[day, env] = base + list(kept.values())
            self.applied[day, env] = {}
            self._put(day, env, specs, reached)
        self.engine.specs = new
        if self.on_settings is not None:
            marks = loosened(before[now], self.engine.in_force(day, now))
            row = settings_row(settings, int(recv_ms), day, self.base[day, now], marks)
            self.on_settings(settings, row)
        if day in self.plan and self.on_plan is not None:
            # its values over the new rules
            self.on_plan(self.plan[day], self.applied[day, now], [])

    def _in_force(self, day: str) -> dict[str | None, list[RuleSpec]]:
        return {env: self.engine.in_force(day, env) for env in [*self.engine.envs(day), ANY]}

    def _base(self, day: str, env: str | None) -> list[RuleSpec]:
        return self.base.get((day, env), self.base.get((day, ANY), self.engine.specs))

    def _put(self, day: str, env: str | None, before: list[RuleSpec], reached: set[str]) -> None:
        """The day's rules in `env` from its settings and its plan; those in `reached` stay as they
        are."""
        from .plan import merge

        version = self.plan.get(day) or {"rules": {}}
        wanted = {name: v for name, v in version["rules"].items() if name not in reached}
        base = self._base(day, env)
        specs, applied = merge(base, wanted, version.get("start"), self.locked)
        kept = {s.name: s for s in before if s.name in reached}
        for name in kept:
            if name in self.applied.get((day, env), {}):
                applied[name] = self.applied[day, env][name]
        self.applied[day, env] = applied
        self.engine.apply_plan(day, [kept.get(s.name, s) for s in specs], env)

    def feed(self, rec: dict) -> None:
        recv = rec.get("recv_ms")
        if (
            (self.plans or self.versions)
            and isinstance(recv, (int, float))
            and not isinstance(recv, bool)
        ):
            self.apply_plans(recv)
        frame = rec.get("frame")
        if rec.get("src") == "meta" and isinstance(frame, dict) and frame.get("type") == PLAN_META:
            self.engine.day_plan = frame.get("on") is True
        days = self.builder.days
        self.builder.feed(rec)
        if self.builder.days != days:  # past midnight: accounts are numbered per day, as trades are
            self.engine.numbers.clear()
        self._hold(rec)
        t = _server_time(rec)
        if t is None or self._held(recv):
            return
        if self.builder.batch and isinstance(self.builder.batch_time, (int, float)):
            t = min(t, self.builder.batch_time - 1)  # that batch's events are not out yet
        self.engine.advance(t)

    def flush_batch(self) -> None:
        """Live (stage 7): close the pending batch once no frame of its time is expected any more.
        A replay closes it only when the next account frame arrives, up to a heartbeat later."""
        if self.builder.batch:
            self.builder.flush()

    def _hold(self, rec: dict) -> None:
        """Time stands still from a restart or a broken connection until the new stream has told
        what was missed (D120): a timer must not run out on a position closed in between."""
        src, frame = rec.get("src"), rec.get("frame")
        if not isinstance(frame, dict):
            return
        kind = frame.get("type")
        if src == "account":
            begins = kind == "hello"
            if not begins and kind != "snapshot" and frame.get("replay") is not True:
                self.hold_until = None
                self.connected = True
        else:
            begins = src == "meta" and (
                kind == "start" or (kind == "disconnect" and frame.get("stream") == "account")
            )
        if begins:
            self.connected = False
        if begins and isinstance(rec.get("recv_ms"), (int, float)):
            self.hold_until = rec["recv_ms"] + HOLD_MS

    def _held(self, pc_now: Any) -> bool:
        if self.hold_until is None or not isinstance(pc_now, (int, float)):
            return False
        return pc_now < self.hold_until

    def advance(self, server_now: float, pc_now: float | None = None) -> None:
        """Live (stage 7): move the clock between account frames; never past a pending batch."""
        if self._held(pc_now):
            return
        if self.builder.batch and isinstance(self.builder.batch_time, (int, float)):
            server_now = min(server_now, self.builder.batch_time - 1)
        self.engine.advance(server_now)

    def finish(self) -> list[Alert]:
        self.builder.flush()
        if self.builder.last_stream_time is not None:
            self.engine.advance(float(self.builder.last_stream_time))
        self.apply_plans(float("inf"))  # saved after the log's last frame: shown, judges nothing
        return self.engine.alerts


def _server_time(rec: dict) -> float | None:
    """The clock follows the account stream only (heartbeat every 15 s): market ticks can arrive
    ahead of an account frame of the same moment, and a timer must not fire before that frame.
    A timer's alert carries its due time, so a late check does not change the alert."""
    frame = rec.get("frame")
    if rec.get("src") != "account" or not isinstance(frame, dict):
        return None
    t = frame.get("time")
    return float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) else None

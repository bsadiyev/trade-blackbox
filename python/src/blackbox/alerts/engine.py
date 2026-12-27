"""Alert engine: rules over the trade events of the rebuild model (D33).

The engine never reads frames itself. `AlertSession` feeds raw-log records to the same `_Builder`
that writes the CSV, receives its `TradeEvent`s and keeps a clock in server time, so a replay of a
finished log and a live run (stage 7) produce the same alerts.

Per account and trading day there is one `Context` (shared state: streak, closed result, open
positions) and one instance of every enabled rule. A rule reads the context, never changes it,
and keeps only its own state. Timed rules say when they next need to look (`next_due`).

A rule judges while it is on, with the settings of the time (D156). Changed during the day, it keeps
its state, reads the new settings from the moment of the change on (`Rule.change`) and looks at the
day as it then stands (`Rule.look`). What happened before a change and is learned after it is judged
by the settings before it (`Rule.as_of`). A pause that has begun runs to its end (`Pause`), and a
rule that ended the day stays as it was until midnight (`Rule.reached`).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar

from ..accounts import AccountNo, Accounts
from ..breaks import COPY_MS, BreakCount
from ..days import trading_day
from ..midnight import META as MIDNIGHT
from ..rebuild import EPS, Trade, TradeEvent, _Builder, _num
from ..resting import LIMIT_STATES, WHEN, Resting, can_open, is_entry_order, placed_text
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
    account: int | None  # numbered in order of first trade, never the account id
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
    side: str | None = None  # "long" or "short", of its trade
    trade: Trade | None = field(default=None, repr=False, compare=False)
    channels: tuple[str, ...] = ()  # those of its rule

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
            "side": self.side,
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
QUIET_MS = 500  # PC time without a frame after which one action has told all of itself
# Orders placed within this time are one alert (D186); one that fills by then is told as an entry
TOGETHER_MS = 5_000
# No second alert about orders so soon after one: an order that is moved comes as a new one
ORDERS_QUIET_MS = 300_000
MARGIN_MS = 1000  # how far the clock stays behind a moment the stream has not told of itself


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
    over_since: dict[int, float] = field(default_factory=dict)  # when that was
    # what the two say in words (`resting.WHEN`), and since when the pause: account -> ...
    limit_states: dict[int, str] = field(default_factory=dict)
    pause_states: dict[int, tuple[float, str]] = field(default_factory=dict)
    closed_at: float | None = None  # the day was closed (stage 10c), server time
    closed_by_limit: bool = False  # by the limit on rule breaks (D99), not by the trader
    marks: Marks | None = None  # why the day is marked after the day before it (stage 10c)
    plan_missing: bool = False  # the trader plans the day first, and has not yet (D133)

    broken: BreakCount = field(default_factory=BreakCount)
    # rule -> (time, account, trade) of the break that reached the limit on rule breaks
    breaks_over: dict[str, tuple[float, int, int | None]] = field(default_factory=dict)
    entries: list[tuple[float, int, str, int]] = field(default_factory=list)  # ..., side

    @property
    def breaks(self) -> int:
        """The day's rule breaks, the number the session screen shows."""
        return self.broken.count

    def add_break(self, alert: Alert) -> None:
        self.broken.add(
            {
                "time_ms": alert.time,
                "account": alert.account,
                "code": alert.code,
                "severity": alert.severity,
                "trade_no": alert.trade_no,
                "symbol": alert.symbol,
                "side": alert.side,
            }
        )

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
            self.over_since[alert.account] = alert.time
            return
        countdown = alert.data.get("countdown_sec")
        if isinstance(countdown, (int, float)):
            # a pause at every level but the quiet note, and never a limit of the day (D178)
            until = alert.time + countdown * 1000
            if alert.severity != "info" and until > self.pauses.get(alert.account, (0.0, ""))[0]:
                self.pauses[alert.account] = (until, alert.rule)
                state = "break" if alert.code == "scheduled_break" else "pause"
                self.pause_states[alert.account] = (alert.time, state)
        elif alert.severity == "limit" and alert.account not in self.limits:
            self.limits[alert.account] = (alert.time, alert.rule)
            self.limit_states[alert.account] = LIMIT_STATES.get(alert.code, "limit")


@dataclass
class Context:
    """What every rule may read about one account's trading day. Only the engine writes it."""

    account: int
    day: str
    shared: DayShared
    now: float = 0.0
    began: float = 0.0  # the first event of a trade of the day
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
    results: int = 0  # closed trades in the two sums, with those held over midnight (D168)
    # these three by `Trade.key`: a trade held over midnight gets another number
    open: dict[int, Trade] = field(default_factory=dict)
    has_stop: dict[int, bool] = field(default_factory=dict)  # last observed
    last_entry: int | None = None
    adding: set[str] = field(default_factory=set)  # the orders that added to a position so far
    new_add: bool = False  # this event is the first fill of an order that adds to a position
    told: Counter[str] = field(default_factory=Counter)  # the day's alerts by code

    @property
    def carried_session(self) -> bool:
        return self.session is not None and self.session.day < self.day

    @property
    def last_closed(self) -> ClosedTrade | None:
        return self.closed[-1] if self.closed else None

    def update(self, ev: TradeEvent, outcome: Outcome | None) -> None:
        trade = ev.trade
        if (ev.fill is not None or ev.kind == "entry") and self.first_fill is None:
            self.first_fill = self.began = ev.time
        if ev.kind == "entry":
            self.entries += 1
            self.last_entry = trade.key
            self.shared.entries.append((ev.time, self.account, trade.symbol, trade.direction))
        self.follow(ev)
        if ev.kind == "exit":
            assert outcome is not None
            self.closed.append(
                ClosedTrade(trade.no, trade.symbol, trade.entry_time, ev.time, outcome)
            )
            self.add_result(outcome.net, outcome.r)
            if outcome.kind == "loss":
                self.loss_streak += 1
                self.losses += 1
            elif outcome.kind == "win":
                self.loss_streak = 0

    def add_result(self, net: float, r: float | None) -> None:
        self.results += 1
        self.closed_net_usd += net
        if r is not None:
            self.closed_r += r
        self.peak_net_usd = max(self.peak_net_usd, self.closed_net_usd)
        self.peak_r = max(self.peak_r, self.closed_r)

    def follow(self, ev: TradeEvent) -> None:
        """The open position after the event: its stop and the orders that added to it."""
        trade = ev.trade
        if ev.kind == "entry":
            self.open[trade.key] = trade
        self.new_add = False
        if ev.kind == "add" and ev.fill is not None:
            # the rest of an entry order is no add, nor are more fills of an order that adds (D133)
            order = ev.fill.order_id
            self.new_add = order != trade.entry_order_id and order not in self.adding
            self.adding.add(order)
        if ev.kind in ("entry", "add", "reduce", "stop"):
            self.has_stop[trade.key] = ev.has_stop
        if ev.kind == "exit":
            self.open.pop(trade.key, None)
            self.has_stop.pop(trade.key, None)


# --------------------------------------------------------------------------- rules


TEMPLATES: dict[str, type[Rule]] = {}


def register(cls: type[Rule]) -> type[Rule]:
    if cls.template in TEMPLATES:
        raise AssertionError(f"template {cls.template} registered twice")
    TEMPLATES[cls.template] = cls
    return cls


@dataclass(frozen=True)
class FirmLimit:
    """What the firm says of an account's daily loss limit, in USD (D176)."""

    floor: float  # the equity at which the account fails
    balance: float  # without the open positions
    allowance: float  # from the equity at midnight down to the floor


def firm_limit(account: Any) -> FirmLimit | None:
    """The daily loss limit in an account of the stream; None for one that has no such limit."""
    limits = account.get("risk_limits") if isinstance(account, dict) else None
    needs = limits.get("requirements") if isinstance(limits, dict) else None
    if not isinstance(needs, dict):
        return None
    floor, balance = _num(limits.get("daily_loss_floor")), _num(account.get("balance"))
    start, pct = _num(account.get("starting_balance")), _num(needs.get("daily_loss_pct"))
    if floor is None or balance is None or not start or not pct:
        return None
    return FirmLimit(floor, balance, start * pct / 100)


@dataclass(frozen=True)
class Pause:
    """A pause that has begun. It keeps its own numbers to its end, whatever becomes of its rule
    meanwhile: made shorter or quieter, turned off, turned on again (D156)."""

    until: float
    severity: str  # of an entry inside it
    params_id: str
    start: float = float("-inf")
    state: str = "pause"  # or "break" (`resting.WHEN`)

    def holds(self, t: float) -> bool:
        return self.start <= t < self.until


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
    # the events of a trade held over midnight it goes on judging, by the settings of the day the
    # trade was opened on (D168)
    after_midnight: ClassVar[tuple[str, ...]] = ()
    ends_day: ClassVar[bool] = False  # is about "End the day": also for a trade of the day before
    always: ClassVar[bool] = False  # on in every setting: the trader chooses only how loud (D161)

    def __init__(self, name: str, settings: dict, params_id: str) -> None:
        self.name = name
        self.p = settings  # turned off: the last ones
        self.params_id = params_id
        self.on = True
        self.since = float("-inf")  # server time from which `p` counts: a change during the day
        # every version of the day: (from when, settings or None while off, params_id)
        self.versions: list[tuple[float, dict | None, str]] = [(self.since, settings, params_id)]
        self.out: list[Alert] = []

    @classmethod
    def schema(cls) -> tuple[Param, ...]:
        return common_params(cls.default_severity, cls.default_enabled) + cls.params

    @classmethod
    def read(cls, table: dict) -> dict:
        """The settings of a file, or of the day's record, as this version understands them."""
        return table

    @classmethod
    def recorded(cls, table: dict) -> dict:
        """What a day was recorded with and could be chosen then, no longer now: it stays so."""
        return {}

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

    def on_result(self, t: float, ctx: Context, trade: Trade) -> None:
        """A trade held over midnight closed: its part of the day is in the day's result now, and
        nothing else of it counts today (D168)."""

    def on_floor(self, t: float, ctx: Context, limit: FirmLimit, trades: list[Trade]) -> None:
        """The firm's daily loss limit of a new day, on an account whose positions `trades` were
        held over midnight, or some of them (D176)."""

    def held(self, ev: TradeEvent, ctx: Context) -> None:
        """In place of `on_event` while the rule is off: a pause that had begun goes on."""

    def look(self, t: float, ctx: Context) -> None:
        """The day as it stands at `t`, when the settings changed. What counts the whole day counts
        it whole: a limit already passed is reached now, and nothing before `t` is a rule break.
        Called again for the same `t` when something from before it is learned later."""

    def take(self, old: Rule) -> None:
        """Turned on again on the same day: what stays of the rule before it was turned off."""

    def reached(self, ctx: Context, at: float) -> bool:
        """Whether the rule ended the day by `at`: then it stays as it is until midnight, whatever
        becomes of the settings or the plan (D105)."""
        return False

    def bars(self, t: float, ctx: Context, trade: Trade | None) -> tuple[float, str] | None:
        """Since when, and why (`resting.WHEN`), the rule would report an entry at `t`, or an add
        to `trade`; None when it would not. Only what holds the trader back from every entry: a day
        that is over, a pause on another account (D186); see `own_pauses`."""
        return None

    def own_pauses(self) -> Iterable[Pause]:
        """The pauses the rule has begun; they hold also while it is off."""
        return ()

    def stands(self, no: int, alert: Alert) -> float | None:
        """Since when the cause of `alert`, on the open trade `no`, is there; None while it is
        gone (D134). Asked only for alerts whose sound may repeat (`signals.repeats`)."""
        return alert.time

    # ---- settings changed during the day (D105, D156)

    @property
    def changed(self) -> float:
        """Server time of the latest change, on or off; -inf: none."""
        return self.versions[-1][0]

    def change(self, t: float, spec: RuleSpec | None) -> None:
        """The settings of `spec` count from server time `t` on; None: the rule is off from then."""
        self.versions.append((t, spec and spec.settings, spec.params_id if spec else ""))
        self._use(self.versions[-1])

    def _use(self, version: tuple[float, dict | None, str]) -> None:
        since, settings, params_id = version
        self.on = settings is not None
        if settings is not None:
            self.since, self.p, self.params_id = since, settings, params_id

    @contextmanager
    def as_of(self, t: float, ctx: Context) -> Iterator[None]:
        """The settings in force at `t`, for what is learned only after they changed, as after a
        break in the recording (D120). A rule that ended the day by then stays as it was."""
        if t >= self.changed:
            yield
            return
        now = self.on, self.since, self.p, self.params_id
        n = max(i for i, version in enumerate(self.versions) if version[0] <= t)
        self._use(self.versions[n])
        yield
        if self.on and self.reached(ctx, t):
            del self.versions[n + 1 :]
        else:
            self.on, self.since, self.p, self.params_id = now

    def comes(self, when: Callable[[dict, float], float | None]) -> float | None:
        """The first moment of the day at which the rule in force says it is time.
        `when(p, since)`: the time by the settings `p`, in force since `since`, or None."""
        for n, (since, p, _) in enumerate(self.versions):
            t = when(p, since) if p is not None else None
            later = self.versions[n + 1 : n + 2]
            if t is not None and not (later and later[0][0] <= t):
                return t
        return None

    def runs_out(self, start: float, key: str) -> float | None:
        """When the `p[key]` seconds of something going on since `start` are over; None: not while
        the rule is off. A stricter number counts from its change on, while the older one runs to
        its end; a looser one counts from `start`."""
        due = before = None
        for since, p, _ in self.versions:
            ms = None if p is None else p[key] * 1000
            if since <= start:
                due = None if ms is None else start + ms
            elif due is not None and due <= since:
                break  # over before this change
            elif ms is None:
                due = None
            elif due is None:
                due = since + ms
            elif ms < before:
                due = min(due, since + ms)
            elif ms > before:
                due = max(due, start + ms)
            before = ms
        return due

    # ---- helper

    def alert(
        self,
        ctx: Context,
        t: float,
        code: str,
        message: str,
        trade: Trade | None = None,
        severity: str | None = None,
        params_id: str | None = None,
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
                params_id=params_id or self.params_id,
                trade_no=trade.no if trade is not None else None,
                symbol=trade.symbol if trade is not None else None,
                side=("long" if trade.direction > 0 else "short") if trade is not None else None,
                data={k: _round(v) for k, v in data.items()},
                trade=trade,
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
    def __init__(self, account_id: str, ctx: Context, rules: list[Rule]) -> None:
        self.account_id = account_id
        self.ctx = ctx
        self.rules = rules
        self.looks: list[float] = []  # the changes of the rules not looked at yet, in order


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
        # by account id: earlier days that a trade held over midnight goes on by (D168)
        self.earlier: dict[str, list[_Day]] = {}
        self.tell_from = float("-inf")  # server time: what an earlier day's log told is known
        self.shared: dict[tuple[str, str], DayShared] = {}  # by trading day and environment
        self.closes: dict[tuple[str, str | None], float] = {}  # days closed by the trader
        self.day_plan = False  # the trader plans the day before the session (D133)
        self.planned: dict[str, float] = {}  # trading day -> when its first plan was saved
        # by trading day and environment: the rules with the day plan, each version with the server
        # time it counts from
        self.day_specs: dict[tuple[str, str | None], list[tuple[float, list[RuleSpec]]]] = {}
        # the orders that can open or enlarge a position now, from the builder of an `AlertSession`
        self.resting: Callable[[], list[Resting]] = list
        self.placed: list[tuple[float, str, str]] = []  # (time, account id, order id), to look at
        # (trading day, environment) -> the latest alert about orders: its time and its state
        self.orders_told: dict[tuple[str, str], tuple[float, str]] = {}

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

    def apply_plan(
        self, day: str, specs: list[RuleSpec], env: str | None = ANY, at: float | None = None
    ) -> None:
        """`specs` are the rules of trading day `day` from server time `at` on (now, if not given):
        the settings changed or the day plan (D55, D105). The rules look at the day with the next
        event or clock from `at` on, or with `look`."""
        at = self.now if at is None else at
        apart = {own for d, own in self.day_specs if d == day}  # have their own rules
        self.day_specs[day, env] = [*self._timeline(day, env), (at, specs)]
        for current in self.days.values():
            own = current.ctx.shared.env
            if current.ctx.day == day and (own == env or (env is ANY and own not in apart)):
                self._change(current, specs, at)
                current.looks.append(at)

    @staticmethod
    def _change(current: _Day, specs: list[RuleSpec], at: float) -> None:
        """A rule keeps its state and reads the new settings from `at` on; one no longer in `specs`
        is off, one that ended the day stays as it was."""
        before = {(rule.name, rule.template): rule for rule in current.rules}
        rules = []
        for spec in (s for s in specs if s.settings["enabled"]):
            old = before.pop((spec.name, spec.template), None)
            if old is not None and old.on:
                if old.p != spec.settings and not old.reached(current.ctx, at):
                    old.change(at, spec)
                rules.append(old)
                continue
            rule = TEMPLATES[spec.template](spec.name, spec.settings, spec.params_id)
            if old is None:
                rule.versions = [(float("-inf"), None, "")]
            else:
                rule.versions = old.versions
                rule.take(old)
            rule.change(at, spec)
            rules.append(rule)
        for rule in before.values():
            if rule.on and not rule.reached(current.ctx, at):
                rule.change(at, None)
            rules.append(rule)
        current.rules = rules

    def look(self, at: float) -> None:
        """The rules changed up to `at` look at the day as it stands."""
        for day in self.days.values():
            while day.looks and day.looks[0] <= at:
                self._look(day)

    def _look(self, day: _Day) -> None:
        at = day.looks.pop(0)
        for rule in day.rules:
            if any(since == at for since, _, _ in rule.versions):
                with rule.as_of(at, day.ctx):
                    if rule.on:
                        rule.look(at, day.ctx)
                self._drain(day, rule)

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
                out |= {r.name for r in current.rules if r.on and r.reached(current.ctx, at)}
        return out

    def _timeline(self, day: str, env: str | None) -> list[tuple[float, list[RuleSpec]]]:
        found = self.day_specs.get((day, env)) or self.day_specs.get((day, ANY))
        return found or [(float("-inf"), self.specs)]

    def in_force(self, day: str, env: str | None) -> list[RuleSpec]:
        return self._timeline(day, env)[-1][1]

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
            timeline = self._timeline(day, env)
            # what was changed before the account's first event was no change for it
            first = max(i for i, (at, _) in enumerate(timeline) if i == 0 or at <= t)
            specs = [s for s in timeline[first][1] if s.settings["enabled"]]
            rules = [TEMPLATES[s.template](s.name, s.settings, s.params_id) for s in specs]
            shared = self._shared(day, env)
            if current is not None and current.ctx.open:
                self.earlier.setdefault(account_id, []).append(current)
            current = _Day(account_id, Context(no, day, shared, now=t, began=t), rules)
            self.days[account_id] = current
            for at, specs in timeline[first + 1 :]:  # that event is learned after a change
                self._change(current, specs, at)
                current.looks.append(at)
        return current

    def _all_days(self) -> list[_Day]:
        return [*self.days.values(), *(d for days in self.earlier.values() for d in days)]

    def _home(self, trade: Trade) -> _Day | None:
        """The day an open trade was entered on, with the rules that judge it."""
        days = [self.days.get(trade.account_id), *self.earlier.get(trade.account_id, ())]
        return next((d for d in days if d is not None and trade.key in d.ctx.open), None)

    def handle(self, ev: TradeEvent) -> None:
        trade = ev.trade
        known = not trade.carried and trade.entry_known
        session = self.sessions.get(trade.account_id)
        if ev.kind == "entry" and known and (session is None or not session.goes_on(ev.time)):
            env = self.accounts.env_of(trade.account_id)
            self.sessions[trade.account_id] = session = Session(ev.time, env=env)
        self._judge(ev)
        # what happens to a trade opened before the session does not make it longer (D93, D177)
        if session is not None and (ev.kind == "exit" or trade.entry_time >= session.start):
            session.touch(ev)  # after the rules: they see the rest before this entry

    def _judge(self, ev: TradeEvent) -> None:
        trade = ev.trade
        if trade.carried and not trade.over_midnight:
            # an older log does not say what was open at midnight: numbered, never judged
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
        if ev.kind != "entry" or trade.carried:
            home = self._home(trade)
            if home is None or home.ctx.day != trading_day(int(ev.time)).isoformat():
                self._after_midnight(ev, home)
                return
            day = home
        else:
            day = self._day(trade.account_id, ev.time)
        outcome = classify(trade, self.outcome) if ev.kind == "exit" else None
        day.ctx.now = max(day.ctx.now, ev.time)
        first = day.ctx.first_fill is None
        day.ctx.session = self.sessions.get(trade.account_id)
        if first and day.ctx.carried_session and self.on_session is not None:
            self.on_session(day.ctx.day, day.ctx.account, day.ctx.session)
        # by its time: a replay sees an entry only with the next frame, maybe after a later plan
        planned = self.planned.get(day.ctx.day, float("inf")) <= ev.time
        day.ctx.shared.plan_missing = self.day_plan and not planned
        day.ctx.update(ev, outcome)
        for rule in day.rules:
            with rule.as_of(ev.time, day.ctx):
                (rule.on_event if rule.on else rule.held)(ev, day.ctx)
            self._drain(day, rule, ev.seen)
        later = {since for rule in day.rules for since, _, _ in rule.versions if since > ev.time}
        if later:  # the event is older than they are: they look again
            day.looks = sorted(later.union(day.looks))

    def _after_midnight(self, ev: TradeEvent, home: _Day | None) -> None:
        """A trade of an earlier day (D168). Its stop, its size and its adds are judged by the rules
        of the day it was opened on, `home`; None: nothing is known of that day. To the new day it
        brings the part of its result made after midnight, and no trade, loss or entry."""
        trade = ev.trade
        if home is not None:
            home.ctx.now = max(home.ctx.now, ev.time)
            home.ctx.follow(ev)
            for rule in home.rules:
                if rule.on and ev.kind in rule.after_midnight:
                    rule.on_event(ev, home.ctx)
                    self._drain(home, rule, ev.seen)
        if ev.kind == "add" and (home is None or home.ctx.shared.closed_at is None):
            today = self._day(trade.account_id, ev.time)
            for rule in today.rules:
                if rule.on and rule.ends_day:  # pressed after midnight: it is for every position
                    rule.on_event(ev, today.ctx)
                    self._drain(today, rule)
        part = trade.after_midnight if ev.kind == "exit" and trade.over_midnight else None
        if part is not None and not ev.gap:
            today = self._day(trade.account_id, ev.time)
            risk = trade.initial_risk if trade.initial_risk and trade.initial_risk > EPS else None
            today.ctx.now = max(today.ctx.now, ev.time)
            today.ctx.add_result(part, part / risk if risk else None)
            for rule in today.rules:
                if rule.on:
                    rule.on_result(ev.time, today.ctx, trade)
                    self._drain(today, rule)
        if home is not None and not home.ctx.open:  # its last trade: the day is over for good
            rest = [d for d in self.earlier.get(trade.account_id, ()) if d is not home]
            self.earlier[trade.account_id] = rest
            if self.days.get(trade.account_id) is home:
                del self.days[trade.account_id]

    def new_floor(self, account_id: str, t: float, limit: FirmLimit, trades: list[Trade]) -> None:
        """The firm has set the daily loss limit of a new day (D176)."""
        if not any(trade.over_midnight for trade in trades):
            return
        self.advance(t)
        day = self._day(account_id, t)
        day.ctx.now = max(day.ctx.now, t)
        for rule in day.rules:
            with rule.as_of(t, day.ctx):
                if rule.on:
                    rule.on_floor(t, day.ctx, limit, trades)
            self._drain(day, rule)

    def advance(self, now: float) -> None:
        """Move the clock to `now`, running every due timer in time order. An account keeps its
        last day until it trades again; a timer of that day's session ends at New York midnight
        (D92), while one of a position (no stop) runs on with the position."""
        if now <= self.now:
            return
        self._run_due(now)
        self.now = now
        for day in self._all_days():
            day.ctx.now = max(day.ctx.now, now)

    def _run_due(self, now: float, day_timers: bool = False) -> None:
        """`day_timers`: only the timers that no position can stop."""
        while True:
            best = None
            for day in self._all_days():
                if day.looks and day.looks[0] <= now and not day_timers:
                    if best is None or day.looks[0] < best[0]:
                        best = (day.looks[0], day, None)
                for rule in day.rules:
                    if day_timers and not rule.day_timer:
                        continue
                    if rule.day_timer and day.ctx.first_fill is None:
                        continue  # only a trade held over midnight so far: no session of the day
                    due = rule.next_due(day.ctx)
                    if due is None or due > now or (best is not None and due >= best[0]):
                        continue
                    if not rule.on and due >= rule.changed:
                        continue  # off by then
                    if rule.day_timer and trading_day(int(due)).isoformat() > day.ctx.day:
                        continue
                    best = (due, day, rule)
            placed = min(self.placed)[0] + TOGETHER_MS if self.placed and not day_timers else None
            if placed is not None and placed <= now and (best is None or placed < best[0]):
                self._look_at_orders(placed)
                continue
            if best is None:
                break
            due, day, rule = best
            if rule is None:
                self._look(day)
                continue
            day.ctx.now = max(day.ctx.now, due)
            with rule.as_of(due, day.ctx):
                rule.on_due(due, day.ctx)
            after = rule.next_due(day.ctx)
            if after is not None and after <= due:
                raise AssertionError(f"rule {rule.name} did not move its timer past {due}")
            self._drain(day, rule)

    def _drain(self, day: _Day, source: Rule, seen: float | None = None) -> None:
        """Tell the alerts of `source`. One of a trade held over midnight belongs to the day it
        happens on: there it is told and counted (D168)."""
        pending = [(a, source, day) for a in source.out]
        source.out.clear()
        while pending:
            alert, origin, of = pending.pop(0)
            if trading_day(int(alert.time)).isoformat() != of.ctx.day:
                day = self._day(of.account_id, alert.time)
                alert.account = day.ctx.account
            else:
                day = of
            alert.env, alert.seen = day.ctx.shared.env, seen
            alert.channels = tuple(origin.p["channels"])
            day.ctx.told[alert.code] += 1
            day.ctx.shared.note(alert, day.ctx.session)
            if "dashboard" in origin.p["channels"]:  # what the session screen shows and counts
                day.ctx.shared.add_break(alert)
            if alert.time >= self.tell_from:
                self.alerts.append(alert)
                if self.sink is not None:
                    self.sink(alert)
            self._raise(of, origin, alert)
            for rule in day.rules:
                if rule is not origin:
                    with rule.as_of(alert.time, day.ctx):
                        if rule.on:
                            rule.on_alert(alert, day.ctx)
                    pending.extend((a, rule, day) for a in rule.out)
                    rule.out.clear()

    # ---- orders placed while no entry is allowed (D186)

    def order_placed(self, account_id: str, order_id: str, t: float) -> None:
        self.placed.append((t, account_id, order_id))

    def barred(self, r: Resting, t: float) -> list[tuple[float, str]]:
        """Why a fill of `r` at `t` would be reported as an entry, or an add, that the rules do not
        allow now: (since when, `resting.WHEN`)."""
        day, env = trading_day(int(t)).isoformat(), self.accounts.env_of(r.account_id)
        current = self.days.get(r.account_id)
        if current is not None and current.ctx.day == day:
            ctx, rules = current.ctx, current.rules
        else:  # no trade there today: what holds on every account
            ctx = Context(0, day, self._shared(day, env), now=t, began=t)
            specs = [s for s in self.in_force(day, env) if s.settings["enabled"]]
            rules = [TEMPLATES[s.template](s.name, s.settings, s.params_id) for s in specs]
        out = []
        for rule in rules:
            if r.trade is not None and r.trade.over_midnight and not rule.ends_day:
                continue  # judged by the rules of the day it was opened on (D168)
            with rule.as_of(t, ctx):
                found = rule.bars(t, ctx, r.trade) if rule.on else None
            if found is not None:
                out.append(found)
            if r.trade is None:
                mine = (p for p in rule.own_pauses() if p.holds(t) and p.severity != "info")
                out += [(p.start, p.state) for p in mine]
        return out

    def _look_at_orders(self, t: float) -> None:
        """The orders placed in the last moments, once a quick fill or a second thought is over:
        those still there that were placed when no entry was allowed are one alert."""
        ids = {(account, order) for at, account, order in self.placed if at <= t}
        self.placed = [x for x in self.placed if x[0] > t]
        day = trading_day(int(t)).isoformat()
        found: dict[str, list[tuple[int, Resting]]] = {}  # by environment, with the place in WHEN
        order = list(WHEN)
        for r in self.resting():
            if (r.account_id, r.order_id) not in ids or r.placed is None:
                continue
            if trading_day(int(r.placed)).isoformat() != day:
                continue
            states = [order.index(s) for since, s in self.barred(r, t) if since <= r.placed]
            if states:
                found.setdefault(self.accounts.env_of(r.account_id), []).append((min(states), r))
        for env, group in found.items():
            state, orders = order[min(n for n, _ in group)], [r for _, r in group]
            told = self.orders_told.get((day, env))
            if told is not None and told[1] == state:
                orders = [r for r in orders if r.placed >= told[0] + ORDERS_QUIET_MS]
            if orders:
                self._tell_orders(day, env, state, orders, t)

    def _tell_orders(self, day: str, env: str, state: str, orders: list[Resting], t: float) -> None:
        at = min(r.placed for r in orders)
        self.orders_told[day, env] = (at, state)
        spec = next((s for s in self.in_force(day, env) if s.template == "resting_order"), None)
        if spec is None or at < self.tell_from:
            return
        # an account without a trade has no number yet: numbers go by the first trade
        numbers = sorted(
            {self.numbers[r.account_id] for r in orders if r.account_id in self.numbers}
        )
        alert = Alert(
            time=at, account=numbers[0] if numbers else None, rule=spec.name,
            template=spec.template, code="resting_order", severity=spec.settings["severity"],
            message=placed_text(orders, state), params_id=spec.params_id,
            symbol=orders[0].symbol if len({r.symbol for r in orders}) == 1 else None,
            data={"state": state, "orders": len(orders), "accounts": numbers, "env": env},
            env=env, seen=t, channels=tuple(spec.settings["channels"]),
        )  # fmt: skip
        self.alerts.append(alert)
        if self.sink is not None:
            self.sink(alert)

    # ---- what the trader can still put right (D134)

    def _raise(self, day: _Day, rule: Rule, alert: Alert) -> None:
        kind = kind_of(alert.code, alert.severity, alert.data)
        self.causes()  # forgets the closed trades
        if alert.trade is None or alert.trade.key not in day.ctx.open or not repeats(kind):
            return
        key = (kind, alert.account, alert.trade.key)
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
            known = any(day is d for d in self._all_days())
            off = not rule.on or rule not in day.rules
            if not known or key[2] not in day.ctx.open or off:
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
        self.offset: float | None = None  # PC time - server time of the latest account frame
        self.recv: float | None = None  # PC time of the latest account frame
        # the firm's daily loss limit of each account as last said, and those that changed but whose
        # action is still open: (account id, server time, limit) (D176)
        self.limits: dict[str, FirmLimit] = {}
        self.new_limits: list[tuple[str, float, FirmLimit]] = []
        self.first_limits: dict[str, FirmLimit] = {}  # of a snapshot, which has no time of its own
        self.changing = False  # a change of the rules is being applied: its alerts are news
        self.engine.resting = lambda: can_open(self.builder)
        # entry orders just seen, until the builder has them: (time placed, account id, order id)
        self.new_orders: list[tuple[float, str, str]] = []
        self.orders_seen: set[str] = set()
        self.add_plans(plans)

    def know(self, accounts: Accounts) -> None:
        """What is known of the accounts before the first record (`accounts.accounts_before`)."""
        self.engine.accounts = self.builder.accounts = accounts

    def go_on_from(self, before: AlertSession) -> None:
        """The trades open when the day began and the rules of their days (D168), as a recorder that
        ran through midnight has them. `before` has read the logs up to then."""
        self.builder, old = before.builder, before.engine
        self.builder.listener = self.engine.handle
        self.engine.accounts = self.builder.accounts
        self.engine.days, self.engine.earlier = old.days, old.earlier
        self.engine.raised, self.engine.now = old.raised, old.now
        self.engine.tell_from = old.tell_from
        self.offset, self.recv = before.offset, before.recv
        self.limits = before.limits
        self.hold_until, self.connected = before.hold_until, before.connected

    def next_day(
        self, settings: Settings, versions: Iterable[tuple[int, Settings]], plans: Iterable[dict]
    ) -> None:
        """What the log read next was recorded with: another day, its settings and its plans."""
        self.flush_batch()
        self.locked = settings.locked
        self.engine.outcome = settings.outcome
        self.engine.specs = [s for s in settings.rules if s.settings["enabled"]]
        self.versions = sorted(versions, key=lambda v: v[0])
        self.plans = []
        self.add_plans(plans)

    def add_plans(self, versions: Iterable[dict]) -> None:
        self.plans = sorted([*self.plans, *versions], key=lambda v: v["recv_ms"])

    def _saved(self) -> tuple[float, bool]:
        """PC time at which the next change was saved, and whether it is one of the settings."""
        plan_at = self.plans[0]["recv_ms"] if self.plans else float("inf")
        settings_at = self.versions[0][0] if self.versions else float("inf")
        return min(plan_at, settings_at), settings_at <= plan_at

    def apply_plans(self, upto_recv_ms: float) -> None:
        """Apply every plan version and every change of the settings saved at or before
        `upto_recv_ms` (PC time, as `recv_ms`), in the order they were saved. Everything that came
        before one is judged by the rules before it: the action still open is closed first, once
        no more of its frames are expected (D156)."""
        while self.plans or self.versions:
            saved, settings = self._saved()
            if saved > upto_recv_ms:
                return
            if self.builder.batch and self.recv is not None:
                if upto_recv_ms - self.recv < QUIET_MS:
                    return
                self.flush_batch()
            engine = self.engine
            heard = [engine.now, *(day.ctx.now for day in engine.days.values())]
            at = max(saved - (self.offset or 0.0), *heard)
            over = upto_recv_ms == float("inf")  # the log has ended: no timer runs out any more
            # while nobody hears the stream, only the timers no position can stop
            silent = self.recv is None or saved - self.recv > HOLD_MS or self._held(saved)
            if not over and not silent:
                engine.advance(at - MARGIN_MS)
            if not over:
                engine._run_due(at, day_timers=True)
            if settings:
                self._apply_settings(*self.versions.pop(0), at)
            else:
                self._apply_plan(self.plans.pop(0), at)
            if over or not silent:  # else once the stream has told what was missed
                self.changing = True
                engine.look(at)  # after the lines that tell the new rules
                self.changing = False

    def _apply_plan(self, version: dict, at: float) -> None:
        from .plan import plan_marks

        day = version["day"]
        now = self.engine.accounts.env
        before = self._in_force(day)
        self.plan[day] = version
        self.engine.planned.setdefault(day, version["recv_ms"])
        for env, specs in before.items():
            self._put(day, env, specs, at)
        if self.on_plan is not None:
            entered = any(s.entries for (d, _), s in self.engine.shared.items() if d == day)
            marks = plan_marks(
                before[now], self.engine.in_force(day, now), self._base(day, now), entered
            )
            self.on_plan(version, self.applied[day, now], marks)

    def _apply_settings(self, recv_ms: int, settings: Settings, at: float) -> None:
        """Settings changed during the day (D105, D156): they count from server time `at` on."""
        from .lock import loosened, settings_row

        day = trading_day(int(recv_ms)).isoformat()
        now = self.engine.accounts.env
        before = self._in_force(day)
        new = [s for s in settings.rules if s.settings["enabled"]]
        self.locked = settings.locked
        for env, specs in before.items():
            self.base[day, env] = new
            self.applied[day, env] = {}
            self.base[day, env] = _keep(new, self._put(day, env, specs, at))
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

    def _put(
        self, day: str, env: str | None, before: list[RuleSpec], at: float
    ) -> dict[str, RuleSpec]:
        """The day's rules in `env` from its settings and its plan. One that ended the day by `at`
        stays as it was when it would become looser; those are returned. Stricter, it goes on for
        the accounts that have not reached it."""
        from .lock import loosened
        from .plan import merge

        version = self.plan.get(day) or {"rules": {}}
        base = self._base(day, env)
        specs, applied = merge(base, version["rules"], version.get("start"), self.locked)
        reached = self.engine.reached(day, at, env)
        looser = {c["rule"] for c in loosened(before, specs)} & reached
        kept = {s.name: s for s in before if s.name in looser}
        for name in kept:
            applied.pop(name, None)
            if name in self.applied.get((day, env), {}):
                applied[name] = self.applied[day, env][name]
        self.applied[day, env] = applied
        self.engine.apply_plan(day, _keep(specs, kept), env, at)
        return kept

    def feed(self, rec: dict) -> None:
        recv, t = rec.get("recv_ms"), _server_time(rec)
        known = isinstance(recv, (int, float)) and not isinstance(recv, bool)
        if (self.plans or self.versions) and known and self._saved()[0] <= recv:
            if t is not None and t != self.builder.batch_time:
                self.flush_batch()  # this frame is of another action
            self.apply_plans(recv)
        frame = rec.get("frame")
        if rec.get("src") == "meta" and isinstance(frame, dict) and frame.get("type") == PLAN_META:
            self.engine.day_plan = frame.get("on") is True
        days = self.builder.days
        self.builder.feed(rec)
        if self.builder.days != days:  # past midnight: accounts are numbered per day, as trades are
            self.engine.numbers.clear()
        if rec.get("src") == "meta" and isinstance(frame, dict) and frame.get("type") == MIDNIGHT:
            for trade in self.builder.trades:  # in the day's table from its start (D168)
                self.engine.numbers.setdefault(trade.account_id, len(self.engine.numbers) + 1)
        if rec.get("src") == "account" and isinstance(frame, dict):
            self._see_limit(frame)
            self._tell_limits()
            self._see_orders(frame)
            self._tell_orders()
        self._hold(rec)
        if known and rec.get("src") == "account":
            self.recv = recv
            if t is not None:
                self.offset = recv - t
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
        self._tell_limits()
        self._tell_orders()

    def _see_orders(self, frame: dict) -> None:
        """An entry order placed now, or in a break: the snapshot after one has it (D186)."""
        found: list[Any] = []
        if frame.get("type") == "order" and frame.get("event") == "created":
            found = [frame.get("order")]
        elif frame.get("type") == "snapshot":
            found = frame.get("orders") or []
        for o in found:
            if not isinstance(o, dict) or not is_entry_order(o) or not isinstance(o.get("id"), str):
                continue
            account, t = o.get("account_id") or frame.get("account_id"), _num(o.get("requested_at"))
            if t is not None and isinstance(account, str) and o["id"] not in self.orders_seen:
                self.orders_seen.add(o["id"])
                self.new_orders.append((t, account, o["id"]))

    def _tell_orders(self) -> None:
        """Once the builder has applied the action, or the snapshot, they came with."""
        waiting = []
        for t, account, order in self.new_orders:
            if order in self.builder.order_index and not self.builder.snapshots:
                self.engine.order_placed(account, order, t)
            else:
                waiting.append((t, account, order))
        self.new_orders = waiting

    def _see_limit(self, frame: dict) -> None:
        kind, account_id, t = frame.get("type"), frame.get("account_id"), _num(frame.get("time"))
        if kind == "snapshot_end" and t is not None:
            found, self.first_limits = self.first_limits, {}
        elif kind in ("snapshot", "account") and isinstance(account_id, str):
            limit = firm_limit(frame.get("account"))
            found = {account_id: limit} if limit is not None else {}
            if kind == "snapshot":
                self.first_limits |= found
                return
        else:
            return
        for name, limit in found.items():
            before = self.limits.get(name)
            self.limits[name] = limit
            if t is not None and before is not None and before.floor != limit.floor:
                self.new_limits.append((name, t, limit))

    def _tell_limits(self) -> None:
        """Once the action a new limit came with is over: its fills and stops count."""
        while self.new_limits:
            account_id, t, limit = self.new_limits[0]
            if self.builder.batch and self.builder.batch_time == t:
                return
            del self.new_limits[0]
            trades = [x for (name, _), x in self.builder.open.items() if name == account_id]
            self.engine.new_floor(account_id, t, limit, trades)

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
        self._tell_limits()
        self._tell_orders()
        if self.builder.last_stream_time is not None:
            self.engine.advance(float(self.builder.last_stream_time))
        self.apply_plans(float("inf"))  # saved after the log's last frame
        self.engine.look(float("inf"))
        return self.engine.alerts


def _keep(specs: list[RuleSpec], kept: dict[str, RuleSpec]) -> list[RuleSpec]:
    """`specs` with the rules in `kept` as they were, also those no longer in `specs`."""
    names = {s.name for s in specs}
    return [kept.get(s.name, s) for s in specs] + [s for n, s in kept.items() if n not in names]


def _server_time(rec: dict) -> float | None:
    """The clock follows the account stream only (heartbeat every 15 s): market ticks can arrive
    ahead of an account frame of the same moment, and a timer must not fire before that frame.
    A timer's alert carries its due time, so a late check does not change the alert."""
    frame = rec.get("frame")
    if rec.get("src") != "account" or not isinstance(frame, dict):
        return None
    t = frame.get("time")
    return float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) else None

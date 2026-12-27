"""One trading session across New York midnight (D93).

A session starts at an account's first entry. Midnight does not end it: an entry of the new trading
day belongs to the session of the day before, with its start and its deadline, until the trader has
been out of the market for `REST_MS` since the last trade closed. The next entry then starts a new
session. Within one trading day there is one session: a rest does not open a second one.

The engine keeps the sessions while it runs. After a restart, or for a replay of one day, they are
read from the log of the day before (`sessions_before`), so the same log gives the same alerts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .days import NEW_YORK, trading_day, trading_day_start_ms
from .logfiles import log_file

if TYPE_CHECKING:
    from .rebuild import TradeEvent

REST_HOURS = 4  # fixed, no setting: it would be shortened in the very moment it is for
REST_MS = REST_HOURS * 3_600_000


def ny_time(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).astimezone(NEW_YORK).strftime("%H:%M")


def hours(sec: float) -> str:
    """A rest as hours and minutes: "2:05"."""
    return f"{int(sec // 3600)}:{int(sec % 3600 // 60):02d}"


@dataclass
class Session:
    """One account's session: its first entry, what is open and when the last trade closed."""

    start: float
    last_exit: float | None = None
    open: set[str] = field(default_factory=set)  # market ids
    env: str = ""  # the environment of its account (D114)

    @property
    def day(self) -> str:
        return trading_day(int(self.start)).isoformat()

    @property
    def free_at(self) -> float | None:
        """When a new session may start; None while a position is open."""
        if self.open:
            return None
        return (self.last_exit if self.last_exit is not None else self.start) + REST_MS

    def rested(self, t: float) -> bool:
        free = self.free_at
        return free is not None and t >= free

    def goes_on(self, t: float) -> bool:
        """Whether an entry at `t` still belongs to this session."""
        days = (trading_day(int(t)) - date.fromisoformat(self.day)).days
        return days <= 0 or (days == 1 and not self.rested(t))

    def touch(self, ev: TradeEvent) -> None:
        if ev.kind == "exit":
            self.open.discard(ev.trade.market_id)
            self.last_exit = ev.time
        else:
            self.open.add(ev.trade.market_id)


def sessions_before(folder: Path, day: str) -> dict[str, Session]:
    """The sessions, by account id, as they were when trading day `day` began: from the log of the
    day before, and one more day back when a session there may itself have begun earlier."""
    from .accounts import accounts_before
    from .alerts.engine import OUTCOME_PARAMS, AlertSession
    from .rebuild import logs_before, read_log

    try:
        before = date.fromisoformat(day) - timedelta(days=1)
    except ValueError:  # a log under another name: no day before it is known
        return {}
    found: dict[str, Session] = {}
    for first in (before, before - timedelta(days=1)):
        logs = [log_file(folder, d) for d in {first, before}]
        logs = sorted((p for p in logs if p.is_file()), key=lambda p: p.name)
        if not logs:
            break
        logs = [*logs_before(logs[0]), *logs]  # a trade held into them is no entry of theirs
        session = AlertSession({p.name: p.default for p in OUTCOME_PARAMS}, ())
        session.know(accounts_before(logs[0]))
        for path in logs:
            for rec in read_log(path, market=False):
                session.feed(rec)
        session.finish()
        found = session.engine.sessions
        begin = trading_day_start_ms(before)
        if not any(0 <= s.start - begin < REST_MS for s in found.values()):
            break
    return found


def next_session(deadline: float, session: Session | None) -> float | None:
    """After a deadline of the day's own session: when the next one can start, the coming midnight
    or the end of the rest, whichever is later. None while a position is open."""
    free = session.free_at if session is not None else None
    day = trading_day(int(deadline)) + timedelta(days=1)
    return None if free is None else max(free, float(trading_day_start_ms(day)))


def resume_text(data: dict[str, Any]) -> str:
    """What the alert of a session deadline, or of an entry after one that passed the day before,
    says about the next session; "" for any other alert."""
    if "next_session_ms" in data:
        at = data["next_session_ms"]
        if at is None:
            return (
                f"The next session can start after midnight NY, {REST_HOURS} hours after your "
                "position is closed at the earliest."
            )
        return (
            f"The next session can start from {ny_time(at)} NY if you open no more trades. "
            f"It needs {REST_HOURS} hours after your last trade closes, also across midnight."
        )
    if not data.get("carried"):
        return ""
    need = f"{REST_HOURS}:00"
    if "since_exit_sec" in data:
        return (
            f"Only {hours(data['since_exit_sec'])} since your last trade closed; "
            f"a new session needs {need}."
        )
    if data.get("new_session_ms") is not None:
        return f"New session from {ny_time(data['new_session_ms'])} NY if you open no more trades."
    return f"A new session can start {REST_HOURS} hours after your last position is closed."

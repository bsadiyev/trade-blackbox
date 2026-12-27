"""The trades held over midnight, for a day that is read from its start (D168).

A recorder that runs through midnight goes on with the open trades and with the rules of the days
they were opened on. After a restart, or for a replay of one day, the logs back to those entries are
read again, each with the settings, the day plan and the "End the day" it was recorded with. So the
same logs give the same alerts.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from ..accounts import accounts_before, read_accounts
from ..days import trading_day_start_ms
from ..logfiles import log_day
from ..presses import close_times, press_path, read_presses
from ..rebuild import logs_before, opened_with, read_log
from .engine import AlertSession
from .lock import day_versions, lock_records
from .plan import plan_path, read_plans
from .settings import Settings


def held_before(log_path: Path, settings: Settings) -> AlertSession | None:
    """A session that has read the days before `log_path`, or None when nothing was open at its
    midnight or the log does not say. `settings`: for a day whose log has none of its own."""
    day = log_day(log_path)
    if day is None or not log_path.is_file() or not opened_with(log_path):
        return None
    logs = logs_before(log_path)
    if not logs:
        return None
    session = AlertSession(settings.outcome, ())
    session.know(accounts_before(logs[0]))
    session.engine.tell_from = float("inf")  # those days have told their alerts
    for path in logs:
        versions = day_versions(lock_records(path)) or [(0, settings)]
        that = log_day(path) or ""
        session.next_day(versions[0][1], versions[1:], read_plans(plan_path(path.parent, that)))
        presses = read_presses(press_path(path.parent, that))
        for env, at in close_times(presses, read_accounts(path)).items():
            session.engine.close_day(that, at, env)
        for rec in read_log(path, market=False):
            session.feed(rec)
    session.flush_batch()
    begin = float(trading_day_start_ms(date.fromisoformat(day)))
    session.engine.tell_from = begin
    return session

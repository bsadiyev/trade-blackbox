"""Alert engine (stage 6): behavior patterns and the trader's own rules over the rebuild model."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from ..accounts import Accounts
from ..sessions import Session
from .engine import ANY, Alert, AlertSession, Marks
from .params import SettingsError
from .plan import alert_row
from .settings import DEFAULT_FILE, Settings, describe, load, parse

__all__ = [
    "DEFAULT_FILE",
    "Alert",
    "AlertSession",
    "Settings",
    "SettingsError",
    "describe",
    "load",
    "parse",
    "replay",
    "write_alerts",
]


def replay(
    records: Iterable[dict],
    settings: Settings,
    plans: Iterable[dict] = (),
    closes: dict[str, float] | dict[str, dict[str, float]] | None = None,
    marks: Marks | None = None,
    sessions: dict[str, Session] | None = None,
    versions: Iterable[tuple[int, Settings]] = (),
    rows: list[Alert | dict] | None = None,
    accounts: Accounts | None = None,
    before: AlertSession | None = None,
) -> list[Alert]:
    """Run the rules over a finished log, in the order the frames were received. `plans`: the
    day plan versions (`plan.read_plans`), applied from the time each was saved (stage 10b).
    `closes`: trading day -> server time the trader closed it (stage 10c), or that time by
    environment (`presses.close_times`, D114).
    `marks`: why a day is marked after the day before it (`marked.mark`).
    `sessions`: the sessions going on when the log begins (`sessions.sessions_before`, D93).
    `versions`: settings that took effect during the day, after `settings` (`lock.day_versions`,
    D105). `accounts`: what is known of them before the log (`accounts.accounts_before`).
    `before`: what was open when the log begins, and the rules it is judged by (`held.held_before`,
    D168).
    `rows`: a list that gets what `write_alerts` writes, in the order it happened."""
    rows = [] if rows is None else rows
    session = AlertSession(
        settings.outcome,
        settings.rules,
        sink=rows.append,
        plans=plans,
        on_plan=lambda version, applied, marks: rows.append(alert_row(version, applied, marks)),
        marks=marks,
        sessions=sessions,
        locked=settings.locked,
        versions=versions,
        on_settings=lambda _, row: rows.append(row),
    )
    if accounts is not None:
        session.know(accounts)
    if before is not None:
        session.go_on_from(before)
    for day, times in (closes or {}).items():
        for env, at in times.items() if isinstance(times, dict) else [(ANY, times)]:
            session.engine.close_day(day, at, env)
    for rec in records:
        session.feed(rec)
    found = session.finish()
    numbers = session.engine.numbers
    session.engine.accounts.traded = sorted(numbers, key=numbers.__getitem__)
    return found


def write_alerts(path: Path, settings: Settings, rows: Iterable[Alert | dict]) -> None:
    """`alerts_<day>.jsonl`: a config line, then one line per alert, day plan version and change of
    the settings during the day, as they happened. No account or order ids."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(settings.config_record(), ensure_ascii=False) + "\n")
        for row in rows:
            line = row.as_dict() if isinstance(row, Alert) else row
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")

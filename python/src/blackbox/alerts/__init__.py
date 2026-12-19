"""Alert engine (stage 6): behavior patterns and the trader's own rules over the rebuild model."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from ..sessions import Session
from .engine import Alert, AlertSession, Marks
from .params import SettingsError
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
    closes: dict[str, float] | None = None,
    marks: Marks | None = None,
    sessions: dict[str, Session] | None = None,
) -> list[Alert]:
    """Run the rules over a finished log, in the order the frames were received. `plans`: the
    day plan versions (`plan.read_plans`), applied from the time each was saved (stage 10b).
    `closes`: trading day -> server time the trader closed it (stage 10c).
    `marks`: why a day is marked after the day before it (`marked.mark`).
    `sessions`: the sessions going on when the log begins (`sessions.sessions_before`, D93)."""
    session = AlertSession(
        settings.outcome, settings.rules, plans=plans, marks=marks, sessions=sessions
    )
    for day, at in (closes or {}).items():
        session.engine.close_day(day, at)
    for rec in records:
        session.feed(rec)
    return session.finish()


def write_alerts(
    path: Path, settings: Settings, alerts: Iterable[Alert], plans: Iterable[dict] = ()
) -> None:
    """`alerts_<day>.jsonl`: a config line, a line per day plan version, then one line per alert.
    No account or order ids."""
    from .plan import alert_rows

    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(settings.config_record(), ensure_ascii=False) + "\n")
        for row in alert_rows(settings.rules, plans):
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        for alert in alerts:
            fh.write(json.dumps(alert.as_dict(), ensure_ascii=False) + "\n")

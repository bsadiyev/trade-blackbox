"""Alert engine (stage 6): behavior patterns and the trader's own rules over the rebuild model."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from .engine import Alert, AlertSession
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


def replay(records: Iterable[dict], settings: Settings) -> list[Alert]:
    """Run the rules over a finished log, in the order the frames were received."""
    session = AlertSession(settings.outcome, settings.rules)
    for rec in records:
        session.feed(rec)
    return session.finish()


def write_alerts(path: Path, settings: Settings, alerts: Iterable[Alert]) -> None:
    """`alerts_<day>.jsonl`: a config line, then one line per alert. No account or order ids."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(settings.config_record(), ensure_ascii=False) + "\n")
        for alert in alerts:
            fh.write(json.dumps(alert.as_dict(), ensure_ascii=False) + "\n")

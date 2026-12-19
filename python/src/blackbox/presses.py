"""Presses on the session screen (stage 10a, D53): "I'm back" after a pause, "Urge to enter" and,
from stage 10c, "Close the day" (D56).

A press is a note the trader makes; it never reaches the firm. Presses go to their own local file,
`presses_<trading-day>.jsonl` beside the raw log, never into the raw log, which holds only what the
firm sent (D53). One JSON object per line:

    {"type": "press", "kind": "back", "recv_ms": 1796977945558, "server_ms": 1796977945391.0}

`recv_ms` is the PC clock at the press, as in the raw log; `server_ms` is the server time the
session screen showed at that moment (the newest server time plus the PC time since, D24), or
null before any frame arrived. The trading day is that of `recv_ms`.

The limit on rule breaks closes the day as well (D99): the recorder then writes the `close` line
with `"by": "limit"`, so that everything that looks for the close finds it in one place.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .days import trading_day

KINDS = ("back", "urge", "close")
_write_lock = threading.Lock()


def press_path(data_dir: Path, day: str) -> Path:
    return Path(data_dir) / f"presses_{day}.jsonl"


def record_press(
    data_dir: Path, kind: str, recv_ms: int, server_ms: float | None, by: str | None = None
) -> dict:
    """Append one press to the day's file and return it. Raises ValueError for an unknown kind.
    `by`: "limit" when a rule did it, not the trader."""
    if kind not in KINDS:
        raise ValueError(f"unknown press {kind!r}")
    row: dict[str, Any] = {
        "type": "press",
        "kind": kind,
        "recv_ms": int(recv_ms),
        "server_ms": float(server_ms) if server_ms is not None else None,
    }
    if by is not None:
        row["by"] = by
    path = press_path(data_dir, trading_day(int(recv_ms)).isoformat())
    with _write_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row) + "\n")
    return row


def start_presses(path: Path) -> list[dict[str, Any]]:
    """Make sure the day's file exists, empty if new, and return its presses. The live screen does
    this at the first pause of the day: from then on a pause waits for "I'm back", and the report
    built later reads the day the same way."""
    with _write_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.open("a", encoding="utf-8").close()
    return read_presses(path) or []


def day_close(presses: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """What closed the day (stage 10c), the trader's press or the limit, or None. The first one
    counts: there is no undo and a second press changes nothing."""
    return next((p for p in presses or [] if p["kind"] == "close"), None)


def close_time(presses: list[dict[str, Any]] | None) -> float | None:
    """Server time (ms) at which the trader closed the day, or None; the PC time when the screen
    had no server time yet. A close by the limit is none: the rule finds it again in the log."""
    press = day_close(presses)
    if press is None or press.get("by") is not None:
        return None
    return float(press["server_ms"] if press["server_ms"] is not None else press["recv_ms"])


def read_presses(path: Path) -> list[dict[str, Any]] | None:
    """The presses of one day, oldest first; None when the file does not exist (no press and
    no pause on a live screen that day, or a day recorded before stage 10a).
    A line that does not parse is skipped."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
    except FileNotFoundError:
        return None
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("kind") not in KINDS:
            continue
        recv, server = row.get("recv_ms"), row.get("server_ms")
        if not isinstance(recv, int) or isinstance(recv, bool):
            continue
        if not isinstance(server, (int, float)) or isinstance(server, bool):
            server = None
        press = {"kind": row["kind"], "recv_ms": recv, "server_ms": server}
        if row.get("by") == "limit":
            press["by"] = "limit"
        out.append(press)
    out.sort(key=lambda p: p["recv_ms"])
    return out

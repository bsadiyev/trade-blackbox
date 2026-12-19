"""Check-out after the session (stage 10c, D56): the facts of the day from the recording, and two
optional answers of the trader.

The facts are computed from the day view every time, never stored. The answers are the trader's
own note, like the presses (D53) and the plan (D55): they go to their own local file,
`checkout_<trading-day>.jsonl` beside the raw log, never into it. Every save appends one line and
the last one counts:

    {"type": "checkout", "recv_ms": 1796977945558, "irritation": 3, "note": "Stop after two."}

`irritation` is 0-10 or null; it is stored, never judged. `note` is one line for the next session
or null: the next day plan shows it.
"""

from __future__ import annotations

import json
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .session import (
    COPY_MS,
    _day_result,
    _group_copies,
    accounts_text,
    is_break,
    press_time,
)

IRRITATION = (0, 10)
NOTE_MAX = 200
LOOKBACK_DAYS = 14  # how far back the plan looks for the last check-out
BROKEN_TEXT = {  # what a violation was, in the check-out's words
    "entry_in_countdown": "entry during a pause",
    "entry_in_break": "entry during a break",
    "entry_over_limit": "entry over a daily limit",
    "entry_after_deadline": "entry after the session deadline",
    "entry_after_close": "entry after closing the day",
    "add_after_close": "add after closing the day",
    "entry_on_marked_day": "entry on a marked day",
    "no_stop": "no stop",
    "stop_late": "late stop",
    "stop_widened": "stop moved away",
    "size_increase": "size increase",
    "size_vs_base": "risk above the base",
    "fast_reentry": "fast re-entry after a loss",
    "tilt_burst": "burst of entries",
    "same_side_chain": "same side again at a worse price",
    "add_to_loser": "add to a losing position",
    "outside_hours": "entry outside trading hours",
    "cross_account": "entry on another account during a pause or a limit",
    "warmup": "entry during the warm-up",
}
# An entry inside a losing streak's pause breaks the pause, though its alert is as loud as the pause
BREAKS = ("entry_in_countdown",)
_write_lock = threading.Lock()


# --------------------------------------------------------------------------- the facts


def violations(feed: list[dict] | None, marked: bool = False) -> list[dict[str, Any]]:
    """The rules broken in a day, oldest first (`is_break`, D91). The same rule broken by copies
    of one action on several accounts within 5 s counts once. `marked`: the count of the
    `after_violations` rule, which stays as D57 set it: violations and entries during a pause."""
    groups: list[list[dict]] = []
    for a in feed or []:
        broken = (
            a.get("severity") == "violation" or a.get("code") in BREAKS if marked else is_break(a)
        )
        if not broken or a.get("time_ms") is None:
            continue
        for g in groups:
            first = g[0]
            if (
                (first.get("rule"), first.get("code")) == (a.get("rule"), a.get("code"))
                and 0 <= a["time_ms"] - first["time_ms"] <= COPY_MS
                and all(x.get("account") != a.get("account") for x in g)
            ):
                g.append(a)
                break
        else:
            groups.append([a])
    return [
        {
            "rule": g[0].get("rule"),
            "code": g[0].get("code") or "",
            "time_ms": g[0]["time_ms"],
            "accounts": sorted({a["account"] for a in g if isinstance(a.get("account"), int)}),
        }
        for g in groups
    ]


def facts(view: dict[str, Any], presses: list[dict] | None, offset: float = 0.0) -> dict[str, Any]:
    """The facts of the day, from its day view. Copies of one entry count as one trade."""
    trades, feed = view["trades"], view["alerts"]
    groups = _group_copies(trades)
    nos = sorted({t["account"] for t in trades})
    everywhere = len(nos) > 1 and all(len(g) == len(nos) for g in groups)
    where = accounts_text(nos, capital=False) if nos else ""

    broken = violations(feed)
    counts: dict[str, int] = {}
    for v in broken:
        text = BROKEN_TEXT.get(v["code"], v["code"].replace("_", " "))
        counts[text] = counts.get(text, 0) + 1

    def entries(code: str, kind: str) -> list[float]:
        """Entries inside the countdown (the rule's alert) or before "I'm back" (the tag)."""
        hit = {(a.get("account"), a.get("trade_no")) for a in feed or [] if a.get("code") == code}
        return [
            g[0]["entry_ms"]
            for g in groups
            if any(t.get("pause_entry") == kind or (t["account"], t["trade_no"]) in hit for t in g)
        ]

    limits = [a for a in feed or [] if a.get("code") == "daily_limit" and a.get("time_ms")]
    from .kept import kept

    return {
        "kept": kept(view, feed, presses, offset, view.get("now_ms")),
        "trades": len(groups),
        "trades_on": f"each on {where}" if everywhere else f"on {where}" if len(nos) > 1 else "",
        "alerts_known": feed is not None,
        "broken": {
            "rules": len({v["rule"] for v in broken}),
            "times": len(broken),
            "text": [f"{text}: {n}" for text, n in counts.items()],
        },
        "pause_entries": entries("entry_in_countdown", "streak"),
        "break_entries": entries("entry_in_break", "break"),
        "urges": sorted(press_time(p, offset) for p in presses or [] if p["kind"] == "urge"),
        "no_stop_sec": sum(max(t["no_stop_sec"] or 0.0 for t in g) for g in groups),
        "no_stop_on": f"in all, {where}" if len(nos) > 1 else "",
        "closed_ms": (view.get("session") or {}).get("closed_ms"),
        "closed_by": (view.get("session") or {}).get("closed_by"),
        "limit_ms": min(a["time_ms"] for a in limits) if limits else None,
        "result": _day_result(view["accounts"]),
    }


# --------------------------------------------------------------------------- the answers


def check(body: Any) -> tuple[dict[str, Any], list[str]]:
    """The answers posted by the page, and the problems. Both answers are optional."""
    body = body if isinstance(body, dict) else {}
    errors = []
    irritation = body.get("irritation")
    if irritation is not None and (
        not isinstance(irritation, int)
        or isinstance(irritation, bool)
        or not IRRITATION[0] <= irritation <= IRRITATION[1]
    ):
        errors.append(f"irritation: a whole number {IRRITATION[0]}-{IRRITATION[1]}, or empty")
        irritation = None
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        errors.append("the line for the next session: text, or empty")
        note = None
    note = " ".join((note or "").split()) or None
    if note is not None and len(note) > NOTE_MAX:
        errors.append(f"the line for the next session: at most {NOTE_MAX} characters")
    return {"irritation": irritation, "note": note}, errors


def checkout_path(data_dir: Path, day: str) -> Path:
    return Path(data_dir) / f"checkout_{day}.jsonl"


def save(data_dir: Path, day: str, answers: dict[str, Any], recv_ms: int) -> dict[str, Any]:
    """Append the answers to the file of `day`, which may be an earlier day than `recv_ms`."""
    row = {
        "type": "checkout",
        "recv_ms": int(recv_ms),
        "irritation": answers["irritation"],
        "note": answers["note"],
    }
    path = checkout_path(data_dir, day)
    with _write_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def read_checkout(path: Path) -> dict[str, Any] | None:
    """The last answers saved for one day, or None. A line that does not check is skipped."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
    except FileNotFoundError:
        return None
    last = None
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("type") != "checkout":
            continue
        recv = row.get("recv_ms")
        answers, errors = check(row)
        if not errors and isinstance(recv, int) and not isinstance(recv, bool):
            last = {"recv_ms": recv, **answers}
    return last


def last_note(data_dir: Path, day: date) -> dict[str, Any] | None:
    """The line the trader left for the next session: from the latest check-out before `day`
    within `LOOKBACK_DAYS`, or None when that check-out has none."""
    for back in range(1, LOOKBACK_DAYS + 1):
        before = day - timedelta(days=back)
        answers = read_checkout(checkout_path(data_dir, before.isoformat()))
        if answers is not None:
            if answers["note"] is None:
                return None
            return {
                "day": before.isoformat(),
                "weekday": before.strftime("%a"),
                "note": answers["note"],
            }
    return None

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

from .breaks import BROKEN_TEXT, breaks
from .files import is_file, open_text
from .session import (
    _day_result,
    _group_copies,
    accounts_text,
    day_results,
    day_summary,
    judged_groups,
    press_time,
    watch_of,
)

IRRITATION = (0, 10)
NOTE_MAX = 200
LOOKBACK_DAYS = 14  # how far back the plan looks for the last check-out
_write_lock = threading.Lock()


# --------------------------------------------------------------------------- the facts


def limit_text(alert: dict[str, Any] | None) -> str:
    """ "4 rule breaks": the limit as its alert names it."""
    return ((alert or {}).get("message") or "").partition(": ")[2]


def closing_limit(
    feed: list[dict] | None, closed_ms: float | None, closed_by: str | None
) -> dict[str, Any] | None:
    """The alert of the limit that closed the day. Only one on rule breaks does (D99), so it need
    not be the first limit reached that day."""
    if closed_by != "limit" or closed_ms is None:
        return None
    hits = [
        a
        for a in feed or []
        if a.get("code") == "daily_limit" and (a.get("data") or {}).get("count") == "breaks"
    ]
    return min(hits, key=lambda a: abs((a.get("time_ms") or 0) - closed_ms), default=None)


def facts(view: dict[str, Any], presses: list[dict] | None, offset: float = 0.0) -> dict[str, Any]:
    """The facts of the day, from its day view. Copies of one entry count as one trade."""
    trades, feed = view["trades"], view["alerts"]
    own = [t for t in trades if not t.get("carried")]  # opened on this day (D62)
    groups = _group_copies(own)
    nos = sorted({t["account"] for t in own})
    everywhere = len(nos) > 1 and all(len(g) == len(nos) for g in groups)
    where = accounts_text(nos, capital=False) if nos else ""
    everyone = len({t["account"] for t in trades})  # with a position held over midnight
    held_on = accounts_text(sorted({t["account"] for t in trades}), capital=False) if trades else ""

    broken = breaks(feed)  # the count of the session screen (D100)
    counts: dict[str, tuple[int, int]] = {}  # rule -> (breaks, how often it fired)
    for b in broken:
        text = BROKEN_TEXT.get(b["code"], b["code"].replace("_", " "))
        n, times = counts.get(text, (0, 0))
        counts[text] = (n + 1, times + b["times"])

    def entries(code: str, *kinds: str) -> list[float]:
        """Entries inside the countdown (the rule's alert) or before "I'm back" (the tag)."""
        hit = {(a.get("account"), a.get("trade_no")) for a in feed or [] if a.get("code") == code}
        return [
            g[0]["entry_ms"]
            for g in groups
            if any(t.get("pause_entry") in kinds or (t["account"], t["trade_no"]) in hit for t in g)
        ]

    limits = [a for a in feed or [] if a.get("code") == "daily_limit" and a.get("time_ms")]
    closes = view.get("session") or {}
    reached = min(limits, key=lambda a: a["time_ms"]) if limits else {}
    closing = closing_limit(feed, closes.get("closed_ms"), closes.get("closed_by"))
    ends = [x for x in (reached.get("time_ms"), closes.get("closed_ms")) if x is not None]
    from .kept import kept, urges_calm

    # the day's time with something to break (D161); `outside`: trades that are not in the count
    watch = watch_of(view) if feed is not None else None
    if watch is not None:
        apart = len(groups) - len(judged_groups(view, feed or []))
        watch = {k: watch[k] for k in ("ever", "day", "when", "head", "where")} | {"outside": apart}
    calm, over = urges_calm(view, presses, offset, view.get("now_ms"))
    return {
        "watch": watch,
        "kept": kept(view, feed, presses, offset, view.get("now_ms")),
        "trades": len(groups),
        "trades_on": f"each on {where}" if everywhere else f"on {where}" if len(nos) > 1 else "",
        "alerts_known": feed is not None,
        "broken": {
            "count": len(broken),
            "text": [
                f"{text}: {n}" + (f" ({times} times)" if times > n else "")
                for text, (n, times) in counts.items()
            ],
        },
        "pause_entries": entries("entry_in_countdown", "streak", "risk"),
        "break_entries": entries("entry_in_break", "break"),
        "loosened": (view.get("settings") or {}).get("loosened") or [],  # not a rule break (D105)
        "urges": sorted(press_time(p, offset) for p in presses or [] if p["kind"] == "urge"),
        "urges_over": over,  # their 10 minutes are over, `urges_calm` of them without an entry
        "urges_calm": calm,
        "no_stop_sec": sum(max(t["no_stop_sec"] or 0.0 for t in g) for g in _group_copies(trades)),
        "no_stop_on": f"in all, {held_on}" if everyone > 1 else "",
        "closed_ms": closes.get("closed_ms"),
        "closed_by": closes.get("closed_by"),
        "closed_limit": limit_text(closing),
        "limit_ms": reached.get("time_ms"),
        "limit_text": limit_text(reached),
        "late_entries": [
            g[0]["entry_ms"] for g in groups if ends and (g[0]["entry_ms"] or 0) > min(ends)
        ],
        "result": _day_result(view["accounts"]),
        # each account by itself (D147), and more than a few in one line (D149)
        "results": day_results(view["accounts"], lowest=True),
        "summary": day_summary(view["accounts"]),
    }


def day_facts(views: list[dict[str, Any]]) -> dict[str, Any]:
    """The facts of the day for the check-out page. `others`: those of the other environment, when
    both were traded that day (D114, `view.day_views`)."""
    first, *others = (
        {"env": v["env"], **facts(v, v["presses"], v["status"]["clock_offset_ms"])} for v in views
    )
    return {"facts": first, "others": others}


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


def report_of(data_dir: Path, day: str) -> str | None:
    """The name of the day's report once it is written."""
    name = f"report_{day}.html"
    return name if is_file(Path(data_dir) / name) else None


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
        with open_text(path) as fh:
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

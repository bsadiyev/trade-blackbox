"""What the list of the reports says about each day: its rule breaks and its check-out (D173).

The breaks are counted from the day's alert file with `breaks.breaks`, the count of the check-out;
the report is a file written once, and an older one may show the count of its time. The state of the
page is asked every 2 s, so a day is read again only when one of its files has changed.
"""

from __future__ import annotations

import csv
from collections import Counter, OrderedDict
from pathlib import Path
from threading import Lock
from typing import Any

from .accounts import ENV_NAMES
from .files import open_text, stat_file

LEVELS = ("pause", "violation", "limit")  # of a rule break, the gravest last
KEPT = 4000  # days of all folders
_kept: OrderedDict[str, tuple[tuple, dict[str, Any]]] = OrderedDict()
_lock = Lock()


def _files(folder: Path, day: str) -> list[Path]:
    names = (f"alerts_{day}.jsonl", f"trades_{day}.csv", f"checkout_{day}.jsonl")
    return [Path(folder) / name for name in names]


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        st = stat_file(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _trades(path: Path) -> Counter | None:
    """The trades of the day by environment ("" in a file from before it was written), or None."""
    try:
        with open_text(path, newline="") as fh:
            return Counter(row.get("env") or "" for row in csv.DictReader(fh))
    except (OSError, ValueError, csv.Error):
        return None


def _read(alerts: Path, trades: Path, checkout: Path) -> dict[str, Any]:
    from .alerts.live import feed, read_alert_rows, rules_view
    from .breaks import breaks, is_break
    from .checkout import read_checkout
    from .watch import kind

    rows = read_alert_rows(alerts) or []
    rules = kind(rules_view(rows)["watch"])  # None: no file, or one that names no rules
    made = _trades(trades)
    told = {r.get("env") for r in rows if r.get("type") == "alert"}
    # a file without the environments belongs to the one that is known, if there is one
    envs = sorted({e for e in (*(made or ()), *told) if e}) or [""]
    out = []
    for env in envs:
        mine = [r for r in rows if r.get("type") != "alert" or r.get("env", env) == env]
        shown = feed(mine)
        count = len(breaks(shown))
        n = None if made is None else made[env] + (made[""] if len(envs) == 1 else 0)
        if len(envs) > 1 and not n and not count:
            continue  # an environment that was only connected
        level = max(
            (a["severity"] for a in shown if is_break(a)), key=LEVELS.index, default=None
        )  # fmt: skip
        out.append(
            {
                "env": ENV_NAMES.get(env, env.capitalize()),
                "trades": n,
                "alerts": rules is not None,
                "rules": rules,
                "breaks": count,
                "level": level,
            }
        )
    if not out:  # several environments, and nothing was done in any
        out = [{"env": "", "trades": 0, "alerts": rules is not None, "rules": rules}]
        out[0] |= {"breaks": 0, "level": None}
    return {"envs": out, "checkout": read_checkout(checkout) is not None}


def day_marks(folder: Path, day: str, today: str | None = None) -> dict[str, Any]:
    """The marks of one day. `envs`: for each environment its `trades` (None: not known), whether
    `alerts` ran, `rules` (`watch.kind`), the number of `breaks` and the `level` of the gravest.
    `checkout`: saved or not. `today`: a day that still goes on says so, its trades table is of the
    last stop, and its check-out is not asked for yet (None)."""
    files = _files(folder, day)
    stamp = tuple(_stamp(f) for f in files)
    key = str(Path(folder) / day)
    with _lock:
        kept = _kept.get(key)
    if kept is None or kept[0] != stamp:
        kept = (stamp, _read(*files))
        with _lock:
            _kept[key] = kept
            while len(_kept) > KEPT:
                _kept.popitem(last=False)
    marks = kept[1]
    if day != today:
        return marks
    envs = [{**e, "trades": e["trades"] or None} for e in marks["envs"]]
    return {"envs": envs, "checkout": marks["checkout"] or None, "today": True}


def report_days(folder: Path, names: list[str], today: str | None = None) -> dict[str, Any]:
    """The marks of the days of these reports, by the name of the report."""
    return {n: day_marks(folder, n[len("report_") : -len(".html")], today) for n in names}


def idle(marks: dict[str, Any]) -> bool:
    """A day without a trade: there is nothing to check out."""
    return all(e["trades"] == 0 and not e["breaks"] for e in marks["envs"])

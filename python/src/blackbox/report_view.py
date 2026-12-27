"""What the day report adds to the day view (D150): every account by itself, and of all of them only
what is not a sum. The page (`web/dashboard.html`) chooses between the two and counts nothing.

Each account carries its own `chronology`, `days` and rule breaks, made by the functions of the
whole day from the rows of that account. An account id is used to find the account in the days
before, and never written.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .breaks import breaks
from .chronology import account_days, chronology, day_ends, limit_set, on_accounts, own_feed
from .day_fact import day_fact
from .many import folded, line, lowest_first
from .session import (
    _closed_line,
    _group_copies,
    _row_key,
    day_summary,
    fmt_times,
    short_text,
    watch_of,
)
from .watch import ever

SESSION = ("trades", "alerts", "closed_ms", "closed_by")  # the rest is of the live screen


def add_report(
    view: dict[str, Any], feed: list[dict] | None, folder: Path, rows: list[dict] | None
) -> None:
    """Complete the view of one environment. `feed`: every alert of it, `rows`: the lines of the
    day's alert file; both None when the alerts did not run."""
    accounts, trades, presses = view["accounts"], view["trades"], view["presses"]
    own = account_days(view, feed, presses)
    ends = day_ends(folder, view["day"], [a["no"] for a in accounts], trades, rows,
                    view["env"].lower())  # fmt: skip
    for a in accounts:
        no = a["no"]
        a["short"] = short_text(no)
        a["chronology"] = own[no]
        a["breaks"] = None if feed is None else len(breaks(own_feed(feed, no)))
        if not ever(watch_of(view)):  # no praise: nothing could be broken that day (D161)
            a["breaks"] = a["breaks"] or None
        a["days"] = ends["days"][no] if ends else []
        a["days_elsewhere"] = ends["others"][no] if ends else 0
        mine = {**view, "accounts": [a], "trades": [t for t in trades if t["account"] == no]}
        a["fact"] = day_fact(mine, own[no], _days_before(view, [a]), rows)
    view["days_missing"] = ends["missing"] if ends else []
    # None: the alerts did not run, so nobody knows whether a limit was reached
    view["limit_set"] = None if rows is None else limit_set(rows)
    several = len(accounts) > 1
    view["chronology"] = whole = chronology(view, feed, presses) if several else None
    view["fact"] = day_fact(view, whole, _days_before(view, accounts), rows) if several else None
    view["day_summary"] = day_summary(accounts)
    view["session"] = {k: view["session"][k] for k in SESSION}
    if several:
        _open_copies(view["session"]["trades"], trades)
        flags = dict.fromkeys(f for t in trades for f in t["incomplete"])
        view["flags"] = [
            {"flag": f, "on": on_accounts([t for t in trades if f in t["incomplete"]])}
            for f in flags
        ]


def _days_before(view: dict[str, Any], accounts: list[dict]) -> int:
    """The recorded days with a closed trade on these accounts before the one of the report."""
    return len({d["day"] for a in accounts for d in a["days"]} - {view["day"]})


def _open_copies(rows: list[dict], trades: list[dict]) -> None:
    """An entry that is out on some accounts and open on others: `partly` has the lines of the
    closed ones, as a closed entry has them, and where it is still open."""
    entries = {_row_key(g[0]): g for g in _group_copies(trades)}
    for row in rows:
        g = entries[row["key"]]
        if len(g) < 2 or not any(t["open"] for t in g):
            row["partly"] = None
            continue
        done = lowest_first(_closed_line(t) for t in g if not t["open"])
        lines = folded(done, fmt_times) or [
            {"who": x["name"], "each": False, **x} for x in map(line, done)
        ]
        unseen = sum(1 for t in g if t["unseen"])
        still = [(sum(1 for t in g if t["open"]) - unseen, "open"), (unseen, "exit not seen")]
        row["partly"] = {
            "lines": lines,
            "text": ", ".join(f"{what} on {n} of {len(g)} accounts" for n, what in still if n),
        }

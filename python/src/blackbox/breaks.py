"""What counts as a broken rule, and how many a day has (D90, D91). One count for the session
screen, the reports and the daily limit on rule breaks (D99), so that they never disagree."""

from __future__ import annotations

from typing import Any

COPY_MS = 5_000  # copies of one entry: same symbol and side, entries within 5 s (approved mock-ups)

# signals that tell the state of the day, not something the trader did: a loss streak, a limit
# or the session's end reached, profit given back, a break. An entry during one of them is a break.
STATE_CODES = frozenset(
    {
        "loss_streak",
        "daily_limit",
        "session_deadline",
        "state_limit",
        "peak_giveback",
        "scheduled_break",
    }
)


def is_break(a: dict) -> bool:
    """A broken rule (D90, D91): an alert of level pause, violation or limit that is not a signal
    of the day's state. A fast re-entry is one; the loss streak's pause itself is not, an entry
    during it is. The session screen, the check-out and the day report count with this."""
    return a.get("severity") in ("pause", "violation", "limit") and a.get("code") not in STATE_CODES


def rule_breaks(feed: list[dict]) -> list[set[tuple[Any, Any]]]:
    """The day's rule breaks (D90), each as the set of (account, trade) it touched. One rule in one
    trade is one break however often it fires; outside a trade every alert is one. An alert of
    level pause, violation or limit counts unless it is a state signal. Copies on several accounts
    within 5 s are one break, as in the check-out (D57)."""
    first: dict[tuple, dict] = {}
    for i, a in enumerate(feed):
        if not is_break(a):
            continue
        no = a.get("trade_no")
        key = (a.get("account"), no, a.get("code") if no is not None else i)
        first.setdefault(key, a)
    groups: list[tuple[str, float, set[tuple[Any, Any]]]] = []  # (code, first time, touched)
    for (acc, no, _), a in sorted(first.items(), key=lambda kv: kv[1].get("time_ms") or 0):
        t = a.get("time_ms") or 0
        for code, at, touched in groups:
            if (
                code == a.get("code")
                and t - at <= COPY_MS
                and all(x != acc for x, _ in touched)
            ):  # fmt: skip
                touched.add((acc, no))
                break
        else:
            groups.append((a.get("code"), t, {(acc, no)}))
    return [touched for _, _, touched in groups]

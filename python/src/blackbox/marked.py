"""The day after a day of violations (stage 10c part B, D56, D57).

A trading day is *marked* when the day before it had an entry after a daily limit, or at least as
many violations as the trader's number in the `after_violations` rule. Every broken rule counts,
each time; copies of one action on several accounts count once, as in the check-out. The count is
read from `alerts_<day before>.jsonl`, so a day without that file marks nothing.

The day before is the previous New York calendar day: the market never closes.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

RULE = "after_violations"
CODE = "entry_on_marked_day"
AFTER_LIMIT = ("entry_over_limit",)  # one of these is enough, whatever the count


def alerts_before(data_dir: Path, day: str) -> Path:
    """The alert file of the day before `day`."""
    prior = date.fromisoformat(day) - timedelta(days=1)
    return Path(data_dir) / f"alerts_{prior.isoformat()}.jsonl"


def mark(data_dir: Path, day: str, threshold: int) -> dict[str, Any] | None:
    """Why `day` is marked, or None."""
    from .alerts.live import feed, read_alert_rows
    from .checkout import violations

    rows = read_alert_rows(alerts_before(data_dir, day)) or []
    broken = violations(
        feed(rows, everything=True), marked=True
    )  # also rules not shown on the dashboard
    after_limit = any(v["code"] in AFTER_LIMIT for v in broken)
    if not after_limit and len(broken) < max(1, threshold):
        return None
    prior = date.fromisoformat(day) - timedelta(days=1)
    return {
        "day": prior.isoformat(),
        "weekday": prior.strftime("%a"),
        "violations": len(broken),
        "after_limit": after_limit,
        "last_ms": max(v["time_ms"] for v in broken),
    }


def reason(m: dict[str, Any]) -> str:
    """What happened the day before, in words: "your rules were broken 4 times"."""
    n = m.get("violations") or 0
    if m.get("after_limit") and n <= 1:
        return "an entry after the daily limit"
    times = "once" if n == 1 else f"{n} times"
    among = ", an entry after the daily limit among them" if m.get("after_limit") else ""
    return f"your rules were broken {times}{among}"


def consequence(action: str | None) -> str:
    """What the trader's setting does with an entry on the marked day."""
    if action == "alert":
        return "an entry today on any account is reported"
    if action == "message":
        return "an entry today on any account is reported, your second recipient gets a message"
    return "a reminder: an entry is not reported"

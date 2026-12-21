"""The day after a day of violations (stage 10c part B, D56, D57).

A trading day is *marked* when the day before it had an entry after a daily limit, or at least as
many rule breaks as the trader's number in the `after_violations` rule: the count of the session
screen (`breaks.breaks`, D100), with the rules not shown on the dashboard. The count is read from
`alerts_<day before>.jsonl`, so a day without that file marks nothing.

The day before is the previous New York calendar day: the market never closes.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .breaks import breaks

RULE = "after_violations"
CODE = "entry_on_marked_day"
AFTER_LIMIT = ("entry_over_limit",)  # one of these is enough, whatever the count


def alerts_before(data_dir: Path, day: str) -> Path:
    """The alert file of the day before `day`."""
    prior = date.fromisoformat(day) - timedelta(days=1)
    return Path(data_dir) / f"alerts_{prior.isoformat()}.jsonl"


def mark(data_dir: Path, day: str, threshold: int, env: str = "") -> dict[str, Any] | None:
    """Why `day` is marked in `env`, or None. A day of violations in the sandbox marks nothing on a
    live account (D114). Without `env`, the first environment that marks the day. An alert without
    an environment, written before D114, counts in every one."""
    from .alerts.live import feed, read_alert_rows

    rows = read_alert_rows(alerts_before(data_dir, day)) or []
    if not env:
        envs = sorted({r["env"] for r in rows if r.get("env")})
        if envs:
            return next((m for e in envs if (m := mark(data_dir, day, threshold, e))), None)
    rows = [r for r in rows if r.get("type") != "alert" or r.get("env", env) == env]
    broken = breaks(feed(rows, everything=True))  # also rules not shown on the dashboard
    after_limit = any(v["code"] in AFTER_LIMIT for v in broken)
    if not after_limit and len(broken) < max(1, threshold):
        return None
    prior = date.fromisoformat(day) - timedelta(days=1)
    return {
        "day": prior.isoformat(),
        "weekday": prior.strftime("%a"),
        "violations": len(broken),
        "after_limit": after_limit,
        "last_ms": max(v["last_ms"] for v in broken),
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

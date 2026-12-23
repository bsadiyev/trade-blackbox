"""What counts as a broken rule, and how many a day has (D90, D91). One count for the session
screen, the check-out, the reports, the day after a day of violations and the daily limit on rule
breaks (D99, D100), so that they never disagree."""

from __future__ import annotations

from typing import Any

COPY_MS = 5_000  # copies of one entry: same symbol and side, entries within 5 s (approved mock-ups)

# signals that tell the state of the day, not something the trader did: a loss streak, the pause
# after a trade above the base risk (the risk itself was the break), a limit or the session's end
# reached, profit given back, a break. An entry during one of them is a break. An entry without a
# day plan is a reminder to plan, not a rule broken (D133).
STATE_CODES = frozenset(
    {
        "loss_streak",
        "risk_pause",
        "daily_limit",
        "session_deadline",
        "state_limit",
        "peak_giveback",
        "scheduled_break",
        "no_plan",
    }
)

# an order that added to a position when the day was over: closed, or past a limit of the day (D133)
ADD_CODES = ("add_after_close", "add_over_limit", "add_after_deadline", "add_after_state_limit")

# alerts that hold the pause screen with its countdown
PAUSE_CODES = ("loss_streak", "risk_pause", "scheduled_break")

# One dictionary for every screen (D138). A level is a color and a shape, and these are its names;
# the files, the console and the raw log keep the short ones.
LEVEL_WORDS = {
    "info": "Quiet note",
    "pause": "Amber alert",
    "violation": "Red alert",
    "limit": "Limit",
}

BROKEN_TEXT = {  # what an alert is about, in words
    "entry_in_countdown": "entry during a pause",
    "entry_in_break": "entry during a break",
    "entry_over_limit": "entry over a daily limit",
    "add_over_limit": "add over a daily limit",
    "entry_after_deadline": "entry after the session deadline",
    "add_after_deadline": "add after the session deadline",
    "entry_after_state_limit": "entry after the state counter's limit",
    "add_after_state_limit": "add after the state counter's limit",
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
    "no_plan": "entry without a day plan",
}


def is_break(a: dict) -> bool:
    """A broken rule (D90, D91): an alert of level pause, violation or limit that is not a signal
    of the day's state. A fast re-entry is one; the loss streak's pause itself is not, an entry
    during it is. The session screen, the check-out and the day report count with this."""
    return a.get("severity") in ("pause", "violation", "limit") and a.get("code") not in STATE_CODES


def alert_word(a: dict) -> str:
    """The word before an alert on every screen (D138): what it is. "Rule break" is what the day
    counts, "Pause" has a countdown, at a "Limit" the day is over. How loud it is, its level, is the
    color and the shape beside the word, and the word itself when it is none of these."""
    code, level = a.get("code"), a.get("severity")
    if code == "no_plan":  # nothing is paused or broken (D133)
        return "Reminder"
    if is_break(a):
        return "Rule break"
    if level == "pause" and code in PAUSE_CODES:
        return "Pause"
    return LEVEL_WORDS.get(level or "", LEVEL_WORDS["info"])


def alert_label(a: dict) -> str:
    """The word and what the alert is about: "Rule break · fast re-entry after a loss"."""
    code = a.get("code") or ""
    return f"{alert_word(a)} · {BROKEN_TEXT.get(code) or code.replace('_', ' ')}"


def breaks(feed: list[dict] | None) -> list[dict[str, Any]]:
    """The day's rule breaks (D90), by the time of their first alert. One rule in one trade is one
    break however often it fires; outside a trade every alert is one. An alert of level pause,
    violation or limit counts unless it is a state signal. Copies on several accounts within 5 s
    are one break. Each is its `code`, `time_ms` (first alert), `last_ms`, `touched` (the set of
    (account, trade)) and `times`: how often it fired, on the account where it fired most."""
    fired: dict[tuple, list[dict]] = {}
    for i, a in enumerate(feed or []):
        if is_break(a):
            no = a.get("trade_no")
            key = (a.get("account"), no, a.get("code") if no is not None else i)
            fired.setdefault(key, []).append(a)
    out: list[dict[str, Any]] = []
    for (acc, no, _), alerts in sorted(fired.items(), key=lambda kv: kv[1][0].get("time_ms") or 0):
        code, t = alerts[0].get("code") or "", alerts[0].get("time_ms") or 0
        last = max(a.get("time_ms") or 0 for a in alerts)
        for b in out:
            if (
                b["code"] == code
                and t - b["time_ms"] <= COPY_MS
                and all(x != acc for x, _ in b["touched"])
            ):  # fmt: skip
                b["touched"].add((acc, no))
                b["times"] = max(b["times"], len(alerts))
                b["last_ms"] = max(b["last_ms"], last)
                break
        else:
            touched = {(acc, no)}
            out.append(
                {"code": code, "time_ms": t, "last_ms": last, "touched": touched}
                | {"times": len(alerts)}
            )
    return out


def rule_breaks(feed: list[dict] | None) -> list[set[tuple[Any, Any]]]:
    """The day's rule breaks, each as the set of (account, trade) it touched."""
    return [b["touched"] for b in breaks(feed)]


def by_rules(groups: list[list[dict]], feed: list[dict]) -> tuple[int, int]:
    """(trades by the rules, trades that count). One whose entry nobody recorded counts only when
    a rule reported it: nobody knows how it was opened (D119)."""
    broken = {x for touched in rule_breaks(feed) for x in touched}
    hit = [any((t["account"], t["trade_no"]) in broken for t in g) for g in groups]
    clean = sum(
        1 for g, h in zip(groups, hit, strict=True)
        if not h and all(t.get("entry_known", True) for t in g)
    )  # fmt: skip
    return clean, clean + sum(hit)

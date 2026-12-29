"""What counts as a broken rule, and how many a day has (D90, D91). One count for the session
screen, the check-out, the reports, the day after a day of violations and the daily limit on rule
breaks (D99, D100), so that they never disagree."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

COPY_MS = 5_000  # copies of one entry: same symbol and side, entries within 5 s (approved mock-ups)

# signals that tell the state of the day, not something the trader did: a loss streak, the pause
# after a trade above the usual risk (the risk itself was the break), a limit or the session's end
# reached, profit given back, a good day's mark, a break. An entry during one of them is a break. An
# entry without a day plan is a reminder to plan, not a rule broken (D133), and an alert about an
# order placed when no entry is allowed is one that it can still fill (D186).
STATE_CODES = frozenset(
    {
        "loss_streak",
        "risk_pause",
        "daily_limit",
        "session_deadline",
        "state_limit",
        "peak_giveback",
        "risk_zone",
        "scheduled_break",
        "no_plan",
        "firm_limit",
        "resting_order",
    }
)

# an order that added to a position when the day was over: closed, or past a limit of the day (D133)
ADD_CODES = ("add_after_close", "add_over_limit", "add_after_deadline", "add_after_state_limit")

# alerts that hold the pause screen with its countdown
PAUSE_CODES = ("loss_streak", "risk_pause", "scheduled_break")

# something to see to that is no rule break: a day without its plan, an order that can still fill
REMINDERS = ("no_plan", "resting_order")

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
    "entry_after_state_limit": "entry after too many alerts",
    "add_after_state_limit": "add after too many alerts",
    "entry_after_close": "entry after you ended the day",
    "add_after_close": "add after the day ended",
    "entry_on_marked_day": "entry on a marked day",
    "no_stop": "no stop",
    "stop_late": "late stop",
    "stop_widened": "stop moved away",
    "size_increase": "size increase",
    "size_vs_base": "above your usual risk",
    "fast_reentry": "fast re-entry after a loss",
    "tilt_burst": "burst of entries",
    "same_side_chain": "same side again at a worse price",
    "add_to_loser": "add to a losing position",
    "outside_hours": "entry outside trading hours",
    "cross_account": "entry on another account during a pause or a limit",
    "warmup": "entry during the warm-up",
    "no_plan": "entry without a day plan",
    "firm_limit": "the firm's daily loss limit",
    "resting_order": "an order can still fill",
}


# a burst is of entries or of losses, and its message says which (D208)
_BURST_LOSS = re.compile(r"^(?:a )?loss of ([\d.]+ R) within ([\d.]+ min)$", re.IGNORECASE)


def burst_loss(message: str | None) -> tuple[str, str] | None:
    """("3.3 R", "10 min") when `tilt_burst` reported a loss, None when it reported entries."""
    m = _BURST_LOSS.match(message or "")
    return (m[1], m[2]) if m else None


def broken_text(a: dict) -> str:
    """What an alert is about, in words: the same on every screen."""
    code = a.get("code") or ""
    if code == "tilt_burst" and (loss := burst_loss(a.get("message"))):
        return f"loss of {loss[0]} in {loss[1]}"
    return BROKEN_TEXT.get(code) or code.replace("_", " ")


def is_break(a: dict) -> bool:
    """A broken rule (D90, D91): an alert of level pause, violation or limit that is not a signal
    of the day's state. A fast re-entry is one; the loss streak's pause itself is not, an entry
    during it is. The session screen, the check-out and the day report count with this."""
    return a.get("severity") in ("pause", "violation", "limit") and a.get("code") not in STATE_CODES


def holds_pause(a: dict) -> bool:
    """Whether an alert starts a pause with its countdown on the screen: one that the trader made a
    quiet note stays a line in the list (D169)."""
    return a.get("code") in PAUSE_CODES and a.get("severity") != "info"


def works(template: str, p: dict) -> bool:
    """Whether a rule that is on has the number it needs: the usual risk may be left out."""
    if template == "size_vs_base":
        return (p.get("base_usd") or 0) > 0
    if template == "tilt_burst":
        return bool(p.get("entries") or p.get("loss_r"))
    return True


def rules_on(rules: Iterable[tuple[str, dict]]) -> int:
    """How many rules, given as (template, settings), are on, without the one that is always on."""
    from .alerts.engine import TEMPLATES

    return sum(
        1 for name, p in rules
        if p.get("enabled") and name in TEMPLATES and not TEMPLATES[name].always and works(name, p)
    )  # fmt: skip


def follows(template: str, p: dict) -> bool:
    """A rule that reports only what others bring about: their alerts, breaks, pauses or limits."""
    if template == "after_violations":
        return p.get("action") != "reminder"
    return template in ("cross_account", "state_counter") or p.get("count") == "breaks"


def speaking(on: Iterable[tuple[str, dict]], marked: bool = False) -> list[tuple[str, dict]]:
    """Of the rules that are on, given as (template, settings), those that can report anything
    today: one that follows others needs one of them on. `marked`: the day follows a day of rule
    breaks. A rule that is always on is left out: "Entry after you ended the day" is the trader's
    own word, and the firm's limit after midnight is a note."""
    from .alerts.engine import TEMPLATES

    on = [
        (name, p) for name, p in on
        if name in TEMPLATES and not TEMPLATES[name].always and p.get("action") != "reminder"
    ]  # fmt: skip
    out = [(name, p) for name, p in on if works(name, p) and not follows(name, p)]
    codes = {code for name, _ in out for code in TEMPLATES[name].codes}
    counters = [
        (name, p) for name, p in on
        if name == "state_counter" and not codes.isdisjoint(p.get("counts") or ())
    ]  # fmt: skip
    # a pause of a rule that is no quiet note, or a limit, holds on every account
    holds = any(
        name in ("daily_limit", "session_deadline")
        or (name in ("loss_streak", "size_vs_base", "scheduled_break") and _loud(p))
        or (name == "state_counter" and p.get("severity") == "limit")
        for name, p in out + counters
    )
    for name, p in on:
        if name == "daily_limit" and follows(name, p):
            out.append((name, p))  # an entry after the trader ended the day counts for it as well
        elif (name == "cross_account" and holds) or (
            name == "after_violations" and follows(name, p) and marked
        ):
            out.append((name, p))
    return out + counters


def _loud(p: dict) -> bool:
    return p.get("severity") != "info"


def can_break(on: Iterable[tuple[str, dict]], marked: bool = False) -> bool:
    """Whether any of the rules that are on, given as (template, settings), can report a broken rule
    (D161): the question `is_break` answers about an alert. A quiet note, a reminder or a risk rule
    without the usual risk cannot, nor can a limit on rule breaks by itself. See `speaking`."""

    def can(name: str, p: dict) -> bool:
        if name == "daily_limit":  # an entry after a limit is a break, however loud the limit is
            return not follows(name, p)
        if name == "state_counter":
            return p.get("severity") == "limit"
        if name == "session_deadline":
            return True
        return _loud(p) and name not in ("no_plan", "peak_giveback", "risk_zone")

    return any(can(name, p) for name, p in speaking(on, marked))


def alert_word(a: dict) -> str:
    """The word before an alert on every screen (D138): what it is. "Rule break" is what the day
    counts, "Pause" has a countdown, at a "Limit" the day is over. How loud it is, its level, is the
    color and the shape beside the word, and the word itself when it is none of these."""
    code, level = a.get("code"), a.get("severity")
    if code in REMINDERS:  # nothing is paused or broken (D133, D186)
        return "Reminder"
    if is_break(a):
        return "Rule break"
    if level == "pause" and code in PAUSE_CODES:
        return "Pause"
    return LEVEL_WORDS.get(level or "", LEVEL_WORDS["info"])


def alert_label(a: dict) -> str:
    """The word and what the alert is about: "Rule break · fast re-entry after a loss"."""
    return f"{alert_word(a)} · {broken_text(a)}"


def copy_of(a: dict, b: dict) -> bool:
    """Whether two alerts can be about copies of one entry: one rule, one market, one side. A day
    recorded before the alerts named their side (D169) goes by the market."""
    sides = {a.get("side"), b.get("side")} - {None}
    return (a.get("code"), a.get("symbol")) == (b.get("code"), b.get("symbol")) and len(sides) < 2


class _Breaks:
    """Rule breaks put together one after another, by the time of their first alert."""

    def __init__(self) -> None:
        self.out: list[dict[str, Any]] = []
        self._recent: dict[tuple, list[tuple[dict, dict]]] = {}  # by rule and market: alert, break

    def place(self, alerts: list[dict]) -> None:
        """The alerts of one rule in one trade: a break, or a copy of one within `COPY_MS`."""
        a, account = alerts[0], alerts[0].get("account")
        t = a.get("time_ms") or 0
        last = max(x.get("time_ms") or 0 for x in alerts)
        where = (a.get("code"), a.get("symbol"))
        near = [x for x in self._recent.get(where, ()) if t - x[1]["time_ms"] <= COPY_MS]
        self._recent[where] = near
        for first, b in near:
            if copy_of(first, a) and all(x != account for x, _ in b["touched"]):
                b["touched"].add((account, a.get("trade_no")))
                b["times"] = max(b["times"], len(alerts))
                b["last_ms"] = max(b["last_ms"], last)
                return
        b = {"code": a.get("code") or "", "text": broken_text(a), "time_ms": t, "last_ms": last}
        b |= {"touched": {(account, a.get("trade_no"))}, "times": len(alerts)}
        near.append((a, b))
        self.out.append(b)


class BreakCount:
    """How many rule breaks the day has, counted while the alerts come: the number of `breaks`,
    without going through the whole day at every alert (D169)."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.count = 0
        self._breaks = _Breaks()
        self._first: dict[tuple, float] = {}  # rule and trade -> its first alert
        self._latest = float("-inf")

    def add(self, a: dict) -> None:
        if not is_break(a):
            return
        self.rows.append(a)
        t, no = a.get("time_ms") or 0, a.get("trade_no")
        key = (a.get("account"), no, a.get("code")) if no is not None else (len(self.rows),)
        if t >= self._first.get(key, self._latest):
            if key in self._first:
                return  # the same rule in the same trade again
            self._breaks.place([a])
        else:  # learned later than what came after it: the order of the day decides (D156)
            self._breaks = _in_order(self.rows)
        self._first[key] = min(t, self._first.get(key, t))
        self._latest = max(self._latest, t)
        self.count = len(self._breaks.out)


def breaks(feed: list[dict] | None) -> list[dict[str, Any]]:
    """The day's rule breaks (D90), by the time of their first alert. One rule in one trade is one
    break however often it fires; outside a trade every alert is one. An alert of level pause,
    violation or limit counts unless it is a state signal. Copies of one entry, the same market and
    side on several accounts within 5 s, are one break (D169). Each is its `code`, `text` (what was
    broken, in words), `time_ms` (first alert), `last_ms`, `touched` (the set of (account, trade))
    and `times`: how often it fired, on the account where it fired most."""
    return _in_order(feed).out


def _in_order(feed: list[dict] | None) -> _Breaks:
    fired: dict[tuple, list[dict]] = {}
    for i, a in enumerate(feed or []):
        if is_break(a):
            no = a.get("trade_no")
            key = (a.get("account"), no, a.get("code") if no is not None else i)
            fired.setdefault(key, []).append(a)
    out = _Breaks()
    for alerts in fired.values():
        alerts.sort(key=lambda a: a.get("time_ms") or 0)
    for alerts in sorted(fired.values(), key=lambda alerts: alerts[0].get("time_ms") or 0):
        out.place(alerts)
    return out


def gravest(alerts: Iterable[dict]) -> str:
    """The gravest level among rule breaks, for the shape beside what they are about (D184)."""
    levels = {a.get("severity") for a in alerts}
    return next((lv for lv in ("limit", "violation") if lv in levels), "pause")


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

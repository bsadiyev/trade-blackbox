"""When a day had something to break, and what the screens say when it had not (D161).

A count of rule breaks speaks only of the time in which a rule could be broken: "no rule breaks" on
a day without a rule is no praise, and a trade made before the first rule was on is neither within
the rules nor outside them. `watched` reads the times from the rules of the day in the order they
took effect, a past day by the rules written in its own alert file; `said` puts them in words.
A day whose alert file names no rules is not known, and is shown as before: every function here
takes None for it.
"""

from __future__ import annotations

from typing import Any

from .breaks import can_break, follows, works
from .sessions import ny_time

UNSET = "Usual risk is not set, so nothing tells you when a trade risks more than usual."
# the rules whose alert is a sign that the day turns (`chronology.SIGNS`), as the report words it
SIGN_WORDS = {
    "fast_reentry": "fast re-entry",
    "size_increase": "size increase",
    "size_vs_base": "trade above your usual risk",
}


def rules_on(rules: dict[str, dict]) -> list[tuple[str, dict]]:
    """The rules of a config line that are on, as (template, settings), without those that are
    always on."""
    from .alerts.engine import TEMPLATES

    always = {name for name, rule in TEMPLATES.items() if rule.always}
    found = [(r.get("template") or "", r.get("params") or {}) for r in rules.values()]
    return [(name, p) for name, p in found if p.get("enabled", True) and name not in always]


def watched(
    steps: list[tuple[float | None, dict[str, dict]]], marked: bool = False
) -> dict[str, Any] | None:
    """The day from its rules, each set with the PC time it took effect (None: from the start).
    `spans`: from when until when something could be broken; None is the start or no end."""
    if not steps:
        return None
    spans: list[list[float | None]] = []
    now, signs, last, day = False, [], [], []
    for at, rules in steps:
        last = rules_on(rules)
        day += last
        can = can_break(last, marked)
        if can and not now:
            spans.append([at, None])
        elif now and not can:
            spans[-1][1] = at
        now = can
        on = {name for name, p in last if works(name, p)}
        signs += [w for name, w in SIGN_WORDS.items() if name in on and w not in signs]

    def state(on: list[tuple[str, dict]]) -> dict[str, bool]:
        """What the words about these rules need."""
        return {
            "none": not on,
            "unset": any(name == "size_vs_base" and not works(name, p) for name, p in on),
            "only_risk": bool(on) and not any(works(n, p) or n != "size_vs_base" for n, p in on),
            "waits": any(
                follows(name, p) and (p.get("severity") != "info" or name == "daily_limit")
                for name, p in on
            ),
        }

    return {"spans": spans, "now": now, "signs": signs, "last": state(last), "day": state(day)}


def said(w: dict[str, Any] | None, offset: float) -> dict[str, Any] | None:
    """`watched` for the screens, in the exchange's time. `now`: something can be broken; `ever`:
    it could at some time of the day. `when`: the time beside a count of a part of the day, None
    for a whole one, `head` and `where` the same as a sentence. `day`: why the day had nothing to
    break; `reason`: why nothing can be broken now. `unset`: the risk rule is on, the sum is not."""
    if w is None:
        return None
    spans = [[None if ms is None else ms + offset for ms in span] for span in w["spans"]]
    when = head = where = None
    if len(spans) > 1:
        when, where = "while your rules were on", "outside that time"
        head = "Your rules were on for a part of the day."
    elif spans and spans != [[None, None]]:
        start, end = (None if ms is None else ny_time(ms) for ms in spans[0])
        if end is None:
            when, head, where = f"since {start}", f"from {start}", "before that"
        elif start is None:
            when, head, where = f"until {end}", f"until {end}", "after that"
        elif start == end:
            when, head, where = f"at {start}", f"only for a moment at {start}", "outside that time"
        else:
            when, head, where = f"{start} to {end}", f"from {start} to {end}", "outside that time"
        head = f"Your rules were on {head}."
    return {
        "spans": spans,
        "now": w["now"],
        "ever": bool(spans),
        "when": when,
        "head": head,
        "where": where,
        "signs": w["signs"],
        "unset": w["last"]["unset"],
        "day": None if spans else _day_words(w["day"]),
        "reason": None if w["now"] else _reason(w["last"], spans[-1][1] if spans else None),
    }


def _day_words(on: dict[str, bool]) -> str:
    if on["none"]:
        return "No rule was on this day."
    if on["only_risk"]:
        return "Usual risk was not set, so your only rule could not work."
    if on["waits"]:
        return "The rules that were on this day depended on others that were off."
    unset = ", and usual risk was not set" * on["unset"]
    return f"Only notes and reminders were on this day{unset}."


def _reason(on: dict[str, bool], since: float | None) -> str:
    """`since`: when the last rule that could be broken was turned off, if one was on today."""
    if on["only_risk"]:
        return UNSET
    now = " now" * (since is not None)  # what counted before that stays
    if on["waits"]:
        return (
            "The rules that are on depend on others that are off, so nothing counts as a rule "
            f"break{now}."
        )
    if since is not None:
        who = "No rule has" if on["none"] else "Only notes and reminders have"
        return f"{who} been on since {ny_time(since)}, so nothing counts as a rule break now."
    who = "No rule is" if on["none"] else "Only notes and reminders are"
    return f"{who} on, so nothing counts as a rule break."


def kind(w: dict[str, Any] | None) -> str | None:
    """`watched` in one word, for a list of days: "day" and "part" had something to break; "none",
    "unset", "waits" and "notes" had not, for the reasons `_day_words` tells. None: not known."""
    if w is None:
        return None
    if w["spans"]:
        return "day" if w["spans"] == [[None, None]] else "part"
    words = {"none": "none", "only_risk": "unset", "waits": "waits"}
    return next((word for why, word in words.items() if w["day"][why]), "notes")


def ever(w: dict[str, Any] | None) -> bool:
    """Whether the day had anything to break."""
    return w is None or w["ever"]


def inside(w: dict[str, Any] | None, ms: float) -> bool:
    """Whether something could be broken at `ms`."""
    if w is None:
        return True
    return any((a is None or ms >= a) and (b is None or ms < b) for a, b in w["spans"])

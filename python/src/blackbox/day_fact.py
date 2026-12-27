"""The day fact (D183): one sentence at the top of the day report about how the trader traded that
day, with the number of cases behind it. No judgement and no rule needed: it is counted from the
trades of the day, and the outcome of a trade is the one of the alerts.

Which fact it is depends on the turn, not on the result: each day asks the next of five questions.
A day without an answer asks another one. A rule made looser soon after a loss comes first.

A fact is `{"key", "text", "note", "time_ms"}`. `{t}` in the text is where the page puts `time_ms`
as a time of day, in New York or on the trader's clock.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, field
from statistics import median
from typing import Any

from .alerts.rules import FastReentry
from .alerts.words import change_what
from .chronology import UNSURE
from .days import in_words
from .session import _about, _group_copies

ENOUGH = 3  # with fewer cases the cases themselves; two sides are compared from three on each
CHANGE_MS = 10 * 60_000  # a rule made looser this soon after a loss is a fact of the day
STOP_SEC = 60
# without an answer not the next question, which is tomorrow's anyway: so it rarely comes twice
IN_TURN = (0, 3, 2, 1, 4)


@dataclass
class _Next:
    """The first entry after an exit. `kind`: what was closed, "loss" or "other"; "one action" for
    an entry within the first seconds after a loss, which the alerts do not call a new one."""

    kind: str
    sec: float
    closed: dict[str, Any]
    trade: dict[str, Any]


@dataclass
class _Day:
    view: dict[str, Any]
    chronology: dict[str, Any] | None
    one_action_sec: float
    groups: list[list[dict]] = field(init=False)  # the entries of the day, copies together
    after: list[_Next] = field(init=False)

    def __post_init__(self) -> None:
        # one held over midnight, or whose entry was not recorded, was not opened by this day
        own = [t for t in self.view["trades"] if not t["carried"] and t["entry_known"]]
        self.groups = _group_copies(own)
        self.after = _after_exits(own, self.groups, self.one_action_sec)

    @property
    def one_account(self) -> bool:
        return len(self.view["accounts"]) == 1

    @property
    def copied(self) -> str:
        """The accounts under the line count each copy, the fact does not."""
        return "A copied entry counts once." if any(len(g) > 1 for g in self.groups) else ""

    def entries(self, kind: str) -> list[_Next]:
        return [x for x in self.after if x.kind == kind]


def day_fact(
    view: dict[str, Any],
    chronology: dict[str, Any] | None,
    before: int,
    rows: list[dict] | None,
) -> dict[str, Any] | None:
    """The fact of `view`, one account or all of them; None when no question has an answer.
    `before`: how many days with trades were recorded before this one; `rows`: the lines of the
    day's alert file."""
    looser = _made_looser(view)
    if looser:
        return looser
    day = _Day(view, chronology, one_action_sec(rows))
    turns = ((before + step) % len(QUESTIONS) for step in IN_TURN)
    return next((answer for turn in turns if (answer := QUESTIONS[turn](day))), None)


def one_action_sec(rows: Iterable[dict] | None) -> float:
    """An entry sooner than this after an exit is one action with it, as `fast_reentry` has it."""
    sec = next(p.default for p in FastReentry.params if p.name == "min_sec")
    for row in rows or []:
        if row.get("type") in ("config", "settings"):
            rule = (row.get("rules") or {}).get(FastReentry.template) or {}
            sec = (rule.get("params") or {}).get("min_sec", sec)
    return sec


def _after_exits(own: list[dict], groups: list[list[dict]], one_action: float) -> list[_Next]:
    """The first entry after every exit, each account by itself, copies of one entry once: of them
    the one after a loss, when an account had one."""
    found: dict[int, _Next] = {}
    for no in {t["account"] for t in own}:
        mine = [t for t in own if t["account"] == no]
        closed = sorted((t for t in mine if t["exit_ms"] is not None), key=lambda t: t["exit_ms"])
        exits = [t["exit_ms"] for t in closed]
        used = None
        for t in sorted(mine, key=lambda t: t["entry_ms"]):
            last = bisect_right(exits, t["entry_ms"])
            if not last or exits[last - 1] == used:
                continue
            end = exits[last - 1]
            used = end  # also by one within the first seconds: the entry after it is a later one
            kinds = {x["outcome"] for x in closed[:last] if x["exit_ms"] == end}
            if "unknown" in kinds:
                continue
            sec = (t["entry_ms"] - end) / 1000
            kind = "loss" if kinds == {"loss"} else "other"
            if sec < one_action or not sec:  # not even a second: a reversal in one order
                if kind == "other":
                    continue
                kind = "one action"
            found[id(t)] = _Next(kind, sec, closed[last - 1], t)
    out = []
    for g in groups:
        copies = [found[id(t)] for t in g if id(t) in found]
        if copies:
            order = ("loss", "one action", "other")
            out.append(min(copies, key=lambda x: order.index(x.kind)))
    return out


def _fact(key: str, text: str, *note: str, time_ms: float | None = None) -> dict[str, Any]:
    return {"key": key, "text": text, "note": " ".join(filter(None, note)), "time_ms": time_ms}


def _sure(t: dict) -> bool:
    return not UNSURE & set(t["incomplete"])


# --------------------------------------------------------------------------- the five questions


def _after_loss(day: _Day) -> dict[str, Any] | None:
    """How soon after a loss came the next entry?"""
    loss, other = ([x.sec for x in day.entries(kind)] for kind in ("loss", "other"))
    n = len(loss)
    if not n:
        return None
    notes = (_not_counted(day), day.copied)
    if n < ENOUGH:
        when = " and ".join(f"in {in_words(sec)}" for sec in loss)
        times = "once," if n == 1 else "twice:"
        return _fact("after_loss", f"After a loss you entered again {times} {when}.", *notes)
    text = f"After a loss you entered again in {in_words(median(loss))}"
    if len(other) < ENOUGH:
        return _fact("after_loss", f"{text}.", f"Median of {n} entries after a loss.", *notes)
    return _fact(
        "after_loss",
        f"{text}, after other trades in {in_words(median(other))}.",
        f"Median of {n} entries after a loss and {len(other)} after other trades.",
        *notes,
    )


def _not_counted(day: _Day) -> str:
    """The entries after a loss that are not in the count: the trades below show them."""
    quick = [x.sec for x in day.entries("one action")]
    if len(quick) > 1:
        return (
            f"{len(quick)} more entries came within {day.one_action_sec:g} s of a loss and count"
            " as one action with the exit."
        )
    if not quick:
        return ""
    when = f"{in_words(quick[0])} after a loss" if round(quick[0]) else "within 1 s of a loss"
    return f"One more entry came {when} and counts as one action with the exit."


def _risk(day: _Day) -> dict[str, Any] | None:
    """How much was risked after a loss? The largest risk at the stop of a trade, as the tile "Max
    risk at stop" has it. Money, so of one account only."""
    if not day.one_account:
        return None

    def risk(t: dict) -> float | None:
        return t["risk_usd_max"] if (t["risk_usd_max"] or 0) > 0 and _sure(t) else None

    loss = [(risk(x.closed), risk(x.trade)) for x in day.entries("loss")]
    if len(loss) < ENOUGH:
        if not loss or not all(a and b for a, b in loss):
            return None
        way = ", then ".join(f"{_about(a)} → {_about(b)}" for a, b in loss)
        return _fact(
            "risk",
            f"After a loss your risk went {way}.",
            "Max risk at stop, of the trade that was lost and of the next one.",
        )
    after = [b for _, b in loss if b]
    if len(after) < ENOUGH:
        return None
    first = [g[0] for g in day.groups[:1]]
    rest = [r for t in [*first, *(x.trade for x in day.entries("other"))] if (r := risk(t))]
    text = f"After a loss you risked {_about(median(after))}"
    if len(rest) < ENOUGH:
        return _fact(
            "risk", f"{text}.", f"Median of {len(after)} trades after a loss. Max risk at stop."
        )
    return _fact(
        "risk",
        f"{text}, on your other trades {_about(median(rest))}.",
        f"Median of {len(after)} trades after a loss and {len(rest)} others. Max risk at stop.",
    )


def _held(day: _Day) -> dict[str, Any] | None:
    """How long were winning and losing trades held?"""
    by: dict[str, list[float]] = {"win": [], "loss": []}
    for g in day.groups:
        # one that is open or was interrupted is neither; copies that ended apart are not one case
        known = [t for t in g if t["outcome"] in by]
        if len({t["outcome"] for t in known}) == 1:
            t = known[0]
            by[t["outcome"]].append((t["exit_ms"] - t["entry_ms"]) / 1000)
    win, loss = by["win"], by["loss"]
    if min(len(win), len(loss)) < ENOUGH:
        return None
    return _fact(
        "held",
        f"You held winning trades for {in_words(median(win))}"
        f" and losing ones for {in_words(median(loss))}.",
        f"Median of {len(win)} winning trades and {len(loss)} losing ones.",
        day.copied,
    )


def _peak(day: _Day) -> dict[str, Any] | None:
    """What came after the peak of the day? Of one account: several together have no peak."""
    c = day.chronology
    if c is None or not day.one_account or c["flagged"] or c["open"] or c["trades"] < 2:
        return None
    if (c["peak"] or 0) <= 0:
        return None
    at = next(p["time_ms"] for p in c["path"] if p["result"] == c["peak"])
    more = sum(1 for ms in c["entries"] if ms > at)
    if more:
        return _fact(
            "peak",
            "The peak of the day came at {t}. After it you opened"
            f" {more} more trade{'s' * (more != 1)}.",
            f"Of {c['trades']} trades that day.",
            time_ms=at,
        )
    if at != c["path"][-1]["time_ms"]:
        return None  # what closed after the peak had been opened before it
    return _fact("peak", "The peak of the day came with your last trade, at {t}.", time_ms=at)


def _stop(day: _Day) -> dict[str, Any] | None:
    """How often was there a stop within a minute? Silent when "Kept" has it already."""
    if any(k["key"] == "stop" for k in (day.chronology or {}).get("kept") or []):
        return None
    now = day.view["now_ms"]

    def had_time(t: dict) -> bool:
        """Open for a minute, or with a stop before that."""
        if t["first_stop_sec"] is not None:
            return True
        end = t["exit_ms"] if t["exit_ms"] is not None else now
        return end is None or end - t["entry_ms"] >= STOP_SEC * 1000

    ok = of = short = 0
    for g in day.groups:
        copies = [t for t in g if _sure(t)]
        judged = [t for t in copies if had_time(t)]
        if judged:
            of += 1
            ok += all((t["first_stop_sec"] or 0) <= STOP_SEC and t["first_stop_sec"] is not None
                      for t in judged)  # fmt: skip
        else:
            short += any(t["exit_ms"] is not None for t in copies)
    if of < ENOUGH:
        return None
    more = f"{'One' if short == 1 else short} more closed within 1 min without a stop."
    return _fact(
        "stop",
        f"{ok} of {of} trades had a stop within 1 min.",
        more if short else "",
        day.copied,
    )


QUESTIONS = (_after_loss, _risk, _held, _peak, _stop)


# --------------------------------------------------------------------------- a looser rule


def _made_looser(view: dict[str, Any]) -> dict[str, Any] | None:
    """The first save that made a rule looser within 10 minutes after a loss, or tried to: in
    Steady it waits until the next trading day. The day plan can make one looser too (D105)."""
    changes = [
        {"at": c["time_ms"], "rule": c["rule"], "applied": c["applied"], "text": change_what(c)}
        for c in view["settings"]["changes"]
        if c["direction"] == "looser"
        and (c["rule"] or c.get("section") == "lock")  # not the bands, not Telegram
    ] + [
        {"at": c["time_ms"], "rule": c["text"], "applied": True, "text": f"{c['text']} (day plan)"}
        for c in view["settings"]["loosened"]
        if c["by"] == "plan"
    ]
    losses = [t["exit_ms"] for t in view["trades"] if t["outcome"] == "loss" and not t["carried"]]
    for c in sorted(changes, key=lambda c: c["at"]):
        lost = max((ms for ms in losses if ms <= c["at"]), default=None)
        if lost is not None and c["at"] - lost <= CHANGE_MS:
            break
    else:
        return None
    same = [x for x in changes if (x["at"], x["applied"]) == (c["at"], c["applied"])]
    rules = {x["rule"] for x in same}
    what = "your rules" if None in rules else "a rule" if len(rules) == 1 else f"{len(rules)} rules"
    note = " ".join(f"{x['text']}." for x in same[:2])
    waits = "It waits" if len(same) == 1 else "They wait"
    return _fact(
        "looser",
        f"At {{t}} you {'made' if c['applied'] else 'tried to make'} {what} looser,"
        f" {in_words((c['at'] - lost) / 1000)} after a loss.",
        note,
        f"And {len(same) - 2} more." if len(same) > 2 else "",
        "" if c["applied"] else f"{waits} until the next trading day.",
        time_ms=c["at"],
    )

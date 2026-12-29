"""What the trader kept today (D91): the rules followed, counted from the same recording, alerts and
presses as the rules broken. Process only, never the result. A fact is listed only once its occasion
arose: no pause, no "Pause kept". Copies of one entry on several accounts are one trade.

Only a rule that is on can be kept (D161): on a day that had nothing to break there is the day the
trader ended, and nothing else. How the urges went is a count, `urges_calm`, not a rule.

Each fact is `{"key", "label", "value", "since_ms", "missed"}`: `value` is "N of M", or None with
`since_ms` when the fact is "no entry since" a moment; `missed` when N is less than M (D97). `note`:
the part of the day the fact is about, when it is not the whole one. `why`: how many of the misses
are about something else than the label says (D203).
"""

from __future__ import annotations

from typing import Any

from .alerts.layout import duration
from .breaks import by_rules
from .session import (
    _group_copies,
    fmt_usd,
    judged_groups,
    pause_groups,
    pauses,
    press_time,
    watch_of,
)
from .watch import ever

URGE_WINDOW_MS = 10 * 60_000  # an entry this soon after an urge press follows it (D58)


def urges_calm(
    view: dict[str, Any], presses: list[dict] | None, offset: float, now: float | None
) -> tuple[int, int]:
    """(urge presses without an entry in the next 10 minutes, those whose 10 minutes are over)."""
    now = now if now is not None else float("inf")
    groups = _group_copies([t for t in view["trades"] if not t.get("carried")])
    entries = [g[0]["entry_ms"] for g in groups]
    urges = [press_time(p, offset) for p in presses or [] if p["kind"] == "urge"]
    over = [u for u in urges if u + URGE_WINDOW_MS <= now]
    calm = sum(1 for u in over if not any(u < e <= u + URGE_WINDOW_MS for e in entries))
    return calm, len(over)


def kept(
    view: dict[str, Any],
    feed: list[dict] | None,
    presses: list[dict] | None,
    offset: float,
    now: float | None,
    closed_ms: float | None = None,
    closed_by: str | None = None,
) -> list[dict[str, Any]]:
    """The day's kept rules, in a fixed order. `feed` None: alerts did not run, nothing is known
    about rules; `presses` None: no presses file, the pause ends with its countdown."""
    if feed is None:
        return []
    groups = _group_copies([t for t in view["trades"] if not t.get("carried")])
    entries = [g[0]["entry_ms"] for g in groups]
    rules, watch = view.get("rules") or {}, watch_of(view)
    judging = ever(watch)
    now = now if now is not None else float("inf")
    out: list[dict[str, Any]] = []

    def fact(key: str, label: str, n: int, of: int) -> None:
        if of:
            value = f"{n} of {of}"
            out.append(
                {"key": key, "label": label, "value": value, "since_ms": None, "missed": n < of}
            )

    def since(key: str, label: str, ms: float) -> None:
        if not any(e > ms for e in entries):
            out.append({"key": key, "label": label, "value": None, "since_ms": ms, "missed": False})

    def on(g: list[dict], codes: tuple[str, ...]) -> bool:
        keys = {(t["account"], t["trade_no"]) for t in g}
        return any(
            a.get("code") in codes and (a.get("account"), a.get("trade_no")) in keys for a in feed
        )

    # an entry nobody recorded (D119), or made before the rule was on or as strict (D156): neither
    # kept nor missed, unless a rule reported the trade
    seen = [all(t.get("entry_known", True) for t in g) for g in groups]
    judged_since = rules.get("judged_since") or {}

    def judged(limit: str) -> list[bool]:
        start = judged_since.get(limit, float("-inf"))
        return [known and e >= start for known, e in zip(seen, entries, strict=True)]

    if judging:
        fact("rules", "Trades within your rules", *by_rules(judged_groups(view, feed), feed))
        if out and watch and watch["when"]:
            out[0]["note"] = watch["when"]

    # the trader's own deadline for a stop: `stop_within`, else when `no_stop` reports (D98)
    limit = "stop_within_sec" if rules.get("stop_within_sec") else "no_stop_alert_sec"
    within = rules.get(limit)
    if judging and within:
        # not counted: a trade still inside its time, one closed inside it that never had a stop
        late = ("stop_late", "no_stop")
        due = [
            g for g, known in zip(groups, judged(limit), strict=True)
            if on(g, late)
            or known and (g[0]["entry_ms"] + within * 1000 <= now if g[0]["open"]
                else all(t.get("risk_usd_max") is not None for t in g))
        ]  # fmt: skip
        ok = sum(1 for g in due if not on(g, late))
        # a stop that was there and went missing is reported by `no_stop`: a miss as well (D142),
        # but only once it was off for the time of that rule, and the label says so (D208)
        off = rules.get("no_stop_alert_sec")
        back = ", also if removed" if off == within else f", back within {duration(off or 0)}"
        fact("stop", f"Stop within {duration(within)}{back * bool(off)}", ok, len(due))

    # an entry breaks a pause at once, pressed "I'm back" or not; one still running and not broken
    # is not counted yet (D115); one that copies started on several accounts is one (D150)
    held = broke = 0
    for g in pause_groups(pauses(feed, presses, offset)) if judging else ():
        ends = [p["released_ms"] if p["released_ms"] is not None else float("inf") for p in g]
        spans = [(p["start_ms"], until) for p, until in zip(g, ends, strict=True)]
        if any(start < e < until for start, until in spans for e in entries):
            broke += 1
        elif max(ends) <= now and max(ends) != float("inf"):
            held += 1
    fact("pause", "Pause kept", held, held + broke)

    most = rules.get("risk_limit_usd")
    if judging and most:
        # reported without a stop, a trade had no limit to its loss: not within the risk (D142)
        over = [on(g, ("size_vs_base", "no_stop")) for g in groups]
        ok = sum(1 for k, o in zip(judged("risk_limit_usd"), over, strict=True) if k and not o)
        fact("size", f"Risk within {fmt_usd(most).removesuffix('.00')}", ok, ok + sum(over))
        bare = sum(1 for g in groups if on(g, ("no_stop",)) and not on(g, ("size_vs_base",)))
        if bare and rules.get("no_stop_alert_sec"):
            out[-1]["why"] = f"{bare} had no stop for {duration(rules['no_stop_alert_sec'])}"

    limits, ended = [], []  # the limit on rule breaks ends the day (D99), another one does not
    for a in feed:
        if a.get("code") == "daily_limit" and a.get("time_ms"):
            of_breaks = (a.get("data") or {}).get("count") == "breaks"
            (ended if of_breaks else limits).append(a["time_ms"])
    if closed_ms is None:
        session = view.get("session") or {}
        closed_ms, closed_by = session.get("closed_ms"), session.get("closed_by")
    # a limit holds for adds too (D133): one that closed the day (D99) reports them as the close
    late = ("add_over_limit", *(("add_after_close",) if closed_by == "limit" else ()))
    added = any(a.get("code") in late for a in feed)
    if limits and not added:
        since("limit", "Limit kept", min(limits))
    by_limit = bool(ended) and (closed_ms is None or closed_by == "limit")
    if by_limit and not added:  # "Limit kept" beside "8, limit 7" read as a mistake (D203)
        since("limit", "Day ended", min(ended))
    if closed_ms is not None and not by_limit:  # one fact, not two
        since("closed", "Day ended", closed_ms)
    return out

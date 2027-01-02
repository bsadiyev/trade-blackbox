"""The session screen's part of the day view (stage 10a, D53): one large signal, the accounts, and
entries copied across accounts shown as one line.

Built from what `view.day_view` already has (trades, open positions, the alert feed) plus the
presses of the day (`presses.py`). Times are server times (epoch ms), as in the rest of the view.

The large signal shows the most pressing state across all accounts, in this order:

1. violation, ongoing: an open position without a stop that a stop rule has already reported
   (`no_stop`, `stop_late`). It is the one state the trader can still act on, so it comes first;
2. an entry after a limit, the session deadline or, on a day with a limit, the trader's close:
   while its position is open, at least `HOLD_MS`. Then the limit again, with the count of entries;
   limit: a `limit` alert today ("Day over."), for the rest of the trading day;
3. entry after the close (stage 10c): a new entry, or an add, after the trader closed the day; while
   its position is open, at least `HOLD_MS`;
4. pause: the countdown after a losing streak or after a trade above the usual risk (D104), and
   after it the wait for "I'm back"; of several, the one that ends last. The screen holds the
   pause until the press; on a day without a presses file (recorded before stage 10a) the pause
   ends with its countdown. A day the trader closed has no pause to wait for;
5. a `pause` or `violation` alert with no lasting condition (a fast re-entry, risk above the base),
   held for `HOLD_MS` after it fired;
6. the deadline of a session that began the day before (D93): "Session over." with the time a new
   session can start, then "Ready for a new session." It does not hold the day, as a limit does;
7. an open trade that broke a rule (D94), until it is closed: "In order" would deny it, and so
   would "Ready for a new session" when the trade is on another account;
8. an open position no alert will speak of: one that is not followed (D177), one held over midnight
   without a stop, one whose stop was removed while only the rule for the time after the entry is
   on, and one whose stop covers only a part of it, both for longer than the time of the trader's
   rule (D209). After the close and before a new session too;
9. calm: "In order", or "Day ended" from the trader's close on; "Recording your day" while no
   rule could be broken (D161): then nothing is in order or out of it; "Your day so far" while
   today is not recorded (D170): nobody checks the rules then.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection
from datetime import UTC, datetime, timedelta
from typing import Any

from .accounts import AccountNo, account_text
from .alerts.layout import duration
from .breaks import (
    ADD_CODES,
    COPY_MS,
    PAUSE_CODES,
    alert_label,
    alert_word,
    breaks,
    broken_text,
    burst_loss,
    by_rules,
    copy_of,
    gravest,
    holds_pause,
    is_break,
    rule_breaks,
)
from .days import NEW_YORK, trading_day, trading_day_start_ms
from .many import (
    FEW,
    LINES,
    TIME,
    Result,
    common_text,
    count_text,
    day_counts,
    folded,
    line,
    lowest_first,
    one_text,
    one_time,
    timeless,
)
from .marked import CODE as MARKED_CODE
from .marked import reason
from .presses import day_close
from .resting import LIMIT_STATES, Resting, block, follows
from .sessions import REST_HOURS, REST_MS, ny_time, resume_text
from .watch import UNSET, ever, inside

Orders = Collection[tuple[AccountNo, Resting]]  # an order that waits, with its account

HOLD_MS = 60_000  # an alert with no lasting condition holds the large signal this long
ALERT_LAG_SEC = 5  # an alert that is due is in the feed by then
PRESS_EARLY_MS = 2_000  # a "back" press this close before the countdown's end still counts
STOP_CODES = ("no_stop", "stop_late")
CLOSE_CODES = ("entry_after_close", "add_after_close")  # reported after the trader's close
NO_STOP_R, NO_ENTRY_R = "no stop at entry", "entry not recorded"  # why a trade has no R
LATE_CODES = (  # entries and adds after a limit of the day
    "entry_over_limit", "add_over_limit", "entry_after_deadline", "add_after_deadline",
    "entry_after_state_limit", "add_after_state_limit",
)  # fmt: skip
MARKED_CODES = (MARKED_CODE,)  # an entry on the day after a day of violations (stage 10c part B)
PAUSE_KINDS = {"loss_streak": "streak", "risk_pause": "risk", "scheduled_break": "break"}
LIMIT_REASON = {
    "daily_limit": "daily limit",
    "session_deadline": "session deadline",
    "state_limit": "too many alerts",
}
FOLLOW_UP = "A new entry today is reported as a rule break."  # after a limit of the day
FOLLOW_UP_ADDS = "A new entry today is reported as a rule break, and so is adding to a position."
MINUS = "−"
EPS = 1e-9


# --------------------------------------------------------------------------- formatting
# The same rules as the design system's `format` helpers: a real minus, an explicit plus,
# thousands split with a space, R after the number, the sign before the dollar sign.


TILE_TEXT = {  # an alert on an account's tile: what it was, in two or three words
    "fast_reentry": "Fast re-entry",
    "entry_in_countdown": "Entry in a pause",
    "entry_in_break": "Entry in a break",
    "stop_widened": "Stop moved away",
    "size_increase": "Size raised",
    "size_vs_base": "Above usual risk",
    "tilt_burst": "Burst of entries",
    "same_side_chain": "Same side again",
    "add_to_loser": "Added to a loss",
    "outside_hours": "Outside hours",
    "warmup": "Warm-up entry",
    "no_plan": "No day plan",
}
IN_PAUSE_CODES = ("entry_in_countdown", "entry_in_break")
# an entry while another account had one of these (`cross_account`), by the state in its data
ELSEWHERE_TEXT = {"limit": "Limit elsewhere", "pause": "Pause elsewhere"}
_ELSEWHERE = re.compile(
    r"^Entry on .+? (after a limit|after the session deadline|during a pause) on "
)
_BURST = re.compile(r"^(?:a )?loss of ", re.IGNORECASE)
_OF_BREAKS = re.compile(r" rule breaks?$")  # an entry over the limit on them
GRAVE = ("limit", "violation", "pause", "info")  # a trade's tags, the gravest first (D121)
MOVED_FURTHER = "the trade may have moved further against you or your way"
FLAG_TEXT = {  # why a trade's numbers cannot be fully trusted (`incomplete`)
    "no_entry": "opened while not recording · max move unknown",
    "restart": "recording restarted · the result may be incomplete",
    "gap": "recording was interrupted · the result may be incomplete",
    "tick_gap": f"some prices missed · {MOVED_FURTHER}",
    "no_ticks": "no prices · max move unknown",
}


def no_price_text(gap: dict[str, Any] | None) -> str:
    """The flag `tick_gap` with how long the prices were missing (D125)."""
    if not gap:
        return FLAG_TEXT["tick_gap"]
    sec = gap["sec"]
    span = f"{sec} s" if sec < 120 else f"{round(sec / 60)} min"
    return f"no prices for {'the first ' if gap['first'] else ''}{span} · {MOVED_FURTHER}"


def _group(text: str) -> str:
    whole, _, frac = text.partition(".")
    out = ""
    while len(whole) > 3:
        out = " " + whole[-3:] + out
        whole = whole[:-3]
    return whole + out + ("." + frac if frac else "")


def fmt_r(x: float) -> str:
    sign = MINUS if x < -0.005 else "+" if x > 0.005 else ""
    return f"{sign}{abs(x):.2f} R"


def fmt_usd(x: float, plus: bool = False) -> str:
    a = abs(x)
    text = f"{round(a):d}" if a >= 100 else f"{a:.2f}"
    sign = MINUS if x < 0 and text.strip("0.") else "+" if plus and x > 0 else ""
    return f"{sign}${_group(text)}"


def _about(usd: float) -> str:
    """An amount beside the result it explains: whole dollars from $10."""
    return f"${_group(f'{round(usd):d}')}" if usd >= 10 else fmt_usd(usd)


def price_digits(x: float) -> int:
    return 2 if abs(x) >= 1000 else 4 if abs(x) >= 1 else 6


def fmt_price(x: float) -> str:
    return (MINUS if x < 0 else "") + _group(f"{abs(x):.{price_digits(x)}f}")


def fmt_size(x: float) -> str:
    text = f"{x:.8f}".rstrip("0").rstrip(".")
    return text or "0"


def say(text: str | None) -> str:
    """An alert's message as the screen shows it: "→", "1.12×", "Loss of". The alert file and
    Telegram keep the text as written."""
    text = re.sub(r"(?<=\d)x(?= )", "×", (text or "").replace(" -> ", " → "))
    return re.sub(r"^a loss of\b", "Loss of", text)


def fold_adds(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One trade's alerts with its "Size raised" alerts as one: "10 adds: 22.4 → 33 (×1.5),
    37 s to 4 min 6 s after entry". The times are those the alerts say, so a day recorded before
    D182 keeps its seconds. The alert file keeps each one; only the trade's tags are folded."""
    adds = [a for a in rows if a.get("code") == "size_increase"]
    if len(adds) < 2:
        return rows
    first, last = adds[0], adds[-1]
    d0, d1 = first.get("data") or {}, last.get("data") or {}
    text = f"{len(adds)} adds"
    before, after = d0.get("size_before"), d1.get("size_after")
    if before is not None and after is not None:
        text += f": {fmt_size(before)} → {fmt_size(after)}"
        if before > 0:
            text += f" (×{after / before:.1f})"
    times = [m[0] for a in adds if (m := TIME.search(a.get("message") or ""))]
    if times:
        text += f", {one_time(times)} after entry"
    folded = {**first, "message": text}
    return [
        folded if a is first else a for a in rows if a.get("code") != "size_increase" or a is first
    ]


def fold_alerts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One trade's alerts as its tags: one for a rule that fired more than once (D121). Adds are
    counted in words; an alert that says the same again adds to `times` of the first. Alerts that
    say different things, as two limits reached by one entry, stay apart."""
    losers = [a for a in rows if a.get("code") == "add_to_loser"]
    out: dict[tuple, dict[str, Any]] = {}
    for a in fold_adds(rows):
        text = a.get("message")
        if len(losers) > 1 and a.get("code") == "add_to_loser":  # each at a price of its own
            if a is not losers[0]:
                continue
            text = f"{len(losers)} adds to a losing position"
        key = (a.get("code"), text)
        if key in out:
            out[key]["times"] += 1
        else:
            out[key] = {**a, "message": text, "times": 1}
    return list(out.values())


def fmt_clock(sec: float) -> str:
    sec = max(0, int(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_time(ms: float) -> str:
    """A moment as the screens show it: 24-hour New York time with seconds."""
    return datetime.fromtimestamp(ms / 1000, UTC).astimezone(NEW_YORK).strftime("%H:%M:%S")


def accounts_text(nos: list[int], capital: bool = True) -> str:
    """[7] -> "Account 7"; [1, 2, 3, 5] -> "accounts 1–3, 5" (en dash for a range). Accounts with
    a known number are named by it: "Live ··4821, ··0377" (D114). More than `FEW` names in a row
    are counted: "34 accounts" (D149)."""
    nos = sorted(set(nos))
    if len(nos) == 1:
        return account_text(nos[0], capital)
    if any(getattr(no, "label", None) for no in nos):
        first = [no for no in nos if getattr(no, "label", None)]
        tails = [first[0].label, *(f"··{no.tail}" for no in first[1:])]
        rest = [account_text(no, capital=False) for no in nos if no not in first]
        return ", ".join([*tails, *rest]) if len(nos) <= FEW else count_text(len(nos))
    nos = [getattr(no, "nth", no) for no in nos]
    runs, start = [], nos[0]
    for prev, cur in zip(nos, [*nos[1:], None], strict=True):
        if cur != prev + 1:
            runs.append(str(start) if start == prev else f"{start}–{prev}")
            start = cur
    if len(runs) > FEW:
        return count_text(len(nos))
    return f"{'A' if capital else 'a'}ccounts {', '.join(runs)}"


def short_text(no: int) -> str:
    """The account inside a row, where the environment is said once: "··4821", or "Account 2"."""
    tail = getattr(no, "tail", "")
    return f"··{tail}" if tail else account_text(no)


def fmt_times(x: float) -> str:
    """×8, ×1.5: how many times something grew."""
    return "×" + f"{x:.1f}".removesuffix(".0")


def _span(values: list[float], fmt) -> str:
    lo, hi = min(values), max(values)
    return fmt(lo) if abs(hi - lo) < EPS else f"{fmt(lo)} to {fmt(hi)}"


# --------------------------------------------------------------------------- pauses


def press_time(press: dict, offset: float) -> float:
    """A press in server time: as the screen showed it, or the PC time moved by the log's offset."""
    if press.get("server_ms") is not None:
        return float(press["server_ms"])
    return press["recv_ms"] + offset


def _limits(feed: list[dict] | None) -> list[dict]:
    """The limits reached today: from the first one on the screen says "Day over."."""
    return [
        a for a in feed or []
        if a.get("severity") == "limit" and a.get("time_ms") is not None and not _carried(a)
    ]  # fmt: skip


def _over_ms(feed: list[dict] | None, presses: list[dict] | None, offset: float) -> float | None:
    """When the day was over: at its first limit or its close. From then on the screen has no pause
    and no "I'm back"."""
    press = day_close(presses)
    ends = [float(a["time_ms"]) for a in _limits(feed)]
    if press is not None:
        ends.append(press_time(press, offset))
    return min(ends, default=None)


def pauses(
    feed: list[dict] | None, presses: list[dict] | None, offset: float
) -> list[dict[str, Any]]:
    """The pauses of the day, a loss streak's, a trade's above the usual risk (D104) or a scheduled
    break's (stage 10b): start, end of the countdown, and the "I'm back" press that released it
    (None while it waits). Without a presses file the countdown's end releases it. So does a day
    that is over, at the countdown's end at the earliest: nothing can be pressed then (D142). One
    trade that starts two pauses, by its loss and its risk, is one pause as long as the longer."""
    over = _over_ms(feed, presses, offset)
    backs = sorted(press_time(p, offset) for p in presses or [] if p["kind"] == "back")
    started: dict[tuple, list[dict]] = {}  # alerts that started a pause, by the trade that did
    for i, a in enumerate(feed or []):
        sec = (a.get("data") or {}).get("countdown_sec")
        if not holds_pause(a) or a.get("time_ms") is None or not sec:
            continue
        no = a.get("trade_no")
        key = (a.get("account"), no, a["time_ms"]) if no is not None else (i,)
        started.setdefault(key, []).append(a)
    out = []
    for group in started.values():
        a = min(group, key=lambda a: PAUSE_CODES.index(a["code"]))
        risk = next((x["data"] for x in group if x["code"] == "risk_pause"), {})
        sec = max(x["data"]["countdown_sec"] for x in group)
        start = float(a["time_ms"])
        end = start + float(sec) * 1000
        if presses is None:
            released = end
        else:
            pressed = next((t for t in backs if t >= end - PRESS_EARLY_MS), None)
            released = min((max(t, end) for t in (pressed, over) if t is not None), default=None)
        out.append(
            {
                "start_ms": start,
                "end_ms": end,
                "released_ms": released,
                "streak": (a.get("data") or {}).get("streak"),
                "kind": PAUSE_KINDS[a["code"]],
                "risk_usd": risk.get("risk_usd"),
                "base_usd": risk.get("base_usd"),
                "minutes": round(float(sec) / 60),
                "after_min": (a.get("data") or {}).get("after_min"),
                "account": a.get("account"),
            }
        )
    return out


def pause_groups(pause_list: list[dict]) -> list[list[dict]]:
    """The pauses as the trader had them: copies of one trade start one on every account, seconds
    apart, and it is one pause (D150)."""
    groups: list[list[dict]] = []
    for p in sorted(pause_list, key=lambda p: p["start_ms"]):
        g = groups[-1] if groups else None
        if (
            g
            and p["start_ms"] - g[0]["start_ms"] <= COPY_MS
            and p["account"] not in {x["account"] for x in g}
        ):
            g.append(p)
        else:
            groups.append([p])
    return groups


def mark_pause_entries(trades: list[dict], pause_list: list[dict], presses_known: bool) -> None:
    """`pause_entry` on a trade entered after a pause's countdown ended but before "I'm back":
    the kind of the pause, "streak", "risk" or "break", else False. An entry inside the countdown is
    reported by the rule itself (`entry_in_countdown`, `entry_in_break`)."""
    for t in trades:
        t["pause_entry"] = False
        if not presses_known:
            continue
        for p in pause_list:
            until = p["released_ms"] if p["released_ms"] is not None else float("inf")
            if p["end_ms"] <= t["entry_ms"] < until:
                t["pause_entry"] = p.get("kind") or "streak"


# --------------------------------------------------------------------------- copies


def _group_copies(items: list[dict], key=lambda x: (x["symbol"], x["side"])) -> list[list[dict]]:
    """Copies of one entry: same symbol and side, entries within `COPY_MS` of the group's first."""
    groups: list[list[dict]] = []
    for item in sorted(items, key=lambda x: (x["entry_ms"], x["account"])):
        for g in groups:
            if key(g[0]) == key(item) and 0 <= item["entry_ms"] - g[0]["entry_ms"] <= COPY_MS:
                if all(x["account"] != item["account"] for x in g):
                    g.append(item)
                    break
        else:
            groups.append([item])
    return groups


def _row_key(first: dict) -> str:
    """The entry of a row: the page keeps an opened list open by it when a new row comes above."""
    return f"{first['symbol']}:{first['side']}:{first['entry_ms']:.0f}"


def _trade_key(t: dict) -> tuple:
    return (t["account"], t["trade_no"])


def _side(side: str) -> str:
    return {"long": "Long", "short": "Short"}.get(side, side)


def _net_of(p: dict) -> float | None:
    """The open trade's net result: what it has taken, net of its fees, and the open part."""
    if p.get("unrealized_usd") is None:
        return None
    return p["unrealized_usd"] + (p.get("realized_usd") or 0.0)


def _open_result(p: dict) -> tuple[str, str, str]:
    """An open position in dollars, first as in the trades (D90): its net result so far, the fees in
    it, and what of it was taken. Empty before the first price."""
    net = _net_of(p)
    if net is None:
        return "", "", ""
    # the dollars are net and R is of the price: without the fees, a loss beside a plus in R
    paid = p.get("fees_usd") or 0.0
    fees = f"after {fmt_usd(paid)} fees" if paid >= 0.005 else ""
    split = ""
    if p.get("partly_closed"):
        taken = p.get("realized_usd") or 0.0
        split = f"taken {fmt_usd(taken, plus=True)} · open {fmt_usd(net - taken, plus=True)}"
    return fmt_usd(net, plus=True), fees, split


def _closed_result(t: dict) -> tuple[str, str, str]:
    """A closed trade: its dollars, its R or why there is none, and what explains the R."""
    usd = fmt_usd(t["result_usd_net"] or 0.0, plus=True)
    since = _since_midnight(t)
    if t["result_r"] is None:
        return usd, NO_STOP_R if t.get("entry_known", True) else NO_ENTRY_R, since
    more = [f"risk grew {fmt_times(t['risk_grew'])}"] if t.get("risk_grew") else []
    lost = t.get("loss_parts") or {}  # why the loss is more than 1 R (D118)
    for key, name in (("past_stop_usd", "past the stop"), ("fees_usd", "fees")):
        if lost.get(key):
            more.append(f"{_about(lost[key])} {name}")
    return usd, fmt_r(t["result_r"]), " · ".join(more + [since] * bool(since))


def _since_midnight(x: dict) -> str:
    """What the day's own money limit counts of a trade opened before midnight, or of a day with
    such a trade (D168); "" without one."""
    part = x.get("since_midnight")
    if not part:
        return ""
    usd = "result" if part["usd"] is None else fmt_usd(part["usd"], plus=True)
    return f"{usd} since midnight NY" + " not known" * (part["usd"] is None)


def _results(copies: list[dict], result: Callable[[dict], Result]) -> dict[str, list]:
    """A copied entry on every account, never summed (D147): `each`, a line per account, and with
    more than `FEW` of them `folded`, the few lines in their place (D149). Both empty for one
    account, and while no account has a result."""
    rows = [result(x) for x in sorted(copies, key=lambda x: x["account"])]
    if len(rows) < 2 or all(x.usd is None for x in rows):
        return {"each": [], "folded": []}
    if len(rows) > FEW:
        rows = lowest_first(rows)
    return {"each": [line(x) for x in rows], "folded": folded(rows, fmt_times)}


def _open_line(p: dict) -> Result:
    usd, fees, split = _open_result(p)
    return Result(short_text(p["account"]), _net_of(p), usd or "—", fees, split, fees=bool(fees))


def _closed_line(t: dict) -> Result:
    usd, note, more = _closed_result(t)
    name, net, r = short_text(t["account"]), t["result_usd_net"] or 0.0, t["result_r"]
    if r is None:
        return Result(name, net, usd, note, more)
    past = bool((t.get("loss_parts") or {}).get("past_stop_usd"))
    return Result(name, net, usd, note, more, r=r, grew=t.get("risk_grew"), past_stop=past)


def _range_bar(p: dict, trade: dict | None) -> dict[str, Any]:
    """Points of the range bar for one position: in price R from the stop at entry (D90) or the
    first stop after it (D97), else as a distance in price with the reason why there is no R
    (D204), or the hatched side of a position with no stop."""
    pr = p.get("price_r")
    if not p["has_stop"] or not pr:
        why = (
            "the first stop was at the entry or past it"
            if p.get("entry_known", True)
            else "the entry was not recorded"
        )
        bar = {"r": False, "now_usd": _net_of(p), "has_stop": p["has_stop"], "why": why}
        if not p["has_stop"] or not p.get("price_d"):
            return bar
        digits = price_digits(p["avg_entry"])
        return {**bar, "digits": digits, **_points(p["price_d"])}
    return {"r": True, "has_stop": True, "late_sec": pr.get("late_sec"), **_points(pr)}


def _points(along: dict) -> dict[str, Any]:
    points = {k: along[k] for k in ("stop", "now", "low", "high")}
    return {**points, "cuts": [{"r": c["r"], "left": _share(c["left"])} for c in along["cuts"]]}


def _share(left: float) -> str:
    """What is left of the largest size after a partial exit, in percent."""
    return f"{left * 100:.0f}%"


def _partly(p: dict) -> bool:
    """A stop on a part of the size only: what the rest can lose has no limit (D209)."""
    return p["has_stop"] and (p.get("uncovered_size") or 0.0) > EPS


def _bounded(p: dict) -> bool:
    return p["has_stop"] and not _partly(p)


def _cover(p: dict) -> str:
    """ "1 of 2": how much of the size the stop is for."""
    return f"{fmt_size(p['size'] - p['uncovered_size'])} of {fmt_size(p['size'])}"


def _stop_sum(positions: list[dict]) -> tuple[str, str]:
    """What stands at the stops of `positions`, each with a stop: the risk by the price. Once all
    of them together are at the entry or past it, what they bring after fees, "locked" only when
    that is a profit (D204). With it the word on the fees."""
    risk = sum(p["risk_usd"] or 0.0 for p in positions)
    if risk > EPS:
        return fmt_usd(risk), ""
    nets = [p.get("stop_net_usd") for p in positions]
    if any(n is None for n in nets):  # the entry was not recorded: only the price is known
        return fmt_usd(-risk, plus=True), "before fees"
    net = sum(nets)
    return fmt_usd(net, plus=True) + " locked" * (net >= 0.005), "after fees"


def position_rows(
    positions: list[dict], trades: list[dict], naked_alerted: set, now: float | None
) -> list[dict[str, Any]]:
    by_key = {(t["account"], t["trade_no"]): t for t in trades}
    rows = []
    for g in _group_copies(positions):
        first = g[0]
        nos = sorted(p["account"] for p in g)
        sizes = [p["size"] for p in g]
        common = Counter(round(s, 8) for s in sizes).most_common(1)[0][0]
        size_text = (
            fmt_size(sizes[0]) if len(g) == 1
            else f"{fmt_size(common)} each ({fmt_size(sum(sizes))} in all)"
            if all(abs(s - common) < EPS for s in sizes)
            else f"{_span(sizes, fmt_size)} ({fmt_size(sum(sizes))} in all)"
        )  # fmt: skip
        parts = [f"size {size_text}"]
        entries = [p["avg_entry"] for p in g if p["avg_entry"] is not None]
        if entries:
            parts.append(f"entry {_span(entries, fmt_price)}")
        stopped = [p for p in g if p["has_stop"]]
        partly = [p for p in g if _partly(p)]
        covers = {_cover(p) for p in partly}
        if len(partly) == len(g) and len(covers) == 1:
            stops = [p["stop_price"] for p in g if p["stop_price"] is not None]
            at = f" {_span(stops, fmt_price)}" if stops else ""
            parts.append(f"stop{at} on {covers.pop()}{' each' * (len(g) > 1)}")
        elif partly:
            naked = [p["account"] for p in g if not p["has_stop"]]
            if naked:
                parts.append(f"no stop on {accounts_text(naked, capital=False)}")
            what = covers.pop() if len(covers) == 1 else "a part of the size"
            where = accounts_text([p["account"] for p in partly], capital=False)
            parts.append(f"stop on {what} on {where}")
        elif stopped and len(stopped) == len(g):
            stops = [p["stop_price"] for p in stopped if p["stop_price"] is not None]
            if stops:
                on_all = "" if len(g) < 2 else " on both" if len(g) == 2 else f" on all {len(g)}"
                parts.append(f"stop {_span(stops, fmt_price)}{on_all}")
        elif stopped:
            naked = [p["account"] for p in g if not p["has_stop"]]
            parts.append(f"no stop on {accounts_text(naked, capital=False)}")
        else:
            parts.append("no stop")
        others = [p for p in g if len(g) > 1 and abs(p["size"] - common) >= EPS]
        differs = [f"{accounts_text([p['account']])} · size {fmt_size(p['size'])}" for p in others]
        by_size = ""
        if len(others) > FEW:  # how many have which size says more than so many names (D149)
            differs, on_size = [], Counter(fmt_size(x) for x in sizes).most_common()
            if len(on_size) <= LINES:
                by_size = "Size " + ", ".join(f"{size} on {n}" for size, n in on_size)
        result, fees, split = _open_result(first) if len(g) == 1 else ("", "", "")
        risks = [p["risk_usd"] for p in stopped if p["risk_usd"] is not None]
        locked = False
        if partly or len(stopped) < len(g):
            risk_text = "risk not bounded"
        elif risks and all(r <= EPS for r in risks):  # every stop at the entry or past it
            at_stop, fees_said = _stop_sum(stopped)
            locked, risk_text = at_stop.endswith("locked"), f"{at_stop} at stop {fees_said}"
        elif risks:
            risk_text = f"{_span(risks, fmt_usd)} at stop" + (
                f" · {fmt_usd(sum(risks))} in all" if len(g) > 1 else ""
            )
        else:
            risk_text = ""
        warn = ""
        pr = first.get("price_r")
        if (
            pr
            and pr.get("stop") is not None
            and pr["stop"] < -1.05
            and first.get("initial_risk_usd")
        ):
            # the risk grew by the distance to the stop and by the size: each named by itself
            away = -pr["stop"]
            size = (first.get("risk_usd") or 0.0) / first["initial_risk_usd"] / away
            if _partly(first):  # the risk is of the part with a stop, the size is all of it
                size *= first["size"] / max(EPS, first["size"] - first["uncovered_size"])
            moved = (
                "stop moved away" if pr.get("stop_moved", True) else "average entry off the stop"
            )
            warn = f"{moved} {away:.2f}×" + (f" · size ×{size:.1f}" if size >= 1.05 else "")
        bare = [
            p["no_stop_now_sec"] for p in g
            if (p["account"], p["trade_no"]) in naked_alerted and p["no_stop_now_sec"] is not None
        ]  # fmt: skip
        tags = []
        if bare:  # of several copies the longest time, as the large signal
            tags.append({"level": "violation", "text": "No stop", "since_sec": max(bare)})
        rows.append(
            {
                "key": _row_key(first),
                "symbol": first["symbol"],
                "market_id": first.get("market_id"),
                "title": (
                    f"{first['symbol']} · {_side(first['side'])} · "
                    f"{accounts_text(nos, capital=len(g) == 1)}"
                ),
                "line": " · ".join(parts),
                "entry_ms": first["entry_ms"],
                "differs": differs,
                "sizes": by_size,
                "result": result,
                "fees": fees,
                "split": split,
                **_results(g, _open_line),
                "risk": risk_text,
                "locked": locked,
                "warn": warn,
                "tags": tags,
                "bar": _range_bar(first, by_key.get((first["account"], first["trade_no"]))),
                "accounts": nos,
            }
        )
    return rows


def _tile_text(a: dict) -> str:
    """An alert on an account's tile, in two or three words where the rule has them."""
    if a.get("code") == "cross_account":
        short = ELSEWHERE_TEXT.get((a.get("data") or {}).get("state"))
    elif a.get("code") == "tilt_burst" and (loss := burst_loss(a.get("message"))):
        short = f"Loss of {loss[0]}"  # the time it took is on the trade
    else:
        short = TILE_TEXT.get(a.get("code"))
    return short or say(a.get("message"))


def _in_common(code: str | None, texts: list[str]) -> str | None:
    """One rule on many accounts that says something else on each, in the words they share."""
    if code == "tilt_burst" and any(_BURST.match(t) for t in texts):
        return _losses_in_common(texts)
    if code != "cross_account":
        return common_text(texts, TILE_TEXT.get(code))
    when = {m[1] for t in texts if (m := _ELSEWHERE.match(t))}
    return (
        f"Entry on another account {when.pop() if len(when) == 1 else 'during a pause or a limit'}"
    )


def _losses_in_common(texts: list[str]) -> str:
    """Losses in R on many accounts, from the smallest to the largest; "Too much at once" when on
    some of them it was the number of entries."""
    found = [burst_loss(t) for t in texts]
    if None in found or len({x[1] for x in found if x}) != 1:
        return "Too much at once"
    low, *_, high = sorted((x[0] for x in found if x), key=lambda r: float(r[:-2]))
    return f"Loss of {low[:-2]} to {high} within {found[0][1]}"  # type: ignore[index]


def _rule_tags(copies: list[dict], by_trade: dict[tuple, list[dict]]) -> list[dict[str, Any]]:
    """The rules a trade fired, with the accounts when not all of its copies did. Messages that
    differ between the accounts in their times only are one tag. On more than `FEW` accounts a
    rule with more than two texts has one tag, with what they share (D149)."""
    seen: dict[tuple, dict[str, Any]] = {}
    on: dict[tuple, set[int]] = {}  # rule and level -> the accounts it fired on
    for t in copies:
        for a in fold_alerts(by_trade.get((t["account"], t["trade_no"]), [])):
            if a.get("severity") not in GRAVE:
                continue
            rule, text = (a.get("code"), a["severity"]), say(a.get("message"))
            tag = seen.setdefault(
                (rule, timeless(text)),
                {"level": a["severity"], "texts": [], "on": set(), "times": 1},
            )
            tag["texts"].append(text)
            tag["on"].add(t["account"])
            tag["times"] = max(tag["times"], a["times"])  # of the account with the most
            on.setdefault(rule, set()).add(t["account"])
    out, merged = [], set()
    for (rule, _), tag in seen.items():
        if rule in merged:
            continue
        same, many = [x for key, x in seen.items() if key[0] == rule], len(on[rule]) > FEW
        if many and len(same) > 2:
            texts = [text for x in same for text in x["texts"]]
            if shared := _in_common(rule[0], texts):
                times = max(x["times"] for x in same)
                tag = tag | {"texts": [shared], "on": on[rule], "times": times}
                merged.add(rule)
        who = tag["on"] if many else on[rule]
        text = f"{accounts_text(list(who))}: " if len(who) < len(copies) else ""
        text += one_text(tag["texts"]) + (f" ×{tag['times']}" if tag["times"] > 1 else "")
        out.append({"level": tag["level"], "text": text})
    return out


def trade_rows(trades: list[dict], feed: list[dict] | None) -> list[dict[str, Any]]:
    """The day's trades, newest first, one line per entry copied across accounts."""
    by_trade: dict[tuple, list[dict]] = {}
    for a in feed or []:
        if a.get("trade_no") is not None:
            by_trade.setdefault((a.get("account"), a["trade_no"]), []).append(a)
    rows = []
    for g in _group_copies(trades):
        first = g[0]
        nos = sorted(t["account"] for t in g)
        closed = [t for t in g if not t["open"]]
        result, result_r, lines = "", "", {"each": [], "folded": []}
        if len(closed) < len(g):
            outcome = "open"
        else:
            kinds = Counter(t["outcome"] for t in g).most_common()
            outcome = kinds[0][0] if kinds[0][0] in ("win", "loss", "scratch") else "scratch"
            if len(g) == 1:
                # dollars first for every trade, R second where it had a stop at entry (D90)
                result, *why = _closed_result(first)
                result_r = " · ".join(x for x in why if x)
            else:
                lines = _results(g, _closed_line)
        exits = [t["exit_ms"] for t in closed if t["exit_ms"] is not None]
        tags = _rule_tags(g, by_trade)
        # reported already inside a countdown: an older pause without its press adds nothing
        told = {
            t["account"] for t in g
            if any(a.get("code") in IN_PAUSE_CODES for a in by_trade.get(_trade_key(t), ()))
        }  # fmt: skip
        waiting = [t for t in g if t.get("pause_entry") and t["account"] not in told]
        if waiting:
            on = [t["account"] for t in waiting]
            prefix = f"{accounts_text(on)}: " if len(g) > 1 and len(on) < len(g) else ""
            during = (
                "Entry during the break, before I'm back"
                if any(t["pause_entry"] == "break" for t in waiting)
                else "Entry during the pause, before I'm back"
            )
            tags.append({"level": "pause", "text": prefix + during})
        tags.sort(key=lambda x: GRAVE.index(x["level"]))  # as in the day report (D121, D126)
        flags = sorted({f for t in g for f in t["incomplete"]})
        if "no_ticks" in flags:  # no price at all: "some missed" would contradict it
            flags = [f for f in flags if f != "tick_gap"]
        gaps = [t["no_price"] for t in g if t.get("no_price")]
        for f in flags:
            text = FLAG_TEXT.get(f, f"data: {f}")
            if f == "tick_gap":  # copies on several accounts: the longest
                text = no_price_text(max(gaps, key=lambda x: x["sec"], default=None))
            tags.append({"level": "data", "text": text})
        reasons = {
            (t["exit_reason"] or "").lower().replace("_no_", ", no ").replace("_", " ")
            for t in closed
        }
        rows.append(
            {
                "key": _row_key(first),
                "title": f"{first['symbol']} · {_side(first['side'])} · "
                + (accounts_text(nos) if len(g) == 1 else f"{len(g)} accounts"),
                "entry_ms": first["entry_ms"],
                "exit_ms": max(exits) if exits and len(closed) == len(g) else None,
                "exit_reason": " / ".join(sorted(r for r in reasons if r)),
                "unseen": any(t.get("unseen") for t in g),
                # its market was not recorded yet at the entry: the screen says why (D125)
                "late_prices": any(x["late"] for x in gaps),
                "outcome": outcome,
                "result": result,
                "result_r": result_r,
                **lines,
                "tags": tags,
                "accounts": nos,
                "held": bool(first.get("carried")),  # over midnight: no trade of today (D168)
            }
        )
    rows.reverse()
    return rows


def unnamed(no: int, alerts: list[dict[str, Any]], trades: list[dict[str, Any]]) -> None:
    """Takes the name of the only account that is shown off the rows: one name on every line says
    nothing (D208). The open position and the day's result still have it."""
    name = accounts_text([no])
    for row in alerts:
        row["accounts"] = "" if row["accounts"] == name else row["accounts"]
    for row in trades:
        row["title"] = row["title"].removesuffix(f" · {name}")


def alert_rows(feed: list[dict] | None) -> list[dict[str, Any]]:
    """The day's alerts, newest first; the same alert on several accounts within 5 s is one line.
    Two alerts on one account are two lines, however close."""
    groups: list[list[dict]] = []
    for a in feed or []:
        if a.get("time_ms") is None:
            continue
        for g in groups:
            if (
                copy_of(g[0], a)
                and 0 <= a["time_ms"] - g[0]["time_ms"] <= COPY_MS
                and all(x.get("account") != a.get("account") for x in g)
            ):
                g.append(a)
                break
        else:
            groups.append([a])
    rows = []
    for g in groups:
        nos = sorted({a["account"] for a in g if isinstance(a.get("account"), int)})
        if g[0].get("code") == "resting_order":  # one alert for the orders of several accounts
            nos = sorted((g[0].get("data") or {}).get("accounts") or [])
        rows.append(
            {
                "time_ms": g[0]["time_ms"],
                "text": _alert_text(g, nos),
                "accounts": accounts_text(nos) if nos else "",
                "level": g[0].get("severity") or "info",
                "word": alert_word(g[0]),
            }
        )
    rows.reverse()
    return rows


def _alert_text(copies: list[dict], nos: list[int]) -> str:
    """On more than `FEW` accounts a line says what holds for all of them, not the first's numbers
    (D149)."""
    texts = [say(a.get("message")) for a in copies]
    if len(nos) <= FEW or len(set(texts)) == 1:
        return texts[0]
    if len({timeless(t) for t in texts}) == 1:
        return one_text(texts)
    return _in_common(copies[0].get("code"), texts) or texts[0]


def closed_text(by: str | None) -> str:
    return "Ended by your limit on rule breaks" if by == "limit" else "You ended the day"


def _all_accounts(n: int) -> str:
    return "both accounts" if n == 2 else f"all {n} accounts"


def close_row(
    closed_ms: float, accounts: list[int], open_now: int, by: str | None = None
) -> dict[str, Any]:
    """The close of the day in the list of alerts: a fact from the presses, not from a rule."""
    n = len(accounts)
    where = f"Covers {_all_accounts(n)}" if n > 1 else "Covers every account"
    if open_now:
        where += f" · {open_now} position{'s' * (open_now != 1)} open"
    level = "limit" if by == "limit" else "info"  # the trader's own close is no alert
    return {"time_ms": closed_ms, "text": closed_text(by), "accounts": where, "level": level}


# --------------------------------------------------------------------------- the large signal


def day_results(accounts: list[dict], lowest: bool = False) -> list[dict[str, str]]:
    """The day of every account by itself: the results of two accounts are never summed (D147).
    Empty with one account and on a day without a closed trade: `_day_result` says those.
    `lowest`: more than `FEW` accounts go from the lowest result up (D149)."""
    rows = _day_lines(accounts)
    if lowest and len(rows) > FEW:
        rows = lowest_first(rows)
    return [{"name": x.name, "usd": x.text, "note": x.note} for x in rows]


def day_summary(accounts: list[dict]) -> dict[str, Any] | None:
    """The day of more than `FEW` accounts in one line, None for fewer (D149)."""
    return day_counts(_day_lines(accounts, short_text))


def _day_lines(accounts: list[dict], name: Callable[[int], str] = account_text) -> list[Result]:
    if len(accounts) < 2 or not any(a["summary"]["closed"] for a in accounts):
        return []
    rows = []
    for a in accounts:
        s = a["summary"]
        if not s["closed"]:
            rows.append(Result(name(a["no"]), None, "—", "no closed trades"))
            continue
        note = _day_r(s) or (NO_STOP_R if s.get("entries_known", True) else NO_ENTRY_R)
        if s["net_r"] is not None and s.get("risk_grew"):
            note += f" · risk grew {fmt_times(s['risk_grew'])}"
        if since := _since_midnight(s):
            note += f" · {since}"
        rows.append(Result(name(a["no"]), s["net_usd"], fmt_usd(s["net_usd"], plus=True), note))
    return rows


def _day_r(s: dict) -> str:
    """The day of an account in R. It covers the trades with a stop at entry; when some had none,
    it says how many it covers (D97)."""
    if s["net_r"] is None:
        return ""
    cover = f" on {s['trades_with_r']} of {s['closed']} trades"
    return (
        fmt_r(s["net_r"])
        + " of entry risk" * bool(s.get("risk_grew"))
        + cover * (s["trades_with_r"] < s["closed"])
    )


def _day_result(accounts: list[dict], named: bool = True) -> str:
    """The day in one line, the dollars first and then R (D184). When the risk of a trade grew after
    its entry, the line says so: R is of the entry risk, less than what was at stake (D103).
    `named`: say on which account. Several accounts are named one by one (`day_results`)."""
    if many := day_summary(accounts):
        return "Day result: " + ", ".join(f"{x['n']} {x['text']}" for x in many["counts"])
    if several := day_results(accounts):
        return "Day result: " + " · ".join(f"{x['name']} {x['usd']}" for x in several)
    acc = next((a for a in accounts if a["summary"]["closed"]), None)
    if acc is None:
        return "Day result: no closed trades"
    s = acc["summary"]
    usd = fmt_usd(s["net_usd"], plus=True)
    if named:
        usd += f" on {account_text(acc['no'], capital=False)}"
    parts = [usd, in_r := _day_r(s)]
    if in_r and s.get("risk_grew"):
        parts.append(f"risk grew {fmt_times(s['risk_grew'])}")
    return "Day result: " + " · ".join(x for x in (*parts, _since_midnight(s)) if x)


def _stop_rule(plan: list[dict]) -> str:
    for chip in plan:
        if chip["label"] == "Stop within":
            return f"your rule: a stop within {chip['value']} of the entry"
        if chip["label"] == "No stop alert":
            after = chip["value"].removesuffix(" after entry")
            return f"your rule: no position without a stop for {after}"
    return ""


BREAKS_TODAY = "Rule breaks today"  # over all accounts, as the limit on them counts (D90, D99)


def watch_of(view: dict) -> dict[str, Any] | None:
    """When the day had something to break (D161); None: not known."""
    return (view.get("rules") or {}).get("watch")


def judged_groups(view: dict, feed: list[dict]) -> list[list[dict]]:
    """The trades that count as within the rules or not, copies of one entry as one (D161): those
    entered while something could be broken, and those a rule reported later. An entry after "End
    the day" with every rule off is a rule break and no more: it is not one of these trades."""
    trades = [t for t in view["trades"] if not t.get("carried")]
    watch = watch_of(view)
    told = {x for b in breaks(feed) if b["code"] not in CLOSE_CODES for x in b["touched"]}
    count = [
        t for t in trades if inside(watch, t["entry_ms"]) or (t["account"], t["trade_no"]) in told
    ]
    return _group_copies(count)


def _rule_figures(view: dict) -> list[dict[str, Any]]:
    """The day's discipline in two figures: trades by the rules and rule breaks (D90). Copies of
    one entry are one trade. Empty without trades today, or when alerts did not run. `note`: the
    part of the day the first figure is about, when it is not the whole one (D161)."""
    if view["alerts"] is None:
        return []
    watch = watch_of(view)
    breaks = rule_breaks(view["alerts"])
    out = []
    if ever(watch):
        clean, counted = by_rules(judged_groups(view, view["alerts"]), view["alerts"])
        if counted:
            out.append({"label": "Trades within your rules", "value": f"{clean} of {counted}"})
            if watch and watch["when"]:
                out[0]["note"] = watch["when"]
    traded = ever(watch) and any(not t.get("carried") for t in view["trades"])
    if traded or breaks:
        most = (view.get("rules") or {}).get("break_limit")  # the daily limit on them (D99)
        value = _of_limit(len(breaks), most) if most else str(len(breaks))
        out.append({"label": BREAKS_TODAY, "value": value})
    return out


def _break_text(a: dict, risk_limit: float | None) -> str:
    """What a rule break was, in a few words that say which limit or threshold it was (D203)."""
    code, message, data = a.get("code") or "", a.get("message") or "", a.get("data") or {}
    if code == "size_vs_base" and risk_limit and (data.get("risk_usd") or 0) > risk_limit:
        return f"Risk above {fmt_usd(risk_limit).removesuffix('.00')}"
    if code == "cross_account" and (m := _ELSEWHERE.match(message)):
        return f"Entry {m[1]} on another account"
    if code == "entry_over_limit" and _OF_BREAKS.search(message):  # it ended the day (D99)
        return "Entry after the day ended"
    text = broken_text(a) if burst_loss(message) else TILE_TEXT.get(code) or broken_text(a)
    return text[:1].upper() + text[1:]


def break_list(view: dict) -> list[dict[str, Any]]:
    """Every one of "Rule breaks today" by what it was, with its number: the numbers add up to it
    (D203). The gravest first, then the most frequent, then in the order of the day."""
    risk_limit = (view.get("rules") or {}).get("risk_limit_usd")
    said: dict[tuple, dict] = {}  # what broke, where -> its first alert, as `breaks` has it
    for a in sorted(view["alerts"] or [], key=lambda a: a.get("time_ms") or 0):
        if is_break(a):
            where = (a.get("account"), a.get("trade_no"))
            said.setdefault((a.get("code") or "", a.get("time_ms") or 0, where), a)
    out: dict[str, dict[str, Any]] = {}
    for b in breaks(view["alerts"]):
        first = [a for w in b["touched"] if (a := said.get((b["code"], b["time_ms"], w)))]
        text = _break_text(first[0], risk_limit)
        row = out.setdefault(text, {"text": text, "count": 0, "about": set(), "in": set()})
        row["count"] += 1
        if all(no is not None for _, no in b["touched"]):
            row["in"].add(frozenset(b["touched"]))
        row["about"] |= {(b["code"], w) for w in b["touched"]}
    rows = []
    for row in out.values():
        about, trades = row.pop("about"), row.pop("in")
        # each in a trade of its own: said as trades, because one rule in one trade is one break
        row["unit"] = "trades" if len(trades) == row["count"] else "times"
        level = gravest(a for (code, _, where), a in said.items() if (code, where) in about)
        rows.append(row | {"level": level})
    return sorted(rows, key=lambda r: (GRAVE.index(r["level"]), -r["count"]))


def _of_limit(n: int, most: float) -> str:
    """ "3 of 7"; past the limit "11, limit 10": "11 of 10" reads as a mistake (D99, D126)."""
    return f"{n} of {most:g}" if n <= most else f"{n}, limit\u00a0{most:g}"


def _zone(feed: list[dict]) -> dict[str, Any] | None:
    """The risk zone line (stage 10b): once reached it stays on the screen as a fact for the
    rest of the day. The first account to reach it gives the time."""
    hits = [a for a in feed if a.get("code") == "risk_zone" and a.get("time_ms") is not None]
    if not hits:
        return None
    first = min(hits, key=lambda a: a["time_ms"])
    return {"threshold": (first.get("data") or {}).get("threshold"), "at_ms": first["time_ms"]}


def _not_recording(lines: list[str]) -> dict[str, Any]:
    """The calm state while nothing is recorded: "In order" would vouch for what nobody saw."""
    return {
        "level": "rec",
        "label": "Process mode · not recording",
        "phrase": "Your day so far",
        "sub": ["Your rules are not checked while nothing is recorded.", *lines],
    }


def signal(
    view: dict,
    pause_list: list[dict],
    naked_alerted: set,
    now: float | None,
    closed_ms: float | None = None,
    closed_by: str | None = None,
    held: Collection[tuple] = (),
) -> dict[str, Any]:
    feed = view["alerts"] or []
    by_limit = closed_by == "limit"  # the limit on rule breaks closed the day (D99)
    who = "your limit on rule breaks" if by_limit else "you"
    plan = view.get("plan") or []
    marked = (view.get("rules") or {}).get("marked") or {}
    positions = view["positions"]
    accounts = [a["no"] for a in view["accounts"]]
    base = {
        "plan": plan,
        "day": _day_result(view["accounts"]),
        "results": day_results(view["accounts"]),
        "summary": day_summary(view["accounts"]),
        "zone": _zone(feed),
    }

    naked = [
        p
        for p in positions
        if (p["account"], p["trade_no"]) in naked_alerted and p["no_stop_now_sec"] is not None
    ]
    if naked:
        p = max(naked, key=lambda x: x["no_stop_now_sec"])
        same = [x for x in naked if x["symbol"] == p["symbol"] and x["side"] == p["side"]]
        where = accounts_text([x["account"] for x in same])
        size = _span([x["size"] for x in same], fmt_size)
        facts = [f"{p['symbol']} {p['side']} {size}", where, _stop_rule(plan)]
        return base | {
            "level": "violation",
            "label": "Rule break · no stop",
            "phrase": "No stop. Set it now.",
            "sub": [" · ".join(x for x in facts if x)],
            "timer_sec": p["no_stop_now_sec"],
            "timer_note": "without a stop",
        }

    limits = _limits(feed)
    late_codes = LATE_CODES + (CLOSE_CODES if limits and closed_ms is not None else ())
    after = _held_entries(feed, positions, now, late_codes)
    if after:
        a = after[0]
        facts = _entry_facts(after, view)
        if closed_ms is not None:
            facts.append(f"{_closed_by(who)} at {fmt_time(closed_ms)}")
        sub = [" · ".join(x for x in facts if x), resume_text(a.get("data") or {})]
        if limits:
            sub.append(_entries_after(view, limits[0]["time_ms"]))
        elif (a.get("data") or {}).get("carried") and positions:
            sub.append(_REST_OPEN)
        return base | {
            "level": _loudest(after),
            "label": f"Rule break · {'add' if a['code'] in ADD_CODES else 'entry'} "
            f"after the {'limit' if limits else 'session'}",
            "phrase": f"{a.get('message')}.",
            "sub": sub,
            "since_ms": a["time_ms"],
            "after": sorted({x["account"] for x in after}),
            "added": sorted({x["account"] for x in after if x["code"] in ADD_CODES}),
            "over": "Day over" if limits else None,
        }
    if limits:
        a = limits[0]
        sub = [f"{a.get('message') or 'Limit reached'}."]
        everywhere = (a.get("data") or {}).get("count") == "breaks"  # all accounts together
        if a.get("account") is not None and not everywhere:
            sub[0] = f"{a.get('message')} on {accounts_text([a['account']], capital=False)}."
        sub[0] = _with_time(sub[0], a)
        # adding to the last trade that a limit on trades allows is no rule break (D133)
        free = everywhere or (a.get("data") or {}).get("count") == "trades"
        sub.append(_entries_after(view, a["time_ms"]) or (FOLLOW_UP if free else FOLLOW_UP_ADDS))
        from .checkout import closing_limit, limit_text

        # another limit was the first; the one on rule breaks ended the day later (D208)
        ended = None if everywhere else closing_limit(feed, closed_ms, closed_by)
        if everywhere or ended:
            sub[1] = sub[1].replace("A new entry today is", "A new entry today on any account is")
            if ended:
                sub.append(
                    f"Your limit of {limit_text(ended) or 'rule breaks'} ended the day "
                    f"at {fmt_time(ended['time_ms'])}."
                )
            elif by_limit:
                sub[0] += " This ended the day."
            if by_limit and positions:
                one = len(_group_copies(positions)) == 1
                sub.append(
                    f"The open position{'' if one else 's'} can be managed and closed."
                    + " Adding is reported as a rule break."
                    * bool((view.get("rules") or {}).get("day_closed"))
                )
        if a.get("code") == "session_deadline" and not by_limit:
            sub.append(_next_session(view, a))
        return base | {
            "level": "limit",
            "label": f"Limit · {LIMIT_REASON.get(a.get('code'), 'limit')}",
            "phrase": "Day over.",
            "sub": sub,
            "at_ms": a["time_ms"],
            "facts": _day_facts(view, now, over=True),
        }

    late = _held_entries(feed, positions, now, CLOSE_CODES) if closed_ms is not None else []
    if late:
        a = late[0]
        facts = [*_entry_facts(late, view), f"{_closed_by(who)} at {fmt_time(closed_ms)}"]
        cover = f"The rule covers {_all_accounts(len(accounts))}. " if len(accounts) > 1 else ""
        added = a.get("code") == "add_after_close"
        return base | {
            "level": _loudest(late),
            "label": f"Rule break · {'add' if added else 'entry'} after "
            f"{'the day ended' if by_limit else 'you ended the day'}",
            "phrase": f"{a.get('message')}.",
            "sub": [" · ".join(x for x in facts if x), f"{cover}Recording goes on."],
        }

    if now is not None:
        # the pause that ends last holds the screen: one press then releases every other one
        last = sorted(pause_list, key=lambda p: -p["end_ms"])
        for p in last if closed_ms is None else ():
            released = p["released_ms"]
            if p["start_ms"] <= now and (released is None or now < released):
                streak = p.get("streak")
                cover = (
                    f"The pause covers {_all_accounts(len(accounts))}." if len(accounts) > 1 else ""
                )
                phrase = "Pause. Step away from the desk."
                if p.get("kind") == "break":
                    after = p.get("after_min")
                    when = f" {after:g} min after the session start" if after else ""
                    first = f"Your plan: a break{when}, countdown {p.get('minutes')}:00."
                    label = "Break · on schedule"
                    phrase = "Break. Step away from the desk."
                    if len(accounts) > 1:
                        cover = f"It covers {_all_accounts(len(accounts))}."
                elif p.get("kind") == "risk":
                    first, label = _over_base(p), "Pause · above your usual risk"
                else:
                    first = (
                        _over_base(p) if p.get("risk_usd") is not None else ""
                    )  # the label says the rest
                    label = f"Pause · loss {streak} in a row" if streak else "Pause · losing streak"
                return base | {
                    "level": "pause",
                    "label": label,
                    "phrase": phrase,
                    "sub": [" ".join(x for x in (first, cover) if x)],
                    "pause": {
                        "start_ms": p["start_ms"],
                        "end_ms": p["end_ms"],
                        "awaiting_press": True,
                        "kind": p.get("kind") or "streak",
                    },
                }

        recent = [
            a for a in feed
            if a.get("severity") in ("pause", "violation") and a.get("time_ms") is not None
            and a.get("code")
            not in (*STOP_CODES, *PAUSE_CODES, *CLOSE_CODES, *MARKED_CODES, "resting_order")
            and (0 <= now - a["time_ms"] < HOLD_MS
                 or (a.get("account"), a.get("trade_no"), a.get("code")) in held)
        ]  # fmt: skip
        on_marked = _held_entries(feed, positions, now, MARKED_CODES)
        # held while the position is open; an alert newer than the entry still shows for its minute
        if on_marked and not any(x["time_ms"] > on_marked[0]["time_ms"] for x in recent):
            facts = _entry_facts(on_marked, view)
            if marked:
                facts.append(f"yesterday {reason(marked)}")
            told = ", and your second recipient gets a message" * bool(marked.get("message"))
            return base | {
                "level": "violation",
                "label": "Rule break · entry on a marked day",
                "phrase": "Entry on a marked day.",
                "sub": [
                    " · ".join(x for x in facts if x),
                    "Your setting after a day of rule breaks: every entry today, on any account, "
                    f"is reported{told}.",
                ],
            }
        if recent:
            a = max(recent, key=lambda x: (x["severity"] == "violation", x["time_ms"]))
            where = accounts_text([a["account"]]) if a.get("account") is not None else ""
            trade = f"trade {a['trade_no']}" if a.get("trade_no") is not None else ""
            return base | {
                "level": a["severity"],
                "label": alert_label(a),
                "phrase": say(a.get("message")),
                "sub": [
                    " · ".join(x for x in (where, trade) if x),
                    "Not a rule break. You can still set today's plan."
                    if a.get("code") == "no_plan"
                    else "Not a rule break."
                    if a.get("code") == "firm_limit"
                    else resume_text(a.get("data") or {}),
                ],
                "since_ms": a["time_ms"],
            }

    sessions = carried_sessions(view) if now is not None and closed_ms is None else []
    status = view.get("status") or {}
    # today's rules are not checked while nothing is recorded (D170); a finished day is not live
    unwatched = status.get("mode") == "live" and not status.get("recording")
    unwatched = unwatched and not status.get("replay")
    over = [s for s in sessions if s["traded"] and s["deadline_ms"] <= now]
    if over:
        s = max(over, key=lambda s: s["free_ms"] if s["free_ms"] is not None else float("inf"))
        if s["free_ms"] is None or now < s["free_ms"]:
            ended = _session_over(s, (view.get("rules") or {})["session_minutes"])
            return base | ended | {"facts": _day_facts(view, now, sessions, over=True)}
        ready = {
            "level": "ok",
            "label": "Process mode · calm",
            "phrase": "Ready for a new session",
            "sub": [
                "Your next entry starts it, with its own "
                f"{view['rules']['session_minutes']:g} min deadline."
            ],
        }
        broken_now = _broken_open(view, feed, closed_ms, who, resting=True)
        worries = _unguarded(view, resting=True)
        if broken_now is not None or worries:  # an open trade comes first, on any account
            calm = broken_now or _worry(worries)
            calm["sub"] += [f"A new session can start. {ready['sub'][0]}"]
        else:
            calm = _not_recording(ready["sub"]) if unwatched else ready
        return base | calm | {"facts": _day_facts(view, now, sessions)}

    broken_now = _broken_open(view, feed, closed_ms, who, resting=closed_ms is not None)
    if broken_now is not None:
        return base | broken_now

    groups = len(_group_copies(positions))
    breaks = len(rule_breaks(feed))
    worries = _unguarded(view, resting=closed_ms is not None)
    if closed_ms is not None:
        reported = (view.get("rules") or {}).get("day_closed")
        if positions:
            where = accounts_text([p["account"] for p in positions], capital=False)
            it = "The position" if groups == 1 else "The positions"
            lines = [
                f"Ended by {who} at {fmt_time(closed_ms)}. "
                f"{it} on {where} can be managed and closed."
            ]
            if reported:
                lines.append("Adding to it is an entry: it is reported as a rule break.")
            if not worries and (open_now := _stops_said(positions)):
                lines.append(open_now)
        else:
            early = (
                " before the daily limit" if any(c["label"] == "Daily limit" for c in plan) else ""
            )
            when = f" at {fmt_time(closed_ms)}" if breaks else ""  # else beside the phrase
            lines = [f"Ended by {who}{when}{early}. New entries stop here; recording goes on."]
            entered = _entries_after(view, closed_ms)
            if entered:
                lines.append(entered)
            elif reported:
                lines.append("A new entry today on any account is reported as a rule break.")
    elif positions:
        unbounded = _stops_said(positions)
        sub = (
            f"No alert is active. {unbounded}"
            if unbounded
            else "No alert is active. The open position has a stop."
            if len(positions) == 1
            else f"No alert is active. All {len(positions)} open positions have a stop."
        )
    else:
        sub = "No alert is active. No open positions."
    if closed_ms is None:
        lines = [sub]
        if marked:
            reported = marked.get("action") in ("alert", "message")
            lines.append(
                "Today is marked after a day of rule breaks"
                + (": an entry on any account is reported." if reported else ".")
            )
        for s in sessions:
            if s["deadline_ms"] > now:
                continue
            ended = f"Yesterday's session ended at {ny_time(s['deadline_ms'])} NY."
            if s["free_ms"] is None:
                lines.append(f"{ended} {_REST_OPEN}")
            elif now < s["free_ms"]:
                lines.append(
                    f"{ended} A new one can start from {ny_time(s['free_ms'])} NY, {REST_HOURS} "
                    "hours after your last trade closed; an entry before that is a rule break."
                )
    facts = _day_facts(view, now, sessions, over=closed_ms is not None)
    if closed_ms is not None:
        phrase = "Day ended"
        if worries:
            phrase += f" · {worries[0]['short']}"
            for w in worries:
                lines += w["sub"]
        elif positions:
            phrase += f" · {groups} position{'s' * (groups != 1)} open"
        elif breaks:
            phrase += f" · {breaks} rule break{'s' * (breaks != 1)}"
        # a day with rule breaks does not close in the calm state's green (D97)
        return base | {
            "level": "pause" if breaks or worries else "ok",
            "day_closed": True,
            "label": "Process mode · day ended",
            "phrase": phrase,
            **_blocks_of(worries),
            "at_ms": None if positions or breaks or worries else closed_ms,
            "sub": lines,
            "facts": facts,
        }
    if worries:
        return base | _worry(worries) | {"facts": facts}
    watch = watch_of(view)
    if watch and not watch["now"]:  # nothing can be broken: "In order" would be praise (D161)
        recording = (view.get("status") or {}).get("recording")
        why = [watch["reason"]]
        if watch["unset"] and watch["reason"] != UNSET:
            why.append(UNSET)
        if recording:  # what is open is known only while it is recorded
            why.append(lines[0].removeprefix("No alert is active. "))
        return base | {
            "level": "rec",
            "label": f"Process mode · {'recording' if recording else 'not recording'}",
            "phrase": "Recording your day" if recording else "Your day so far",
            "sub": [*why, *lines[1:]],
            "facts": facts,
        }
    if watch and watch["unset"]:
        lines.append(UNSET)
    if unwatched:  # what is open now is not known either
        return base | _not_recording(lines[1:]) | {"facts": facts}
    return base | {
        "level": "ok",
        "label": "Process mode · calm",
        "phrase": "In order",
        "sub": lines,
        "facts": facts,
    }


def _stops_said(positions: list[dict]) -> str:
    """Which open positions have no stop, or one on a part of the size; "" when all are covered."""
    n, said = len(positions), []
    if bare := sum(1 for p in positions if not p["has_stop"]):
        said.append(f"{bare} of {n} open positions have no stop yet.")
    if partly := [p for p in positions if _partly(p)]:
        if n == 1:
            said.append(f"The open position has a stop on {_cover(partly[0])}.")
        else:
            one = len(partly) == 1
            said.append(
                f"{len(partly)} of {n} open positions {'has' if one else 'have'} a stop on a part "
                "of the size."
            )
    return " ".join(said)


def _unguarded(view: dict, resting: bool) -> list[dict[str, Any]]:
    """What is open and no alert will speak of, the most pressing first: a position that is not
    followed (D177), one without a stop, one with a stop on a part of it (D209). None of them is a
    rule break. A position without a stop counts when it was held over midnight, or when only the
    rule for the time after the entry is on and its time has passed. `resting`: the day is closed
    or the session is over, and the screen would say that nothing more is to be done: then any
    position counts that was without a stop for longer than the trader's rule allows."""
    positions, rules, out = view["positions"], view.get("rules") or {}, []
    if lost := view.get("unfollowed"):
        one = len(lost) == 1
        where = accounts_text(sorted({p["account"] for p in lost}))
        out.append(
            {
                "label": "Open position · not followed",
                "phrase": "A position from an earlier day is not followed."
                if one
                else "Positions from an earlier day are not followed.",
                "short": f"{len(lost)} position{'s' * (not one)} not followed",
                "sub": [
                    " · ".join([", ".join(sorted({p["symbol"] for p in lost})), where]),
                    f"{'It was' if one else 'They were'} open at midnight NY and the recording of "
                    f"the entry is not here. No alert will come for {'it' if one else 'them'}.",
                ],
            }
        )
    within = rules.get("no_stop_alert_sec") or rules.get("stop_within_sec")
    if not within:
        return out

    def late(p: dict) -> bool:
        return (p.get("uncovered_now_sec") or 0.0) >= within

    reported = bool(rules.get("no_stop_alert_sec"))  # a stop that goes missing has its alert

    def silent(p: dict) -> bool:
        """Late, and no alert will say so. `stop_within` reports a position that never had a stop:
        its alert has a moment to arrive, so that this signal does not come just before it."""
        if resting or p.get("had_stop"):
            return late(p) and (resting or not reported)
        return not reported and (p.get("uncovered_now_sec") or 0.0) >= within + ALERT_LAG_SEC

    bare = [p for p in positions if not p["has_stop"] and (p.get("unwatched") or silent(p))]
    if bare:
        p, n = bare[0], len(_group_copies(bare))
        one, held = n == 1, all(p.get("unwatched") for p in bare)
        where = accounts_text(sorted({p["account"] for p in bare}))
        out.append(
            {
                "label": "No stop · held since yesterday" if held else "No stop",
                "phrase": f"No stop on {n} position{'s' * (not one)}."
                if not held
                else "No stop on the position you held over midnight."
                if one
                else "No stop on positions you held over midnight.",
                "short": f"no stop on {n} position{'s' * (not one)}",
                "sub": [
                    " · ".join([f"{p['symbol']} {p['side']}"] * one + [where]),
                    *[
                        f"{'It was' if one else 'They were'} opened on an earlier day and no rule "
                        f"watches {'it' if one else 'them'}: no alert will come."
                    ]
                    * held,
                    *["The risk is not bounded. Not a rule break."] * (not held and not reported),
                ],
                "bare": sorted({p["account"] for p in bare}),
            }
        )
    if partly := [p for p in positions if _partly(p) and late(p)]:
        p, groups = partly[0], _group_copies(partly)
        one, covers = len(groups) == 1, {_cover(x) for x in partly}
        where = accounts_text(sorted({p["account"] for p in partly}))
        out.append(
            {
                "label": "Stop · on a part of the position",
                "phrase": f"The stop is on {_cover(p)} only."
                if len(covers) == 1 and one
                else "The stop is on a part of the position only."
                if one
                else f"{len(groups)} positions have a stop on a part only.",
                "short": f"stop on a part of {len(groups)} position{'s' * (not one)}",
                "sub": [
                    " · ".join([f"{p['symbol']} {p['side']}"] * one + [where]),
                    "The risk of the rest is not bounded. Not a rule break.",
                ],
                "partly": sorted({p["account"] for p in partly}),
            }
        )
    return out


def _worry(worries: list[dict[str, Any]]) -> dict[str, Any]:
    """The amber signal for `_unguarded`: the first one large, the others in a line each."""
    first, *rest = worries
    return {
        "level": "pause",
        "label": first["label"],
        "phrase": first["phrase"],
        "sub": [*first["sub"], *(f"Also: {w['short']}." for w in rest)],
        **_blocks_of(worries),
    }


def _blocks_of(worries: list[dict[str, Any]]) -> dict[str, list[int]]:
    """The accounts whose block says so as well: with no stop, and with one on a part."""
    return {key: [no for w in worries for no in w.get(key, ())] for key in ("bare", "partly")}


def _day_facts(
    view: dict,
    now: float | None,
    sessions: list[dict[str, Any]] | None = None,
    over: bool = False,
) -> list[dict[str, Any]]:
    """The day in figures: the open risk, the session, the trades and the rule breaks. `over`: no
    entry is expected any more, so the time since the last loss is left out."""
    if sessions is None:
        sessions = carried_sessions(view) if now is not None else []
    positions, trades = view["positions"], view["trades"]
    risks = [p["risk_usd"] for p in positions if _bounded(p) and p["risk_usd"] is not None]
    losses = [t["exit_ms"] for t in trades if t.get("outcome") == "loss" and t["exit_ms"]]
    facts = []
    if positions:
        n = len(positions)
        open_risk, fees = ("not bounded", "") if len(risks) < n else _stop_sum(positions)
        facts.append(
            {
                "label": "Open risk at stop",
                "value": open_risk,
                "note": f"{fees} · " * bool(fees) + f"{n} position{'s' * (n != 1)}",
            }
        )
    for s in sessions:
        if now < s["deadline_ms"]:
            facts.append(
                {
                    "label": f"Session since {ny_time(s['start_ms'])}",
                    "value": f"until {ny_time(s['deadline_ms'])} NY",
                }
            )
            break
    limit = (view.get("rules") or {}).get("trade_limit")
    own = [t for t in trades if not t.get("carried")]  # as the limit counts them (D62)
    if own and limit:
        per_account: dict[int, int] = {}
        for t in own:
            per_account[t["account"]] = per_account.get(t["account"], 0) + 1
        label = "Trades today" if len(per_account) == 1 else "Trades, most on one account"
        facts.append({"label": label, "value": _of_limit(max(per_account.values()), limit)})
    facts += _rule_figures(view)
    if losses and now is not None and not over:
        facts.append({"label": "Since the last loss", "since_ms": max(losses)})
    return facts


# ---- orders that can still fill (D186)


def _held_back(
    view: dict, sig: dict, orders: Orders, closed_ms: float | None, closed_by: str | None
) -> tuple[Orders, str] | None:
    """The orders whose fill would be reported as an entry, or an add, the rules do not allow now,
    and why (`resting.WHEN`); None while the screen does not say so itself. An order is judged as
    its fill would be: "End the day" and the limit on rule breaks are of every account, another
    limit of its own one, and of the entries on the others with the rule for that."""
    limits = _limits(view["alerts"])
    if closed_ms is not None and not (closed_by == "limit" and limits):
        return orders, "limit" if closed_by == "limit" else "ended"
    if limits:
        state = LIMIT_STATES.get(limits[0].get("code"), "limit")
        across = bool((view.get("rules") or {}).get("cross_account"))
        everywhere = any((a.get("data") or {}).get("count") == "breaks" for a in limits)
        out = []
        for no, r in orders:
            own = [a for a in limits if a.get("account") == no]
            if r.trade is not None and not everywhere:
                # one held over midnight is judged by the rules of the day it was opened on (D168)
                own = [
                    a for a in own
                    if not r.trade.over_midnight and not _last_allowed(view, a, r.trade.no)
                ]  # fmt: skip
            if everywhere or own or (across and r.trade is None):
                out.append((no, r))
        return out, state
    if sig.get("pause"):  # an add inside a pause is no rule break
        entries = [(no, r) for no, r in orders if r.trade is None]
        return entries, "break" if sig["pause"]["kind"] == "break" else "pause"
    if sig["level"] == "limit":  # the session of the day before is over, its rest is not (D93)
        return [(no, r) for no, r in orders if r.trade is None], "session"
    return None


def _last_allowed(view: dict, a: dict, trade_no: int) -> bool:
    """Whether the limit `a` on trades allows adding to this trade, the last within it (D133)."""
    data = a.get("data") or {}
    if data.get("count") != "trades" or (data.get("value") or 0) > (data.get("max") or 0):
        return False
    last = a.get("trade_no")
    if last is None:  # reached by a change of the rules
        last = max(
            (t for t in view["trades"] if t["account"] == a["account"] and not t.get("carried")),
            key=lambda t: t["entry_ms"] or 0, default={},
        ).get("trade_no")  # fmt: skip
    return trade_no == last


def _with_orders(
    view: dict, sig: dict, orders: Orders, closed_ms: float | None, closed_by: str | None
) -> tuple[dict, dict[str, Any] | None]:
    """The signal with the orders it holds back from, and what "End the day now?" says of the orders
    that wait: the day's end cancels none of them."""
    count = len({a["no"] for a in view["accounts"]} | {no for no, _ in orders})
    names = {r.account_id: no for no, r in orders}

    def where(account_ids: tuple[str, ...]) -> str:
        if count < 2:
            return ""
        if len(account_ids) == count:
            return f" on {'both' if count == 2 else f'all {count}'} accounts"
        return f" on {accounts_text([names[i] for i in account_ids], capital=False)}"

    every = [r for _, r in orders]
    ask = None
    if closed_ms is None:
        ask = block(every, f"Blackbox does not cancel orders. {follows(every, 'ended')}", where)
    found = _held_back(view, sig, orders, closed_ms, closed_by)
    if found is None or sig.get("timer_sec") is not None:  # "No stop. Set it now." comes first
        return sig, ask
    mine, state = [r for _, r in found[0]], found[1]
    waiting = block(mine, follows(mine, state), where)
    if waiting is None:
        return sig, ask
    sig = sig | {"waiting": waiting}
    # what a new entry would be, the orders' own line says
    lines = [
        " ".join(s for s in re.split(r"(?<=\.) ", x) if "reported as a rule break" not in s)
        for x in sig.get("sub") or []
    ]
    sig["sub"] = [x for x in lines if x]
    if sig.get("day_closed"):  # not the calm green: something can still open a trade
        n = waiting["count"]
        sig |= {"level": "pause", "at_ms": None}
        if not view["positions"] and not view.get("unfollowed"):
            sig["phrase"] = f"Day ended · {n} order{'s' * (n != 1)} waiting"
            who = "your limit on rule breaks" if closed_by == "limit" else "you"
            sig["sub"] = [f"Ended by {who} at {fmt_time(closed_ms)}. Recording goes on."]
            entered = _entries_after(view, closed_ms)
            sig["sub"] += [entered] if entered else []
    return sig, ask


def _after_loss(view: dict, pause_list: list[dict]) -> dict[str, Any] | None:
    """The trader's own rule beside the time since the last loss (D160): no new entry on the
    accounts where one would be reported now as a fast re-entry. The rule judges each account by its
    last closed trade; one that has entered since that trade is left out. None while something
    stronger holds the trader: a pause, a break, a day that is over, a marked day. `until_ms`: from
    then on the page hides it by itself."""
    rules, now = view.get("rules") or {}, view["now_ms"]
    window = (rules.get("reentry_sec") or 0) * 1000
    if not window or now is None or not (view.get("status") or {}).get("recording"):
        return None
    paused = any(
        p["start_ms"] <= now and (p["released_ms"] is None or now < p["released_ms"])
        for p in pause_list
    )
    if paused or rules.get("marked") or _limits(view["alerts"]) or _rests(view, now):
        return None
    ends: dict[int, float] = {}  # the accounts to wait on -> when their last trade closed
    latest = 0.0
    for no in (a["no"] for a in view["accounts"]):
        mine = [t for t in view["trades"] if t["account"] == no and not t.get("carried")]
        end = max((t["exit_ms"] for t in mine if t["exit_ms"]), default=0.0)
        entry = max((t["entry_ms"] for t in mine if t["entry_ms"]), default=0.0)
        latest = max(latest, end, entry)
        lost = all(t["outcome"] == "loss" for t in mine if t["exit_ms"] == end)
        if lost and entry < end and now < end + window:
            ends[no] = end
    if not ends:
        return None
    on = ""
    if len(ends) < len(view["accounts"]):
        if now - latest < COPY_MS:
            return None  # copies reach the accounts seconds apart: no names that change at once
        on = f" on {accounts_text(list(ends), capital=False)}"
    return {
        "until_ms": max(ends.values()) + window,
        "text": f"your rule: no new entry{on} for",
        "value": duration(rules["reentry_sec"]),
    }


def _rests(view: dict, now: float) -> bool:
    """A session of the day before is over and its rest is not (D93): the screen says so."""
    return any(
        s["traded"] and s["deadline_ms"] <= now and (s["free_ms"] is None or now < s["free_ms"])
        for s in carried_sessions(view)
    )


def _with_time(text: str, a: dict) -> str:
    """The line of a reached limit with its time (D126), beside what was reached."""
    at = f"at {fmt_time(a['time_ms'])}"
    if " reached: " in text:
        return text.replace(" reached: ", f" reached {at}: ", 1)
    return f"{text[:-1]}{', reached' if a.get('code') == 'session_deadline' else ''} {at}."


def _entries_after(view: dict, ms: float) -> str:
    """How many entries followed a limit or the trader's close; "" for none. Copies are one."""
    trades = [t for t in view["trades"] if not t.get("carried") and t["entry_ms"] is not None]
    late = [g[0]["entry_ms"] for g in _group_copies(trades) if g[0]["entry_ms"] > ms]
    if not late:
        return ""
    if len(late) == 1:
        return f"1 entry after that, at {fmt_time(late[0])}."
    return f"{len(late)} entries after that · last at {fmt_time(max(late))}."


def _closed_by(who: str) -> str:
    return f"{who} ended the day"


def _over_base(p: dict) -> str:
    """Why the pause after a trade above the usual risk holds."""
    if p.get("risk_usd") is None or p.get("base_usd") is None:
        return "This trade was above your usual risk."
    risk, base = (fmt_usd(p[k]).removesuffix(".00") for k in ("risk_usd", "base_usd"))
    return f"The trade risked {risk} at the stop, your usual risk is {base}."


def _broken_open(
    view: dict, feed: list[dict], closed_ms: float | None, who: str, resting: bool
) -> dict[str, Any] | None:
    """The state of open trades that broke a rule: what was broken, the size and the risk now. It
    stays until they are closed, also when the size was cut back: the rule was broken. `resting`:
    see `_unguarded`, for the other positions."""
    keys = {x for touched in rule_breaks(feed) for x in touched}
    groups = [
        g for g in _group_copies(view["positions"])
        if any((p["account"], p["trade_no"]) in keys for p in g)
    ]  # fmt: skip
    if not groups:
        return None
    base_risk = (view.get("rules") or {}).get("base_risk_usd")
    lines, accounts = [], set()
    for g in groups:
        p = next(p for p in g if (p["account"], p["trade_no"]) in keys)
        accounts |= {x["account"] for x in g if (x["account"], x["trade_no"]) in keys}
        key = (p["account"], p["trade_no"])
        mine = [a for a in feed if is_break(a) and (a.get("account"), a.get("trade_no")) == key]
        said: dict[str, str] = {}
        for a in fold_adds(mine):  # one rule, one line, however often it fired
            text = say(a.get("message"))
            said[a["code"]] = text.partition(", ")[0] if a["code"] == "size_increase" else text
        if len(groups) > 1:
            lines.append(f"{p['symbol']} {p['side']}: {' · '.join(said.values())}.")
            continue
        lines.append(" · ".join(said.values()) + ".")
        if not p["has_stop"]:
            lines.append("It has no stop: the risk is not bounded.")
        elif _partly(p):
            lines.append(f"The stop is on {_cover(p)}: the risk is not bounded.")
        elif p["risk_usd"] is not None and p["risk_usd"] > 0 and p["has_stop"]:
            each = " on each account" if len(g) > 1 else ""
            own = f", usual risk {fmt_usd(base_risk).removesuffix('.00')}" if base_risk else ""
            lines.append(
                f"Size now {fmt_size(p['size'])}, {fmt_usd(p['risk_usd'])} at stop{each}{own}."
            )
    one = len(groups) == 1
    told = [p for g in groups for p in g] if one else []  # its stop is in the line above
    others = [p for p in view["positions"] if p not in told]
    unguarded = _unguarded(view | {"positions": others}, resting=resting)
    lines += [f"Also: {w['short']}." for w in unguarded]
    if closed_ms is not None:
        said = _closed_by(who)
        lines.append(f"{said[0].upper()}{said[1:]} at {fmt_time(closed_ms)}.")
    lines.append(f"This stays until the {'trade is' if one else 'trades are'} closed.")
    return {
        "level": "pause",
        "label": f"Rule break · trade{'' if one else 's'} still open",
        "phrase": "This trade broke your rules."
        if one
        else f"{len(groups)} open trades broke your rules.",
        "sub": lines,
        "broken": sorted(accounts),
    }


# --------------------------------------------------------------------------- past midnight (D93)

_REST_OPEN = (
    f"The {REST_HOURS} hours before a new session start when your position is closed. "
    "A new entry before that is reported as a rule break."
)


def _carried(a: dict) -> bool:
    return a.get("code") == "session_deadline" and bool((a.get("data") or {}).get("carried"))


def _last_close(trades: list[dict], ms: float, last: float) -> float | None:
    """The last close before `ms` (`last`: the one of the day before), None with a position open
    at that time. A close seen only as a gap has no time of its own and is left out."""
    for t in trades:
        if t["entry_ms"] is not None and t["entry_ms"] >= ms:
            continue
        if t["open"] or (t["exit_ms"] is not None and t["exit_ms"] > ms):
            return None
        if t["exit_ms"] is not None:
            last = max(last, t["exit_ms"])
    return last


def carried_sessions(view: dict) -> list[dict[str, Any]]:
    """The sessions of the day before that still hold: `accounts` (none for one with no trade in
    today's log), `start_ms`, `deadline_ms`, `free_ms` (when a new session can start, None while a
    position is open) and `traded`, whether the account entered today. One that a new session
    replaced is left out. Empty when no deadline counts from the first fill."""
    rules = view.get("rules") or {}
    minutes = rules.get("session_minutes")
    rows = rules.get("sessions") or []
    if minutes is None or not rows:
        return []
    numbered = [r for r in rows if r.get("account") is not None]
    waiting = [r for r in rows if r.get("account") is None]
    for r in numbered:  # the same session, written again once its account had a number
        same = next((w for w in waiting if w["start_ms"] == r["start_ms"]), None)
        if same is not None:
            waiting.remove(same)
    taken = {r["account"] for r in numbered}
    out = []
    for r in [*numbered, *waiting]:
        if r.get("account") is not None:
            trades = [t for t in view["trades"] if t["account"] == r["account"]]
        else:  # nothing entered today: at most a position held since yesterday
            trades = [t for t in view["trades"] if t["account"] not in taken and t.get("carried")]
        last = r.get("last_exit_ms") or r["start_ms"]
        replaced = traded = False
        for t in sorted(trades, key=lambda t: t["entry_ms"] or 0):
            if t.get("carried") or t["entry_ms"] is None:
                continue
            before = _last_close(trades, t["entry_ms"], last)
            if before is not None and t["entry_ms"] - before >= REST_MS:
                replaced = True
                break
            traded = True
        if replaced:
            continue
        end = _last_close(trades, float("inf"), last)
        if r.get("open") and not any(t.get("carried") for t in trades):
            end = None  # held since yesterday, not in today's log yet
        out.append(
            {
                "accounts": {t["account"] for t in trades} | {r.get("account")} - {None},
                "start_ms": r["start_ms"],
                "deadline_ms": r["start_ms"] + minutes * 60_000,
                "closed_ms": end,
                "free_ms": None if end is None else end + REST_MS,
                "traded": traded,
            }
        )
    return out


def _session_over(s: dict[str, Any], minutes: float) -> dict[str, Any]:
    sub = [
        f"{minutes:g} min since the session start at {ny_time(s['start_ms'])}. "
        f"Deadline reached at {ny_time(s['deadline_ms'])}."
    ]
    if s["free_ms"] is None:
        sub.append(_REST_OPEN)
    else:
        sub.append(
            f"{REST_HOURS} hours after your last trade closed at {ny_time(s['closed_ms'])}. "
            "An entry before that is reported as a rule break."
        )
    return {
        "level": "limit",
        "label": "Limit · session over",
        "phrase": "Session over.",
        "sub": sub,
        "resume_ms": s["free_ms"],
    }


def _next_session(view: dict, a: dict) -> str:
    """After today's own deadline: when the next session can start. "" when the day plan sets it."""
    if (view.get("rules") or {}).get("session_minutes") is None:
        return ""
    day = trading_day(int(a["time_ms"])) + timedelta(days=1)
    midnight = trading_day_start_ms(day)
    mine = [t for t in view["trades"] if t["account"] == a.get("account")]
    if any(t["open"] for t in mine):
        return (
            f"The next session can start after midnight NY, {REST_HOURS} hours after your "
            "position is closed at the earliest."
        )
    free = max((t["exit_ms"] or 0 for t in mine), default=0) + REST_MS
    if free <= midnight:
        return "The next session can start after midnight NY."
    return (
        f"The next session can start from {ny_time(free)} NY, {REST_HOURS} hours after your last "
        "trade closed."
    )


def _entry_facts(alerts: list[dict], view: dict) -> list[str]:
    """What was opened, where and when, for the alerts of one entry (`_held_entries`)."""
    a = alerts[0]
    key = (a.get("account"), a.get("trade_no"))
    nos = sorted({x["account"] for x in alerts if isinstance(x.get("account"), int)})
    trade = next((t for t in view["trades"] if (t["account"], t["trade_no"]) == key), None)
    what = ""
    if trade is not None:
        copies = {(x.get("account"), x.get("trade_no")) for x in alerts}
        sizes = [p["size"] for p in view["positions"] if (p["account"], p["trade_no"]) in copies]
        what = f"{trade['symbol']} {trade['side']}"
        if sizes:
            what += f" {_span(sizes, fmt_size)}"
    where = accounts_text(nos, capital=len(nos) == 1) if nos else ""
    return [what, f"{where} at {fmt_time(a['time_ms'])}".strip()]


def _held_entries(
    feed: list[dict], positions: list[dict], now: float | None, codes: tuple[str, ...]
) -> list[dict[str, Any]]:
    """The newest alerts of `codes` about an entry, one per account: held while the position is
    open, and at least `HOLD_MS`."""
    open_now = {(p["account"], p["trade_no"]) for p in positions}
    held = [
        a for a in feed
        if a.get("code") in codes and a.get("time_ms") is not None
        and (
            (a.get("account"), a.get("trade_no")) in open_now
            or (now is not None and 0 <= now - a["time_ms"] < HOLD_MS)
        )
    ]  # fmt: skip
    if not held:
        return []
    newest = max(a["time_ms"] for a in held)
    return [a for a in held if newest - a["time_ms"] <= COPY_MS]


def _loudest(entries: list[dict]) -> str:
    """The level of entries after a limit or the close: how loud one after "End the day" is, the
    trader chooses (D161); the others are always red."""
    return "pause" if all(a.get("severity") == "pause" for a in entries) else "violation"


# --------------------------------------------------------------------------- accounts


def _tile_lines(mine: list[dict], reported: bool) -> list[str]:
    """What is open on one account, and its risk: of every position together, as in "Open risk at
    stop". `reported`: the state already says "No stop", with its timer."""
    if not mine:
        return ["no position", ""]
    n = len(mine)
    p = mine[0]
    what = f"{p['symbol']} · {_side(p['side'])} · {fmt_size(p['size'])}"
    bare = sum(1 for p in mine if not p["has_stop"])
    risks = [p["risk_usd"] for p in mine if p["risk_usd"] is not None]
    if 0 < bare < n:
        risk = f"{bare} without a stop"
    elif bare:
        risk = "" if reported else "no stop"
    elif any(_partly(p) for p in mine):
        risk = "risk not bounded"
    else:
        risk = f"{_stop_sum(mine)[0]} at stop" if len(risks) == n else ""
    return [what if n == 1 else f"{n} positions", risk]


def _table_row(s: dict, mine: list[dict], state: bool, reported: bool) -> dict[str, str]:
    """One account in the table of many: its day in dollars and R, the risk of what is open and what
    explains them. `state`: the last column has the state of the account, so the risk goes under the
    row; `reported`: that state is "No stop"."""
    more = []
    r = fmt_r(s["net_r"]) if s["closed"] and s["net_r"] is not None else ""
    if s["closed"] and not r:
        more.append(NO_STOP_R if s.get("entries_known", True) else NO_ENTRY_R)
    elif r and s["trades_with_r"] < s["closed"]:
        more.append(f"R on {s['trades_with_r']} of {s['closed']} trades")
    if r and s.get("risk_grew"):
        more.append(f"risk grew {fmt_times(s['risk_grew'])}")
    n, bare = len(mine), sum(1 for p in mine if not p["has_stop"])
    risks = [p["risk_usd"] for p in mine if p["risk_usd"] is not None]
    if not mine:
        risk = "flat"
    elif bare:
        risk = "no stop" if bare == n else f"{bare} without a stop"
    elif any(_partly(p) for p in mine):
        risk = "not bounded"
    else:
        risk = _stop_sum(mine)[0] if len(risks) == n else "open"
    if state and mine and not reported:
        if bare:
            what = "position" if n == 1 else f"{bare} of {n} positions"
            more.append(f"{what} without a stop")
        elif risk == "not bounded":
            more.append("risk not bounded")
        else:
            more.append(f"{risk} at stop" if len(risks) == n else "position open")
    return {
        "usd": fmt_usd(s["net_usd"], plus=True) if s["closed"] else "—",
        "r": r,
        "risk": risk,
        "more": " · ".join(more),
    }


def account_tiles(
    view: dict, sig: dict, naked_alerted: set, now: float | None, closed: bool = False
) -> list[dict[str, Any]]:
    feed = view["alerts"] or []
    late = _held_entries(feed, view["positions"], now, CLOSE_CODES) if closed else []
    after_close = {a.get("account"): a for a in late}
    on_marked = {
        a.get("account") for a in _held_entries(feed, view["positions"], now, MARKED_CODES)
    }
    tiles = []
    for acc in view["accounts"]:
        no = acc["no"]
        mine = [p for p in view["positions"] if p["account"] == no]
        level, state = ("ok", "Trading") if mine else ("flat", "Flat")
        since = None
        lost = not mine and any(p["account"] == no for p in view.get("unfollowed") or [])
        if lost:
            level, state = "pause", "Not followed"
        naked = [
            p
            for p in mine
            if (no, p["trade_no"]) in naked_alerted and p["no_stop_now_sec"] is not None
        ]
        recent = [
            a for a in feed
            if a.get("account") == no and a.get("severity") in ("pause", "violation")
            and a.get("time_ms") is not None
            and now is not None
            and 0 <= now - a["time_ms"] < HOLD_MS
            and a.get("code") not in (*STOP_CODES, *MARKED_CODES, "resting_order")
        ]  # fmt: skip
        if naked:
            level, state = "violation", "No stop"
            since = max(p["no_stop_now_sec"] for p in naked)  # as the large signal
        elif no in sig.get("after", ()):
            added = no in sig.get("added", ())
            over = "Added after the limit" if added else "Entry after the limit"
            early = "Added too late" if added else "Too early"
            level, state = sig["level"], over if sig["over"] else early
        elif sig["level"] == "limit" or sig.get("over"):
            level, state = "limit", "Session over" if "resume_ms" in sig else "Day over"
        elif no in after_close:
            level = _loudest([after_close[no]])
            added = after_close[no].get("code") == "add_after_close"
            state = "Added after day ended" if added else "Entry after day ended"
        elif sig["level"] == "pause" and sig.get("pause"):
            level = "pause"
            state = "Break" if sig["pause"].get("kind") == "break" else "Pause"
        elif recent:
            a = recent[-1]
            level, state = a["severity"], _tile_text(a)
        elif no in sig.get("broken", ()):
            level, state = "pause", "Rule break"
        elif no in sig.get("bare", ()):
            level, state = "pause", "No stop"
        elif no in sig.get("partly", ()):
            level, state = "pause", "Stop on a part"
        elif no in on_marked:
            level, state = "violation", "Marked day"
        tiles.append(
            {
                "no": no,
                "name": account_text(no),
                "short": short_text(no),
                "level": level,
                "state": state,
                "since_sec": since,
                "lines": ["position open", ""] if lost else _tile_lines(mine, state == "No stop"),
            }
        )
    weight = {"violation": 0, "limit": 1, "pause": 2}
    if len(tiles) <= FEW:
        tiles.sort(key=lambda t: (weight.get(t["level"], 3), t["no"]))
        return tiles
    # many accounts are a table (D149): the lowest day on top, the nearest to a daily limit
    day = {a["no"]: a["summary"] for a in view["accounts"]}
    for t in tiles:
        mine = [p for p in view["positions"] if p["account"] == t["no"]]
        t["row"] = _table_row(day[t["no"]], mine, t["level"] in weight, t["state"] == "No stop")
        if t["lines"][0] == "position open":
            t["row"]["risk"] = "open"  # not followed: its risk is not known
    tiles.sort(
        key=lambda t: (
            weight.get(t["level"], 3),
            day[t["no"]]["net_usd"] if day[t["no"]]["closed"] else float("inf"),
            t["no"],
        )
    )
    return tiles


def session_view(
    view: dict,
    pause_list: list[dict],
    presses: list[dict] | None,
    offset: float,
    process_mode: bool,
    held: Collection[tuple] = (),
    orders: Orders = (),
) -> dict[str, Any]:
    """The `session` part of the day view; `view` is the rest of it. `held`: see `view_of`.
    `orders`: those that can still open or enlarge a position, with their account (D186)."""
    now = view["now_ms"]
    naked_alerted = {
        (a.get("account"), a.get("trade_no"))
        for a in view["alerts"] or []
        if a.get("code") in STOP_CODES and a.get("trade_no") is not None
    }
    press = day_close(presses)
    closed_ms = press_time(press, offset) if press is not None else None
    closed_by = (press.get("by") or "you") if press is not None else None
    sig = signal(view, pause_list, naked_alerted, now, closed_ms, closed_by, held)
    sig, ask = _with_orders(view, sig, orders, closed_ms, closed_by)
    calm = sig["level"] in ("ok", "rec") or sig.get("day_closed", False)
    from .kept import kept
    from .one_account import by_account

    # how the day goes, apart from the signal and the same in every state (D102)
    day = kept(view, view["alerts"], presses, offset, now, closed_ms, closed_by)
    over = closed_ms is not None or bool(sig.get("over"))
    facts = sig["facts"] if "facts" in sig else _day_facts(view, now, over=over)
    rule = _after_loss(view, pause_list)
    if rule is not None:
        facts = [f | {"rule": rule} if "since_ms" in f else f for f in facts]
    shown = [k for k in day if k["key"] != "rules"]
    today = {"facts": facts, "kept": shown, "breaks": break_list(view)}
    if not process_mode and calm:
        sig["label"] = (
            "Day ended" if closed_ms is not None
            else "Calm" if sig["level"] == "ok"
            else sig["label"].partition(" · ")[2].capitalize()
        )  # fmt: skip
    tiles = account_tiles(view, sig, naked_alerted, now, closed_ms is not None)
    alerts = alert_rows(view["alerts"])
    close = None
    if closed_ms is not None:
        # what was open at the close, not what is open now
        open_then = [
            t for t in view["trades"]
            if t["entry_ms"] < closed_ms and (t["exit_ms"] is None or t["exit_ms"] > closed_ms)
        ]  # fmt: skip
        nos = [a["no"] for a in view["accounts"]]
        # first, so that it stays above the alerts of the same moment, which led to it
        close = close_row(closed_ms, nos, len(_group_copies(open_then)), closed_by)
        alerts.insert(0, close)
        alerts.sort(key=lambda a: -a["time_ms"])
    trades = trade_rows(view["trades"], view["alerts"])
    if len(view["accounts"]) == 1:  # the name of the only account is not said on every row (D208)
        unnamed(view["accounts"][0]["no"], alerts, trades)
    urges = [press_time(p, offset) for p in presses or [] if p["kind"] == "urge"]
    attention = sum(1 for t in tiles if t["level"] in ("violation", "pause", "limit"))
    return {
        "process_mode": process_mode,
        "signal": sig,
        "today": today,
        "accounts": tiles,
        "attention": attention,
        "positions": position_rows(view["positions"], view["trades"], naked_alerted, now),
        "trades": trades,
        "alerts": alerts,
        "by_account": by_account(view, naked_alerted, presses, offset, today, close),
        "urges": {"count": len(urges), "last_ms": max(urges) if urges else None},
        "closed_ms": closed_ms,
        "closed_by": closed_by,
        "ask_orders": ask,  # beside "End the day now?"
        # the size hint is gone (D116); a page opened before the update still reads it
        "hint": {"risk_usd": None, "loaded": False, "markets": []},
    }

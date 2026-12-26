"""The chronology of a day and where past days ended, for the day report (stage 10d, D58).

Computed from the recording each time, never stored. Every account has a chronology and past days of
its own, and the day of several accounts has one more (D150): the moments of the trader, copies of
one entry counted once. The results of two accounts are never summed (D147), so that one has no
result, no peak and no limit of its own. The past days come from `trades_<day>.csv` and
`alerts_<day>.jsonl` beside the raw log, up to the report's own day, so the report of an old day
never looks ahead.

Facts only. What was not recorded is `None` ("unknown" on the page), never a zero.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from .breaks import BROKEN_TEXT, breaks, by_rules
from .checkout import closing_limit, facts, limit_text
from .many import FEW, count_text
from .one_account import OWN_KEPT
from .session import (
    CLOSE_CODES,
    COPY_MS,
    _group_copies,
    closed_text,
    judged_groups,
    pauses,
    short_text,
)

SIGNS = ("fast_reentry", "size_increase", "size_vs_base")  # the first sign is the earliest of these
URGE_WINDOW_MIN = 10  # an entry this soon after an urge press counts as following it
LEVELS = ("flat", "pause", "violation", "limit")  # how an event is marked, the loudest last
# the order within one moment
KINDS = ("loosened", "sign", "break", "limit", "last", "last_add", "peak", "close")
DAY_FILE = re.compile(r"(trades|events)_(\d{4}-\d{2}-\d{2})\.(csv|jsonl|jsonl\.gz)")
UNSURE = {"gap", "restart"}  # flags that make a trade's result itself uncertain (D26, D30)
DAY_NAME = re.compile(r"\d{4}-\d{2}-\d{2}")


SAME_MS = 2000  # a limit and the close it caused, written a moment apart, are one event


def _gap(a_ms: float, b_ms: float) -> float:
    """Seconds between two moments as their clocks show them: whole seconds, never rounded up."""
    return float(b_ms // 1000 - a_ms // 1000)


def _words(sec: float) -> str:
    sec = max(0, round(sec))
    if sec < 60:
        return f"{sec} s"
    minutes, s = divmod(sec, 60)
    if minutes < 60:
        return f"{minutes} min {s} s" if s else f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def _net(trades: Iterable[dict]) -> float:
    return sum(t["result_usd_net"] or 0.0 for t in trades if t["exit_ms"] is not None)


def names_text(nos: Iterable[int]) -> str:
    """The accounts inside a line that says the environment elsewhere: "··0377, ··4821", more than
    `FEW` counted."""
    nos = sorted(set(nos))
    return ", ".join(short_text(no) for no in nos) if len(nos) <= FEW else count_text(len(nos))


def _shared(a: dict | None) -> bool:
    """A limit on rule breaks: one for all accounts together (D99), wherever it was reached."""
    return a is not None and (a.get("data") or {}).get("count") == "breaks"


def own_feed(feed: list[dict] | None, no: int) -> list[dict] | None:
    """The alerts of one account, with the limits that hold on every account."""
    if feed is None:
        return None
    return [
        a for a in feed
        if a.get("account") == no or a.get("code") == "daily_limit" and _shared(a)
    ]  # fmt: skip


def first_entries(trades: list[dict]) -> dict[int, float]:
    """When the entry of each trade (by `id()`) was made first on any account."""
    return {id(t): g[0]["entry_ms"] for g in _group_copies(trades) for t in g}


def first_limit(feed: list[dict] | None) -> dict[str, Any] | None:
    """The first daily limit the trader set that was reached that day in `feed`."""
    hits = [a for a in feed or [] if a.get("code") == "daily_limit" and a.get("time_ms")]
    return min(hits, key=lambda a: a["time_ms"]) if hits else None


def limit_set(rows: Iterable[dict]) -> bool:
    """Whether a daily limit was on that day (the settings in the alert file)."""
    return any(
        r.get("template") == "daily_limit" and (r.get("params") or {}).get("enabled", True)
        for row in rows
        if row.get("type") in ("config", "settings") and isinstance(row.get("rules"), dict)
        for r in row["rules"].values()
        if isinstance(r, dict)
    )


def entries_after(
    groups: list[list[dict]], ms: float, first: dict[int, float] | None = None
) -> list[list[dict]]:
    """Entries after a moment. A copy of an entry made at or before it is not a new one. `first`:
    `first_entries` of the whole day, for a moment of all accounts in the day of one of them."""
    return [g for g in groups if (first or {}).get(id(g[0]), g[0]["entry_ms"]) > ms]


def after_limit(groups: list[list[dict]], limit: dict, first: dict[int, float]) -> list[list[dict]]:
    """Entries after a daily limit. Only one of all accounts looks at the entry a copy follows."""
    return entries_after(groups, limit["time_ms"], first if _shared(limit) else None)


def adds(trades: list[dict]) -> list[float]:
    """When every add of the day was made, oldest first. Copies of one add, in the same market and
    direction on several accounts within 5 s, are one."""
    out: list[tuple[float, tuple, set[int]]] = []
    for ms, where, account in sorted(
        (ms, (t.get("symbol"), t.get("side")), t["account"])
        for t in trades
        for ms in t.get("add_ms") or []
    ):
        for at, market, accounts in out:
            if market == where and ms - at <= COPY_MS and account not in accounts:
                accounts.add(account)
                break
        else:
            out.append((ms, where, {account}))
    return [ms for ms, _, _ in out]


# --------------------------------------------------------------------------- one day


def _sign_text(a: dict) -> str:
    data = a.get("data") or {}
    after = data.get("after_sec")
    if a["code"] == "fast_reentry":
        return "fast re-entry" + (f", {_words(after)} after a loss" if after is not None else "")
    if a["code"] == "size_increase":
        tail = f", {_words(after)} after the entry" if after is not None else ""
        return "size increase" + tail
    ratio = data.get("ratio")
    return f"{ratio:.1f}× your usual risk" if ratio is not None else "above your usual risk"


def _merge(events: list[dict]) -> list[dict]:
    """Events in time order; those about one entry (a sign that is also the last entry) are one,
    when they were on the same accounts."""
    out: list[dict] = []
    for e in sorted(events, key=lambda e: (e["time_ms"], KINDS.index(e["kind"]))):
        prev = out[-1] if out else None
        near = prev and e["time_ms"] - prev["time_ms"] <= COPY_MS
        if near and prev["entry"] and e["entry"] and prev["on"] == e["on"]:
            the = "" if e["kind"] == "limit" else "the "  # "also daily limit reached"
            prev["title"] += f", also {the}{e['title'][0].lower()}{e['title'][1:]}"
            if e["text"] and e["text"] not in prev["text"]:  # "size increase" is said once
                prev["text"] = " · ".join(x for x in (prev["text"], e["text"]) if x)
            prev["level"] = max(prev["level"], e["level"], key=LEVELS.index)
        else:
            out.append(dict(e))
    for e in out:
        del e["entry"]
    return out


def _bands(pause_list: list[dict]) -> list[dict[str, Any]]:
    """The pauses as time bands, overlapping ones (copies on several accounts) joined. `end_ms`
    None: never released, the pause held to the end of the recording."""
    out: list[dict[str, Any]] = []
    for p in sorted(pause_list, key=lambda p: p["start_ms"]):
        start, end = p["start_ms"], p["released_ms"]
        if out and (out[-1]["end_ms"] is None or start <= out[-1]["end_ms"]):
            if end is None or out[-1]["end_ms"] is None:
                out[-1]["end_ms"] = None
            else:
                out[-1]["end_ms"] = max(out[-1]["end_ms"], end)
        else:
            out.append({"start_ms": start, "end_ms": end, "kind": p["kind"]})
    return out


def account_days(
    view: dict[str, Any], feed: list[dict] | None, presses: list[dict] | None
) -> dict[int, dict[str, Any] | None]:
    """The chronology of every account by itself: the same function on its own rows. A pause holds
    on every account, so its bands are those of the whole day, and with several accounts only what
    is kept trade by trade, and the limit, is kept by one of them."""
    first = first_entries(view["trades"])
    bands = _bands(pauses(feed, presses, view["status"].get("clock_offset_ms") or 0.0))
    out: dict[int, dict[str, Any] | None] = {}
    for acc in view["accounts"]:
        no = acc["no"]
        mine = {**view, "accounts": [acc]} | {
            k: [x for x in view.get(k) or [] if x["account"] == no] for k in ("trades", "positions")
        }
        c = out[no] = chronology(mine, own_feed(feed, no), presses, first)
        if c is None:
            continue
        c["pauses"] = bands
        if len(view["accounts"]) > 1 and c["kept"] is not None:
            c["kept"] = [k for k in c["kept"] if k["key"] in (*OWN_KEPT, "limit")]
    return out


def chronology(
    view: dict[str, Any],
    feed: list[dict] | None,
    presses: list[dict] | None,
    first: dict[int, float] | None = None,
) -> dict[str, Any] | None:
    """The day of `view`, or None without an entry that day. `feed`: every alert of the
    day, also of rules not shown on the dashboard; None = alerts did not run. `first`: see
    `entries_after`. With several accounts every moment says whose it was (`on`, "" for all of
    them), and what is of one account alone is left out."""
    trades = view["trades"]
    groups = _group_copies([t for t in trades if not t.get("carried")])
    if not groups:  # no trade, or only one opened before midnight
        return None
    offset = view["status"].get("clock_offset_ms") or 0.0
    start = groups[0][0]["entry_ms"]
    last = groups[-1][0]["entry_ms"]
    first = first or {}
    nos = sorted({t["account"] for t in trades})
    several = len(nos) > 1
    added = adds(trades)
    last_add = max((ms for ms in added if ms > last), default=None)  # the day ended with an add
    path, total = [], 0.0
    for t in sorted((t for t in trades if t["exit_ms"] is not None), key=lambda t: t["exit_ms"]):
        total += t["result_usd_net"] or 0.0
        path.append({"time_ms": t["exit_ms"], "result": total})

    events: list[dict[str, Any]] = []

    def event(
        ms: float, kind: str, level: str, title: str, text: str = "", entry=False, on=()
    ) -> None:
        """`on`: the accounts whose moment it was; every one of them, or nobody's, is not said."""
        events.append(
            {
                "time_ms": ms,
                "kind": kind,
                "level": level,
                "title": title,
                "text": text,
                "on": names_text(on) if several and 0 < len(set(on)) < len(nos) else "",
                "entry": entry,
            }
        )

    for c in (view.get("settings") or {}).get("loosened") or []:  # D105
        by = ", day plan" if c["by"] == "plan" else ""
        event(c["time_ms"], "loosened", "flat", "Limits loosened", c["text"] + by)
    peak = max(path, key=lambda p: p["result"], default=None)  # the first moment of the maximum
    if peak and peak["result"] > 0 and not several:
        event(peak["time_ms"], "peak", "flat", "Peak of the day")
    signs = [a for a in feed or [] if a.get("code") in SIGNS and a.get("time_ms")]
    sign = min(signs, key=lambda a: a["time_ms"]) if signs else None
    if sign:
        same = [a for a in signs if a["code"] == sign["code"]]
        on = {a["account"] for a in same if a["time_ms"] - sign["time_ms"] <= COPY_MS}
        event(sign["time_ms"], "sign", "pause", "First sign", _sign_text(sign), True, on)
    broken = breaks(feed)
    if broken:
        code = broken[0]["code"]
        text = BROKEN_TEXT.get(code, code.replace("_", " "))
        if sign and (sign["time_ms"], sign.get("code")) == (broken[0]["time_ms"], code):
            text = ""  # the sign itself broke the rule: its own words say it once
        on = {no for no, _ in broken[0]["touched"]}
        event(broken[0]["time_ms"], "break", "violation", "First rule break", text, True, on)
    limit = first_limit(feed)
    after = after_limit(groups, limit, first) if limit else []
    limits = {no: x for no in nos if (x := first_limit(own_feed(feed, no)))} if several else {}
    the_limit = "the limit"
    if several and limit and not _shared(limit):
        one = len(limits) == 1
        the_limit = f"the limit on {names_text(limits)}" if one else "the first limit"
    if limit:
        event(
            limit["time_ms"],
            "limit",
            "limit",
            "Daily limit reached",
            f"your limit: {limit_text(limit)}" if limit_text(limit) else "",
            True,
            limits,
        )
        if len(limits) > 1 and events[-1]["on"]:
            events[-1]["on"] = f"the first of {events[-1]['on']}"
    text = f"{_words(_gap(limit['time_ms'], last))} after {the_limit}" if after else ""
    event(last, "last", "flat", "Last entry", text, True, {t["account"] for t in groups[-1]})
    if last_add is not None:
        past = _gap(limit["time_ms"], last_add) if limit else 0
        on = {t["account"] for t in trades
              if any(0 <= ms - last_add <= COPY_MS for ms in t.get("add_ms") or [])}  # fmt: skip
        event(
            last_add, "last_add", "flat", "Last add",
            f"{_words(past)} after {the_limit}" if past > 0 else "", True, on,
        )  # fmt: skip
    closed_ms = (view.get("session") or {}).get("closed_ms")
    if closed_ms is not None:
        n = len(entries_after(groups, closed_ms, first))
        more = sum(1 for ms in added if ms > closed_ms)
        said = [f"{n} {'entry' if n == 1 else 'entries'}"] * bool(n)
        said += [f"{more} add{'s' * (more != 1)}"] * bool(more)
        tail = f"{', '.join(said) or 'no entry'} after it"
        by = (view.get("session") or {}).get("closed_by")
        same = next(
            (e for e in events if e["kind"] == "limit" and abs(e["time_ms"] - closed_ms) < SAME_MS),
            None,
        )
        closing = closing_limit(feed, closed_ms, by)
        # one moment: the limit that closed the day; not another one reached a moment before (D121)
        if by == "limit" and same is not None and (closing is None or closing is limit):
            same["title"] = "Daily limit reached, day ended"
        else:
            event(closed_ms, "close", "flat", closed_text(by), tail)

    day = facts({**view, "alerts": feed}, presses, offset)
    urges = None
    if presses is not None:
        window = URGE_WINDOW_MIN * 60_000
        hits = [
            next((g[0]["entry_ms"] for g in groups if u < g[0]["entry_ms"] <= u + window), None)
            for u in day["urges"]
        ]
        urges = {
            "times": day["urges"],
            "followed": [h is not None for h in hits],
            "entries": sorted({h for h in hits if h is not None}),
            "window_min": URGE_WINDOW_MIN,
        }
    unsure = [t for t in trades if UNSURE & set(t["incomplete"])]
    judged = judged_groups(view, feed or [])
    clean, of = by_rules(judged, feed or [])
    count = {(t["account"], t["trade_no"]) for g in judged for t in g}
    apart = sum(1 for b in broken if b["code"] in CLOSE_CODES and not b["touched"] & count)
    whole = {
        "start_ms": start,
        "accounts": nos,
        "trades": len(groups),
        "open": sum(1 for g in groups if any(t["exit_ms"] is None for t in g)),
        "entries": [g[0]["entry_ms"] for g in groups],
        "pauses": _bands(pauses(feed, presses, offset)),
        "events": _merge(events),
        "alerts_known": feed is not None,
        # from the first sign to the last entry or add; 0 = nothing was opened or added after it
        "sign_to_last_sec": max(0.0, _gap(sign["time_ms"], last_add or last)) if sign else None,
        "after_sign": {
            "entries": len(entries_after(groups, sign["time_ms"])),
            "adds": sum(1 for ms in added if ms > sign["time_ms"]),
        }
        if sign
        else None,
        "rule_break": bool(broken),
        # the trades of the day's time with something to break (D161), and the rule breaks: `late`
        # are those after "End the day" in trades that are not among them
        "counted": {"clean": clean, "of": of, "breaks": len(broken) - apart, "late": apart}
        if feed is not None
        else None,
        "pause_entries": day["pause_entries"] if feed is not None else None,
        "break_entries": day["break_entries"] if feed is not None else None,
        "urges": urges,
        "kept": day["kept"] if feed is not None else None,
    }
    if several:
        return whole | {
            "elsewhere": _elsewhere(trades, limits),
            "flagged": on_accounts(unsure),
        }
    return whole | {
        "result": total if path else None,
        "peak": peak["result"] if peak else None,
        "path": path,
        "limit": {
            "time_ms": limit["time_ms"],
            "text": limit_text(limit),
            "shared": _shared(limit),
            # copies on other accounts close within seconds: the result once all of them did
            "result_then": _net(
                t
                for t in trades
                if t["exit_ms"] is not None and t["exit_ms"] <= limit["time_ms"] + COPY_MS
            ),
            "entries_after": len(after),
            "adds_after": sum(1 for ms in added if ms > limit["time_ms"]),
            "first_after_sec": _gap(limit["time_ms"], after[0][0]["entry_ms"]) if after else None,
            "result_after": _net(t for g in after for t in g) if after else None,
            "open_after": sum(1 for g in after if any(t["exit_ms"] is None for t in g)),
        }
        if limit
        else None,
        "flagged": [t["trade_no"] for t in unsure],
    }


def on_accounts(trades: list[dict]) -> str:
    """Trades of several accounts in words: "1 trade on 30 accounts". Copies of one entry are one
    trade; the number a trade has on its account says nothing here."""
    n = len(_group_copies(trades))
    where = names_text(t["account"] for t in trades)
    return f"{n} trade{'s' * (n != 1)} on {where}" if n else ""


def _elsewhere(trades: list[dict], limits: dict[int, dict]) -> dict[str, Any] | None:
    """The entries after the first limit of the day on accounts that had not reached their own."""
    if not limits:
        return None
    first = min(a["time_ms"] for a in limits.values()) + COPY_MS
    late = [
        t for t in trades
        if not t.get("carried") and first < t["entry_ms"]
        and (t["account"] not in limits or t["entry_ms"] < limits[t["account"]]["time_ms"])
    ]  # fmt: skip
    if not late:
        return None
    return {"entries": len(_group_copies(late)), "on": names_text(t["account"] for t in late)}


# --------------------------------------------------------------------------- past days


def _ms(text: str) -> float | None:
    try:
        return datetime.fromisoformat(text).timestamp() * 1000
    except ValueError:
        return None


def read_trades(path: Path) -> list[dict[str, Any]]:
    """The columns of `trades_<day>.csv` the distribution needs. Accounts are numbered in the
    order of their first trade, as the alerts of that day number them; `id` finds an account of
    another day and goes no further. `env` is "" in a table made before it had the column (D114)."""
    numbers: dict[str, int] = {}
    out = []
    with open(path, encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            entry = _ms(row.get("entry_time_utc") or "")
            if entry is None:
                continue
            net = row.get("result_usd_net") or ""
            out.append(
                {
                    "account": numbers.setdefault(row.get("account_id") or "", len(numbers) + 1),
                    "id": row.get("account_id") or "",
                    "env": row.get("env") or "",
                    "symbol": row.get("symbol"),
                    "side": row.get("side"),
                    "entry_ms": entry,
                    "exit_ms": _ms(row.get("exit_time_utc") or ""),
                    "result_usd_net": float(net) if net else None,
                    "incomplete": (row.get("incomplete") or "").split(","),
                }
            )
    return out


def day_end(
    day: str,
    trades: list[dict],
    alerts: list[dict] | None,
    limit_known: bool,
    first: dict[int, float] | None = None,
) -> dict[str, Any] | None:
    """How one day of one account ended, or None when no trade of it was closed. A limit that was
    reached decides the category whatever the result; without a limit to reach (`limit_known`), the
    category is `unknown`. `alerts`: its `own_feed`; `first`: `first_entries` of the whole day."""
    if not any(t["exit_ms"] is not None for t in trades):
        return None
    result = _net(trades)
    limit = first_limit(alerts)
    if limit:
        after = after_limit(_group_copies(trades), limit, first or {}) or [
            a for a in alerts or []  # a limit holds for adds too (D99, D133)
            if a.get("code") in ("add_after_close", "add_over_limit")
            and (a.get("time_ms") or 0) > limit["time_ms"]
        ]  # fmt: skip
        category = "after" if after else "kept"
    elif not limit_known:
        category = "unknown"
    else:
        category = "loss" if result < 0 else "plus"
    flagged = any(UNSURE & set(t["incomplete"]) for t in trades)
    return {"day": day, "result": round(result, 2), "category": category} | (
        {"flagged": True} if flagged else {}
    )


def _ends(
    day: str, trades: list[dict], alert_rows: list[dict] | None, accounts: Iterable[int]
) -> dict[int, dict[str, Any] | None]:
    """How the day ended on each of `accounts`, as that day numbers them."""
    from .alerts.live import feed

    alerts = feed(alert_rows, everything=True) if alert_rows is not None else None
    known, first = alert_rows is not None and limit_set(alert_rows), first_entries(trades)
    return {
        no: day_end(
            day, [t for t in trades if t["account"] == no], own_feed(alerts, no), known, first
        )
        for no in accounts
    }


def _only(
    env: str, trades: list[dict], alert_rows: list[dict] | None
) -> tuple[list[dict], list[dict] | None]:
    """A day's trades and alert rows of `env` alone (D114). What carries no environment stays,
    except an alert on an account whose trades say another one."""
    if not env:
        return trades, alert_rows
    other = {t["account"] for t in trades if t["env"] not in ("", env)}
    if alert_rows is not None:
        alert_rows = [
            r
            for r in alert_rows
            if r.get("type") != "alert"
            or (r["env"] == env if r.get("env") else r.get("account") not in other)
        ]
    return [t for t in trades if t["account"] not in other], alert_rows


def day_ends(
    folder: Path,
    day: str,
    accounts: Iterable[int],
    trades: list[dict],
    alert_rows: list[dict] | None,
    env: str = "",
) -> dict[str, Any] | None:
    """Every recorded day up to `day` on each of `accounts` (`AccountNo`), found in the days before
    by the account id. `day` itself comes from its own view. `days`: the days of an account, by its
    number; `others`: how many more recorded days had closed trades on other accounts only;
    `missing`: days with a raw log but no trades table (never rebuilt). None for a log that is not
    named after a day. `env`: the environment of `trades`; the others stay out of it (D114)."""
    from .alerts.live import read_alert_rows

    if not DAY_NAME.fullmatch(day):
        return None
    tables, logs = {}, set()
    for path in Path(folder).iterdir():
        m = DAY_FILE.fullmatch(path.name)
        if m and m[2] < day:
            if m[1] == "trades" and m[3] == "csv":
                tables[m[2]] = path
            elif m[1] == "events":
                logs.add(m[2])
    ids = {no.account_id: no for no in accounts if getattr(no, "account_id", "")}
    days: dict[int, list[dict]] = {no: [] for no in accounts}
    recorded = 0  # days with a closed trade on any account
    for d, path in sorted(tables.items()):
        rows = read_alert_rows(Path(folder) / f"alerts_{d}.jsonl")
        past, rows = _only(env, read_trades(path), rows)
        recorded += any(t["exit_ms"] is not None for t in past)
        numbers = {t["account"]: ids[t["id"]] for t in past if t["id"] in ids}
        for number, end in _ends(d, past, rows, numbers).items():
            if end:
                days[numbers[number]].append(end)
    if env and alert_rows is not None:
        alert_rows = [r for r in alert_rows if r.get("type") != "alert" or r.get("env", env) == env]
    others = {no: recorded - len(own) for no, own in days.items()}
    for no, end in _ends(day, trades, alert_rows, days).items():
        if end:
            days[no].append(end)
    return {"days": days, "others": others, "missing": sorted(logs - set(tables))}

"""The chronology of a day and where past days ended, for the day report (stage 10d, D58).

Computed from the recording each time, never stored. The chronology is one for the whole day, over
all accounts: results are summed, and copies of one entry on several accounts count once. The past
days come from `trades_<day>.csv` and `alerts_<day>.jsonl` beside the raw log, up to the report's
own day, so the report of an old day never looks ahead.

Facts only. What was not recorded is `None` ("unknown" on the page), never a zero.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from .accounts import account_text
from .breaks import BROKEN_TEXT, breaks
from .checkout import closing_limit, facts, limit_text
from .session import COPY_MS, _group_copies, closed_text, pauses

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


def first_limit(feed: list[dict] | None) -> dict[str, Any] | None:
    """The first daily limit the trader set that was reached that day, on any account."""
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


def entries_after(groups: list[list[dict]], ms: float) -> list[list[dict]]:
    """Entries after a moment. A copy of an entry made at or before it is not a new one."""
    return [g for g in groups if g[0]["entry_ms"] > ms]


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
    return "risk above the base" + (f", {ratio:.1f}× your base" if ratio is not None else "")


def _merge(events: list[dict]) -> list[dict]:
    """Events in time order; those about one entry (a sign that is also the last entry) are one."""
    out: list[dict] = []
    for e in sorted(events, key=lambda e: (e["time_ms"], KINDS.index(e["kind"]))):
        prev = out[-1] if out else None
        if prev and prev["entry"] and e["entry"] and e["time_ms"] - prev["time_ms"] <= COPY_MS:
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


def chronology(
    view: dict[str, Any], feed: list[dict] | None, presses: list[dict] | None
) -> dict[str, Any] | None:
    """The day of `view`, or None without an entry that day. `feed`: every alert of the
    day, also of rules not shown on the dashboard; None = alerts did not run."""
    trades = view["trades"]
    groups = _group_copies([t for t in trades if not t.get("carried")])
    if not groups:  # no trade, or only one opened before midnight
        return None
    offset = view["status"].get("clock_offset_ms") or 0.0
    start = groups[0][0]["entry_ms"]
    last = groups[-1][0]["entry_ms"]
    added = adds(trades)
    last_add = max((ms for ms in added if ms > last), default=None)  # the day ended with an add
    path, total = [], 0.0
    for t in sorted((t for t in trades if t["exit_ms"] is not None), key=lambda t: t["exit_ms"]):
        total += t["result_usd_net"] or 0.0
        path.append({"time_ms": t["exit_ms"], "result": total})

    events: list[dict[str, Any]] = []

    def event(ms: float, kind: str, level: str, title: str, text: str = "", entry=False) -> None:
        events.append(
            {
                "time_ms": ms,
                "kind": kind,
                "level": level,
                "title": title,
                "text": text,
                "entry": entry,
            }
        )

    for c in (view.get("settings") or {}).get("loosened") or []:  # D105
        by = ", day plan" if c["by"] == "plan" else ""
        event(c["time_ms"], "loosened", "flat", "Limits loosened", c["text"] + by)
    peak = max(path, key=lambda p: p["result"], default=None)  # the first moment of the maximum
    if peak and peak["result"] > 0:
        event(peak["time_ms"], "peak", "flat", "Peak of the day")
    signs = [a for a in feed or [] if a.get("code") in SIGNS and a.get("time_ms")]
    sign = min(signs, key=lambda a: a["time_ms"]) if signs else None
    if sign:
        event(sign["time_ms"], "sign", "pause", "First sign", _sign_text(sign), True)
    broken = breaks(feed)
    if broken:
        code = broken[0]["code"]
        text = BROKEN_TEXT.get(code, code.replace("_", " "))
        if sign and (sign["time_ms"], sign.get("code")) == (broken[0]["time_ms"], code):
            text = ""  # the sign itself broke the rule: its own words say it once
        event(broken[0]["time_ms"], "break", "violation", "First rule break", text, True)
    limit = first_limit(feed)
    after = entries_after(groups, limit["time_ms"]) if limit else []
    if limit:
        event(
            limit["time_ms"],
            "limit",
            "limit",
            "Daily limit reached",
            f"your limit: {limit_text(limit)}" if limit_text(limit) else "",
            True,
        )
    text = f"{_words(_gap(limit['time_ms'], last))} after the limit" if after else ""
    event(last, "last", "flat", "Last entry", text, True)
    if last_add is not None:
        past = _gap(limit["time_ms"], last_add) if limit else 0
        event(
            last_add, "last_add", "flat", "Last add",
            f"{_words(past)} after the limit" if past > 0 else "", True,
        )  # fmt: skip
    closed_ms = (view.get("session") or {}).get("closed_ms")
    if closed_ms is not None:
        n = len(entries_after(groups, closed_ms))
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
            same["title"] = "Daily limit reached, day closed"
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
    return {
        "start_ms": start,
        "accounts": sorted({t["account"] for t in trades}),
        "trades": len(groups),
        "open": sum(1 for g in groups if any(t["exit_ms"] is None for t in g)),
        "result": total if path else None,
        "peak": peak["result"] if peak else None,
        "path": path,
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
        "pause_entries": day["pause_entries"] if feed is not None else None,
        "break_entries": day["break_entries"] if feed is not None else None,
        "urges": urges,
        "kept": day["kept"] if feed is not None else None,
        "limit": {
            "time_ms": limit["time_ms"],
            "text": limit_text(limit),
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
        "flagged": [
            {"account": t["account"], "name": account_text(t["account"], capital=False)}
            | {"trade_no": t["trade_no"]}
            for t in trades
            if UNSURE & set(t["incomplete"])
        ],
    }


# --------------------------------------------------------------------------- past days


def _ms(text: str) -> float | None:
    try:
        return datetime.fromisoformat(text).timestamp() * 1000
    except ValueError:
        return None


def read_trades(path: Path) -> list[dict[str, Any]]:
    """The columns of `trades_<day>.csv` the distribution needs. Accounts are numbered in the
    order of their first trade: no id leaves this function. `env` is "" in a table made before it
    had the column (D114)."""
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


def day_end(day: str, trades: list[dict], alert_rows: list[dict] | None) -> dict[str, Any] | None:
    """How one day ended, or None when no trade was closed. A limit that was reached decides the
    category whatever the result; without a limit to reach, the category is `unknown`."""
    from .alerts.live import feed

    if not any(t["exit_ms"] is not None for t in trades):
        return None
    result = _net(trades)
    alerts = feed(alert_rows, everything=True) if alert_rows is not None else []
    limit = first_limit(alerts)
    if limit:
        after = entries_after(_group_copies(trades), limit["time_ms"]) or [
            a for a in alerts  # a limit holds for adds too (D99, D133)
            if a.get("code") in ("add_after_close", "add_over_limit")
            and (a.get("time_ms") or 0) > limit["time_ms"]
        ]  # fmt: skip
        category = "after" if after else "kept"
    elif alert_rows is None or not limit_set(alert_rows):
        category = "unknown"
    else:
        category = "loss" if result < 0 else "plus"
    return {
        "day": day,
        "result": result,
        "category": category,
        "flagged": any(UNSURE & set(t["incomplete"]) for t in trades),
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
    folder: Path, day: str, trades: list[dict], alert_rows: list[dict] | None, env: str = ""
) -> dict[str, Any] | None:
    """Every recorded day up to `day`, which comes from its own view. `missing`: days with a raw
    log but no trades table (never rebuilt). None for a log that is not named after a day.
    `env`: only the days and trades of that environment, as `trades` already are (D114)."""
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
    days = [
        day_end(
            d, *_only(env, read_trades(path), read_alert_rows(Path(folder) / f"alerts_{d}.jsonl"))
        )
        for d, path in sorted(tables.items())
    ]
    if env and alert_rows is not None:
        alert_rows = [r for r in alert_rows if r.get("type") != "alert" or r.get("env", env) == env]
    days.append(day_end(day, trades, alert_rows))
    return {"days": [d for d in days if d], "missing": sorted(logs - set(tables))}

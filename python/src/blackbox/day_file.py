"""One finished day as a file for the trader's own AI (D198): the tables of a day report in a zip.

It is made from the report itself and not from the raw log. So it holds what the page shows: the
same numbers, the same accounts under the same names, and no id of an account, an order or a fill,
because the report has none. Only the rules come from the day's alert file: the report keeps a few
of them.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from collections.abc import Iterable
from datetime import datetime
from importlib import resources
from typing import Any
from zoneinfo import ZoneInfo

from .alerts.engine import TEMPLATES
from .alerts.live import rule_steps
from .alerts.words import choice_title, param_title, rule_title
from .breaks import works
from .chronology import _shared, own_feed

NEW_YORK = ZoneInfo("America/New_York")
DATA = re.compile(r'<script id="data" type="application/json">(.*?)</script>', re.S)
EVERY = "all accounts"  # the account of a limit that ends the day on each of them
UNKNOWN = "unknown"
NOT_RUN = "the alerts did not run on this day\n"
NO_RULES = "the rules of this day are not known\n"

TRADES = """account trade_no carried symbol side entry_time_new_york exit_time_new_york duration_sec
entry_size max_size adds avg_entry avg_exit outcome result_usd_net mae_usd mfe_usd
initial_risk_usd result_r mae_r mfe_r risk_usd_max risk_grew no_stop_sec exit_reason
incomplete""".split()
ALERTS = "account time_new_york trade_no rule code level message".split()
TOTALS = """trading_day account trades_closed won lost scratch open net_usd net_r rule_breaks
no_stop_sec daily_limit_reached""".split()
RULES = "rule what settings level from_new_york".split()


def report_views(html: str) -> list[dict[str, Any]]:
    """The days in a report, one for each environment that traded; none in a page without them."""
    found = DATA.search(html)
    try:
        day = json.loads(found[1]) if found else None
    except ValueError:
        return []
    if not isinstance(day, dict):
        return []
    return [v for v in (day, *(day.get("others") or [])) if v.get("trades") and v.get("accounts")]


def parts(views: list[dict[str, Any]], rules_known: bool) -> list[dict[str, Any]]:
    """What can be downloaded from a report: for each environment all accounts together, when there
    are several, and each one. `text`: what is in the file, for the page."""
    return [
        {
            "env": view.get("env") or "",
            "account": no,
            "name": _file_name(view, no, len(views) > 1),
            "text": _text(view, no, rules_known),
        }
        for view in views
        for no in _choices(view)
    ]


def day_zip(
    views: list[dict[str, Any]], env: str, account: int | None, rows: list[dict] | None
) -> tuple[str, bytes] | None:
    """The name and the bytes of one of `parts`, None for what the report does not have. `rows`: the
    lines of the day's alert file."""
    view = next((v for v in views if (v.get("env") or "") == env), None)
    if view is None or account not in _choices(view):
        return None
    texts = {
        "trades.csv": _table(TRADES, _trades(view, account)),
        "days.csv": _table(TOTALS, _totals(view, account)),
        "alerts.csv": NOT_RUN if view.get("alerts") is None
        else _table(ALERTS, _alerts(view, account)),
        "rules.csv": _table(RULES, _rules(rows)) if rows else NO_RULES,
        "columns.md": site_text("day-columns.md"),
        "prompt.txt": site_text("day-prompt.txt"),
    }  # fmt: skip
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in texts.items():
            archive.writestr(name, text)
    return _file_name(view, account, len(views) > 1), out.getvalue()


def site_text(name: str) -> str:
    return resources.files("blackbox").joinpath(f"web/site/{name}").read_text("utf-8")


# --------------------------------------------------------------------------- the tables


def _choices(view: dict[str, Any]) -> list[int | None]:
    nos = [a["no"] for a in view["accounts"]]
    return [None, *nos] if len(nos) > 1 else nos


def _names(view: dict[str, Any]) -> dict[int, str]:
    return {a["no"]: a.get("name") or f"Account {a['no']}" for a in view["accounts"]}


def _of(rows: Iterable[dict], account: int | None) -> list[dict]:
    return [r for r in rows if account is None or r.get("account") == account]


def _trades(view: dict[str, Any], account: int | None) -> list[dict]:
    names = _names(view)
    return [
        {
            **t,
            "account": names.get(t["account"], ""),
            "carried": "yes" if t.get("carried") else "",
            "entry_time_new_york": _clock(t.get("entry_ms")),
            "exit_time_new_york": _clock(t.get("exit_ms")),
            "incomplete": "; ".join(t.get("incomplete") or []),
        }
        for t in _of(view["trades"], account)
    ]


def _alerts(view: dict[str, Any], account: int | None) -> list[dict]:
    """The alerts of the report. An account by itself keeps what holds on every account: a limit on
    the rule breaks of all of them, and an alert about no account at all."""
    names, feed = _names(view), view.get("alerts") or []
    if account is not None:
        own = {id(a) for a in own_feed(feed, account) or []}
        feed = [a for a in feed if id(a) in own or a.get("account") is None and _on(a, account)]
    out = []
    for a in feed:
        on = [names[no] for no in _named(a) if no in names]
        name = EVERY if a.get("code") == "daily_limit" and _shared(a) else names.get(a["account"])
        out.append(
            {
                **a,
                "account": name or ", ".join(on),
                "time_new_york": _clock(a.get("time_ms")),
                "level": a.get("severity"),
            }
        )
    return out


def _named(alert: dict) -> list[int]:
    """The accounts an alert about orders names (D186)."""
    return (alert.get("data") or {}).get("accounts") or []


def _on(alert: dict, account: int) -> bool:
    return not _named(alert) or account in _named(alert)


def _totals(view: dict[str, Any], account: int | None) -> list[dict]:
    out = []
    for a in view["accounts"]:
        if account not in (None, a["no"]):
            continue
        s, limit = a.get("summary") or {}, (a.get("chronology") or {}).get("limit") or {}
        kinds = s.get("outcomes") or {}
        known = view.get("alerts") is not None and a.get("breaks") is not None
        out.append(
            {
                "trading_day": view.get("day"),
                "account": _names(view)[a["no"]],
                "trades_closed": s.get("closed"),
                "won": kinds.get("win", s.get("won")),  # as the page counts them
                "lost": kinds.get("loss", s.get("lost")),
                "scratch": kinds.get("scratch"),
                "open": s.get("open"),
                "net_usd": _round(s.get("net_usd")),
                "net_r": _round(s.get("net_r")),
                "rule_breaks": a["breaks"] if known else UNKNOWN,
                "no_stop_sec": s.get("no_stop_sec"),
                "daily_limit_reached": _clock(limit.get("time_ms")),
            }
        )
    return out


def _rules(rows: list[dict]) -> list[dict]:
    """The rules that were on, and every change of the day as a line with the time it began."""
    out: list[dict] = []
    before: dict[str, dict] = {}
    for at, rules in rule_steps(rows):
        now = {name: _rule(name, r) for name, r in rules.items() if _is_on(r)}
        for name in before.keys() - now.keys():
            now_off = {**before[name], "settings": "turned off", "level": ""}
            out.append({**now_off, "from_new_york": _clock(at)})
        for name, line in now.items():
            if before.get(name) != line:
                out.append({**line, "from_new_york": _clock(at)})
        before = now
    return out


def _is_on(rule: Any) -> bool:
    """Whether the trader had this rule: turned on, with the number it needs, and not one that the
    program always has."""
    if not isinstance(rule, dict):
        return False
    name, params = rule.get("template") or "", rule.get("params") or {}
    always = name in TEMPLATES and TEMPLATES[name].always
    return bool(params.get("enabled", True)) and not always and works(name, params)


def _rule(name: str, rule: dict) -> dict:
    params = dict(rule.get("params") or {})
    level = params.get("severity")
    for key in ("enabled", "severity", "channels"):
        params.pop(key, None)
    if params.get("mode") == "first_fill":  # a fixed time is kept, but not in use
        params.pop("start", None)
        params.pop("timezone", None)
    said = [f"{param_title(k)}: {_value(v)}" for k, v in params.items()]
    title = rule_title(rule.get("template") or name)
    return {"rule": name, "what": title, "settings": "; ".join(said), "level": level}


def _value(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return choice_title(value) if isinstance(value, str) else str(_cell(value))


# --------------------------------------------------------------------------- the words


def _file_name(view: dict[str, Any], account: int | None, envs: bool) -> str:
    """`trading-day-2026-12-23-4821.zip`: the digits of the account the page shows, no others."""
    name = f"trading-day-{view['day']}"
    if envs and view.get("env"):
        name += f"-{re.sub(r'[^a-z]', '', view['env'].lower())}"
    if account is not None and len(view["accounts"]) > 1:
        digits = re.search(r"··(\d+)$", _names(view)[account])
        name += f"-{digits[1]}" if digits else f"-account-{account}"
    return f"{name}.zip"


def _text(view: dict[str, Any], account: int | None, rules_known: bool) -> str:
    trades, several = _count(len(_of(view["trades"], account)), "trade"), len(view["accounts"]) > 1
    if view.get("alerts") is None:
        alerts = "alerts unknown (they did not run)"
    else:
        alerts = _count(len(_alerts(view, account)), "alert")
    rules = "your rules, " if rules_known else ""
    if account is None:
        on = _count(len(view["accounts"]), "account")
        return f"{trades} on {on}, {alerts}, {rules}day totals. No full account numbers."
    only = "Only " if several else ""
    name = _names(view)[account]
    return f"{only}{name}: {trades}, {alerts}, {rules}day total. No full account number."


def _count(n: int, what: str) -> str:
    return f"{n or 'no'} {what}{'' if n == 1 else 's'}"


def _clock(ms: Any) -> str:
    if not isinstance(ms, int | float):
        return ""
    return datetime.fromtimestamp(ms / 1000, NEW_YORK).strftime("%Y-%m-%d %H:%M:%S")


def _round(value: Any) -> Any:
    return round(value, 2) if isinstance(value, float) else value


def _cell(value: Any) -> Any:
    """A text that a spreadsheet would run as a formula stays a text."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{value}"
    return value


def _table(columns: list[str], rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows([_cell(row.get(c)) for c in columns] for row in rows)
    return out.getvalue()

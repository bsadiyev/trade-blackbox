"""Acceptance: a limit on rule breaks per day. The count is the one of "Rule breaks today"."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_after_session import write_day
from test_alerts import S, run
from test_alerts_beyond_loss import on_account
from test_rebuild import T0, fill, heartbeat, stop_order

from blackbox.alerts import parse, replay, write_alerts
from blackbox.dashboard import LiveView
from blackbox.days import trading_day
from blackbox.session import fmt_time

DAY = trading_day(T0).isoformat()
MIN = 60 * S


def limit(most: int) -> dict:
    return {"max_rule_breaks": {"template": "daily_limit", "count": "breaks", "max": most}}


def trade(t: int, name: str, adds: int = 0, after: int = 60 * S) -> list[dict]:
    """A profitable long with a stop, closed `after` its entry. Every add, from 10 s on, raises the
    size: however many, that is one broken rule in this trade."""
    size = 1.0 + adds
    out = [
        stop_order(0, t - 1, f"s{name}", "sell", 9.0, 99.0),
        fill(1, t, f"e{name}", "buy", 1.0, 100.0, "long", 1.0),
    ]
    for i in range(adds):
        out.append(fill(2 + i, t + (10 + i) * S, f"a{name}{i}", "buy", 1.0, 100.0, "long", 2.0 + i))
    out.append(stop_order(0, t + after - 1, f"s{name}", "sell", 9.0, 99.0, "canceled", "canceled"))
    out.append(fill(50, t + after, f"x{name}", "sell", size, 102.0, "flat", 0.0, pnl=2 * size))
    return out


def found(records: list[dict], most: int, code: str) -> list:
    return [a for a in run([*records, heartbeat(60 * MIN)], limit(most)) if a.code == code]


TWO = [*trade(0, "a", adds=3), *trade(5 * MIN, "b", adds=1)]


def test_the_limit_is_reached_at_the_nth_break_and_only_once():
    records = [*TWO, *trade(10 * MIN, "c", adds=1)]
    (a,) = found(records, 2, "daily_limit")  # three adds in one trade are one break
    assert (a.time, a.severity) == (T0 + 5 * MIN + 10 * S, "limit")
    assert a.message == "Daily limit reached: 2 rule breaks"
    assert found(TWO, 3, "daily_limit") == []


def test_entries_after_the_limit_are_violations():
    records = [*TWO, *trade(10 * MIN, "c"), *trade(15 * MIN, "d")]
    over = found(records, 2, "entry_over_limit")
    assert [(a.trade_no, a.severity) for a in over] == [(3, "violation"), (4, "violation")]


def test_the_entry_that_is_the_nth_break_is_not_reported_twice():
    records = [*trade(0, "a", adds=1), *trade(5 * MIN, "b"), *trade(10 * MIN, "c")]
    rules = limit(2) | {
        "hours": {"template": "trading_hours", "start": "00:00", "end": "00:01"}
    }  # every entry is a break: trade 1 has two, so the first entry already counts
    alerts = run([*records, heartbeat(60 * MIN)], rules)
    (reached,) = [a for a in alerts if a.code == "daily_limit"]
    over = [a.trade_no for a in alerts if a.code == "entry_over_limit"]
    assert reached.trade_no == 1 and over == [2, 3]
    late = run([*trade(0, "a"), *trade(5 * MIN, "b"), heartbeat(60 * MIN)], rules)
    assert [a.trade_no for a in late if a.code == "daily_limit"] == [2]
    assert [a for a in late if a.code == "entry_over_limit"] == []


def test_the_limit_covers_all_accounts_and_a_copied_break_counts_once():
    second = on_account(trade(5 * MIN, "b", adds=1), "acc_2")
    third = on_account(trade(10 * MIN, "c"), "acc_2")
    alerts = run([*trade(0, "a", adds=1), *second, *third, heartbeat(60 * MIN)], limit(2))
    assert len([a for a in alerts if a.code == "daily_limit"]) == 1
    (over,) = [a for a in alerts if a.code == "entry_over_limit"]
    assert over.account == 2
    assert [a for a in alerts if a.code == "cross_account"] == []  # one entry, one violation
    copied = sorted(
        [*trade(0, "a", adds=1), *on_account(trade(S, "b", adds=1), "acc_2")],
        key=lambda r: r["recv_ms"],
    )
    assert found(copied, 2, "daily_limit") == []


# --------------------------------------------------------------------------- the session screen


def signal(folder: Path, records: list[dict], at: int, most: int) -> dict:
    records = [*records, heartbeat(at)]
    write_day(folder, records, close_ms=None)
    settings = parse({"rules": limit(most)})
    write_alerts(folder / f"alerts_{DAY}.jsonl", settings, replay(records, settings))
    return LiveView(folder, clock=lambda: T0 + at).current()["session"]["signal"]


@pytest.mark.parametrize("most, value", [(3, "2 of 3"), (2, "2 of 2")])
def test_the_screen_shows_the_count_against_the_limit(tmp_path, most, value):
    sig = signal(tmp_path, TWO, 30 * MIN, most)
    assert {f["label"]: f["value"] for f in sig["facts"]}["Rule breaks today"] == value
    assert (sig["phrase"] == "Day over.") == (most == 2)
    if most == 2:
        at = fmt_time(T0 + 5 * MIN + 10 * S)  # the second break, with its time (D126)
        assert sig["sub"][0] == f"Daily limit reached at {at}: 2 rule breaks."
        assert sig["sub"][1].startswith("A new entry today on any account")


def test_a_count_past_the_limit_says_so(tmp_path):
    sig = signal(tmp_path, [*TWO, *trade(10 * MIN, "c")], 30 * MIN, 2)
    assert {f["label"]: f["value"] for f in sig["facts"]}["Rule breaks today"] == "3, limit\u00a02"

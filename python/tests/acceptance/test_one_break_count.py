"""Acceptance (TB-13, TB-14): one count of rule breaks on every screen, and the adds after the
first sign. The count is "Rule breaks today": one rule in one trade is one break."""

from __future__ import annotations

from datetime import timedelta

import pytest
from test_after_session import write_day
from test_alerts import S
from test_alerts_beyond_loss import on_account
from test_chronology import alert, events, limit, trade, view
from test_rebuild import T0, heartbeat
from test_rule_break_limit import DAY, MIN, TWO
from test_rule_break_limit import trade as frames

from blackbox.alerts.live import feed
from blackbox.checkout import facts
from blackbox.chronology import chronology, day_end
from blackbox.dashboard import LiveView
from blackbox.days import trading_day
from blackbox.marked import mark, reason

NEXT = (trading_day(T0) + timedelta(days=1)).isoformat()


def day(folder, records):
    write_day(folder, [*records, heartbeat(30 * MIN)], close_ms=None)
    return LiveView(folder, clock=lambda: T0 + 30 * MIN).current()


# --------------------------------------------------------------------------- TB-13: one count


def test_three_adds_in_a_trade_are_one_break_on_every_screen(tmp_path):
    v = day(tmp_path, TWO)  # three adds in the first trade, one in the second
    sig = v["session"]["signal"]
    assert {f["label"]: f["value"] for f in sig["facts"]}["Rule breaks today"] == "2"
    broken = facts(v, [])["broken"]
    assert broken["count"] == 2
    assert broken["text"] == ["size increase: 2 (4 times)"]  # the repeats are not lost
    marked = mark(tmp_path, NEXT, 2)
    assert marked["violations"] == 2 and reason(marked) == "your rules were broken 2 times"
    assert mark(tmp_path, NEXT, 3) is None


def test_a_copied_trade_is_one_break_and_its_copies_are_not_repeats(tmp_path):
    copied = [*frames(0, "a", adds=2), *on_account(frames(S, "b", adds=2), "acc_2")]
    v = day(tmp_path, sorted(copied, key=lambda r: r["recv_ms"]))
    assert facts(v, [])["broken"]["text"] == ["size increase: 1 (2 times)"]


def test_a_day_without_breaks():
    broken = facts(view([trade(1, 0, 5, 10)]), [])["broken"]
    assert (broken["count"], broken["text"]) == (0, [])


# --------------------------------------------------------------------------- TB-14: the adds


def with_adds(t: dict, *minutes: float) -> dict:
    return t | {"add_ms": [t["entry_ms"] + m * MIN for m in minutes]}


def test_the_recording_gives_the_time_of_every_add(tmp_path):
    first, second = day(tmp_path, TWO)["trades"]
    assert first["add_ms"] == [T0 + s * S for s in (10, 11, 12)]
    assert second["add_ms"] == [T0 + 5 * MIN + 10 * S]


def test_adds_after_the_first_sign_are_trading_on():
    trades = [with_adds(trade(1, 0, 10, 50), 1, 2, 5.5)]
    feed = [alert(m, "size_increase", "violation", trade_no=1) for m in (1, 2, 5.5)]
    c = chronology(view(trades), feed, [])
    assert c["sign_to_last_sec"] == 4.5 * 60
    assert c["after_sign"] == {"entries": 0, "adds": 2}
    e = events(c)
    assert e["last_add"]["time_ms"] == trades[0]["entry_ms"] + 5.5 * MIN
    assert e["last_add"]["title"] == "Last add"


def test_an_add_before_the_last_entry_is_no_event_and_copies_are_one_add():
    trades = [
        with_adds(trade(1, 0, 10, 50), 1),
        with_adds(trade(1, 0.02, 10, 50, account=2), 1),  # the copy, 1.2 s later
        trade(2, 20, 30, 5),
    ]
    c = chronology(view(trades), [alert(0, "fast_reentry", trade_no=1)], [])
    assert c["after_sign"] == {"entries": 1, "adds": 1}
    assert "last_add" not in events(c) and c["sign_to_last_sec"] == 20 * 60


def test_a_sign_at_the_last_action():
    c = chronology(view([with_adds(trade(1, 0, 10, 50), 1)]), [alert(1, "size_increase")], [])
    assert c["sign_to_last_sec"] == 0 and c["after_sign"] == {"entries": 0, "adds": 0}


def test_adds_after_the_daily_limit():
    trades = [with_adds(trade(1, 0, 30, 50), 1, 12, 13)]
    c = chronology(view(trades), [limit(5)], [])
    assert (c["limit"]["entries_after"], c["limit"]["adds_after"]) == (0, 2)
    assert events(c)["last_add"]["text"] == "8 min after the limit"


def test_the_close_of_the_day_counts_the_adds_after_it():
    trades = [with_adds(trade(1, 0, 30, 50), 1, 12)]
    c = chronology(view(trades, closed=trades[0]["entry_ms"] + 5 * MIN), [], [])
    assert events(c)["close"]["text"] == "1 add after it"


@pytest.mark.parametrize("minute, category", [(4, "kept"), (6, "after")])
def test_a_past_day_with_an_add_after_the_closing_limit_did_not_keep_it(minute, category):
    from test_chronology import config, iso, limit_row

    late = limit_row(iso(minute)) | {"code": "add_after_close", "severity": "violation"}
    rows = [config(), limit_row(iso(5)), late]
    alerts = feed(rows, everything=True)
    assert day_end(DAY, [trade(1, 0, 10, 40)], alerts, True)["category"] == category

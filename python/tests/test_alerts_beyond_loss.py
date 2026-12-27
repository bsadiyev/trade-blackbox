"""Stage 7b rules (D37): size_vs_base, peak_giveback, tilt_burst, same_side_chain, warmup and
the one day context across accounts (cross_account). Synthetic logs from the test_rebuild helpers.
"""

from __future__ import annotations

import json

import pytest
from test_alerts import S, long_trade, loss, run, win, with_stop
from test_rebuild import T0, fill, heartbeat

from blackbox.alerts import parse
from blackbox.alerts.engine import AlertSession
from blackbox.days import trading_day


def only(alerts, rule):
    return [a for a in alerts if a.rule == rule]


def coded(alerts, code):
    return [a for a in alerts if a.code == code]


def stopped(trade, start, oid, trigger=99.0, size=1.0):
    """A trade with a stop placed at its entry."""
    entry, exit_ = trade
    return [entry, with_stop(start, oid, trigger, size), exit_]


def on_account(records, account_id):
    return [json.loads(json.dumps(r).replace('"acc_1"', f'"{account_id}"')) for r in records]


# --------------------------------------------------------------------------- size_vs_base


def test_size_vs_base_at_entry():
    # size 3, entry 100, stop 99: risk 3 USD = 3x a base of 1
    trade = stopped(long_trade(0, "a", 5 * S, size=3.0), 0, "a", size=3.0)
    (a,) = coded(run(trade, {"size_vs_base": {"base_usd": 1.0}}), "size_vs_base")
    assert a.trade_no == 1 and a.time == T0 and a.severity == "pause"
    assert a.data["risk_usd"] == pytest.approx(3.0) and a.data["ratio"] == pytest.approx(3.0)
    assert a.data["at_entry"] is True
    assert a.message == "Risk $3, 3.0x your usual $1"
    assert only(run(trade, {"size_vs_base": {"base_usd": 2.0}}), "size_vs_base") == []
    assert only(run(trade), "size_vs_base") == []  # base 0: silent


def test_size_vs_base_on_a_stop_placed_later_and_once_per_trade():
    entry = fill(1, 0, "a", "buy", 3.0, 100.0, "long", 3.0)
    recs = [entry, with_stop(10 * S, "a", size=3.0), with_stop(20 * S, "b", 98.0, size=3.0)]
    (a,) = only(run(recs, {"size_vs_base": {"base_usd": 1.0}}), "size_vs_base")
    assert a.time == T0 + 10 * S and a.data["at_entry"] is False


def test_a_trade_above_the_base_starts_a_pause_when_it_closes():
    """The countdown runs from the close, won or lost: from the alert it would pass in the trade."""
    big = stopped(long_trade(0, "a", 200 * S, size=3.0, exit_price=101.0), 0, "a", size=3.0)
    inside = long_trade(290 * S, "b", S)
    rules = {"size_vs_base": {"base_usd": 1.0}}
    alerts = run([*big, *inside], rules)
    (p,) = coded(alerts, "risk_pause")
    assert p.time == T0 + 200 * S and p.trade_no == 1 and p.severity == "pause"
    assert p.data == {"countdown_sec": 120, "risk_usd": 3.0, "base_usd": 1.0}
    (e,) = coded(alerts, "entry_in_countdown")
    assert e.trade_no == 2 and e.data["left_sec"] == 30
    later = [*big, *long_trade(321 * S, "b", S)]
    assert coded(run(later, rules), "entry_in_countdown") == []
    for off in ({"pause_sec": 0}, {"severity": "info"}, {"base_usd": 5.0}):
        alerts = run([*big, *inside], {"size_vs_base": {"base_usd": 1.0} | off})
        assert coded(alerts, "risk_pause") == coded(alerts, "entry_in_countdown") == []


@pytest.mark.parametrize("pause_sec, left", [(60, 60), (120, 60), (300, 240)])
def test_an_entry_in_two_pauses_is_reported_once(pause_sec, left):
    # the second loss in a row was also above the base: 120 s by the streak, pause_sec by the risk
    second = stopped(
        long_trade(100 * S, "b", 5 * S, exit_price=99.0, size=3.0), 100 * S, "b", size=3.0
    )
    recs = [*loss(0, "a"), *second, *long_trade(165 * S, "c", S)]
    rules = {"size_vs_base": {"base_usd": 1.0, "pause_sec": pause_sec}}
    alerts = run(recs, rules)
    assert coded(alerts, "loss_streak") and len(coded(alerts, "risk_pause")) == 1
    (e,) = coded(alerts, "entry_in_countdown")
    assert e.data["left_sec"] == left


def test_size_vs_base_is_silent_when_the_risk_shrinks():
    # the base is set during the day (a day plan): a cut of an open trade is not a new risk
    records = [
        with_stop(-1, "a", size=3.0),
        fill(1, 0, "a", "buy", 3.0, 100.0, "long", 3.0),
        fill(2, 30 * S, "c", "sell", 1.0, 100.0, "long", 2.0),
    ]
    loose = parse({})
    session = AlertSession(loose.outcome, loose.rules)
    for r in records[:2]:
        session.feed(r)
    session.feed(heartbeat(10 * S))
    strict = parse({"rules": {"size_vs_base": {"base_usd": 1.0}}})
    session.engine.apply_plan(trading_day(T0).isoformat(), strict.rules)
    for r in [records[2], heartbeat(60 * S)]:
        session.feed(r)
    assert only(session.engine.alerts, "size_vs_base") == []


def test_size_vs_base_on_the_profit_side_of_the_day():
    big = stopped(long_trade(60 * S, "b", 5 * S, size=3.0), 60 * S, "b", size=3.0)
    (a,) = coded(run([*win(0, "a"), *big], {"size_vs_base": {"base_usd": 1.0}}), "size_vs_base")
    assert a.trade_no == 2 and a.data["day_net_usd"] == pytest.approx(0.8)


# --------------------------------------------------------------------------- peak_giveback


def test_peak_giveback_once_the_peak_reached_its_minimum():
    big_win = long_trade(0, "a", 5 * S, exit_price=103.0)  # net +2.8
    recs = [*big_win, *loss(100 * S, "b"), *loss(200 * S, "c")]  # -1.2 each: 0.4 left
    rules = {"peak_giveback": {"unit": "usd", "min_peak": 2.0, "giveback_pct": 50}}
    (a,) = only(run(recs, rules), "peak_giveback")
    assert a.trade_no == 3 and a.data["peak"] == pytest.approx(2.8)
    assert a.data["giveback_pct"] == pytest.approx(100 * 2.4 / 2.8)
    rules["peak_giveback"]["min_peak"] = 3.0
    assert only(run(recs, rules), "peak_giveback") == []


def test_peak_giveback_in_r_counts_trades_with_a_stop():
    recs = [
        *stopped(long_trade(0, "a", 5 * S, exit_price=103.0), 0, "a"),  # +2.8 R
        *stopped(long_trade(100 * S, "b", 5 * S, exit_price=98.5), 100 * S, "b"),  # -1.7 R
    ]
    (a,) = only(run(recs), "peak_giveback")  # defaults: R, peak >= 2, 50%
    assert a.data["unit"] == "r" and a.data["result"] == pytest.approx(1.1)


def test_peak_giveback_of_exactly_the_share():
    """+2.0, then -1.0: half of the peak is 49.99999999999979 % in floats."""
    recs = [
        *long_trade(0, "a", 5 * S, exit_price=102.2),
        *long_trade(100 * S, "b", 5 * S, exit_price=99.2),
    ]
    for share, told in ((50, 1), (50.1, 0)):
        rules = {"peak_giveback": {"unit": "usd", "min_peak": 1.0, "giveback_pct": share}}
        assert len(only(run(recs, rules), "peak_giveback")) == told


def test_peak_giveback_from_a_peak_of_exactly_the_minimum():
    """Three wins of 2.3 add up to 6.8999999999999995."""
    recs = [r for n in range(3) for r in long_trade(n * 60 * S, f"w{n}", 5 * S, exit_price=102.5)]
    recs += long_trade(200 * S, "l", 5 * S, exit_price=95.0)
    for least, told in ((6.9, 1), (6.91, 0)):
        rules = {"peak_giveback": {"unit": "usd", "min_peak": least, "giveback_pct": 50}}
        assert len(only(run(recs, rules), "peak_giveback")) == told


# --------------------------------------------------------------------------- tilt_burst


def test_tilt_burst_on_entries_reported_once_per_burst():
    recs = []
    for i in range(5):
        recs += win(i * 60 * S, f"w{i}")
    recs += win(30 * 60 * S, "late")  # the window is empty again: re-armed, but alone
    alerts = only(run(recs), "tilt_burst")
    assert [(a.trade_no, a.data["kind"]) for a in alerts] == [(4, "entries")]


def test_tilt_burst_on_loss_in_r():
    recs = []
    for i, oid in enumerate("ab"):
        recs += stopped(loss(i * 120 * S, oid), i * 120 * S, oid)  # -1.2 R each
    off = {"enabled": False}
    (a,) = only(run(recs, {"loss_streak": off}), "tilt_burst")
    assert a.trade_no == 2 and a.data["kind"] == "loss_r"
    assert a.data["loss_r"] == pytest.approx(2.4)


def test_tilt_burst_on_a_loss_of_exactly_the_limit():
    """Three losses of 1.2 R add up to 3.5999999999999996."""
    recs = [r for n in range(3) for r in stopped(loss(n * 60 * S, f"l{n}"), n * 60 * S, f"l{n}")]
    for limit, told in ((3.6, [3]), (3.61, [])):
        alerts = only(run(recs, {"tilt_burst": {"entries": 0, "loss_r": limit}}), "tilt_burst")
        assert [a.trade_no for a in alerts] == told


# --------------------------------------------------------------------------- same_side_chain


def test_same_side_chain_after_a_loss_at_worse_prices():
    recs = [
        *long_trade(0, "a", 5 * S, entry=100.0, exit_price=99.0),  # loss
        *long_trade(60 * S, "b", 5 * S, entry=100.5, exit_price=99.5),  # worse re-entry 1
        *long_trade(120 * S, "c", 5 * S, entry=101.0, exit_price=101.0),  # worse re-entry 2
    ]
    (a,) = only(run(recs), "same_side_chain")
    assert a.trade_no == 3 and a.data["reentries"] == 2
    assert a.data["previous_price"] == 100.5


def test_same_side_chain_ends_on_a_better_price_a_win_or_the_other_side():
    better = [
        *long_trade(0, "a", 5 * S, entry=100.0, exit_price=99.0),
        *long_trade(60 * S, "b", 5 * S, entry=99.5, exit_price=99.0),  # better: chain ends
        *long_trade(120 * S, "c", 5 * S, entry=100.0, exit_price=99.0),
    ]
    assert only(run(better), "same_side_chain") == []
    after_win = [
        *long_trade(0, "a", 5 * S, entry=100.0, exit_price=99.0),
        *long_trade(60 * S, "b", 5 * S, entry=100.5, exit_price=102.0),  # win
        *long_trade(120 * S, "c", 5 * S, entry=101.0, exit_price=101.0),
    ]
    assert only(run(after_win), "same_side_chain") == []
    late = [
        *long_trade(0, "a", 5 * S, entry=100.0, exit_price=99.0),
        *long_trade(60 * S, "b", 5 * S, entry=100.5, exit_price=99.5),
        *long_trade(40 * 60 * S, "c", 5 * S, entry=101.0, exit_price=101.0),  # past 30 min
    ]
    assert only(run(late), "same_side_chain") == []


# --------------------------------------------------------------------------- warmup


def test_warmup_is_off_by_default_and_skips_the_first_entry():
    recs = [*win(0, "a"), *win(5 * 60 * S, "b"), *win(20 * 60 * S, "c")]
    assert only(run(recs), "warmup") == []
    (a,) = only(run(recs, {"warmup": {"enabled": True}}), "warmup")
    assert a.trade_no == 2 and a.severity == "info" and a.data["after_min"] == 5


def test_warmup_from_a_fixed_time():
    # T0 = 22:20 UTC: 10 minutes after a 22:10 start
    rules = {"warmup": {"enabled": True, "mode": "time", "start": "22:10", "timezone": "UTC"}}
    (a,) = only(run(win(0, "a"), rules), "warmup")
    assert a.trade_no == 1 and a.data["after_min"] == 10
    rules["warmup"]["start"] = "22:00"  # 20 min in: past the window
    assert only(run(win(0, "a"), rules), "warmup") == []


# --------------------------------------------------------------------------- cross_account

PAUSED = ("cross_account", "entry_in_countdown")


def test_entry_on_another_account_during_a_pause():
    first = [*loss(0, "a"), *loss(30 * S, "b")]  # account 1: streak of 2 at 35 s, pause 120 s
    second = on_account(long_trade(60 * S, "c", 5 * S), "acc_2")
    alerts = run(sorted([*first, *second], key=lambda r: r["frame"]["time"]))
    (a,) = only(alerts, "cross_account")
    assert a.account == 2 and a.data["state"] == "pause" and a.data["other_account"] == 1
    assert a.data["left_sec"] == 95 and a.severity == "violation"
    late = on_account(long_trade(200 * S, "c", 5 * S), "acc_2")  # the pause is over
    alerts = run(sorted([*first, *late], key=lambda r: r["frame"]["time"]))
    assert only(alerts, "cross_account") == []


@pytest.mark.parametrize("level", ["info", "pause", "violation", "limit"])
def test_a_pause_holds_on_every_account_at_every_level_but_the_quiet_note(level):
    """The level says how loud a pause is, not how long it holds or where (D178)."""
    streak = {"loss_streak": {"severity": level}}
    first = [*loss(0, "a"), *loss(30 * S, "b")]  # account 1: the pause runs from 35 s to 155 s

    def told(start, account, rules=streak):
        other = on_account(long_trade(start, "c", 5 * S), account)
        alerts = run(sorted([*first, *other], key=lambda r: r["frame"]["time"]), rules)
        return [(a.code, a.severity) for a in alerts if a.code in PAUSED and a.trade_no == 3]

    loud = level != "info"
    assert told(60 * S, "acc_2") == ([("cross_account", "violation")] if loud else [])
    assert told(200 * S, "acc_2") == []  # the pause is over, and the day is not
    assert told(60 * S, "acc_1") == [("entry_in_countdown", "violation" if loud else "info")]


@pytest.mark.parametrize("level", ["info", "pause", "violation"])
def test_a_scheduled_break_holds_on_every_account_at_every_level_but_the_quiet_note(level):
    rest = {"scheduled_break": {"enabled": True, "after_min": 1, "minutes": 5, "severity": level}}

    def told(start):
        other = on_account(long_trade(start, "c", 5 * S), "acc_2")
        records = [*win(0, "a"), heartbeat(61 * S), *other]
        alerts = run(sorted(records, key=lambda r: r["frame"]["time"]), rest)
        return [a.data["state"] for a in only(alerts, "cross_account")]

    assert told(120 * S) == ([] if level == "info" else ["pause"])
    assert told(400 * S) == []


def test_of_a_red_pause_and_a_longer_pause_after_a_large_risk_one_tells_the_entry():
    rules = {
        "loss_streak": {"severity": "violation"},
        "size_vs_base": {"base_usd": 0.5, "k": 1, "pause_sec": 300},
    }
    first = [*stopped(loss(0, "a"), 0, "a"), *stopped(loss(30 * S, "b"), 30 * S, "b")]
    alerts = run([*first, *long_trade(60 * S, "c", 5 * S)], rules)
    assert only(alerts, "size_vs_base")  # the pause after a large risk did begin
    told = [a.rule for a in coded(alerts, "entry_in_countdown") if a.trade_no == 3]
    assert told == ["size_vs_base"]


def test_entry_on_another_account_after_a_limit():
    rules = {"one": {"template": "daily_limit", "count": "trades", "max": 1}}
    first = win(0, "a")
    second = on_account(win(600 * S, "b"), "acc_2")
    alerts = run([*first, *second], rules)
    (a,) = only(alerts, "cross_account")
    assert a.account == 2 and a.data == {
        "other_account": 1, "state": "limit", "other_rule": "one",
    }  # fmt: skip


# --------------------------------------------------------------------------- limit on rule breaks


BREAKS = {"most": {"template": "daily_limit", "count": "breaks", "max": 2}}
# every entry is a break
BROKEN = {"hours": {"template": "trading_hours", "start": "00:00", "end": "00:01"}}


def test_the_copy_of_the_entry_that_reached_the_limit_is_no_new_entry():
    records = [*win(0, "a"), *win(100 * S, "b"), *on_account(win(103 * S, "c"), "acc_2")]
    records += on_account(win(300 * S, "d"), "acc_2")
    records.sort(key=lambda r: r["recv_ms"])
    alerts = run(records, BREAKS | BROKEN)
    assert [a.trade_no for a in only(alerts, "most")] == [2, 4]  # 3 is the copy
    assert [(a.code, a.account) for a in only(alerts, "most")] == [
        ("daily_limit", 1),
        ("entry_over_limit", 2),
    ]


def test_a_plan_that_lowers_the_limit_to_the_count_makes_the_next_entry_late():
    loose, strict = parse({"rules": BREAKS | BROKEN}), {**BREAKS["most"], "max": 1}
    session = AlertSession(loose.outcome, loose.rules)
    for r in [*win(0, "a"), heartbeat(60 * S)]:
        session.feed(r)
    assert only(session.engine.alerts, "most") == []
    rules = parse({"rules": {"most": strict} | BROKEN}).rules
    session.engine.apply_plan(trading_day(T0).isoformat(), rules)
    for r in [*win(100 * S, "b"), heartbeat(300 * S)]:
        session.feed(r)
    codes = [a.code for a in only(session.engine.alerts, "most")]
    assert codes == ["daily_limit", "entry_over_limit"]


def test_a_rule_kept_off_the_dashboard_is_not_counted():
    muted = {"hours": BROKEN["hours"] | {"channels": ["console"]}}
    assert only(run([*win(0, "a"), *win(100 * S, "b")], BREAKS | muted), "most") == []

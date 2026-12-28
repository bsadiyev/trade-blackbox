"""Stage 10a part B: the session screen (D53): the large signal, copies of one entry across
accounts as one line, the presses and their file, the press route of both servers."""

from __future__ import annotations

import json
import threading
from datetime import date
from pathlib import Path

import httpx
import pytest
from test_app import _cookie, _post, served  # noqa: F401 (pytest fixture)

from blackbox.accounts import AccountNo
from blackbox.alerts import parse
from blackbox.alerts.live import plan_chips, rules_view
from blackbox.alerts.words import rule_title
from blackbox.dashboard import LiveView, make_server, session_page
from blackbox.days import trading_day
from blackbox.presses import press_path, read_presses, record_press
from blackbox.session import (
    _day_result,
    account_tiles,
    accounts_text,
    alert_rows,
    day_results,
    fmt_r,
    fmt_time,
    fmt_usd,
    fold_adds,
    mark_pause_entries,
    pauses,
    position_rows,
    rule_breaks,
    say,
    session_view,
    signal,
    trade_rows,
)
from blackbox.view import day_view

S = 1000
T = 1_794_840_000_000  # 2026-11-16 14:40 UTC
SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "sample" / "events_2026-11-16.jsonl"


# --------------------------------------------------------------------------- words and numbers


def test_numbers_follow_the_design_system():
    assert fmt_r(-1) == "\u22121.00 R" and fmt_r(2.1) == "+2.10 R" and fmt_r(0.001) == "0.00 R"
    assert fmt_usd(-1890) == "\u2212$1 890" and fmt_usd(690, plus=True) == "+$690"
    assert fmt_usd(-4.2) == "\u2212$4.20" and fmt_usd(0.0, plus=True) == "$0.00"


def test_accounts_are_named_with_ranges():
    assert accounts_text([7]) == "Account 7"
    assert accounts_text([3, 1, 2, 5]) == "Accounts 1\u20133, 5"
    assert accounts_text([1, 2], capital=False) == "accounts 1\u20132"


# --------------------------------------------------------------------------- pauses


def streak(t: float, sec: int = 120, account: int = 1) -> dict:
    return {
        "time_ms": t, "account": account, "code": "loss_streak", "severity": "pause",
        "message": f"Loss 2 in a row. Pause {sec} s", "trade_no": 2,
        "data": {"countdown_sec": sec, "streak": 2},
    }  # fmt: skip


def back(t: float) -> dict:
    return {"kind": "back", "recv_ms": int(t), "server_ms": float(t)}


def test_pause_lasts_until_i_am_back_after_the_countdown():
    feed = [streak(T)]
    [p] = pauses(feed, [], 0)
    assert p["end_ms"] == T + 120 * S and p["released_ms"] is None  # waits for the press
    [p] = pauses(feed, [back(T + 30 * S), back(T + 200 * S)], 0)
    assert p["released_ms"] == T + 200 * S  # a press during the countdown does not count
    [p] = pauses(feed, [back(T + 119.5 * S)], 0)
    assert p["released_ms"] == T + 120 * S  # a press just before the end counts, from the end


def test_without_a_presses_file_the_countdown_ends_the_pause():
    [p] = pauses([streak(T)], None, 0)
    assert p["released_ms"] == T + 120 * S


def test_first_pause_of_a_live_day_waits_for_the_press(tmp_path):
    """Found in the 0.2.2 sandbox check: with no press yet, the pause ended with its countdown."""
    day = "2026-11-16"
    (tmp_path / f"events_{day}.jsonl").write_text(SAMPLE.read_text(encoding="utf-8"), "utf-8")
    presses = press_path(tmp_path, day)
    alerts = tmp_path / f"alerts_{day}.jsonl"
    head = {"type": "config", "rules": {"x": {"params": {"channels": ["dashboard"]}}}}
    row = {"type": "alert", "trading_day": day, "account": 1, "rule": "x", "template": "x",
           "severity": "pause", "message": "m", "trade_no": None, "symbol": None}  # fmt: skip
    at = "2026-11-16T14:50:10.000Z"  # the sample log ends at 14:50:05
    now = T + 810 * S  # 14:53:30, after the countdown
    other = {**row, "time_utc": at, "code": "fast_reentry"}
    alerts.write_text(f"{json.dumps(head)}\n{json.dumps(other)}\n", encoding="utf-8")
    live = LiveView(tmp_path, clock=lambda: now)
    live.current()
    assert not presses.exists()  # only a pause starts the file
    pause = {**row, "time_utc": at, "code": "loss_streak",
             "data": {"countdown_sec": 120, "streak": 2}}  # fmt: skip
    alerts.write_text(f"{json.dumps(head)}\n{json.dumps(pause)}\n", encoding="utf-8")
    LiveView(tmp_path, date(2026, 11, 16), clock=lambda: now).current()
    assert not presses.exists()  # a past day opened on purpose stays as it was
    assert live.current()["session"]["signal"]["pause"]["awaiting_press"] is True
    assert read_presses(presses) == []
    live.press("back")
    assert live.current()["session"]["signal"].get("pause") is None
    assert [p["kind"] for p in read_presses(presses)] == ["back"]


def test_press_without_server_time_uses_the_log_offset():
    press = {"kind": "back", "recv_ms": T + 300 * S, "server_ms": None}
    [p] = pauses([streak(T)], [press], -100 * S)
    assert p["released_ms"] == T + 200 * S


def test_entry_after_the_countdown_and_before_the_press_is_marked():
    trades = [{"entry_ms": T + e * S} for e in (60, 150, 300)]
    pause_list = pauses([streak(T)], [back(T + 200 * S)], 0)
    mark_pause_entries(trades, pause_list, presses_known=True)
    # inside the countdown the rule reports it (entry_in_countdown); after the press it is free
    assert [t["pause_entry"] for t in trades] == [False, "streak", False]
    mark_pause_entries(trades, pauses([streak(T)], None, 0), presses_known=False)
    assert not any(t["pause_entry"] for t in trades)


# --------------------------------------------------------------------------- the large signal


def position(
    account, trade_no=1, has_stop=True, entry=T, symbol="XYZ100", side="long", size=0.5, **kw
):
    return {
        "account": account, "trade_no": trade_no, "symbol": symbol, "side": side, "size": size,
        "avg_entry": 26412.5, "entry_ms": entry, "mark": 26500.0,
        "unrealized_usd": 50.0 if has_stop else -4.2, "has_stop": has_stop,
        "stop_price": 26222.5 if has_stop else None, "risk_usd": 100.0 if has_stop else None,
        "uncovered_size": 0.0, "no_stop_sec": 0.0 if has_stop else 42.0,
        "no_stop_now_sec": None if has_stop else 42.0, "entry_known": True,
        "initial_risk_usd": 100.0 if has_stop else None, "realized_usd": 0.0,
        "partly_closed": False,
        "price_r": {"unit": 190.0, "now": 0.46, "stop": -1.0, "low": -0.2, "high": 0.6, "cuts": []}
        if has_stop else None, **kw,
    }  # fmt: skip


def view_of(positions=(), feed=(), accounts=(1,), trades=()):
    summary = {"closed": 0, "net_usd": 0.0, "net_r": None, "trades_with_r": 0}
    return {
        "now_ms": T + 600 * S,
        "positions": list(positions),
        "alerts": list(feed),
        "accounts": [{"no": n, "summary": summary} for n in accounts],
        "trades": list(trades),
        "plan": [{"label": "Stop within", "value": "30 s"}],
    }


def test_calm_when_nothing_is_active():
    sig = signal(view_of([position(1)]), [], set(), T + 600 * S)
    assert sig["level"] == "ok" and sig["phrase"] == "In order"
    assert (sig["facts"][0]["value"], sig["facts"][0]["note"]) == ("$100", "1 position")


def test_calm_keeps_the_trade_limit_apart_from_the_clean_trades():
    trades = [trade(1, 1, T), trade(1, 2, T + 60 * S), trade(2, 1, T)]
    v = view_of(trades=trades, accounts=(1, 2)) | {"rules": {"trade_limit": 15}}
    v["alerts"] = [{"time_ms": T, "account": 1, "trade_no": 2, "code": "fast_reentry",
                    "severity": "pause", "message": "Entry 18 s after a loss"}]  # fmt: skip
    facts = {f["label"]: f.get("value") for f in signal(v, [], set(), T + 3600 * S)["facts"]}
    assert facts["Trades, most on one account"] == "2 of 15"
    v["rules"]["trade_limit"] = 1  # past the limit it is not "2 of 1" (D126)
    past = {f["label"]: f.get("value") for f in signal(v, [], set(), T + 3600 * S)["facts"]}
    assert past["Trades, most on one account"] == "2, limit\u00a01"
    # the entry copied on both accounts is one trade
    assert facts["Trades within your rules"] == "1 of 2" and facts["Rule breaks today"] == "1"
    v["rules"] = {"trade_limit": None}
    facts = {f["label"] for f in signal(v, [], set(), T + 3600 * S)["facts"]}
    assert "Trades, most on one account" not in facts


def test_ongoing_no_stop_is_the_violation_with_its_timer():
    v = view_of(
        [position(1), position(7, trade_no=4, has_stop=False, symbol="ABC50", side="short")]
    )
    sig = signal(v, [], {(7, 4)}, T + 600 * S)
    assert sig["level"] == "violation" and sig["phrase"] == "No stop. Set it now."
    assert sig["timer_sec"] == 42.0
    assert "Account 7" in sig["sub"][0] and "your rule: a stop within 30 s" in sig["sub"][0]
    # not yet reported by a stop rule: still calm, the tile and the row say "no stop"
    assert signal(v, [], set(), T + 600 * S)["level"] == "ok"


def test_tile_says_no_stop_once():
    v = view_of([position(1, has_stop=False)])
    sig = signal(v, [], {(1, 1)}, T + 600 * S)
    [tile] = account_tiles(v, sig, {(1, 1)}, T + 600 * S)
    assert tile["state"] == "No stop" and tile["lines"] == ["XYZ100 · Long · 0.5", ""]
    # before a stop rule reports it, the state is "Trading" and the line says "no stop"
    [tile] = account_tiles(v, signal(v, [], set(), T), set(), T)
    assert tile["state"] == "Trading" and tile["lines"][1] == "no stop"


def test_tile_adds_up_the_risk_of_several_positions():
    def tile(*positions, reported=()):
        v = view_of(positions)
        sig = signal(v, [], set(reported), T + 600 * S)
        [found] = account_tiles(v, sig, set(reported), T + 600 * S)
        return found

    a = position(1)
    b = position(1, trade_no=2, symbol="ABC50", side="short", risk_usd=62.0)
    bare = [position(1, trade_no=n, has_stop=False, symbol=f"M{n}") for n in (3, 4)]
    assert tile(a)["lines"] == ["XYZ100 · Long · 0.5", "$100 at stop"]
    assert tile(a, b)["lines"] == tile(b, a)["lines"] == ["2 positions", "$162 at stop"]
    # without a stop the sum would be of the others only, so the line says how many have none
    assert tile(a, b, bare[0])["lines"] == ["3 positions", "1 without a stop"]
    assert tile(*bare)["lines"] == ["2 positions", "no stop"]
    # reported: the state says "No stop", the line still says that it is one of them
    one = tile(a, bare[0], reported={(1, 3)})
    assert (one["state"], one["lines"]) == ("No stop", ["2 positions", "1 without a stop"])
    assert tile(*bare, reported={(1, 3), (1, 4)})["lines"] == ["2 positions", ""]
    # a risk that is not known is not left out of the sum in silence
    assert tile(a, b | {"risk_usd": None})["lines"] == ["2 positions", ""]


def test_limit_holds_for_the_rest_of_the_day():
    limit = {"time_ms": T, "account": 1, "code": "daily_limit", "severity": "limit",
             "message": "Daily limit reached: 3 R loss", "trade_no": None, "data": {}}  # fmt: skip
    sig = signal(view_of(feed=[limit]), [], set(), T + 5 * 3600 * S)
    assert sig["level"] == "limit" and sig["phrase"] == "Day over."
    assert sig["label"] == "Limit · daily limit" and "rule break" in sig["sub"][1]


def test_a_reached_limit_has_its_time_in_its_line():
    """D126: "Reached at" was the last line, far from the limit it belongs to."""

    def first(message, code="daily_limit", **data):
        a = alert(T, code, "limit", trade_no=None, message=message, **data)
        sig = signal(view_of(feed=[a]), [], set(), T + 3600 * S, closed_by=data.get("by"))
        return sig["sub"][0].replace(fmt_time(T), "TIME")

    deadline = first("120 min since the first fill: session deadline", "session_deadline")
    assert deadline == (
        "120 min since the first fill: session deadline on account 1, reached at TIME."
    )
    assert first("Daily limit reached: 10 trades") == (
        "Daily limit reached at TIME: 10 trades on account 1."
    )
    closed = first("Daily limit reached: 7 rule breaks", count="breaks", by="limit")
    assert closed == "Daily limit reached at TIME: 7 rule breaks. This ended the day."
    # a rule that the trader set to the level of a limit
    assert first("Entry 9 s after a loss", "fast_reentry") == (
        "Entry 9 s after a loss on account 1 at TIME."
    )


def test_a_trade_has_its_gravest_tag_first_and_its_doubts_last():
    """As in the day report (D121, D126); the tags of one level stay in the order of time."""
    t = trade(1, 1, T) | {
        "incomplete": ["gap"], "pause_entry": "pause", "exit_reason": "MANUAL_NO_STOP",
    }  # fmt: skip
    feed = [
        alert(T, "fast_reentry", "pause", message="Entry 9 s after a loss"),
        alert(T + S, "late", message="Entry 8 min after the session deadline"),
        alert(T + 2 * S, "daily_limit", "limit", message="Daily limit reached: 3 trades"),
        alert(T + 3 * S, "no_stop", message="Position without a stop for 60 s"),
        alert(T + 4 * S, "tilt_burst", "pause", message="a loss of 2.1 R within 10 min"),
    ]
    [row] = trade_rows([t], feed)
    assert [x["text"] for x in row["tags"]] == [
        "Daily limit reached: 3 trades",
        "Entry 8 min after the session deadline",
        "Position without a stop for 60 s",
        "Entry 9 s after a loss",
        "Loss of 2.1 R within 10 min",
        "Entry during the pause, before I'm back",
        "recording was interrupted · the result may be incomplete",
    ]
    assert row["tags"][-1]["level"] == "data" and row["exit_reason"] == "manual, no stop"
    [both] = trade_rows([t, trade(2, 1, T) | {"exit_reason": "MANUAL"}], [])
    assert both["exit_reason"] == "manual / manual, no stop"


def alert(t, code, severity="violation", account=1, trade_no=1, message=None, **data):
    return {"time_ms": t, "account": account, "code": code, "severity": severity,
            "message": message or code, "trade_no": trade_no, "data": data}  # fmt: skip


def raised(t, before, after, account=1):
    return alert(t, "size_increase", account=account, size_before=before, size_after=after,
                 message=f"Size raised: {before} -> {after}", after_sec=24.0)  # fmt: skip


def test_an_open_trade_that_broke_a_rule_is_not_in_order():
    """D94: 60 s after the last alert the screen said "In order" over a position of 7 times the
    size."""
    feed = [raised(T, 1.0, 2.0), raised(T + 3 * S, 2.0, 7.0)]
    v = view_of([position(1, size=7.0)], feed) | {"rules": {"base_risk_usd": 50.0}}
    assert signal(v, [], set(), T + 30 * S)["level"] == "violation"  # its first minute
    sig = signal(v, [], set(), T + 3600 * S)
    assert (sig["level"], sig["phrase"]) == ("pause", "This trade broke your rules.")
    assert sig["sub"] == [
        "2 adds: 1 → 7 (×7.0).", "Size now 7, $100 at stop, usual risk $50.",
        "This stays until the trade is closed.",
    ]  # fmt: skip
    [tile] = account_tiles(v, sig, set(), T + 3600 * S)
    assert (tile["level"], tile["state"]) == ("pause", "Rule break")
    sig = signal(v, [], set(), T + 3600 * S, closed_ms=T + 60 * S)  # "End the day" does not hide it
    assert sig["level"] == "pause" and any("You ended the day" in x for x in sig["sub"])
    assert signal(view_of((), feed), [], set(), T + 3600 * S)["phrase"] == "In order"  # closed


def test_signals_of_the_day_and_other_trades_break_no_open_trade():
    feed = [alert(T, "risk_zone", "info"), alert(T, "fast_reentry", "pause", trade_no=9)]
    sig = signal(view_of([position(1)], feed), [], set(), T + 3600 * S)
    assert sig["phrase"] == "In order"


def test_several_open_trades_that_broke_rules():
    feed = [raised(T, 1.0, 2.0), alert(T, "fast_reentry", "pause", trade_no=2, message="Entry 9 s")]
    v = view_of([position(1), position(1, 2, entry=T + 60 * S, symbol="ABC")], feed)
    sig = signal(v, [], set(), T + 3600 * S)
    assert sig["phrase"] == "2 open trades broke your rules."
    assert "ABC long: Entry 9 s." in sig["sub"]


def test_an_entry_after_a_limit_is_the_signal_while_it_is_open():
    """D94: "Day over." hid the entries made after the trader closed the day."""
    feed = [
        alert(T, "session_deadline", "limit", trade_no=None),
        alert(T + 600 * S, "entry_after_close", message="Entry after you ended the day"),
        alert(T + 600 * S, "entry_after_deadline", message="Entry 10 min after the deadline"),
    ]
    opened = trade(1, 1, T + 600 * S, open_=True)
    v = view_of([position(1, entry=T + 600 * S)], feed, accounts=(1, 2), trades=[opened])
    sig = signal(v, [], set(), T + 1800 * S, closed_ms=T + 60 * S)
    assert sig["level"] == "violation" and sig["phrase"] == "Entry after you ended the day."
    assert sig["sub"][2].startswith("1 entry after that, at ")
    states = {t["no"]: t["state"] for t in account_tiles(v, sig, set(), T + 1800 * S, True)}
    assert states == {1: "Entry after the limit", 2: "Day over"}
    done = [trade(1, 1, T + 600 * S), trade(2, 1, T + 600 * S), trade(1, 2, T + 900 * S)]
    sig = signal(view_of((), feed, (1, 2), done), [], set(), T + 1800 * S, closed_ms=T + 60 * S)
    assert sig["phrase"] == "Day over."  # copies on two accounts are one entry
    assert sig["sub"][1].startswith("2 entries after that · last at ")


def test_a_closed_day_counts_the_entries_after_it():
    v = view_of(trades=[trade(1, 1, T), trade(1, 2, T + 600 * S)])
    sig = signal(v, [], set(), T + 3600 * S, closed_ms=T + 300 * S)
    assert sig["phrase"] == "Day ended" and sig["sub"][1].startswith("1 entry after that, at ")


def test_two_alerts_on_one_account_are_two_rows():
    """D94: two adds 3.6 s apart were one line, so five of six were listed."""
    feed = [raised(T, 4.0, 5.0), raised(T + 3600, 5.0, 6.0)]
    assert len(alert_rows(feed)) == 2
    copies = [raised(T, 4.0, 5.0), raised(T + 300, 4.0, 5.0, account=2), *feed[1:]]
    rows = alert_rows(copies)
    assert [r["accounts"] for r in rows] == ["Account 1", "Accounts 1–2"]


def test_the_stop_and_the_size_are_named_apart():
    """D94: "risk 8.0×" came from the size (7×), not from the stop (1.15×)."""
    bar = {"unit": 8.42, "now": 1.0, "stop": -1.15, "low": -1.0, "high": 1.3, "cuts": []}
    p = position(1, size=7.0, risk_usd=69.28, initial_risk_usd=8.61, price_r=bar)
    [row] = position_rows([p], [trade(1, 1, T, open_=True)], set(), T)
    assert row["warn"] == "stop moved away 1.15× · size ×7.0"
    p["price_r"] = bar | {"stop_moved": False}
    [row] = position_rows([p], [trade(1, 1, T, open_=True)], set(), T)
    assert row["warn"] == "average entry off the stop 1.15× · size ×7.0"


def test_pause_countdown_then_waiting_for_the_press():
    feed = [streak(T)]
    v = view_of(feed=feed, accounts=(1, 2, 3))
    waiting = pauses(feed, [], 0)
    assert signal(v, waiting, set(), T + 60 * S)["pause"]["end_ms"] == T + 120 * S
    sig = signal(v, waiting, set(), T + 600 * S)  # countdown over, no press yet: still a pause
    assert sig["level"] == "pause" and "covers all 3 accounts" in sig["sub"][0]
    released = pauses(feed, [back(T + 300 * S)], 0)
    assert signal(v, released, set(), T + 600 * S)["level"] == "ok"


def risk_pause(t: float, sec: int = 120, no: int = 2) -> dict:
    return {
        "time_ms": t, "account": 1, "code": "risk_pause", "severity": "pause",
        "message": f"Above your usual risk. Pause {sec} s", "trade_no": no,
        "data": {"countdown_sec": sec, "risk_usd": 495.0, "base_usd": 50.0},
    }  # fmt: skip


def test_the_pause_after_a_trade_above_the_base():
    """D104: the same screen as after a losing streak, held until the press."""
    feed = [risk_pause(T)]
    waiting = pauses(feed, [], 0)
    for at in (60, 600):
        sig = signal(view_of(feed=feed), waiting, set(), T + at * S)
        assert sig["label"] == "Pause · above your usual risk"
        assert sig["sub"] == ["The trade risked $495 at the stop, your usual risk is $50."]
        assert sig["pause"]["end_ms"] == T + 120 * S and sig["pause"]["kind"] == "risk"
    trades = [{"entry_ms": T + 150 * S}]
    mark_pause_entries(trades, waiting, presses_known=True)
    assert trades[0]["pause_entry"] == "risk"
    released = pauses(feed, [back(T + 130 * S)], 0)
    assert signal(view_of(feed=feed), released, set(), T + 140 * S)["level"] == "ok"
    assert rule_breaks(feed) == []  # the risk was the break, the pause after it is not a second


def test_one_trade_that_starts_two_pauses_is_one_pause():
    feed = [risk_pause(T, 300), streak(T)]
    [p] = pauses(feed, [], 0)
    assert p["kind"] == "streak" and p["end_ms"] == T + 300 * S
    sig = signal(view_of(feed=feed), [p], set(), T + 200 * S)
    assert sig["label"] == "Pause · loss 2 in a row"
    assert sig["sub"][0].startswith("The trade risked $495 at the stop")


def test_of_two_pauses_the_later_end_holds_the_screen():
    feed = [risk_pause(T, 900), streak(T + 60 * S) | {"trade_no": 3}]
    both = pauses(feed, [], 0)
    assert len(both) == 2
    assert signal(view_of(feed=feed), both, set(), T + 90 * S)["pause"]["end_ms"] == T + 900 * S
    both = pauses(feed, [back(T + 901 * S)], 0)  # one press releases both
    assert signal(view_of(feed=feed), both, set(), T + 902 * S)["level"] == "ok"


def test_an_alert_without_a_lasting_condition_holds_for_a_minute():
    fast = {"time_ms": T, "account": 2, "code": "fast_reentry", "severity": "pause",
            "message": "Entry 18 s after a loss", "trade_no": 5, "data": {}}  # fmt: skip
    v = view_of(feed=[fast], accounts=(1, 2))
    sig = signal(v, [], set(), T + 30 * S)
    assert sig["level"] == "pause" and sig["phrase"] == "Entry 18 s after a loss"
    assert signal(v, [], set(), T + 61 * S)["level"] == "ok"


def test_violation_comes_before_limit_and_pause():
    limit = {"time_ms": T, "account": 1, "code": "daily_limit", "severity": "limit",
             "message": "Daily limit reached: 5 trades", "trade_no": None, "data": {}}  # fmt: skip
    v = view_of([position(1, has_stop=False)], feed=[limit, streak(T)])
    assert signal(v, pauses([streak(T)], [], 0), {(1, 1)}, T + 60 * S)["level"] == "violation"
    assert signal(v, pauses([streak(T)], [], 0), set(), T + 60 * S)["level"] == "limit"


# --------------------------------------------------------------------------- copies


def test_copies_within_five_seconds_are_one_row():
    positions = [position(n, entry=T + n * 400) for n in range(1, 7)]
    positions.append(position(9, entry=T + 1000, size=0.75))
    positions.append(position(10, entry=T + 6 * S))  # too late: its own row
    positions.append(position(11, entry=T, side="short"))  # other side: its own row
    rows = position_rows(positions, [], set(), T + 60 * S)
    assert [r["accounts"] for r in rows] == [[11], [1, 2, 3, 4, 5, 6, 9], [10]]
    row = rows[1]
    assert row["title"] == "XYZ100 · Long · accounts 1\u20136, 9"
    assert row["differs"] == ["Account 9 · size 0.75"]
    assert "stop 26 222.50 on all 7" in row["line"] and row["result"] == ""
    assert [x["name"] for x in row["each"]] == [f"Account {n}" for n in (1, 2, 3, 4, 5, 6, 9)]
    assert {x["usd"] for x in row["each"]} == {"+$50.00"}  # each its own, never a sum (D147)
    assert rows[0]["result"] == "+$50.00" and rows[0]["each"] == []


def test_a_copied_position_shows_each_account_with_its_fees():
    first = position(1, realized_usd=-4.0, fees_usd=4.0)
    second = position(2, unrealized_usd=-90.0, realized_usd=30.0, fees_usd=6.0, partly_closed=True)
    [row] = position_rows([second, first], [], set(), T)
    assert row["each"] == [
        {"name": "Account 1", "usd": "+$46.00", "note": "after $4.00 fees", "more": ""},
        {"name": "Account 2", "usd": "\u2212$60.00", "note": "after $6.00 fees",
         "more": "taken +$30.00 · open \u2212$90.00"},
    ]  # fmt: skip
    assert (row["result"], row["fees"], row["split"]) == ("", "", "")
    unknown = {"unrealized_usd": None}
    [row] = position_rows([first, position(2, **unknown)], [], set(), T)
    assert [x["usd"] for x in row["each"]] == ["+$46.00", "—"]  # no price yet: said, not left out
    [row] = position_rows([position(1, **unknown), position(2, **unknown)], [], set(), T)
    assert row["each"] == [] and row["result"] == ""


def test_the_lines_of_a_row_name_the_account_by_its_digits():
    nos = [AccountNo(1, 1, "Live", "0377"), AccountNo(2, 2, "Live", "4821")]
    [row] = position_rows([position(no) for no in nos], [], set(), T)
    assert row["title"] == "XYZ100 · Long · Live ··0377, ··4821"
    assert [x["name"] for x in row["each"]] == ["··0377", "··4821"]


def test_a_copy_without_a_stop_is_named():
    rows = position_rows([position(1), position(2, has_stop=False)], [], {(2, 1)}, T)
    assert "no stop on account 2" in rows[0]["line"] and rows[0]["risk"] == "risk not bounded"
    assert rows[0]["tags"][0]["level"] == "violation" and rows[0]["bar"]["r"]


def trade(account, no, entry, result_r=-1.0, outcome="loss", open_=False):
    return {
        "account": account, "trade_no": no, "symbol": "XYZ100", "side": "long", "entry_ms": entry,
        "exit_ms": None if open_ else entry + 60 * S, "open": open_,
        "outcome": None if open_ else outcome,
        "result_r": result_r, "result_usd_net": -100.0, "exit_reason": "STOP", "incomplete": [],
        "pause_entry": False,
    }  # fmt: skip


def test_trades_and_alerts_merge_the_copies():
    trades = [trade(1, 1, T), trade(2, 1, T + 300), trade(1, 2, T + 600 * S, 2.1, "win")]
    fast = {"time_ms": T + 2 * S, "account": 2, "code": "fast_reentry", "severity": "pause",
            "message": "Entry 18 s after a loss", "trade_no": 1}  # fmt: skip
    rows = trade_rows(trades, [fast])
    assert [r["title"] for r in rows] == ["XYZ100 · Long · Account 1", "XYZ100 · Long · 2 accounts"]
    assert rows[1]["result"] == rows[1]["result_r"] == "" and rows[1]["outcome"] == "loss"
    line = {"usd": "\u2212$100", "note": "\u22121.00 R", "more": ""}  # dollars first (D90)
    assert rows[1]["each"] == [{"name": f"Account {n}"} | line for n in (1, 2)]
    assert rows[0]["result"] == "\u2212$100" and rows[0]["result_r"] == "+2.10 R"
    assert rows[0]["each"] == []
    assert rows[1]["tags"] == [{"level": "pause", "text": "Account 2: Entry 18 s after a loss"}]
    same = [dict(fast, account=n, time_ms=T + n * 100) for n in (1, 2, 3)]
    [row] = alert_rows(same)
    assert row["accounts"] == "Accounts 1\u20133"


# --------------------------------------------------------------------------- plan chips


def test_plan_chips_show_what_was_set_before_the_session():
    rules = {
        "size_vs_base": {"base_usd": 100},
        "stop": {"template": "stop_within", "seconds": 30},
        "limit": {"template": "daily_limit", "count": "loss_r", "max": 3},
    }
    config = parse({"rules": rules}).config_record()
    chips = {c["label"]: c["value"] for c in plan_chips(config["rules"])}
    assert chips["Usual risk"] == "$100 · alert above $150" and chips["Stop within"] == "30 s"
    assert chips["Daily limit"] == "3 R" and chips["Pause"] == "2 min after 2 losses"
    assert rules_view([config])["plan"] == plan_chips(config["rules"])


@pytest.mark.parametrize(("most", "said"), [(1, "1 rule break"), (3, "3 rule breaks")])
def test_the_limit_on_rule_breaks_says_what_it_does(most, said):
    rule = {"max_rule_breaks": {"template": "daily_limit", "count": "breaks", "max": most}}
    chips = plan_chips(parse({"rules": rule}).config_record()["rules"])
    assert {"label": "End the day after", "value": said} in chips
    assert rule_title("max_rule_breaks") == "Max rule breaks per day"


# --------------------------------------------------------------------------- presses


def test_presses_file_round_trip(tmp_path):
    row = record_press(tmp_path, "urge", T, T - 120.0)
    assert row == {"type": "press", "kind": "urge", "recv_ms": T, "server_ms": T - 120.0}
    record_press(tmp_path, "back", T + S, None)
    path = press_path(tmp_path, trading_day(T).isoformat())
    with open(path, "a", encoding="utf-8") as fh:
        fh.write('{"kind": "buy", "recv_ms": 1}\n{"half a line')
    got = read_presses(path)
    assert [p["kind"] for p in got] == ["urge", "back"] and got[1]["server_ms"] is None
    assert read_presses(tmp_path / "presses_1999-01-01.jsonl") is None
    with pytest.raises(ValueError):
        record_press(tmp_path, "buy", T, None)


def test_dashboard_press_route_is_local_and_same_origin_only(tmp_path):
    (tmp_path / "events_2026-11-16.jsonl").write_text(SAMPLE.read_text(encoding="utf-8"), "utf-8")
    server = make_server(LiveView(tmp_path, date(2026, 11, 16)), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    good = {"Content-Type": "application/json", "X-Blackbox": "1"}
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5) as c:
            page = c.get("/").text
            assert "/assets/theme.css" in page and "__BLACKBOX" not in page
            assert c.post("/api/press", content='{"kind":"urge"}', headers=good).status_code == 200
            for bad in (
                {"Content-Type": "application/json"},  # no custom header: a form from any site
                {**good, "Origin": "https://evil.example"},
                {**good, "Host": f"evil.example:{port}"},
                {"Content-Type": "text/plain", "X-Blackbox": "1"},
            ):
                assert (
                    c.post("/api/press", content='{"kind":"urge"}', headers=bad).status_code == 403
                )
            assert c.post("/api/press", content='{"kind":"buy"}', headers=good).status_code == 400
            assert c.post("/api/view", content="{}", headers=good).status_code == 404
            view = c.get("/api/view").json()
        [p] = [p for f in tmp_path.glob("presses_*.jsonl") for p in read_presses(f)]
        assert p["kind"] == "urge" and p["server_ms"] is not None
        assert "session" in view and view["session"]["process_mode"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_app_press_and_process_mode(served):  # noqa: F811 (pytest fixture)
    app, client, _, tmp_path = served
    settings = app.store.settings()
    settings.data_dir = str(
        tmp_path / "data"
    )  # never the default folder of the PC running the tests
    app.store.save_settings(settings)
    page = client.get("/dashboard/", headers=_cookie(app))
    assert page.status_code == 200 and 'class="wa-dark tb-theme"' in page.text
    assert _post(app, client, "/dashboard/api/press", {"kind": "back"}).status_code == 200
    data = app.store.settings().data_path()
    assert data == tmp_path / "data"
    assert [p["kind"] for f in data.glob("presses_*.jsonl") for p in read_presses(f)] == ["back"]
    assert _post(app, client, "/dashboard/api/press", {"kind": "x"}).status_code == 400
    no_cookie = {"Content-Type": "application/json", "X-Blackbox": "1"}
    r = client.post("/dashboard/api/press", content='{"kind":"urge"}', headers=no_cookie)
    assert r.status_code == 403
    assert client.get("/api/state", headers=_cookie(app)).json()["settings"]["process_mode"] is True
    assert _post(app, client, "/api/display", {"process_mode": False}).status_code == 200
    assert app.store.settings().process_mode is False
    assert app.live().current()["session"]["process_mode"] is False
    assert _post(app, client, "/api/display", {"process_mode": "no"}).status_code == 400


def test_session_page_embeds_the_view_and_points_at_the_assets():
    page = session_page({"x": "</script><b>"}, assets="assets/")
    assert 'href="assets/theme.css"' in page and 'src="assets/webawesome/webawesome.js"' in page
    data = page.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0]
    assert json.loads(data) == {"x": "</script><b>"}


def test_a_page_opened_before_the_update_still_finds_the_size_hint():
    """The card is gone (D116), but an open page of 0.4.10 stops drawing without `hint`."""
    lines = [json.loads(x) for x in SAMPLE.read_text(encoding="utf-8").splitlines()]
    hint = day_view(lines, "2026-11-16", alerts=None)["session"]["hint"]
    assert hint == {"risk_usd": None, "loaded": False, "markets": []}


def test_base_risk_comes_from_size_vs_base_only_when_set():
    def base(params):
        return rules_view([parse({"rules": {"size_vs_base": params}}).config_record()])

    assert base({"base_usd": 150})["base_risk_usd"] == 150
    assert base({"base_usd": 0})["base_risk_usd"] is None
    assert base({"base_usd": 150, "enabled": False})["base_risk_usd"] is None


@pytest.mark.parametrize(
    "times, span",
    [
        (("37 s", "1 min 30 s", "4 min 6 s"), "37 s to 4 min 6 s"),
        (("37 s", "90 s", "246 s"), "37–246 s"),  # a day recorded before D182 stays as it was
        (("2 min", "2 min", "2 min"), "2 min"),
    ],
)
def test_the_adds_of_a_trade_fold_into_one_tag(times, span):
    """Several "Size raised" of one trade are one tag with the count, the sizes and the times;
    one stays as it is, and other alerts are kept."""

    def add(before, after, time):
        return {
            "code": "size_increase", "severity": "violation",
            "message": f"Size raised {time} after entry: {before} -> {after}",
            "data": {"size_before": before, "size_after": after},
        }  # fmt: skip

    first, second, third = times
    stop = {"code": "no_stop", "severity": "violation", "message": "No stop"}
    rows = [add(22.4, 23.46, first), stop, add(23.46, 24.51, second), add(24.51, 32.97, third)]
    folded = fold_adds(rows)
    assert [a["code"] for a in folded] == ["size_increase", "no_stop"]
    assert folded[0]["message"] == f"3 adds: 22.4 → 32.97 (×1.5), {span} after entry"
    assert fold_adds(rows[:2]) == rows[:2]


# --------------------------------------------------------------------------- figures (D90)


def test_the_bar_is_in_price_r_and_keeps_a_stop_moved_away():
    moved = {"unit": 10.0, "now": 0.13, "stop": -2.23, "low": -0.61, "high": 0.4, "cuts": []}
    [row] = position_rows([position(1, risk_usd=223.0, price_r=moved)], [], set(), T)
    assert row["bar"] == {"r": True, "has_stop": True, "late_sec": None, "stop": -2.23, "now": 0.13,
                          "low": -0.61, "high": 0.4, "cuts": []}  # fmt: skip
    assert row["warn"] == "stop moved away 2.23×"
    assert row["risk"] == "$223 at stop" and not row["locked"]


def test_the_day_in_r_says_how_many_trades_it_covers():
    def day(*rows):
        keys = ("closed", "net_usd", "net_r", "trades_with_r")
        return _day_result([{"no": i + 1, "summary": dict(zip(keys, r, strict=True))}
                            for i, r in enumerate(rows)])  # fmt: skip

    assert day((2, 59.07, 0.57, 2)) == "Day result: +$59.07 on account 1 · +0.57 R"
    assert day((3, 59.57, 0.57, 2)) == "Day result: +$59.57 on account 1 · +0.57 R on 2 of 3 trades"
    assert day((1, 5.0, None, 0)) == "Day result: +$5.00 on account 1"
    assert day((0, 0.0, None, 0), (0, 0.0, None, 0)) == "Day result: no closed trades"


def test_the_day_of_several_accounts_is_never_summed():
    """A profit on one account does not make up for a loss on another (D147)."""

    def acc(no, closed, usd, r=None, with_r=0, **kw):
        summary = {"closed": closed, "net_usd": usd, "net_r": r, "trades_with_r": with_r, **kw}
        return {"no": no, "summary": summary}

    accounts = [
        acc(1, 2, 250.0, 0.5, 1),
        acc(2, 3, -90.0, -0.34, 3, risk_grew=1.52),
        acc(3, 0, 0.0),
        acc(4, 1, -5.0, entries_known=True),
        acc(5, 1, 7.0, entries_known=False),
    ]
    assert [(x["name"], x["usd"], x["note"]) for x in day_results(accounts)] == [
        ("Account 1", "+$250", "+0.50 R on 1 of 2 trades"),
        ("Account 2", "\u2212$90.00", "\u22120.34 R of entry risk · risk grew ×1.5"),
        ("Account 3", "—", "no closed trades"),
        ("Account 4", "\u2212$5.00", "no stop at entry"),
        ("Account 5", "+$7.00", "entry not recorded"),
    ]
    assert _day_result(accounts[:3]) == (
        "Day result: Account 1 +$250 · Account 2 \u2212$90.00 · Account 3 —"
    )
    assert day_results(accounts[:1]) == [] == day_results([accounts[2], acc(6, 0, 0.0)])


def test_a_grown_risk_puts_the_dollars_first():
    """R is of the entry risk: after adds it does not say how much was at stake (D103)."""
    day = {"closed": 1, "net_usd": 29.42, "net_r": 3.42, "trades_with_r": 1, "risk_grew": 8.046}
    assert _day_result([{"no": 1, "summary": day}]) == (
        "Day result: +$29.42 on account 1 · +3.42 R of entry risk · risk grew ×8"
    )
    [row] = trade_rows([trade(1, 1, T, 3.42, "win") | {"risk_grew": 1.52}], [])
    assert row["result_r"] == "+3.42 R · risk grew ×1.5"


def test_a_loss_past_the_stop_says_what_it_is_made_of():
    """More than 1 R with the stop in place is a worse fill and the fees, not a mistake (D118)."""

    def result(*parts):
        copies = [
            trade(i + 1, 1, T, -1.92)
            | {"loss_parts": p and dict(zip(("past_stop_usd", "fees_usd"), p, strict=True))}
            for i, p in enumerate(parts)
        ]
        [row] = trade_rows(copies, [])
        return row["result_r"]

    assert result((80.4, 30.0)) == "\u22121.92 R · $80 past the stop · $30 fees"
    assert result((0.0, 1234.5)) == "\u22121.92 R · $1 234 fees"
    assert result((4.5, 0.0)) == "\u22121.92 R · $4.50 past the stop"
    assert result(None) == "\u22121.92 R"
    # copies on several accounts: each has its own
    [row] = trade_rows(
        [
            trade(1, 1, T, -1.92) | {"loss_parts": {"past_stop_usd": 80.0, "fees_usd": 30.0}},
            trade(2, 1, T, -1.49) | {"risk_grew": 1.52},
            trade(3, 1, T, None),
            trade(4, 1, T, None) | {"entry_known": False},
        ],
        [],
    )
    assert [(x["note"], x["more"]) for x in row["each"]] == [
        ("\u22121.92 R", "$80 past the stop · $30 fees"),
        ("\u22121.49 R", "risk grew ×1.5"),
        ("no stop at entry", ""),
        ("entry not recorded", ""),
    ]


def test_a_position_with_no_r_says_why():
    p = position(1, initial_risk_usd=None, price_r=None)
    [row] = position_rows([p], [], set(), T)
    assert row["bar"]["why"] == "the first stop was at the entry or past it"
    [row] = position_rows([p | {"entry_known": False}], [], set(), T)
    assert row["bar"]["why"] == "the entry was not recorded"


def test_day_over_shows_the_rule_figures():
    feed = [{"time_ms": T + S, "account": 1, "trade_no": 1, "code": "size_increase",
             "severity": "violation", "message": "Size raised 9 s after entry: 1 -> 2"},
            {"time_ms": T + 60 * S, "account": 1, "trade_no": None, "code": "daily_limit",
             "severity": "limit", "message": "Daily limit"}]  # fmt: skip
    sig = signal(view_of(feed=feed, trades=[trade(1, 1, T)]), [], set(), T + 600 * S)
    assert sig["phrase"] == "Day over."
    assert [f["value"] for f in sig["facts"]] == ["0 of 1", "1"]


def test_after_cuts_the_result_splits_and_a_stop_past_the_entry_locks_profit():
    cut = {"unit": 10.0, "now": 1.6, "stop": 0.05, "low": -0.61, "high": 1.72,
           "cuts": [{"r": 1.1, "left": 0.5}, {"r": 1.3, "left": 0.25}]}  # fmt: skip
    p = position(1, unrealized_usd=118.26, realized_usd=787.2, partly_closed=True,
                 risk_usd=-13.06, stop_net_usd=11.4, price_r=cut)  # fmt: skip
    [row] = position_rows([p], [], set(), T)
    assert row["result"] == "+$905"
    assert row["split"] == "taken +$787 · open +$118"
    assert row["risk"] == "+$11.40 locked at stop after fees" and row["locked"]
    assert [c["left"] for c in row["bar"]["cuts"]] == ["50%", "25%"]
    assert row["warn"] == ""


def test_a_trade_without_a_stop_at_entry_says_so_beside_its_dollars():
    t = trade(1, 1, T) | {"result_r": None, "result_usd_net": 44.34, "outcome": "win"}
    [row] = trade_rows([t], [])
    assert (row["result"], row["result_r"]) == ("+$44.34", "no stop at entry")


def test_texts_of_the_screen():
    """An alert as the screen says it, and short on the tile; a flag in words, not its name."""
    assert say("Size raised 9 s after entry: 1 -> 2") == "Size raised 9 s after entry: 1 → 2"
    moved = "Stop moved away 7 s after entry: 1.12x the first distance"
    assert say(moved).endswith("1.12× the first distance")
    feed = [
        {
            "time_ms": T + 5 * S,
            "account": 1,
            "trade_no": 1,
            "code": "size_increase",
            "severity": "violation",
            "message": "Size raised 9 s after entry: 1 -> 2",
        }
    ]
    v = view_of(feed=feed, trades=[trade(1, 1, T) | {"incomplete": ["gap", "tick_gap"]}])
    out = session_view(v | {"now_ms": T + 10 * S}, [], None, 0.0, True)
    assert out["signal"]["phrase"] == "Size raised 9 s after entry: 1 → 2"
    assert out["accounts"][0]["state"] == "Size raised"
    assert out["alerts"][0]["text"] == "Size raised 9 s after entry: 1 → 2"
    tags = [t["text"] for t in out["trades"][0]["tags"]]
    assert tags[1:] == [
        "recording was interrupted · the result may be incomplete",
        # a view without the length (D125)
        "some prices missed · the trade may have moved further against you or your way",
    ]


def test_an_entry_on_another_account_says_what_the_other_one_had():
    """Not "Other account". Most often "Day over" or "Pause" stands on every account; the
    words are there while a position without a stop holds the screen, and after "I'm back"."""

    def states(first, state, message, entry, now, presses, naked=False):
        entered = {
            "time_ms": entry, "account": 2, "trade_no": 1, "code": "cross_account",
            "severity": "violation", "message": f"Entry on account 2 {message}",
            "data": {"other_account": 1, "state": state},
        }  # fmt: skip
        no_stop = {
            "time_ms": entry + 31 * S, "account": 3, "trade_no": 1, "code": "no_stop",
            "severity": "violation", "message": "No stop 30 s after entry", "data": {},
        }  # fmt: skip
        feed = [first, entered, *([no_stop] if naked else [])]
        held = [position(2, entry=entry)] + [position(3, has_stop=False, entry=entry)] * naked
        v = view_of(held, feed, accounts=(1, 2, 3)) | {"now_ms": now, "rules": {}}
        for a in v["accounts"]:
            a["name"] = f"Account {a['no']}"
        out = session_view(v, pauses(feed, presses, 0.0), presses, 0.0, True)
        return {a["no"]: a["state"] for a in out["accounts"]}

    limit = {
        "time_ms": T, "account": 1, "trade_no": 1, "code": "daily_limit", "severity": "limit",
        "message": "Daily limit reached", "data": {"count": "loss_usd"},
    }  # fmt: skip
    after, during = "after a limit on account 1", "during a pause on account 1, 20 s left"
    at = T + 100 * S
    assert states(limit, "limit", after, at, at + 5 * S, []) == dict.fromkeys((1, 2, 3), "Day over")
    naked = states(limit, "limit", after, at, at + 35 * S, [], naked=True)
    assert naked == {1: "Flat", 2: "Limit elsewhere", 3: "No stop"}
    naked = states(streak(T), "pause", during, at, at + 35 * S, [], naked=True)
    assert naked == {1: "Flat", 2: "Pause elsewhere", 3: "No stop"}
    released = states(streak(T), "pause", during, at, T + 130 * S, [back(T + 125 * S)])
    assert released == {1: "Flat", 2: "Pause elsewhere", 3: "Flat"}


def test_today_is_there_in_every_state():
    """The day's figures stand beside a violation as beside the calm state (D102)."""
    feed = [
        {
            "time_ms": T + 5 * S,
            "account": 1,
            "trade_no": 1,
            "code": "size_increase",
            "severity": "violation",
            "message": "Size raised 9 s after entry: 1 -> 2",
        }
    ]
    v = view_of(feed=feed, trades=[trade(1, 1, T)])

    def today(now):
        out = session_view(v | {"now_ms": now}, [], None, 0.0, True)
        return out["signal"]["level"], out["today"]

    level, hot = today(T + 10 * S)
    calm_level, calm = today(T + 600 * S)
    assert (level, calm_level) == ("violation", "ok")
    assert hot["facts"] == calm["facts"]
    values = {f["label"]: f.get("value") for f in hot["facts"]}
    assert (values["Trades within your rules"], values["Rule breaks today"]) == ("0 of 1", "1")


def test_one_rule_in_one_trade_is_one_break():
    def a(code, no, sev="violation"):
        return {"time_ms": T, "account": 1, "trade_no": no, "code": code, "severity": sev}

    feed = [a("size_increase", 1)] * 10 + [a("no_stop", 1), a("fast_reentry", 2, "pause")]
    feed += [a("entry_after_close", None), a("entry_after_close", None)]  # outside a trade
    feed += [
        a("loss_streak", None, "pause"),
        a("daily_limit", None, "limit"),
        a("warmup", 3, "info"),
    ]
    assert len(rule_breaks(feed)) == 5  # 2 in trade 1, 1 in trade 2, 2 outside; states not counted
    copy = [
        dict(a("no_stop", 1), account=2, time_ms=T + 2 * S)
    ]  # the same entry copied to account 2
    assert len(rule_breaks(feed + copy)) == 5
    later = [dict(a("no_stop", 4), time_ms=T + 60 * S)]  # another trade: a break of its own
    assert len(rule_breaks(feed + later)) == 6


def test_an_entry_reported_inside_a_pause_is_not_tagged_a_second_time():
    """An older pause waits for its press while a newer one counts down: one tag says it (D184)."""
    row = trade(1, 1, T, None, None) | {"pause_entry": "streak"}
    told = {"account": 1, "trade_no": 1, "time_ms": T, "code": "entry_in_countdown",
            "severity": "violation", "message": "Entry during the pause, 5 s before it ended",
            "symbol": "XYZ100", "side": "long"}  # fmt: skip
    [plain] = trade_rows([row], [])
    [once] = trade_rows([row], [told])
    assert [t["text"] for t in plain["tags"]] == ["Entry during the pause, before I'm back"]
    assert [t["text"] for t in once["tags"]] == [told["message"]]

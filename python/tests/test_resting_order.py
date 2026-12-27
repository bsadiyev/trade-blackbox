"""An order that can still open or enlarge a position while the rules allow no entry (D186): which
orders those are, the one alert about orders placed then, and what the session screen says."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_alerts import long_trade, loss
from test_live_alerts import Clock, arrived, file_alerts, run_live
from test_midnight import DAY2, NIGHT
from test_over_midnight import on_account
from test_rebuild import T0, fill, heartbeat, hello_rec, rec, snap, stop_order

from blackbox.alerts import parse, replay
from blackbox.alerts.held import held_before
from blackbox.alerts.live import LiveAlerts, console_line, read_alert_file
from blackbox.alerts.signals import kind_of
from blackbox.breaks import alert_label, is_break
from blackbox.logfiles import log_file
from blackbox.presses import read_presses, record_press
from blackbox.rawlog import RawLog
from blackbox.rebuild import _Builder, builder_for, read_log
from blackbox.resting import can_open, price_text, rows_of, still_text
from blackbox.telegram import alert_text
from blackbox.view import day_view

S, M = 1000, 60_000
FIXTURES = Path(__file__).parent / "fixtures"
DAY = "2026-12-02"
OFF = {name: {"enabled": False} for name in ("no_plan", "session_deadline", "state_counter")}
QUIET = {**OFF, "no_stop": {"enabled": False}, "loss_streak": {"enabled": False}}
TWO_LOSSES = {"daily_limit": {"enabled": True, "count": "losses", "max": 2}}
ONE_TRADE = {"daily_limit": {"enabled": True, "count": "trades", "max": 1}}
PAUSE = {**QUIET, "loss_streak": {"losses": 2, "countdown_sec": 300}}
START = rec("meta", {"type": "start", "version": "t", "env": "sandbox"}, recv=-100 * S)


def losses(t) -> list[dict]:
    """Two losses in a row: the pause begins at `t` + 1 s."""
    return [*loss(t - 60 * S, "l1"), *loss(t, "l2")]


def limit(
    t, oid, side="buy", price=99.0, size=1.0, event="created", status="resting", **more
) -> dict:
    """An order frame as the sandbox sends it for a limit order."""
    o = {
        "account_id": "acc_1", "id": oid, "market_id": "p|X", "symbol": "X", "side": side,
        "size": size, "filled_size": 0.0, "status": status, "type": "limit", "limit_price": price,
        "trigger_price": None, "reduce_only": False, "requested_at": float(T0 + t), **more,
    }  # fmt: skip
    frame = {"seq": 0, "account_id": "acc_1", "event": event, "order": o, "time": T0 + t}
    return rec("account", {**frame, "type": "order"})


def entry_stop(t, oid, side="buy", price=101.0, size=1.0, **more) -> dict:
    """The same for a stop order that opens a position."""
    more = {"type": "stop_market", "trigger_price": price, "limit_price": None, **more}
    return limit(t, oid, side, size=size, **more)


def cancel(t, oid, placed=0, **more) -> dict:
    at = {"requested_at": float(T0 + placed)}
    return limit(t, oid, event="canceled", status="canceled", **{**at, **more})


def of(market: str, r: dict) -> dict:
    r["frame"]["order"] |= {"market_id": f"p|{market}", "symbol": market}
    return r


def told(folder, records, rules=QUIET, close=None, back=None) -> list[dict]:
    """The alerts about orders, live; a replay of the same frames must give the same file."""
    folder.mkdir(exist_ok=True)
    clock = Clock(T0 - S)
    records = [START, *sorted((arrived(r) for r in records), key=lambda r: r["recv_ms"])]
    live = LiveAlerts(parse({"rules": rules}), folder, status=lambda s: None, clock=clock)
    live.notify_from = 0
    for at, kind in ((close, "close"), (back, "back")):
        if at is not None:
            record_press(folder, kind, T0 + at + 80, float(T0 + at))
    run_live(live, clock, records)
    live.close()
    assert not live.failed
    closes = {} if close is None else {DAY: float(T0 + close)}
    again = replay(records, parse({"rules": rules}), closes=closes)
    live_rows = [
        (a["time_utc"], a["code"], a["message"], a["account"]) for a in file_alerts(folder)
    ]
    assert live_rows == [
        (d["time_utc"], d["code"], d["message"], d["account"]) for d in (a.as_dict() for a in again)
    ]
    return [a for a in file_alerts(folder) if a["code"] == "resting_order"]


def texts(alerts) -> list[str]:
    return [a["message"] for a in alerts]


def screen(folder, records, rules=QUIET, now=None, close=None, back=None) -> dict:
    """The session part of the view at `now`, with the alerts of the same frames."""
    folder.mkdir(exist_ok=True)
    now = max(r["frame"]["time"] for r in records if "time" in r["frame"]) if now is None else now
    told(folder, records, rules, close, back)
    log = [START, *sorted((arrived(r, 0) for r in records), key=lambda r: r["recv_ms"])]
    return day_view(
        log, DAY, now, read_alert_file(folder / f"alerts_{DAY}.jsonl"),
        read_presses(folder / f"presses_{DAY}.jsonl") or [],
    )["session"]  # fmt: skip


def built(*records) -> _Builder:
    b = _Builder()
    for r in records:
        b.feed(r)
    b.flush()
    return b


# --------------------------------------------------------------------------- which orders


def open_long(size=2.0) -> dict:
    return fill(1, 0, "e", "buy", size, 100.0, "long", size)


def test_a_limit_order_without_a_position_is_an_entry():
    (r,) = can_open(built(limit(S, "a")))
    assert (r.symbol, r.side, r.price, r.placed, r.trade) == ("X", "buy", 99.0, T0 + S, None)


@pytest.mark.parametrize("status", ["canceled", "filled", "rejected", "expired"])
def test_an_order_that_is_gone_is_not_there(status):
    assert can_open(built(limit(S, "a"), limit(2 * S, "a", event=status, status=status))) == []


def test_orders_that_only_protect_or_close_are_no_entries():
    bound = limit(S, "a", "sell", 110.0, reduce_only=True)
    assert can_open(built(open_long(), bound, stop_order(3, S, "s", "sell", 2.0, 95.0))) == []


def test_a_stop_with_a_limit_price_was_never_recorded_and_is_left_out():
    unknown = limit(S, "a", type="stop_limit", trigger_price=101.0)
    assert can_open(built(unknown)) == []


def test_an_entry_stop_is_an_entry_and_one_that_protects_is_not():
    (r,) = can_open(built(entry_stop(S, "a")))
    assert (r.side, r.kind, r.price, r.trade) == ("buy", "stop", 101.0, None)
    b = built(open_long(), entry_stop(S, "a"), entry_stop(S, "s", "sell", 95.0, reduce_only=True))
    (r,) = can_open(b)
    assert r.order_id == "a" and r.trade is b.open["acc_1", "p|X"]  # an add


def test_a_target_and_a_stop_of_the_whole_position_only_close_it():
    target, stop = limit(S, "t", "sell", 110.0, 2.0), entry_stop(S, "s", "sell", 95.0, 2.0)
    assert can_open(built(open_long(), target, stop)) == []
    closed = fill(9, 2 * S, "t", "sell", 2.0, 110.0, "flat", 0.0)
    done = limit(2 * S, "t", "sell", 110.0, 2.0, event="filled", status="filled")
    (r,) = can_open(built(open_long(), target, stop, done, closed))
    assert (r.order_id, r.trade) == ("s", None)  # the stop that is left would be an entry


@pytest.mark.parametrize("side, position, far", [("sell", "long", 90.0), ("buy", "short", 110.0)])
def test_of_two_stops_against_a_position_the_nearer_one_closes(side, position, far):
    opened = fill(1, 0, "e", "buy" if side == "sell" else "sell", 2.0, 100.0, position, 2.0)
    b = built(
        opened, entry_stop(S, "far", side, far, 1.5),
        entry_stop(S, "near", side, (far + 100) / 2, 1.5),
    )  # fmt: skip
    assert [r.order_id for r in can_open(b)] == ["far"]


def test_the_recorded_entry_orders():
    """A limit order that is moved and outlives a restart, then an entry stop that is moved."""
    b, seen = _Builder(), []
    for r in read_log(FIXTURES / "entry_orders_2026-12-27.jsonl.gz"):
        b.feed(r)
        if r["src"] != "account" or r["frame"]["type"] not in ("order", "snapshot_end"):
            continue
        b.flush()
        seen.append([row.text for row in rows_of(can_open(b))])
    first, moved = "BTC buy limit at 50 034.60", "BTC buy limit at 49 990.53"
    assert seen == [
        [], [first], [moved], [moved],  # the third change is its stop only
        [moved],  # the snapshot after the restart
        [moved, "BTC buy stop at 50 416.50"], [moved, "BTC buy stop at 50 380.84"],
        [moved], [],
    ]  # fmt: skip


def test_an_order_against_the_position_closes_it():
    assert can_open(built(open_long(), limit(S, "a", "sell", 110.0, 2.0))) == []


def test_an_order_with_the_position_adds_to_it():
    b = built(open_long(), limit(S, "a", "buy", 99.0))
    (r,) = can_open(b)
    assert r.trade is b.open["acc_1", "p|X"]


def test_an_order_larger_than_the_position_turns_it_around():
    (r,) = can_open(built(open_long(), limit(S, "a", "sell", 110.0, 3.0)))
    assert r.trade is None and r.order_id == "a"


def test_orders_against_the_position_are_judged_by_their_sum():
    """Long 2, two sells of 1.5: the nearer one closes a part, both together turn it around."""
    b = built(
        open_long(), limit(S, "far", "sell", 120.0, 1.5), limit(2 * S, "near", "sell", 110.0, 1.5)
    )
    assert [r.order_id for r in can_open(b)] == ["far"]
    assert can_open(built(open_long(), limit(S, "a", "sell", 120.0), limit(S, "b", "sell"))) == []


def test_what_an_order_has_filled_is_not_counted_twice():
    b = built(open_long(1.0), limit(S, "a", "sell", 110.0, 3.0, filled_size=2.0))
    assert can_open(b) == []


def test_a_position_nobody_saw_open_has_no_adds():
    b = built(fill(1, 0, "e", "sell", 1.0, 100.0, "long", 1.0), limit(S, "a"))
    assert b.open and can_open(b) == []


def test_a_snapshot_replaces_the_orders():
    gone = built(limit(S, "a"), hello_rec(T0 + M), snap(), rec("account", {"type": "snapshot_end"}))
    assert can_open(gone) == []
    there = snap()
    there["frame"]["orders"] = [limit(2 * S, "b")["frame"]["order"]]
    b = built(limit(S, "a"), hello_rec(T0 + M), there, rec("account", {"type": "snapshot_end"}))
    assert [r.order_id for r in can_open(b)] == ["b"]


# --------------------------------------------------------------------------- words


def test_a_price_is_written_in_full():
    assert price_text(26780.0) == "26 780.00"
    assert price_text(0.00001234) == "0.00001234"
    assert price_text(1.23456) == "1.23456"


def test_copies_are_one_order_and_a_ladder_is_one_row():
    copies = [limit(S, "a", price=26780.0), *on_account([limit(S, "a", price=26780.0)], "acc_2")]
    (row,) = rows_of(can_open(built(*copies)))
    assert (row.text, row.count) == ("X buy limit at 26 780.00", 1)
    ladder = [limit(S * n, f"o{n}", price=26750.0 + n) for n in (1, 2, 3)]
    (row,) = rows_of(can_open(built(*ladder)))
    assert (row.text, row.count) == ("3 X buy limits, 26 751.00 to 26 753.00", 3)
    assert still_text(can_open(built(*ladder))) == f"{row.text}, can still fill."
    (row,) = rows_of(can_open(built(limit(S, "a"), limit(S, "b"))))
    assert row.text == "2 X buy limits at 99.00"


def test_limits_and_stops_are_rows_of_their_own():
    ladder = [entry_stop(S * n, f"o{n}", price=100.0 + n) for n in (1, 2)]
    rows = rows_of(can_open(built(limit(0, "a"), *ladder)))
    assert [r.text for r in rows] == ["X buy limit at 99.00", "2 X buy stops, 101.00 to 102.00"]


# --------------------------------------------------------------------------- the alert


def test_an_entry_stop_placed_after_the_day_ended_is_one_reminder(tmp_path):
    (a,) = told(tmp_path, [heartbeat(0), entry_stop(20 * S, "a"), heartbeat(M)], close=10 * S)
    assert a["message"] == "Placed after you ended the day: X buy stop at 101.00"
    assert alert_label(a) == "Reminder · an order can still fill" and not is_break(a)


def test_an_order_placed_after_the_day_ended_is_one_reminder(tmp_path):
    (a,) = told(tmp_path, [heartbeat(0), limit(20 * S, "a"), heartbeat(M)], close=10 * S)
    assert a["message"] == "Placed after you ended the day: X buy limit at 99.00"
    assert (a["severity"], a["account"], a["trade_no"]) == ("pause", None, None)
    assert a["time_utc"].startswith("2026-12-02") and a["data"]["state"] == "ended"
    assert alert_label(a) == "Reminder · an order can still fill" and not is_break(a)
    assert kind_of(a["code"], a["severity"]) == "pause"


def test_an_order_placed_before_the_day_ended_is_not_told(tmp_path):
    """The dialog named it before the press."""
    assert told(tmp_path, [limit(5 * S, "a"), heartbeat(M)], close=10 * S) == []


@pytest.mark.parametrize("gone", ["canceled", "filled"])
def test_an_order_gone_within_five_seconds_is_not_told(tmp_path, gone):
    end = [cancel(24 * S, "a", 20 * S)]
    if gone == "filled":  # the entry itself is told, as a rule break
        end = [
            limit(24 * S, "a", event="filled", status="filled", requested_at=float(T0 + 20 * S)),
            fill(2, 24 * S, "a", "buy", 1.0, 99.0, "long", 1.0),
        ]
    records = [heartbeat(0), limit(20 * S, "a"), *end, heartbeat(M)]
    assert told(tmp_path, records, close=10 * S) == []


def test_an_order_canceled_later_was_told(tmp_path):
    """The next frame of the stream is the cancel: a replay must not take the order for gone."""
    records = [heartbeat(0), limit(20 * S, "a"), cancel(27 * S, "a", 20 * S), heartbeat(M)]
    assert len(told(tmp_path, records, close=10 * S)) == 1


def test_a_grid_is_one_alert_with_its_number(tmp_path):
    grid = [limit(20 * S + n * 300, f"o{n}", price=90.0 + n) for n in range(6)]
    (a,) = told(tmp_path, [heartbeat(0), *grid, heartbeat(M)], close=10 * S)
    assert a["message"] == "6 orders placed after you ended the day: X"


def test_a_grid_in_several_markets_names_two(tmp_path):
    grid = [of(m, limit(20 * S + n * 300, m)) for n, m in enumerate("ABCD")]
    (a,) = told(tmp_path, [heartbeat(0), *grid, heartbeat(M)], close=10 * S)
    assert a["message"] == "4 orders placed after you ended the day: A, B and 2 more"


def test_quiet_for_five_minutes_also_in_another_market_then_told_again(tmp_path):
    records = [
        heartbeat(0),
        limit(20 * S, "a"),
        cancel(M, "a", 20 * S),
        limit(M + S, "b", price=98.0),  # dragged
        of("Y", limit(4 * M, "c")),
        of("Z", limit(20 * S + 5 * M, "d")),
        heartbeat(7 * M),
    ]
    assert texts(told(tmp_path, records, close=10 * S)) == [
        "Placed after you ended the day: X buy limit at 99.00",
        "Placed after you ended the day: Z buy limit at 99.00",
    ]


def test_copies_on_three_accounts_are_one_alert(tmp_path):
    copies = [
        r for n, acc in enumerate(("acc_1", "acc_2", "acc_3"))
        for r in on_account([limit(20 * S + n * S, "a")], acc)
    ]  # fmt: skip
    trades = [r for acc in ("acc_1", "acc_2") for r in on_account(long_trade(0, "t", S), acc)]
    (a,) = told(tmp_path, [*trades, *copies, heartbeat(M)], close=10 * S)
    assert a["message"] == "Placed after you ended the day: X buy limit at 99.00"
    assert a["account"] == 1 and a["data"]["accounts"] == [1, 2]  # the third has no number yet


def test_an_order_placed_after_the_daily_limit(tmp_path):
    records = [*long_trade(0, "t", S), limit(20 * S, "a"), heartbeat(M)]
    (a,) = told(tmp_path, records, QUIET | ONE_TRADE)
    assert a["message"] == "Placed after your daily limit: X buy limit at 99.00"
    assert (
        alert_label(a) == "Reminder · an order can still fill"
        and kind_of(a["code"], a["severity"]) == "pause"
    )


def test_an_add_to_the_last_trade_within_the_limit_is_free(tmp_path):
    entry = fill(1, 0, "e", "buy", 1.0, 100.0, "long", 1.0)
    assert told(tmp_path, [entry, limit(20 * S, "a"), heartbeat(M)], QUIET | ONE_TRADE) == []


def test_the_limit_of_one_account_and_an_order_on_another(tmp_path):
    first = long_trade(0, "t", S)
    other = on_account([limit(20 * S, "a")], "acc_2")
    records = [*first, *other, heartbeat(M)]
    (a,) = told(tmp_path / "on", records, QUIET | ONE_TRADE)
    assert a["message"].startswith("Placed after your daily limit")
    off = QUIET | ONE_TRADE | {"cross_account": {"enabled": False}}
    assert told(tmp_path / "off", records, off) == []


def test_an_order_placed_during_a_pause(tmp_path):
    records = [*losses(0), limit(M, "a"), heartbeat(2 * M)]
    (a,) = told(tmp_path, records, PAUSE)
    assert a["message"] == "Placed during the pause: X buy limit at 99.00"
    assert (
        alert_label(a) == "Reminder · an order can still fill"
        and kind_of(a["code"], a["severity"]) == "pause"
    )


def test_an_order_placed_before_or_after_the_pause_is_not_told(tmp_path):
    assert told(tmp_path / "a", [limit(0, "a"), *losses(S), heartbeat(2 * M)], PAUSE) == []
    assert told(tmp_path / "b", [*losses(0), limit(9 * M, "a"), heartbeat(10 * M)], PAUSE) == []


def test_an_add_during_a_pause_is_no_rule_break_and_is_not_told(tmp_path):
    y = fill(5, 0, "y", "buy", 1.0, 100.0, "long", 1.0)
    y["frame"]["fill"] |= {"market_id": "p|Y", "symbol": "Y", "coin": "Y"}
    records = [y, *losses(S), of("Y", limit(M, "a")), heartbeat(2 * M)]
    assert told(tmp_path, records, PAUSE) == []


def test_an_order_placed_during_a_break(tmp_path):
    rules = QUIET | {"scheduled_break": {"enabled": True, "after_min": 1, "minutes": 10}}
    records = [*long_trade(0, "t", S), limit(2 * M, "a"), heartbeat(3 * M)]
    (a,) = told(tmp_path, records, rules)
    assert a["message"] == "Placed during the break: X buy limit at 99.00"


def test_an_order_placed_after_the_session_deadline(tmp_path):
    rules = QUIET | {"session_deadline": {"minutes": 10}}
    records = [*long_trade(0, "t", S), limit(11 * M, "a"), heartbeat(12 * M)]
    (a,) = told(tmp_path, records, rules)
    assert a["message"] == "Placed after the session deadline: X buy limit at 99.00"


def test_a_new_state_is_told_within_the_five_minutes(tmp_path):
    records = [*losses(0), limit(M, "a"), limit(3 * M, "b", price=98.0), heartbeat(4 * M)]
    assert texts(told(tmp_path, records, PAUSE, close=2 * M)) == [
        "Placed during the pause: X buy limit at 99.00",
        "Placed after you ended the day: X buy limit at 98.00",
    ]


def test_without_rules_only_the_end_of_the_day_counts(tmp_path):
    names = {r.name: {"enabled": False} for r in parse({}).rules}
    records = [*losses(0), limit(M, "a"), heartbeat(2 * M)]
    assert told(tmp_path / "a", records, names) == []
    assert len(told(tmp_path / "b", records, names, close=30 * S)) == 1


def test_yesterdays_order_is_silent_on_the_new_day(tmp_path):
    log = RawLog(tmp_path, clock=lambda: now[0])
    now = [T0]
    log.meta("start")
    for r in [heartbeat(0), limit(S, "a"), heartbeat(NIGHT + M), heartbeat(NIGHT + 2 * M)]:
        now[0] = int(r["frame"]["time"])
        log.write_obj(r["src"], r["frame"])
    log.close()
    path = log_file(tmp_path, DAY2)
    settings = parse({"rules": QUIET})
    again = replay(read_log(path), settings, before=held_before(path, settings))
    assert [a for a in again if a.code == "resting_order"] == []
    view = day_view(read_log(path), str(DAY2), now[0], builder=builder_for(path), presses=[])
    assert "waiting" not in view["session"]["signal"]


def test_the_new_day_tells_its_own_orders_also_with_a_position_held_over_midnight(tmp_path):
    """The recorder runs through midnight; a replay begins with the new day's log."""
    settings, now = parse({"rules": QUIET}), [T0]
    log = RawLog(tmp_path, clock=lambda: now[0])
    live = LiveAlerts(settings, tmp_path / "live", status=lambda s: None, clock=lambda: now[0])
    live.notify_from, log.listener = 0, live.on_record
    log.meta("start")
    close = NIGHT + 5 * M
    records = [
        heartbeat(0), fill(1, S, "e", "buy", 1.0, 100.0, "long", 1.0), heartbeat(NIGHT + M),
        limit(NIGHT + 10 * M, "add"), of("Y", limit(NIGHT + 10 * M + S, "entry")),
        heartbeat(NIGHT + 11 * M), heartbeat(NIGHT + 12 * M),
    ]  # fmt: skip
    for r in records:
        now[0] = int(r["frame"]["time"])
        if now[0] == T0 + NIGHT + 10 * M:
            record_press(tmp_path / "live", "close", T0 + close, float(T0 + close))
            live.tick()
        log.write_obj(r["src"], r["frame"])
        live.tick()
    log.close()
    live.session.flush_batch()
    assert not live.failed
    path = log_file(tmp_path, DAY2)
    closes = {str(DAY2): float(T0 + close)}
    again = replay(read_log(path), settings, before=held_before(path, settings), closes=closes)
    for alerts in (live.session.engine.alerts, again):
        assert [a.message for a in alerts if a.code == "resting_order"] == [
            "2 orders placed after you ended the day: X, Y"
        ]
    live.close()


def after_a_break(oid, placed) -> list[dict]:
    """A new stream whose snapshot has the order."""
    s = snap()
    s["frame"]["orders"] = [limit(placed, oid)["frame"]["order"]]
    end = rec("account", {"type": "snapshot_end", "time": T0 + 2 * M + S})
    return [hello_rec(T0 + 2 * M), s, end, heartbeat(2 * M + 20 * S)]


def test_a_break_in_the_connection_tells_an_order_once(tmp_path):
    settings = parse({"rules": QUIET})
    closes = {DAY: float(T0 + 10 * S)}
    known = [heartbeat(0), limit(20 * S, "a"), heartbeat(M), *after_a_break("a", 20 * S)]
    unseen = [heartbeat(0), heartbeat(M), *after_a_break("a", 90 * S)]
    for records, at in ((known, 20 * S), (unseen, 90 * S)):
        (a,) = [x for x in replay(records, settings, closes=closes) if x.code == "resting_order"]
        assert a.time == T0 + at


def test_a_restart_does_not_sound_the_same_order_again(tmp_path):
    played = []
    now = [T0]
    record_press(tmp_path, "close", T0 + 10 * S, float(T0 + 10 * S))
    log = RawLog(tmp_path, clock=lambda: now[0])
    log.meta("start")

    def run(records):
        live = LiveAlerts(
            parse({"rules": QUIET}), tmp_path, status=played.append, clock=lambda: now[0]
        )
        live.catch_up(log_file(tmp_path, DAY), DAY)
        log.listener = live.on_record
        for r in records:
            now[0] = int(r["frame"]["time"])
            log.write_obj(r["src"], r["frame"])
            live.tick()
        live.close()
        assert not live.failed

    run([heartbeat(0), heartbeat(15 * S), limit(20 * S, "a"), heartbeat(35 * S), heartbeat(50 * S)])
    run([heartbeat(M), heartbeat(M + 15 * S), heartbeat(M + 30 * S)])
    log.close()
    assert sum("ALERT PAUSE resting_order" in line for line in played) == 1
    assert len([a for a in file_alerts(tmp_path) if a["code"] == "resting_order"]) == 1


def test_two_environments_on_one_day_are_apart(tmp_path):
    settings = parse({"rules": QUIET})
    records = [heartbeat(0), limit(20 * S, "a"), heartbeat(M)]
    for env, count in (("live", 0), ("sandbox", 1)):
        meta = rec("meta", {"type": "start", "version": "t", "env": "sandbox"}, recv=0)
        found = replay([meta, *records], settings, closes={DAY: {env: float(T0 + 10 * S)}})
        assert len([a for a in found if a.code == "resting_order"]) == count


# --------------------------------------------------------------------------- the messages


def test_the_messages_of_an_alert_without_an_account(tmp_path):
    records = [heartbeat(0), limit(20 * S, "a"), heartbeat(M)]
    found = replay(records, parse({"rules": QUIET}), closes={DAY: float(T0 + 10 * S)})
    (a,) = [x for x in found if x.code == "resting_order"]
    text = "Placed after you ended the day: X buy limit at 99.00"
    assert console_line(a) == f"ALERT PAUSE resting_order: {text}"
    assert alert_text(a).splitlines()[1:] == [text, "X"] and "Reminder" in alert_text(a)


class Bot:
    second_reachable = False

    def __init__(self) -> None:
        self.got: list[tuple[str, str]] = []

    def alert(self, alert, *, to_trader, names=None, more="") -> None:
        if to_trader:
            self.got.append((alert.code, more))

    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.mark.parametrize(
    "rules, code", [(QUIET | TWO_LOSSES, "daily_limit"), (PAUSE, "loss_streak")]
)
def test_the_message_about_a_limit_or_a_pause_names_the_orders_that_wait(tmp_path, rules, code):
    rules = {**rules, code: {**rules[code], "channels": ["telegram"]}}
    records = [limit(0, "a", price=90.0), *losses(S), heartbeat(M)]
    clock = Clock(T0 - S)
    live = LiveAlerts(parse({"rules": rules}), tmp_path, status=lambda s: None, clock=clock)
    live.notify_from, live.telegram = 0, Bot()
    run_live(live, clock, [arrived(r) for r in records])
    assert not live.failed
    assert (code, "X buy limit at 90.00 can still fill.") in live.telegram.got
    live.telegram = None
    live.close()


# --------------------------------------------------------------------------- the screen


def test_the_question_before_the_day_ends_names_the_orders(tmp_path):
    s = screen(tmp_path, [heartbeat(0), limit(S, "a", price=26780.0), heartbeat(M)])
    assert s["ask_orders"] == {
        "count": 1, "head": "X buy limit at 26 780.00 can still fill.", "rows": [],
        "tail": "Blackbox does not cancel orders. A fill today counts as an entry after you ended "
        "the day.",
    }  # fmt: skip
    assert "waiting" not in s["signal"] and s["signal"]["level"] == "ok"
    assert screen(tmp_path / "none", [heartbeat(0), heartbeat(M)])["ask_orders"] is None


def test_a_closed_day_with_an_order_is_amber_until_it_is_gone(tmp_path):
    records = [heartbeat(0), limit(S, "a"), heartbeat(M)]
    s = screen(tmp_path / "a", records, close=10 * S)
    sig = s["signal"]
    assert (sig["level"], sig["phrase"]) == ("pause", "Day ended · 1 order waiting")
    assert len(sig["sub"]) == 1 and sig["sub"][0].endswith("Recording goes on.")
    assert sig["waiting"]["head"] == "X buy limit at 99.00 can still fill."
    assert sig["waiting"]["tail"] == "A fill today counts as an entry after you ended the day."
    assert s["ask_orders"] is None
    gone = [*records, cancel(M + S, "a", S), heartbeat(2 * M)]
    sig = screen(tmp_path / "b", gone, close=10 * S)["signal"]
    assert (sig["level"], sig["phrase"]) == ("ok", "Day ended") and "waiting" not in sig


def test_a_closed_day_with_a_position_and_an_add(tmp_path):
    records = [open_long(), limit(S, "a"), heartbeat(M)]
    sig = screen(tmp_path, records, close=10 * S)["signal"]
    assert (sig["level"], sig["phrase"]) == ("pause", "Day ended · 1 position open")
    assert sig["waiting"]["tail"] == "A fill today adds to your position after you ended the day."
    assert "can be managed and closed." in sig["sub"][0]
    assert "rule break" not in " ".join(sig["sub"])


def test_the_daily_limit_and_an_order(tmp_path):
    records = [*long_trade(0, "t", S), limit(20 * S, "a"), heartbeat(M)]
    sig = screen(tmp_path, records, QUIET | ONE_TRADE)["signal"]
    assert (sig["level"], sig["phrase"]) == ("limit", "Day over.")
    assert sig["waiting"]["tail"] == "A fill today counts as an entry after your daily limit."
    assert "rule break" not in " ".join(sig["sub"])


def test_the_limit_leaves_the_last_allowed_trade_its_add(tmp_path):
    records = [fill(1, 0, "e", "buy", 1.0, 100.0, "long", 1.0), limit(S, "a"), heartbeat(M)]
    sig = screen(tmp_path, records, QUIET | ONE_TRADE)["signal"]
    assert sig["level"] == "limit" and "waiting" not in sig


def test_a_pause_shows_the_order_until_the_press(tmp_path):
    records = [limit(0, "a", price=90.0), *losses(S), heartbeat(2 * M)]
    sig = screen(tmp_path / "a", records, PAUSE)["signal"]
    assert sig["pause"] and sig["waiting"]["tail"] == (
        "A fill now counts as an entry during the pause."
    )
    late = [*records, heartbeat(8 * M)]
    assert "waiting" in screen(tmp_path / "b", late, PAUSE)["signal"]
    sig = screen(tmp_path / "c", late, PAUSE, back=7 * M)["signal"]
    assert not sig.get("pause") and "waiting" not in sig


def test_more_than_three_rows_are_a_number(tmp_path):
    orders = [of(m, limit(n * S, m)) for n, m in enumerate("ABCDE")]
    w = screen(tmp_path, [*orders, heartbeat(M)], close=10 * S)["signal"]["waiting"]
    assert w["head"] == "These orders can still fill:" and w["count"] == 5
    assert w["rows"] == [f"{m} buy limit at 99.00" for m in "ABC"] + ["+ 2 more orders"]


def test_the_accounts_of_an_order_are_named_only_among_several(tmp_path):
    both = [limit(S, "a"), *on_account([limit(S, "a")], "acc_2")]
    w = screen(tmp_path / "a", [*both, heartbeat(M)], close=10 * S)["signal"]["waiting"]
    assert w["head"] == "X buy limit at 99.00 on both accounts can still fill."
    assert w["count"] == 1
    one = [*long_trade(0, "t", S), *on_account([limit(S, "a")], "acc_2"), heartbeat(M)]
    w = screen(tmp_path / "b", one, close=10 * S)["signal"]["waiting"]
    assert w["head"] == "X buy limit at 99.00 on account 2 can still fill."


def test_the_alert_is_a_line_of_the_list_and_no_rule_break(tmp_path):
    records = [*long_trade(0, "t", S), limit(20 * S, "a"), heartbeat(M)]
    s = screen(tmp_path, records, close=10 * S)
    (line,) = [a for a in s["alerts"] if a.get("word") == "Reminder"]
    assert line["level"] == "pause" and line["text"].startswith("Placed after you ended the day")
    assert s["signal"]["phrase"] == "Day ended · 1 order waiting"  # and not "1 rule break"
    assert [t["level"] for t in s["accounts"]] == ["flat"]


def test_nothing_is_said_of_orders_while_nothing_is_recorded(tmp_path):
    stopped = [heartbeat(0), limit(S, "a"), rec("meta", {"type": "stop"}, recv=M)]
    view = day_view([rec("meta", {"type": "start"}, recv=0), *stopped], DAY, T0 + 2 * M)
    assert view["session"]["ask_orders"] is None


def test_a_report_of_the_day_has_no_waiting_orders():
    view = day_view([limit(S, "a"), heartbeat(M)], DAY)
    assert view["session"]["ask_orders"] is None and "order_id" not in json.dumps(view)

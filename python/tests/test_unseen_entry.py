"""An entry nobody recorded (D119): opened during a restart or an outage. The trade starts from the
firm's position in the next snapshot, and the rules judge what is known of it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_kept import MIN, alert, got, view
from test_kept import T as KEPT_T
from test_kept import trade as kept_trade
from test_live_alerts import Clock, file_alerts, make, run_live
from test_prices import XYZ, Wants
from test_rebuild import T0, fill, heartbeat, hello_rec, rec, rest_fills, rest_item, stop_order

from blackbox.alerts import parse, replay
from blackbox.alerts.engine import classify
from blackbox.days import trading_day
from blackbox.prices import Prices
from blackbox.rebuild import _Builder, builder_for, read_log, rebuild, trade_row
from blackbox.session import trade_rows
from blackbox.view import day_view

FIXTURES = Path(__file__).parent / "fixtures"
S = 1000
DAY = trading_day(T0).isoformat()
OPENED, SEEN = 40 * S, 60 * S  # opened, and found when the recorder is back


def held(opened, size=1.0, side="long", price=100.0, fees=0.1, pnl=0.0, **more):
    """A position as a snapshot carries it (docs/api-notes.md)."""
    return {
        "account_id": "acc_1", "coin": "X", "entry_price": price, "fees": fees, "funding": 0.0,
        "id": "pos_1", "market_id": "p|X", "opened_at": float(T0 + opened), "provider": "p",
        "realized_pnl": pnl, "side": side, "size": size, "status": "open", "symbol": "X",
    } | more  # fmt: skip


def snapshot(*positions, orders=()):
    frame = {"type": "snapshot", "seq": 1, "account_id": "acc_1", "latest_fill": None}
    return rec("account", frame | {"orders": list(orders), "positions": list(positions)}, SEEN)


def snapshot_end(t=SEEN, **replayed):
    replay_state = {"complete": True, "incomplete_accounts": [], "window_exceeded": False}
    frame = {"type": "snapshot_end", "seq": 9, "accounts": 1, "time": T0 + t}
    return rec("account", frame | ({"replay": replay_state} if replayed else {}), t)


def replayed(record):
    return {**record, "frame": {**record["frame"], "replay": True}}


def back(*positions, orders=(), missed=()):
    """The recorder starts again: what the new stream begins with."""
    start = rec("meta", {"type": "start"}, SEEN)
    return [start, hello_rec(SEEN), snapshot(*positions, orders=orders), *missed, snapshot_end()]


def stop_in_snapshot(trigger, size=1.0):
    return stop_order(1, OPENED, "sl", "sell", size, trigger)["frame"]["order"]


def rows(records):
    return [trade_row(t) for t in rebuild(records).trades]


# --------------------------------------------------------------------------- the trade


def test_a_position_opened_while_not_recording_is_a_trade():
    records = [heartbeat(10 * S), *back(held(OPENED), orders=[stop_in_snapshot(90.0)])]
    (row,) = rows(records)
    assert row["entry_time_utc"] == "2026-12-02T22:20:40.000Z" and row["avg_entry"] == "100"
    assert row["incomplete"] == "no_entry,open"
    # what nobody saw stays empty: the order, the first size and price, the stop at the entry, R
    for column in ("entry_order_id", "entry_size", "first_entry_price", "stop_at_entry"):
        assert row[column] == ""
    assert row["initial_risk_usd"] == "" and row["risk_usd_max"] == "10"

    out = fill(5, 90 * S, "o2", "sell", 1.0, 104.0, "flat", 0.0, pnl=4.0)
    (trade,) = rebuild([*records, out]).trades
    row = trade_row(trade)
    assert row["incomplete"] == "no_entry" and row["duration_sec"] == "50"
    assert (row["result_usd_gross"], row["fees_usd"], row["result_usd_net"]) == ("4", "0.2", "3.8")
    assert row["result_r"] == "" and row["mae_usd"] == ""
    # the firm's costs and result cover every fill: the result is known, so it counts in a streak
    assert classify(trade, parse({}).outcome).kind == "win"


def test_a_recorded_position_gives_the_trade_of_the_full_log():
    records = list(read_log(FIXTURES / "scenario_2026-12-05.jsonl.gz"))
    whole = rebuild(records).trades[1]
    at = next(
        i for i, r in enumerate(records)
        if r["src"] == "account" and r["frame"].get("positions")
    )  # fmt: skip
    first = max(i for i in range(at) if records[i]["frame"].get("type") == "hello")
    late = rebuild(records[first:]).trades[0]
    assert late.from_position and late.entry_order_id is None and "no_entry" in late.incomplete
    assert late.entry_time == whole.entry_time and late.avg_entry == whole.avg_entry
    assert late.direction == whole.direction and late.max_size == whole.max_size
    assert late.fees == pytest.approx(whole.fees) and late.gross == pytest.approx(whole.gross)


def test_missed_events_that_are_replayed_give_a_whole_trade():
    entry = replayed(fill(1, OPENED, "o1", "buy", 1.0, 100.0, "long", 1.0))
    (row,) = rows([heartbeat(10 * S), *back(held(OPENED), missed=[entry])])
    assert row["incomplete"] == "no_ticks,open" and row["entry_order_id"] == "o1"


def test_a_replayed_exit_closes_the_trade_once():
    first = fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0)
    out = replayed(fill(2, OPENED, "o2", "sell", 1.0, 103.0, "flat", 0.0, pnl=3.0))
    (row,) = rows([first, hello_rec(SEEN), snapshot(), out, snapshot_end()])
    assert row["incomplete"] == "no_ticks" and row["result_usd_gross"] == "3"


def test_an_add_replayed_without_its_entry_joins_the_position():
    add = replayed(fill(2, 50 * S, "o2", "buy", 1.0, 104.0, "long", 2.0))
    position = held(OPENED, size=2.0, price=102.0, fees=0.2)
    (row,) = rows([heartbeat(10 * S), *back(position, missed=[add])])
    assert row["incomplete"] == "no_entry,open" and row["avg_entry"] == "102"
    assert row["max_size"] == "2" and row["fees_usd"] == "0.2"


def test_closed_and_opened_again_in_one_gap_are_two_trades():
    first = fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0)
    missed = rest_fills(
        rest_item("o2", 30 * S, "sell", 1.0, 103.0, "flat", 0.0, pnl=3.0),
        rest_item("o3", OPENED, "buy", 1.0, 104.0, "long", 1.0),
    )
    position = held(OPENED, price=104.0)
    old, new = rows([first, hello_rec(SEEN), snapshot(position), snapshot_end(), missed])
    assert old["incomplete"] == "gap,no_ticks" and old["result_usd_gross"] == "3"
    assert new["incomplete"] == "no_entry,open" and new["avg_entry"] == "104"


def test_the_same_position_is_not_a_new_trade():
    first = fill(1, OPENED, "o1", "buy", 1.0, 100.0, "long", 1.0)
    (row,) = rows([first, hello_rec(SEEN), snapshot(held(OPENED)), snapshot_end()])
    assert row["incomplete"] == "no_ticks,open"
    found = [*back(held(OPENED)), hello_rec(90 * S), snapshot(held(OPENED)), snapshot_end(90 * S)]
    assert [r["incomplete"] for r in rows(found)] == ["no_entry,open"]


@pytest.mark.parametrize("name", ["opened_at", "entry_price", "fees", "realized_pnl"])
def test_a_position_without_a_known_field_is_not_guessed(name):
    assert rows([heartbeat(10 * S), *back(held(OPENED, **{name: None}))]) == []


def test_a_position_of_an_earlier_day_is_not_judged():
    """In the day's table while it is open (D168), and by the same number once it is closed."""
    records = back(held(-24 * 3600 * S))
    (trade,) = rebuild(records).trades
    assert (trade.no, trade.carried, trade.over_midnight) == (1, True, False)
    assert replay([*records, heartbeat(400 * S)], parse({})) == []
    (row,) = rows([*records, fill(5, 90 * S, "o2", "sell", 1.0, 104.0, "flat", 0.0, pnl=4.0)])
    assert row["trade_no"] == "1" and row["trading_day"] != DAY


def test_the_next_day_knows_a_trade_found_in_a_snapshot(tmp_path):
    night = 24 * 3600 * S
    out = fill(5, night, "o2", "sell", 1.0, 104.0, "flat", 0.0, pnl=4.0)
    days = [trading_day(T0).isoformat(), trading_day(T0 + night).isoformat()]
    turn = rec("meta", {"type": "rotate", "from_day": days[0], "to_day": days[1]}, night - S)
    for day, records in zip(days, ([*back(held(OPENED)), turn], [turn, out]), strict=True):
        text = "".join(json.dumps(r) + "\n" for r in records)
        (tmp_path / f"events_{day}.jsonl").write_text(text, "utf-8")
    path = tmp_path / f"events_{days[1]}.jsonl"
    builder = builder_for(path)
    for r in read_log(path):
        builder.feed(r)
    (trade,) = builder.finish().trades
    assert trade.entry_time == T0 + OPENED and trade.incomplete == {"no_entry"}


# --------------------------------------------------------------------------- the rules


def found(records, rules=None, **kw):
    """(code, seconds of its time) of every alert."""
    settings = parse({"rules": rules or {}})
    return [(a.code, (a.time - T0) / 1000) for a in replay(records, settings, **kw)]


def test_the_entry_is_judged_at_its_own_time():
    records = [heartbeat(10 * S), *back(held(OPENED)), heartbeat(100 * S)]
    closes = {DAY: {"": float(T0 + 20 * S)}}
    assert found(records, closes=closes) == [("entry_after_close", 40.0)]
    # before the stop is missed for a minute: the time without one starts when it was seen
    late = found([*records, heartbeat(130 * S)], closes=closes)
    assert late == [("entry_after_close", 40.0), ("no_stop", 120.0)]


def test_the_risk_is_judged_from_the_moment_it_is_known():
    base = {"size_vs_base": {"base_usd": 5}}
    records = back(held(OPENED), orders=[stop_in_snapshot(90.0)])
    assert found([heartbeat(10 * S), *records], base) == [("size_vs_base", 60.0)]


@pytest.mark.parametrize("seconds, told", [(10, []), (30, [("stop_late", 70.0)])])
def test_a_late_stop_is_reported_only_when_it_was_missing_for_sure(seconds, told):
    rules = {"s": {"template": "stop_within", "seconds": seconds, "enabled": True}}
    rules |= {"no_stop": {"enabled": False}}
    assert found([heartbeat(10 * S), *back(held(OPENED)), heartbeat(200 * S)], rules) == told


def test_live_it_is_told_when_it_is_found(tmp_path):
    class Player:
        played: list = []

        def play(self, kind):
            self.played.append(kind)

        def stand(self, causes):
            pass

    hours = {"h": {"template": "trading_hours", "start": "01:00", "end": "01:01",
                   "timezone": "UTC", "enabled": True, "channels": ["sound"]}}  # fmt: skip
    clock = Clock(T0 + SEEN - S)
    live, _ = make(tmp_path, hours, clock=clock, sound=Player())
    live.catch_up(tmp_path / "none.jsonl", DAY)
    live.notify_from = T0 + SEEN - S  # the entry itself is older than the start
    run_live(live, clock, back(held(OPENED), orders=[stop_in_snapshot(90.0)]))
    assert not live.failed
    assert [r["code"] for r in file_alerts(tmp_path)] == ["outside_hours"]
    assert "seen" not in file_alerts(tmp_path)[0]
    assert Player.played == ["violation"]


# --------------------------------------------------------------------------- screens and prices


def test_the_screen_shows_the_position_and_names_the_gap():
    records = [heartbeat(10 * S), *back(held(OPENED), orders=[stop_in_snapshot(90.0)])]
    v = day_view(records, DAY, pc_now_ms=T0 + 70 * S)
    (p,) = v["positions"]
    assert p["avg_entry"] == 100.0 and p["risk_usd"] == 10.0 and p["entry_known"] is False
    assert v["session"]["positions"][0]["bar"]["why"] == "the entry was not recorded"

    out = fill(5, 90 * S, "o2", "sell", 1.0, 104.0, "flat", 0.0, pnl=4.0)
    (row,) = trade_rows(day_view([*records, out], DAY)["trades"], [])
    assert row["result_r"] == "entry not recorded"
    assert [t["text"] for t in row["tags"]] == ["opened while not recording · max move unknown"]


def test_one_line_for_missing_prices():
    trade = {"account": 1, "trade_no": 1, "symbol": "X", "side": "long", "entry_ms": T0}
    trade |= {"exit_ms": T0 + S, "open": False, "outcome": "win", "result_usd_net": 1.0}
    trade |= {"result_r": 1.0, "exit_reason": "TAKE", "incomplete": ["no_ticks", "tick_gap"]}
    (row,) = trade_rows([trade], [])
    assert [t["text"] for t in row["tags"]] == ["no prices · max move unknown"]


def test_an_unknown_entry_is_neither_kept_nor_missed():
    unknown = kept_trade(1, 2, KEPT_T + MIN, stop=False) | {"entry_known": False}
    trades = [kept_trade(1, 1, KEPT_T), unknown]
    rules = {"no_stop_alert_sec": 60, "risk_limit_usd": 150}
    out = got(view(trades, **rules), [], [], 0.0, KEPT_T + 60 * MIN)
    assert [out[k][1] for k in ("rules", "stop", "size")] == ["1 of 1"] * 3
    # a rule that reported it counts: that much is known
    feed = [alert(KEPT_T + 3 * MIN, code, no=2) for code in ("no_stop", "size_vs_base")]
    out = got(view(trades, **rules), feed, [], 0.0, KEPT_T + 60 * MIN)
    assert [out[k][1] for k in ("rules", "stop", "size")] == ["1 of 2"] * 3
    assert got(view([unknown]), [], [], 0.0, KEPT_T) == {}


def test_its_market_is_recorded_and_the_position_counts(tmp_path):
    said, stream = [], Wants()
    prices = Prices(tmp_path, stream, status=said.append, clock=lambda: T0 + 70 * S)
    prices.builder = _Builder(keep_ticks=False)
    position = held(OPENED, market_id="composite|XYZ100", provider="composite", symbol="XYZ100")
    for r in [*back(position), heartbeat(70 * S)]:
        prices.on_record(r)
    prices.builder.flush()
    prices.step()
    assert stream.calls[-1][0] == {XYZ: "position"} and said[-1] == "open positions: 1"

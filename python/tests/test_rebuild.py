"""Rebuild of fills and trades.

Fixture tests: expected numbers are worked out by hand from the frames of the 2026-12-02 scenario
(prices, sizes, stop triggers), not taken from the code's own output.
Synthetic tests cover cases the scenario does not have: reversal, unknown entry, replays, restarts.
"""

from __future__ import annotations

import csv
import random
from pathlib import Path

import pytest

from blackbox.__main__ import main
from blackbox.rebuild import _Builder, read_log, rebuild, trade_row
from blackbox.view import _price_range

FIXTURE = Path(__file__).parent / "fixtures" / "scenario_2026-12-02.jsonl.gz"


@pytest.fixture(scope="module")
def result():
    return rebuild(read_log(FIXTURE))


@pytest.fixture(scope="module")
def rows(result):
    return [trade_row(t) for t in result.trades]


# --------------------------------------------------------------------------- fixture


def test_fixture_fills_and_trades(result):
    assert len(result.fills) == 20
    assert len(result.trades) == 9
    kinds = [f.kind for f in result.fills]
    assert (
        kinds
        == ["ENTRY", "EXIT"] * 2
        + ["ENTRY", "ADD", "EXIT", "ENTRY", "REDUCE", "EXIT"]
        + [
            "ENTRY",
            "EXIT",
        ]
        * 5
    )
    assert [f.bracket_role for f in result.fills if f.bracket_role] == ["stop_loss", "take_profit"]
    assert all(f.order_fill_no == 1 for f in result.fills)


def test_fixture_exit_reasons(rows):
    assert [r["exit_reason"] for r in rows] == [
        "MANUAL",  # 1: stop attached at entry, closed by hand
        "MANUAL",  # 2: stop added later, closed by hand
        "MANUAL",  # 3: entry with stop, add, closed by hand
        "MANUAL_NO_STOP",  # 4: half, then the rest, no stop
        "STOP",  # 5
        "TAKE",  # 6
        "MANUAL_NO_STOP",  # 7, 8: the two-order "reversal", no stops
        "MANUAL_NO_STOP",
        "MANUAL",  # 9: stop moved once, closed by hand
    ]
    assert all(r["incomplete"] == "" and r["sanity"] == "ok" for r in rows)


def test_fixture_results_match_the_firm(rows):
    gross = [16.51458, -35.81136, 95.31472, 26.4512, -3.73996, 2.528, -1.11276, -0.35406, -1.31508]
    fees = [
        8.180881,
        14.996024,
        15.686815,
        14.999836,
        0.694753,
        0.694863,
        0.69489,
        0.694871,
        0.694871,
    ]
    for r, g, f in zip(rows, gross, fees, strict=True):
        assert float(r["result_usd_gross"]) == pytest.approx(g, abs=1e-6)
        assert float(r["firm_realized_pnl"]) == pytest.approx(g, abs=1e-6)
        assert float(r["fees_usd"]) == pytest.approx(f, abs=1e-6)
        assert float(r["result_usd_net"]) == pytest.approx(g - f, abs=1e-6)


def test_fixture_stop_at_entry_and_initial_risk(rows):
    # Trade 1: short 5.9533 @ 27484.90317639, stop 27500.92 in the entry batch.
    assert float(rows[0]["stop_at_entry"]) == 27500.92
    assert float(rows[0]["initial_risk_usd"]) == pytest.approx(5.9533 * (27500.92 - 27484.90317639))
    assert float(rows[0]["no_stop_sec"]) == 0
    # Trade 5: long 0.5054 @ 27496.9, stop 27478.49.
    assert float(rows[4]["initial_risk_usd"]) == pytest.approx(0.5054 * (27496.9 - 27478.49))
    # Trade 9: short 0.5058 @ 27474.8, stop 27552.91.
    assert float(rows[8]["initial_risk_usd"]) == pytest.approx(0.5058 * (27552.91 - 27474.8))
    # R uses the net result.
    net1 = 16.51458 - 8.180881
    assert float(rows[0]["result_r"]) == pytest.approx(
        net1 / (5.9533 * (27500.92 - 27484.90317639))
    )


def test_fixture_stop_added_later(rows):
    # Trade 2: long 10.9148 @ 27479.97059405 at 20:07:02.740; plain stop 27475.2 ~32.6 s later.
    r = rows[1]
    assert r["stop_at_entry"] == "" and r["initial_risk_usd"] == "" and r["result_r"] == ""
    assert float(r["no_stop_sec"]) == pytest.approx(32.585, abs=0.001)
    assert float(r["max_uncovered_size"]) == 10.9148
    assert float(r["risk_usd_max"]) == pytest.approx(10.9148 * (27479.97059405 - 27475.2))


def test_fixture_add_raises_risk(rows):
    # Trade 3: long 10.9091 @ 27480.83332905, stop 27463.04; add 0.5056 @ 27487.1, stop resized.
    r = rows[2]
    avg = (10.9091 * 27480.83332905 + 0.5056 * 27487.1) / 11.4147
    assert float(r["avg_entry"]) == pytest.approx(avg)
    assert float(r["initial_risk_usd"]) == pytest.approx(10.9091 * (27480.83332905 - 27463.04))
    assert float(r["risk_usd_max"]) == pytest.approx(11.4147 * (avg - 27463.04))
    assert float(r["size_at_max_risk"]) == 11.4147
    assert float(r["max_uncovered_size"]) == 0  # the stop was resized in the same batch
    assert (r["adds"], r["entry_size"], r["max_size"]) == ("1", "10.9091", "11.4147")


def test_fixture_partial_exit_and_no_stop(rows):
    r = rows[3]  # short 10.9125, buy 5.4562, buy 5.4563; never a stop
    assert (r["partial_exits"], r["exit_fills"]) == ("1", "2")
    avg_exit = (5.4562 * 27488.9 + 5.4563 * 27490.89410589) / 10.9125
    assert float(r["avg_exit"]) == pytest.approx(avg_exit)
    assert float(r["no_stop_sec"]) == pytest.approx(float(r["duration_sec"]))
    assert r["risk_usd_max"] == ""


def test_fixture_excursions(rows):
    for r in rows:
        assert r["price_source"] == "mark"
        assert float(r["mae_usd"]) >= 0 and float(r["mfe_usd"]) >= 0
        loss = -float(r["result_usd_gross"])
        if loss > 0 and r["partial_exits"] == "0":
            assert float(r["mae_usd"]) >= loss - 1e-6  # MAE is never smaller than the loss
    # Trade 5 exits at its stop (27489.5); no mark below the stop price was seen before the fill.
    assert float(rows[4]["mae_usd"]) == pytest.approx(0.5054 * (27496.9 - 27489.5))


# --------------------------------------------------------------------------- synthetic

T0 = 1796250000000


def rec(src, frame, recv=0):
    return {"recv_ms": T0 + recv, "src": src, "frame": frame}


def fill(
    seq, t, fid, side, size, price, side_after, size_after, pnl=0.0, fee=0.1, order_type="market"
):
    f = {
        "account_id": "acc_1", "coin": "X", "fee": fee, "id": fid, "market_id": "p|X",
        "notional": size * price, "order_id": fid, "order_type": order_type,
        "position_side_after": side_after, "position_size_after": size_after, "price": price,
        "provider": "p", "realized_pnl": pnl, "reduce_only": False, "side": side, "size": size,
        "symbol": "X", "time": float(T0 + t),
    }  # fmt: skip
    return rec(
        "account", {"seq": seq, "account_id": "acc_1", "fill": f, "time": T0 + t, "type": "fill"}
    )


def stop_order(seq, t, oid, side, size, trigger, event="created", status="resting"):
    o = {
        "account_id": "acc_1", "id": oid, "market_id": "p|X", "reduce_only": True, "side": side,
        "size": size, "status": status, "trigger_price": trigger, "type": "stop_market",
        "requested_at": float(T0 + t),
    }  # fmt: skip
    frame = {"seq": seq, "account_id": "acc_1", "event": event, "order": o, "time": T0 + t}
    return rec("account", {**frame, "type": "order"})


def closed(seq, t, reason, pnl):
    p = {"account_id": "acc_1", "market_id": "p|X", "close_reason": reason, "realized_pnl": pnl}
    frame = {"seq": seq, "account_id": "acc_1", "event": "closed", "position": p, "time": T0 + t}
    return rec("account", {**frame, "type": "position"})


def tick(t, price):
    ev = {
        "type": "tick",
        "provider": "p",
        "symbol": "X",
        "kind": "mark",
        "price": str(price),
        "time": T0 + t,
    }
    return rec("market", {"op": "events", "sub": "s", "events": [ev]})


def test_reversal_closes_one_trade_and_opens_the_next():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            tick(500, 101.0),
            fill(2, 1000, "o2", "sell", 3.0, 102.0, "short", 2.0, pnl=2.0, fee=0.3),
            closed(3, 1000, "reversal", 2.0),
            tick(1500, 101.0),
            fill(4, 2000, "o3", "buy", 2.0, 101.0, "flat", 0.0, pnl=2.0),
        ]
    )
    assert [f.kind for f in res.fills] == ["ENTRY", "REVERSE", "EXIT"]
    first, second = (trade_row(t) for t in res.trades)
    assert first["side"] == "long" and first["exit_reason"] == "REVERSAL"
    assert float(first["fees_usd"]) == pytest.approx(0.1 + 0.1)  # 1/3 of the reversal fee
    assert second["side"] == "short" and second["entry_size"] == "2"
    assert float(second["first_entry_price"]) == 102.0
    assert float(second["fees_usd"]) == pytest.approx(0.2 + 0.1)


def test_unknown_entry_is_flagged_restart():
    res = rebuild([fill(1, 0, "o1", "sell", 1.0, 100.0, "flat", 0.0, pnl=-1.0)])
    (row,) = [trade_row(t) for t in res.trades]
    assert row["incomplete"] == "restart" and row["entry_order_id"] == ""
    assert res.fills[0].kind == "EXIT"


def test_replayed_fill_is_counted_once():
    frames = [
        fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
        fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),  # replay after a new stream
        fill(2, 1000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
    ]
    res = rebuild(frames)
    assert len(res.fills) == 2 and res.skipped_replays == 1
    assert res.trades[0].entry_size == 1.0


def test_restart_while_open_and_open_at_end():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            rec("meta", {"type": "start"}),
            fill(1, 5000, "o2", "buy", 1.0, 100.0, "long", 2.0),
        ]
    )
    row = trade_row(res.trades[0])
    assert row["incomplete"] == "no_ticks,open,restart"
    assert row["exit_time_utc"] == "" and row["exit_reason"] == ""


def test_two_stops_count_the_farthest_first():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 2.0, 100.0, "long", 2.0),
            stop_order(2, 0, "s1", "sell", 1.0, 99.0),
            stop_order(3, 0, "s2", "sell", 3.0, 95.0),  # larger than the position
            tick(10, 100.5),
            fill(4, 1000, "o2", "sell", 2.0, 101.0, "flat", 0.0, pnl=2.0),
        ]
    )
    row = trade_row(res.trades[0])
    # Farthest stop (95) covers the whole position first: 2 x 5.
    assert float(row["initial_risk_usd"]) == pytest.approx(10.0)
    assert float(row["max_uncovered_size"]) == 0


def test_a_result_the_firm_disagrees_with_is_flagged():
    for told, flag in ((-1.0, "ok"), (-1.5, "firm_pnl_mismatch")):
        records = [
            fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0),
            fill(2, 5000, "b", "sell", 1.0, 99.0, "flat", 0.0, pnl=-1.0),
            closed(3, 5000, "user", told),
        ]
        (row,) = [trade_row(t) for t in rebuild(records).trades]
        assert (row["result_usd_gross"], row["sanity"]) == ("-1", flag)


def test_an_excursion_smaller_than_the_loss_is_flagged():
    """The exit price counts as a price seen, so only a result that does not fit the prices of the
    fills is larger than the excursion."""
    for pnl, flag in ((-1.0, "ok"), (-2.0, "mae_lt_loss")):
        records = [
            fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0),
            tick(1000, 99.5),
            fill(2, 5000, "b", "sell", 1.0, 99.0, "flat", 0.0, pnl=pnl),
        ]
        (row,) = [trade_row(t) for t in rebuild(records).trades]
        assert (row["mae_usd"], row["sanity"]) == ("1", flag)


class _Prices(list):
    """Counts the prices read one by one."""

    read = 0

    def __getitem__(self, i):
        self.read += 1
        return super().__getitem__(i)


def _seen(builder):
    return [(trade_row(t), t.mae, t.mfe) for t in builder.snapshot().finish().trades]


def test_a_view_made_again_does_not_read_the_prices_of_a_closed_trade():
    builder = _Builder()
    for rec in (
        fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0),
        tick(1000, 97.0),
        tick(2000, 104.0),
        fill(2, 5000, "b", "sell", 1.0, 101.0, "flat", 0.0),
        tick(6000, 90.0),
    ):
        builder.feed(rec)
    (series,) = builder.ticks.values()
    series.prices = prices = _Prices(series.prices)
    first = _seen(builder)
    assert (first[0][0]["mae_usd"], first[0][0]["mfe_usd"], prices.read) == ("3", "4", 2)
    builder.feed(tick(7000, 80.0))  # after the exit: nothing of this trade
    assert _seen(builder) == first and prices.read == 2
    builder.feed(fill(3, 8000, "c", "sell", 1.0, 80.0, "short", 1.0))
    builder.feed(tick(9000, 82.0))
    again = _seen(builder)
    assert again[0] == first[0] and prices.read == 3  # the open trade alone
    assert again[1][0]["mae_usd"] == "2"


def test_a_price_that_comes_after_the_exit_still_counts():
    """Its time is before the exit: the log is written in the order of arrival."""
    builder = _Builder()
    builder.feed(fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0))
    builder.feed(tick(1000, 99.0))
    builder.feed(fill(2, 5000, "b", "sell", 1.0, 101.0, "flat", 0.0))
    assert _seen(builder)[0][0]["mae_usd"] == "1"
    builder.feed(tick(4000, 95.0))
    assert _seen(builder)[0][0]["mae_usd"] == "5"


def test_kept_excursions_are_those_of_a_fresh_rebuild():
    """At moments all over a recorded day, as a page that stays open asks for them."""
    builder = _Builder()
    for i, rec in enumerate(read_log(FIXTURE)):
        builder.feed(rec)
        if i % 500 == 0:
            kept, builder.excursions = _seen(builder), {}
            assert kept == _seen(builder), i


def test_a_view_of_an_open_trade_reads_only_the_new_prices():
    builder = _Builder()
    builder.feed(fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0))
    for i in range(50):
        builder.feed(tick(1000 + i, 99.0))
    (series,) = builder.ticks.values()
    series.prices = prices = _Prices(series.prices)
    assert _seen(builder)[0][0]["mae_usd"] == "1" and prices.read == 50
    builder.feed(tick(2000, 95.0))
    builder.feed(tick(2001, 103.0))
    row = _seen(builder)[0][0]
    assert (row["mae_usd"], row["mfe_usd"], prices.read) == ("5", "3", 52)
    builder.feed(fill(2, 3000, "b", "buy", 1.0, 101.0, "long", 2.0))  # the size changed: from anew
    builder.feed(tick(4000, 90.0))
    row = _seen(builder)[0][0]
    assert (row["mae_usd"], row["mfe_usd"], prices.read) == ("21", "3", 52 + 53)


@pytest.mark.parametrize("seed", range(8))
def test_what_is_kept_is_what_a_fresh_count_gives(seed):
    """Entries, adds, partial exits and exits, prices one by one, some of them late, some with the
    time of a fill: at any moment a view with what earlier ones kept is the view without it."""
    rnd = random.Random(seed)
    builder, held, t, price = _Builder(), 0.0, 0, 100.0

    def view(kept: bool):
        known, ranges = builder.excursions, builder.price_ranges
        if not kept:
            builder.excursions, builder.price_ranges = {}, {}
        rows, snap = _seen(builder), builder.snapshot()
        snap.flush()
        seen = [
            _price_range(snap, key, trade, snap.ticks.get(trade.price_key))
            for key, trade in snap.open.items()
        ]
        builder.excursions, builder.price_ranges = known, ranges
        return rows, seen

    views = 0
    for n in range(600):
        t += rnd.choice((0, 1, 250, 900))
        price = round(price + rnd.uniform(-1, 1), 2)
        if rnd.random() < 0.06:
            size = 1.0 if held < 0.5 or rnd.random() < 0.5 else -rnd.choice((0.5, held))
            held += size
            builder.feed(
                fill(n + 1, t, f"o{n}", "buy" if size > 0 else "sell", abs(size), price,
                     "long" if held else "flat", held)
            )  # fmt: skip
        else:
            builder.feed(tick(t - rnd.choice((0, 0, 0, 0, 0, 0, 0, 0, 700, 5000)), price))
        if rnd.random() < 0.3:
            views += 1
            assert view(kept=True) == view(kept=False), n
    assert views > 100 and len(builder.trades) > 2 and builder.excursions


def test_a_new_day_forgets_what_was_kept():
    builder = _Builder()
    builder.feed(fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0))
    builder.feed(tick(1000, 90.0))
    snap = builder.snapshot()
    snap.finish()
    ((key, trade),) = snap.open.items()
    assert _price_range(snap, key, trade, snap.ticks[trade.price_key]) == (90.0, 100.0)
    assert builder.excursions and builder.price_ranges  # one copy serves the next
    builder.start_day("2026-12-03")
    assert not builder.excursions and not builder.price_ranges


def test_cli_rebuild_writes_both_csv(tmp_path, capsys):
    assert main(["rebuild", "--file", str(FIXTURE), "--out", str(tmp_path)]) == 0
    trades = list(
        csv.DictReader(open(tmp_path / "trades_scenario_2026-12-02.csv", encoding="utf-8"))
    )
    fills = list(csv.DictReader(open(tmp_path / "fills_scenario_2026-12-02.csv", encoding="utf-8")))
    assert len(trades) == 9 and len(fills) == 20
    assert "trades: 9 (0 still open)" in capsys.readouterr().out


def test_cli_rebuild_missing_log(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FP_DATA_DIR", str(tmp_path))
    assert main(["rebuild", "--day", "2026-12-02"]) == 2
    assert "log not found" in capsys.readouterr().err


def test_csv_never_contains_raw_json(tmp_path):
    main(["rebuild", "--file", str(FIXTURE), "--out", str(tmp_path)])
    text = (tmp_path / "trades_scenario_2026-12-02.csv").read_text(encoding="utf-8")
    assert "{" not in text and "}" not in text


# --------------------------------------------------------------------------- gaps (D26)


def hello_rec(server_time):
    return rec("account", {"type": "hello", "resumed": False, "server_time": T0 + server_time})


def snap(positions=()):
    frame = {"type": "snapshot", "seq": 1, "account_id": "acc_1", "orders": [], "positions": []}
    frame["positions"] = [
        {"market_id": "p|X", "side": side, "size": size} for side, size in positions
    ]
    return rec("account", frame)


def heartbeat(t):
    return rec("account", {"type": "heartbeat", "time": T0 + t})


def rest_fills(*items):
    path = "/v1/fills?account_id=acc_1&limit=100"
    body = {"data": list(items), "has_more": False}
    return rec("rest", {"method": "GET", "path": path, "status": 200, "body": body})


def rest_item(fid, t, side, size, price, side_after, size_after, pnl=0.0):
    return {
        "id": fid, "account_id": "acc_1", "market_id": "p|X", "provider": "p", "symbol": "X",
        "side": side, "size": size, "filled_size": 0, "fill_price": price, "fee": 0.1,
        "realized_pnl": pnl, "position_side_after": side_after, "position_size_after": size_after,
        "settled_at": float(T0 + t), "type": "market", "status": "filled",
    }  # fmt: skip


def test_position_gone_from_new_snapshot_closes_the_trade_as_gap():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            tick(1000, 101.0),
            heartbeat(2000),
            hello_rec(9000),  # new stream after an outage
            snap(),  # no position: it was closed unseen
            tick(9500, 120.0),  # after the gap: must not count
        ]
    )
    (row,) = [trade_row(t) for t in res.trades]
    assert row["incomplete"] == "gap"
    assert row["exit_time_utc"] == "" and row["avg_exit"] == "" and row["exit_reason"] == ""
    assert row["mfe_usd"] == "1"  # the 120.0 tick after the gap is ignored


def test_rest_fill_inside_the_gap_supplies_the_exit():
    res = rebuild(
        [
            rest_fills(rest_item("old", -50000, "sell", 1.0, 90.0, "flat", 0.0)),  # before the log
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            heartbeat(2000),
            hello_rec(9000),
            snap(),
            rest_fills(rest_item("o9", 5000, "sell", 1.0, 103.0, "flat", 0.0, pnl=3.0)),
        ]
    )
    (row,) = [trade_row(t) for t in res.trades]
    assert row["incomplete"] == "gap,no_ticks"
    assert (row["avg_exit"], row["result_usd_gross"]) == ("103", "3")
    assert [(f.kind, f.source) for f in res.fills] == [("ENTRY", "stream"), ("EXIT", "rest")]


def test_entry_while_a_trade_is_still_open_closes_it_as_gap():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            fill(2, 5000, "o2", "sell", 2.0, 99.0, "short", 2.0),  # firm says it was flat before
        ]
    )
    first, second = (trade_row(t) for t in res.trades)
    assert first["incomplete"] == "gap,no_ticks" and first["exit_time_utc"] == ""
    assert second["side"] == "short" and "gap" not in second["incomplete"]


def test_snapshot_with_another_size_flags_gap_and_keeps_the_trade_open():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 2.0, 100.0, "long", 2.0),
            hello_rec(9000),
            snap([("long", 1.0)]),
            fill(2, 10000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        ]
    )
    (row,) = [trade_row(t) for t in res.trades]
    assert "gap" in row["incomplete"] and row["exit_time_utc"] != ""


def test_same_position_in_snapshot_is_not_a_gap():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            hello_rec(9000),
            snap([("long", 1.0)]),
            fill(2, 10000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        ]
    )
    assert "gap" not in trade_row(res.trades[0])["incomplete"]


# --------------------------------------------------------------------------- tick gaps


def market_down():
    return rec("meta", {"type": "disconnect", "stream": "market", "code": None, "next": "new"})


def test_market_disconnect_during_a_trade_flags_tick_gap():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            tick(1000, 101.0),
            market_down(),
            tick(40000, 99.0),  # first tick after the reconnect
            fill(2, 50000, "o2", "sell", 1.0, 100.0, "flat", 0.0),
        ]
    )
    assert trade_row(res.trades[0])["incomplete"] == "tick_gap"


def test_market_disconnect_outside_the_trade_is_not_flagged():
    res = rebuild(
        [
            tick(500, 100.0),
            market_down(),
            tick(3000, 100.0),
            fill(1, 5000, "o1", "buy", 1.0, 100.0, "long", 1.0),
            tick(6000, 101.0),
            fill(2, 7000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
            tick(8000, 100.0),  # a tick after the exit: the later outage starts after the trade
            market_down(),
            tick(9000, 100.0),
        ]
    )
    assert trade_row(res.trades[0])["incomplete"] == ""


def test_market_down_until_the_end_flags_an_open_trade():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            tick(1000, 101.0),
            market_down(),
        ]
    )
    assert trade_row(res.trades[0])["incomplete"] == "open,tick_gap"


def test_gap_starting_at_a_tick_before_the_exit_is_flagged():
    # The socket died some time after its last tick; if that tick came before the exit, the
    # outage may have covered the end of the trade, so the flag is set (conservative).
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            tick(6000, 101.0),
            fill(2, 7000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
            market_down(),
            tick(9000, 100.0),
        ]
    )
    assert trade_row(res.trades[0])["incomplete"] == "tick_gap"

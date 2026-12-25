"""Stage H4 part C3 (D76): the session, the markets a worker records, and the per-market windows.

A worker records prices while a session is on (its markets), a position is open (its market) and,
after a trade, in that market until New York midnight (D125).
The market socket subscribes and drops markets one by one; the rebuild flags a trade on such a
market that no subscription window covers whole.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import time
from datetime import date
from pathlib import Path

import pytest
from fakes import FAKE_KEY, FakeWs, wait_for
from test_rebuild import T0, fill, rec, tick

from blackbox.days import trading_day, trading_day_start_ms
from blackbox.inbox import InputError, apply
from blackbox.market_stream import Market, MarketStream
from blackbox.prices import Prices
from blackbox.rawlog import RawLog
from blackbox.rebuild import NoPrice, rebuild, trade_row
from blackbox.session_markets import (
    check_markets,
    coin_of,
    last_markets,
    market_choices,
    read_markets,
    read_starts,
    record_start,
    session_now,
    session_path,
    write_markets,
)
from blackbox.view import _Status as RecorderStatus
from blackbox.view import day_view

S = 1000
BTC, XYZ = Market("binance", "BTCUSDT"), Market("composite", "XYZ100")


def now_ms() -> int:
    return int(time.time() * 1000)


def today() -> str:
    return trading_day(now_ms()).isoformat()


# ---- the session file


def test_markets_of_a_start_are_checked():
    assert check_markets(["composite:XYZ100", "binance:BTCUSDT", "composite:XYZ100"]) == [
        "composite:XYZ100",
        "binance:BTCUSDT",
    ]
    for bad in ("composite:XYZ100", [1], ["nocolon"], ["a:A", "b:B", "c:C", "d:D"]):
        with pytest.raises(ValueError):
            check_markets(bad)


def test_a_session_runs_from_its_start_to_the_close(tmp_path):
    start = now_ms()
    day = trading_day(start).isoformat()
    assert session_now(tmp_path, day, None) == (False, [], None)
    record_start(tmp_path, ["composite:XYZ100"], start)
    record_start(tmp_path, ["binance:BTCUSDT"], start + 5 * S)  # a second start: new markets
    assert session_now(tmp_path, day, None) == (True, ["binance:BTCUSDT"], start)
    # "End the day" at start + 3 s: the session is over, with the markets it had then
    assert session_now(tmp_path, day, start + 3 * S) == (False, ["composite:XYZ100"], start)
    assert last_markets(tmp_path) == ["binance:BTCUSDT"]
    session_path(tmp_path, day).open("a").write("not json\n")
    assert len(read_starts(session_path(tmp_path, day))) == 2


def test_the_session_input(tmp_path):
    item = {"kind": "session", "markets": ["composite:XYZ100"], "recv_ms": now_ms()}
    assert apply(tmp_path, item, today=today()) == "session"
    assert session_now(tmp_path, today(), None)[:2] == (True, ["composite:XYZ100"])
    with pytest.raises(InputError):
        apply(tmp_path, {**item, "markets": ["x"]}, today=today())


def test_the_recorded_market_list_is_offered_whole():
    text = (Path(__file__).parent / "fixtures" / "markets_2026-12-11.json").read_text("utf-8")
    got = market_choices(json.loads(text)["frame"]["body"]["data"])
    assert [(m["market"], m["symbol"]) for m in got if m["supported"]] == [
        ("binance:BTCUSDT", "BTC"),
        ("binance:DOGEUSDT", "DOGE"),
        ("veranta:EURUSD", "EUR"),
        ("binance:SOLUSDT", "SOL"),
        ("composite:XYZ100", "XYZ100"),
    ]


def test_the_market_list_for_the_website(tmp_path):
    data = [
        {"provider": "composite", "symbol": "XYZ100", "coin": "XYZ100", "default_venue": True},
        {"provider": "hyperliquid", "symbol": "XYZ100", "coin": "xyz:XYZ100"},
        {"provider": "binance", "symbol": "BTC", "coin": "BTCUSDT", "default_venue": True},
        {"provider": "binance", "symbol": "BTC", "coin": "BTCUSDT"},  # a repeat
        "junk",
    ]
    assert write_markets(tmp_path, data, now_ms()) == 3
    got = read_markets(tmp_path)
    assert [(m["market"], m["supported"]) for m in got] == [
        ("binance:BTCUSDT", True),
        ("composite:XYZ100", True),
        ("hyperliquid:xyz:XYZ100", False),
    ]
    assert market_choices("x") == []
    assert coin_of(got, "binance", "BTC") == "BTCUSDT"  # the short name
    assert coin_of(got, "binance", "BTCUSDT") == "BTCUSDT"  # the coin itself
    assert coin_of(got, "hyperliquid", "XYZ100") == "XYZ100"  # unsupported: the symbol itself
    assert coin_of([], "composite", "XYZ100") == "XYZ100"


# ---- the markets a worker wants


class Wants:
    def __init__(self) -> None:
        self.calls: list[tuple[dict, float | None]] = []

    def want(self, reasons, until_ms=None):
        self.calls.append((dict(reasons), until_ms))


def xyz_fill(seq, t, fid, side, size, side_after, size_after):
    f = {
        "account_id": "acc_1", "coin": "XYZ100", "fee": 0.1, "id": fid,
        "market_id": "composite|XYZ100", "notional": size * 100.0, "order_id": fid,
        "order_type": "market", "position_side_after": side_after,
        "position_size_after": size_after, "price": 100.0, "provider": "composite",
        "realized_pnl": 0.0, "reduce_only": False, "side": side, "size": size,
        "symbol": "XYZ100", "time": float(t),
    }  # fmt: skip
    frame = {"seq": seq, "account_id": "acc_1", "fill": f, "time": t, "type": "fill"}
    return {"recv_ms": t, "src": "account", "frame": frame}


def test_session_markets_then_a_position_then_the_close(tmp_path):
    clock = [now_ms()]
    stream = Wants()
    prices = Prices(tmp_path, stream, status=print, clock=lambda: clock[0])
    prices.start()
    prices.step()
    assert stream.calls[-1][0] == {}  # no session, no position: nothing

    record_start(tmp_path, ["binance:BTCUSDT"], clock[0])
    prices.step()
    assert stream.calls[-1][0] == {BTC: "session"}

    # a position on a market outside the session's list
    prices.on_record(xyz_fill(1, clock[0], "o1", "buy", 1.0, "long", 1.0))
    clock[0] += 2 * S  # the batch is complete after a quiet moment
    prices.step()
    assert stream.calls[-1][0] == {BTC: "session", XYZ: "position"}

    # "End the day": the session's market goes, the position's stays
    from blackbox.presses import record_press

    record_press(tmp_path, "close", clock[0], None)
    prices.step()
    assert stream.calls[-1][0] == {XYZ: "position"}

    prices.on_record(xyz_fill(2, clock[0] + 10, "o2", "sell", 1.0, "flat", 0.0))
    clock[0] += 2 * S
    prices.step()
    # closed, and the day is ended: the market goes on, for the next entry there (D125)
    assert stream.calls[-1] == ({XYZ: "traded"}, clock[0] - 2 * S + 10)


NOON = trading_day_start_ms(date(2026, 12, 22)) + 12 * 3600 * S


def market_fill(seq, t, market, side, size_after, account="acc_1"):
    row = xyz_fill(seq, t, f"o{seq}", side, 1.0, "long" if size_after else "flat", size_after)
    provider, _, coin = market.partition(":")
    row["frame"]["account_id"] = account
    row["frame"]["fill"] |= {
        "account_id": account, "coin": coin, "symbol": coin, "provider": provider,
        "market_id": f"{provider}|{coin}",
    }  # fmt: skip
    return row


def test_a_market_traded_today_is_recorded_until_new_york_midnight(tmp_path):
    clock = [NOON]
    stream = Wants()
    prices = Prices(tmp_path, stream, status=print, clock=lambda: clock[0])
    prices.start()
    prices.on_record(market_fill(1, NOON, "composite:XYZ100", "buy", 1.0))
    prices.on_record(market_fill(2, NOON + 60 * S, "composite:XYZ100", "sell", 0.0))
    clock[0] = NOON + 63 * S
    prices.step()
    assert stream.calls[-1][0] == {XYZ: "traded"}
    clock[0] = trading_day_start_ms(date(2026, 12, 23)) - 1  # the last moment of the day
    assert prices.wanted(clock[0]) == {XYZ: "traded"}
    assert prices.wanted(clock[0] + 1) == {}

    # a restart in the afternoon knows it from the log
    log = tmp_path / "events_2026-12-22.jsonl"
    rows = [
        market_fill(1, NOON, "composite:XYZ100", "buy", 1.0),
        market_fill(2, NOON + 60 * S, "composite:XYZ100", "sell", 0.0),
    ]
    log.write_text("".join(json.dumps(r) + "\n" for r in rows))
    again = Prices(tmp_path, Wants(), status=print, clock=lambda: NOON + 3600 * S)
    again.start()
    assert again.wanted(NOON + 3600 * S) == {XYZ: "traded"}


def test_the_newest_three_traded_markets_are_recorded(tmp_path):
    prices = Prices(tmp_path, Wants(), status=print, clock=lambda: NOON)
    prices.start()
    names = ["a:A", "b:B", "c:C", "d:D", "b:B"]
    for i, name in enumerate(names):
        t = NOON + i * 60 * S
        prices.on_record(market_fill(2 * i + 1, t, name, "buy", 1.0))
        prices.on_record(market_fill(2 * i + 2, t + 30 * S, name, "sell", 0.0))
    prices.builder.flush()
    assert [str(m) for m in prices.wanted(NOON + 600 * S)] == ["b:B", "d:D", "c:C"]
    # an open position is one more, and a market of the session keeps its reason
    prices.on_record(market_fill(20, NOON + 601 * S, "a:A", "buy", 1.0))
    prices.builder.flush()
    record_start(tmp_path, ["d:D"], NOON + 602 * S)
    got = prices.wanted(NOON + 610 * S)
    assert {str(m): why for m, why in got.items()} == {
        "d:D": "session", "a:A": "position", "b:B": "traded", "c:C": "traded",
    }  # fmt: skip


def test_a_market_traded_with_the_other_key_is_not_recorded(tmp_path):
    def start(env, t):
        return {"recv_ms": t, "src": "meta", "frame": {"type": "start", "env": env}}

    rows = [
        start("sandbox", NOON),
        market_fill(1, NOON + S, "composite:XYZ100", "buy", 1.0),
        market_fill(2, NOON + 60 * S, "composite:XYZ100", "sell", 0.0),
        start("live", NOON + 120 * S),
    ]
    (tmp_path / "events_2026-12-22.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    prices = Prices(tmp_path, Wants(), status=print, clock=lambda: NOON + 130 * S, env="live")
    prices.start()
    assert prices.wanted(NOON + 130 * S) == {}
    prices.on_record(market_fill(3, NOON + 140 * S, "binance:BTCUSDT", "buy", 1.0, "acc_live"))
    prices.on_record(market_fill(4, NOON + 150 * S, "binance:BTCUSDT", "sell", 0.0, "acc_live"))
    prices.builder.flush()
    assert prices.wanted(NOON + 160 * S) == {BTC: "traded"}


def test_a_position_open_since_an_earlier_log_is_known_at_start(tmp_path):
    t = now_ms()
    log = tmp_path / f"events_{trading_day(t).isoformat()}.jsonl"
    log.write_text(json.dumps(xyz_fill(1, t - 60 * S, "o1", "buy", 1.0, "long", 1.0)) + "\n")
    stream = Wants()
    prices = Prices(tmp_path, stream, status=print, clock=lambda: t)
    prices.start()
    prices.step()
    assert stream.calls[-1][0] == {XYZ: "position"}


# ---- the market socket


def sub_ok(msg: str) -> str:
    sent = json.loads(msg)
    p = sent["payload"]
    key = "ticks " + json.dumps({"symbols": p["symbols"], "providers": p["providers"]})
    return json.dumps({"op": "sub_ok", "id": sent["id"], "sub": key})


def test_markets_are_subscribed_and_dropped_one_by_one(tmp_path):
    connections = []

    async def script(ws, n):
        connections.append(n)
        async for msg in ws:
            sock.received.append(msg)
            if json.loads(msg)["op"] == "sub":
                await ws.send(sub_ok(msg))

    sock = None
    statuses: list[str] = []

    async def main():
        nonlocal sock
        async with FakeWs(script) as sock_:
            sock = sock_
            log = RawLog(tmp_path)
            stream = MarketStream(sock.url, FAKE_KEY, [], log, dynamic=True, status=statuses.append)
            task = asyncio.create_task(stream.run())
            await asyncio.sleep(0.2)
            assert connections == []  # nothing wanted: no socket
            stream.want({BTC: "session"})
            await wait_for(lambda: len(sock.received) == 1)
            stream.want({BTC: "session", XYZ: "position"})
            await wait_for(lambda: len(sock.received) == 2)
            stream.want({XYZ: "position"}, until_ms=T0)
            await wait_for(lambda: len(sock.received) == 3)
            stream.want({}, until_ms=T0 + 5)
            await wait_for(lambda: len(sock.received) == 4)
            await wait_for(lambda: stream.active == {})
            await asyncio.sleep(0.1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            log.close()

    asyncio.run(main())
    sent = [json.loads(m) for m in sock.received]
    assert [(m["op"], m["id"]) for m in sent] == [
        ("sub", 1),
        ("sub", 2),
        ("unsub", 1),
        ("unsub", 2),
    ]
    assert sent[1]["payload"] == {"symbols": ["XYZ100"], "providers": ["composite"]}
    assert sock.requests[0]["headers"]["authorization"] == f"Bearer {FAKE_KEY}"
    lines = [json.loads(x) for x in next(tmp_path.glob("events_*.jsonl")).read_text().splitlines()]
    meta = [r["frame"] for r in lines if r["src"] == "meta"]
    kinds = [
        (m["type"], m.get("market"), m.get("until_ms"))
        for m in meta
        if m["type"] not in ("connect", "price_file")
    ]
    assert kinds == [
        ("subscribe", "binance:BTCUSDT", None),
        ("subscribe", "composite:XYZ100", None),
        ("unsubscribe", "binance:BTCUSDT", T0),
        ("unsubscribe", "composite:XYZ100", T0 + 5),
        ("idle", None, None),
    ]
    for path in tmp_path.rglob("*.jsonl"):
        assert FAKE_KEY not in path.read_text()
    # the console names each market (the log of a hosted worker)
    assert statuses == [
        "market data: connected",
        "market data: binance:BTCUSDT subscribed (session)",
        "market data: composite:XYZ100 subscribed (position)",
        "market data: binance:BTCUSDT dropped",
        "market data: composite:XYZ100 dropped",
        "market data: no market needed, closed",
    ]
    status = RecorderStatus()
    for r in lines:
        status.feed(r)
    assert status.markets == [] and not status.market_down


# ---- the rebuild: windows of markets subscribed while recording


def sub_meta(kind, recv, **extra):
    return rec("meta", {"type": kind, "stream": "market", "market": "p:X", **extra}, recv)


def test_a_trade_inside_one_window_is_whole():
    res = rebuild(
        [
            sub_meta("subscribe", 0, reason="session"),
            tick(100, 100.0),
            fill(1, 200, "o1", "buy", 1.0, 100.0, "long", 1.0),
            tick(300, 99.0),
            fill(2, 400, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
            sub_meta("unsubscribe", 500, until_ms=T0 + 400),
        ]
    )
    assert trade_row(res.trades[0])["incomplete"] == ""


def test_a_position_opened_before_its_market_was_recorded_is_flagged():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            sub_meta("subscribe", 100, reason="position"),
            tick(800, 99.0),  # the first price comes after the entry
            fill(2, 1000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
            tick(1100, 99.0),
            fill(3, 5000, "o3", "buy", 1.0, 100.0, "long", 1.0),  # the market goes on (D125)
            tick(5500, 99.0),
            fill(4, 6000, "o4", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        ]
    )
    assert [trade_row(t)["incomplete"] for t in res.trades] == ["tick_gap", ""]
    assert res.trades[0].no_price == NoPrice(ms=800, first=True, late=True)
    assert res.trades[1].no_price is None


def test_a_trade_across_a_dropped_and_resubscribed_market_is_flagged():
    res = rebuild(
        [
            sub_meta("subscribe", 0, reason="session"),
            tick(100, 100.0),
            fill(1, 200, "o1", "buy", 1.0, 100.0, "long", 1.0),
            sub_meta("unsubscribe", 300, until_ms=T0 + 250),
            sub_meta("subscribe", 600, reason="position"),
            tick(700, 99.0),
            fill(2, 1000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        ]
    )
    assert trade_row(res.trades[0])["incomplete"] == "tick_gap"
    assert res.trades[0].no_price == NoPrice(ms=450, first=False, late=False)


def test_the_length_of_every_stretch_without_prices_counts():
    def down(t):
        return rec("meta", {"type": "disconnect", "stream": "market"}, t)

    records = [
        sub_meta("subscribe", 0, reason="session"),
        tick(100, 100.0),
        down(150),
        fill(1, 1000, "o1", "buy", 1.0, 100.0, "long", 1.0),  # opened while the socket was down
        sub_meta("subscribe", 2500, reason="session"),
        tick(3000, 99.0),
        tick(10_000, 99.0),
        down(10_100),
        sub_meta("subscribe", 14_000, reason="session"),
        tick(15_000, 99.0),
    ]
    end = fill(2, 20_000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0)
    # 2 s after the entry and 5 s in the middle; the session was on, so nobody forgot to start it
    assert rebuild([*records, end]).trades[0].no_price == NoPrice(7000, False, False)
    # only the first stretch
    assert rebuild([*records[:7], end]).trades[0].no_price == NoPrice(2000, True, False)
    # still open and still down: up to the newest time in the log
    beat = rec("account", {"type": "heartbeat", "time": T0 + 12_000}, 12_000)
    assert rebuild([*records[:8], beat]).trades[0].no_price == NoPrice(4000, False, False)


def test_a_position_without_any_price_yet_is_late_from_its_entry():
    res = rebuild(
        [
            fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
            sub_meta("subscribe", 100, reason="position"),
            fill(2, 4000, "o2", "buy", 1.0, 100.0, "long", 2.0),
        ]
    )
    assert res.trades[0].no_price == NoPrice(ms=4000, first=True, late=True)


def test_a_market_dropped_at_the_end_of_the_session_is_late_again():
    res = rebuild(
        [
            sub_meta("subscribe", 0, reason="session"),
            tick(100, 100.0),
            sub_meta("unsubscribe", 300, until_ms=None),
            rec("meta", {"type": "idle", "stream": "market"}, 300),
            fill(1, 5000, "o1", "buy", 1.0, 100.0, "long", 1.0),
            sub_meta("subscribe", 5600, reason="position"),
            tick(7000, 99.0),
            fill(2, 9000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        ]
    )
    assert res.trades[0].no_price == NoPrice(ms=2000, first=True, late=True)


def test_the_view_says_how_long_the_prices_were_missing():
    from blackbox.session import no_price_text, trade_rows

    records = [
        fill(1, 0, "o1", "buy", 1.0, 100.0, "long", 1.0),
        sub_meta("subscribe", 100, reason="position"),
        tick(2300, 99.0),
        fill(2, 9000, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        fill(3, 20_000, "o3", "buy", 1.0, 100.0, "long", 1.0),
        tick(21_000, 99.0),
        fill(4, 22_000, "o4", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
    ]
    trades = day_view(records, "2026-12-02")["trades"]
    assert [t["no_price"] for t in trades] == [{"sec": 3, "first": True, "late": True}, None]
    second, first = trade_rows(trades, [])
    assert [t["text"] for t in first["tags"]] == [
        "no prices for the first 3 s · the trade may have moved further against you or your way"
    ]
    assert (first["late_prices"], second["late_prices"], second["tags"]) == (True, False, [])
    assert no_price_text({"sec": 38, "first": False}).startswith("no prices for 38 s ·")
    assert no_price_text({"sec": 600, "first": False}).startswith("no prices for 10 min ·")


def test_logs_without_market_metas_are_unchanged():
    res = rebuild(
        [
            rec("meta", {"type": "subscribe", "stream": "market", "message": {}}, 0),
            tick(100, 100.0),
            fill(1, 200, "o1", "buy", 1.0, 100.0, "long", 1.0),
            tick(300, 100.0),
            fill(2, 400, "o2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        ]
    )
    assert trade_row(res.trades[0])["incomplete"] == ""


# ---- the sandbox probe (fixture): one socket, markets added and dropped


FIXTURE = Path(__file__).parent / "fixtures" / "market_subs_2026-12-15.jsonl.gz"


def test_sandbox_frames_of_subscriptions_on_one_socket():
    lines = [json.loads(x) for x in gzip.decompress(FIXTURE.read_bytes()).splitlines()]
    frames = [(r["recv_ms"], r["frame"]) for r in lines if r["src"] == "market"]
    oks = [f for _, f in frames if f["op"] == "sub_ok"]
    assert [f["id"] for f in oks] == [1, 2, 3]  # a sub on the open socket is answered alike
    assert oks[1]["sub"] == 'ticks {"symbols":["BTCUSDT"],"providers":["binance"]}'
    assert {f["op"] for _, f in frames} == {"sub_ok", "snapshot_end", "events"}  # unsub: no answer
    meta = {r["frame"]["type"]: r["recv_ms"] for r in lines if r["src"] == "meta"}

    def btc_ticks(lo, hi):
        return [
            t for t, f in frames if f["op"] == "events" and lo < t < hi and "BTCUSDT" in f["sub"]
        ]

    unsub_at = next(
        r["recv_ms"]
        for r in lines
        if r["src"] == "meta" and r["frame"].get("market") and r["frame"]["type"] == "unsubscribe"
    )
    assert btc_ticks(unsub_at + 50, meta["subscribe"]) == []  # dropped at once, until the next sub
    assert btc_ticks(meta["subscribe"], float("inf"))  # and back after it

    from blackbox.rebuild import read_log

    status = RecorderStatus()
    for r in read_log(FIXTURE):
        status.feed(r)
    assert status.markets == ["composite:XYZ100", "binance:BTCUSDT"]
    builder_windows = rebuild_windows(lines)
    btc = builder_windows[("binance", "BTCUSDT")]
    assert len(btc) == 2 and btc[0].until < btc[1].since and btc[1].until == float("inf")
    assert len(builder_windows[("composite", "XYZ100")]) == 1


def rebuild_windows(_lines):
    from blackbox.rebuild import _Builder, read_log

    builder = _Builder()
    for r in read_log(FIXTURE):  # frames parsed, as `rebuild` reads a log
        builder.feed(r)
    return builder.windows


# ---- a market with two names (D95): the fill says BTC, the prices say BTCUSDT


BTC_FIXTURE = Path(__file__).parent / "fixtures" / "btc_2026-12-19.jsonl.gz"


def btc_lines():
    return [json.loads(x) for x in gzip.decompress(BTC_FIXTURE.read_bytes()).splitlines()]


def test_the_prices_of_a_market_with_two_names_reach_its_trade():
    (trade,) = rebuild(btc_lines()).trades
    assert (trade.symbol, trade.price_key) == ("BTC", ("binance", "BTCUSDT"))
    row = trade_row(trade)
    assert row["incomplete"] == ""
    assert float(row["mae_usd"]) == pytest.approx(4.7399)
    assert float(row["mfe_usd"]) == pytest.approx(85.3182)


def test_the_open_position_of_a_market_with_two_names_has_a_price():
    lines = btc_lines()
    entry = next(r["recv_ms"] for r in lines if r["frame"].get("type") == "fill")
    now = entry + 30_000
    view = day_view([r for r in lines if r["recv_ms"] <= now], "2026-12-19", pc_now_ms=now)
    (position,) = view["positions"]
    assert position["mark"] == pytest.approx(47122, abs=100)
    assert view["status"]["price_age_sec"] < 5


def test_a_position_without_a_market_list_is_subscribed_by_the_name_of_its_prices(tmp_path):
    prices = Prices(tmp_path, MarketStream(FAKE_KEY, "wss://x", lambda *a: None, []), status=print)
    prices.start()
    for r in btc_lines():
        if r["src"] == "account":
            prices.on_record(r)
            if r["frame"].get("type") == "position":
                break
    prices.builder.flush()
    assert prices.wanted(now_ms()) == {Market("binance", "BTCUSDT"): "position"}


# ---- how long an open position has been without a price (D95)


def waiting(upto):
    entry = fill(1, 200_000, "o1", "buy", 1.0, 100.0, "long", 1.0) | {"recv_ms": T0 + 200_000}
    lines = [tick(0, 100.0), sub_meta("unsubscribe", 100, until_ms=T0), entry]
    return day_view(lines, today(), pc_now_ms=lines[-1]["recv_ms"] + upto)["status"]


def test_the_wait_for_a_price_starts_at_the_entry():
    status = waiting(2_000)
    assert status["tick_age_sec"] > 190  # the prices ended with the session, long before the entry
    assert status["price_age_sec"] < 5
    assert waiting(60_000)["price_age_sec"] >= 55  # still nothing after a minute: worth telling


def test_no_wait_for_a_price_without_a_position():
    assert (
        day_view([tick(0, 1.0)], today(), pc_now_ms=T0 + 90_000)["status"]["price_age_sec"] is None
    )


def test_a_stop_while_the_markets_change_ends_the_stream(tmp_path):
    """A read that is slow to end must not take the stop for its own."""

    class SlowWs:
        async def recv(self):
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.05)

    async def main():
        log = RawLog(tmp_path)
        stream = MarketStream("wss://x", FAKE_KEY, [], log, dynamic=True, status=print)

        async def sync(_ws):
            stream.active = {BTC: 1}

        stream._sync = sync
        task = asyncio.create_task(stream._receive(SlowWs()))
        await asyncio.sleep(0.01)
        stream._changed.set()  # the read is given up, and is not over yet
        await asyncio.sleep(0.01)
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=2)
        assert done and task.cancelled()
        log.close()

    asyncio.run(main())

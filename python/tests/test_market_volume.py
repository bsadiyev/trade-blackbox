"""What was traded in each market in 24 hours, and the order of the website's market list (D144).

The frames have the form recorded on the sandbox on 2026-12-24 (docs/api-notes.md).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fakes import FAKE_KEY, FakeRest, FakeWs, wait_for
from test_rebuild import T0
from test_unattended import Clock, handshake, idle, no_sleep, rest_ok, stop

from blackbox.market_stream import Market, subscribe_messages
from blackbox.market_volume import CHANNEL, FRESH_MS, read_volumes, volumes_of, wait_before
from blackbox.rawlog import RawLog
from blackbox.rebuild import read_log
from blackbox.record import Endpoints, record
from blackbox.session_markets import (
    offered_markets,
    read_markets,
    recent_markets,
    record_start,
    volumes_read_ms,
    write_markets,
    write_volumes,
)

DAY = 86_400_000
LIST = [
    {"provider": "binance", "symbol": "BTC", "coin": "BTCUSDT", "default_venue": True},
    {"provider": "binance", "symbol": "ADA", "coin": "ADAUSDT", "default_venue": True},
    {"provider": "binance", "symbol": "ETH", "coin": "ETHUSDT", "default_venue": True},
    {"provider": "composite", "symbol": "XYZ100", "coin": "XYZ100", "default_venue": True},
    {"provider": "hyperliquid", "symbol": "SP500", "coin": "xyz:SP500", "default_venue": True},
    {"provider": "veranta", "symbol": "EUR", "coin": "EURUSD", "default_venue": True},
    {"provider": "veranta", "symbol": "AUD", "coin": "AUDUSD", "default_venue": True},
]
VOLUMES = {"BTCUSDT": 11.1e9, "ETHUSDT": 6.5e9, "XYZ100": 608e6, "ADAUSDT": 40e6}


def stats(provider: str, symbol: str, **fields) -> dict:
    return {"type": CHANNEL, "provider": provider, "symbol": symbol, "markPx": 1.5, **fields}


async def answer(ws, msg: dict) -> None:
    """One subscription: accepted, the snapshot, its end."""
    sub, (provider,) = f"marketStats {msg['id']}", msg["payload"]["providers"]
    events = [
        stats(provider, s, dayNtlVlm=VOLUMES[s]) for s in msg["payload"]["symbols"] if s in VOLUMES
    ]
    await ws.send(json.dumps({"op": "sub_ok", "id": msg["id"], "sub": sub}))
    if events:
        await ws.send(json.dumps({"op": "events", "sub": sub, "events": events}))
    await ws.send(json.dumps({"op": "snapshot_end", "id": msg["id"]}))


def names(folder: Path) -> list[str]:
    return [m["symbol"] for m in offered_markets(folder)]


def metas(path: Path, kind: str) -> list[dict]:
    return [r["frame"] for r in read_log(path) if r["src"] == "meta" and r["frame"]["type"] == kind]


# ---- the frames


def test_only_a_volume_that_is_a_number_counts():
    events = [
        stats("binance", "BTCUSDT", dayNtlVlm=11.1e9),
        stats("binance", "ETHUSDT"),  # a patch without the field says nothing
        stats("binance", "SOLUSDT", dayNtlVlm=None),
        stats("binance", "ADAUSDT", dayNtlVlm="5"),
        stats("binance", "XRPUSDT", dayNtlVlm=True),
        stats("binance", "BNBUSDT", dayNtlVlm=-1),
        {"type": "tick", "provider": "binance", "symbol": "LTCUSDT", "dayNtlVlm": 1},
        "junk",
    ]
    assert volumes_of({"op": "events", "events": events}) == {"binance:BTCUSDT": 11.1e9}
    for other in ({"op": "sub_ok"}, {"events": None}, None, []):
        assert volumes_of(other) == {}


def test_a_subscription_holds_at_most_32_symbols():
    many = [Market("binance", f"C{i}USDT") for i in range(71)] + [Market("composite", "XYZ100")]
    sent = subscribe_messages(many, CHANNEL)
    assert [len(m["payload"]["symbols"]) for m in sent] == [32, 32, 7, 1]
    assert [m["id"] for m in sent] == [1, 2, 3, 4] and {m["channel"] for m in sent} == {CHANNEL}
    assert sum((m["payload"]["symbols"] for m in sent), []) == [m.symbol for m in many]


def test_the_recorded_frames_give_the_order_of_the_list(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "market_stats_2026-12-24.jsonl.gz"
    records = list(read_log(fixture))
    (data,) = [r["frame"]["body"]["data"] for r in records if r["src"] == "rest"]
    volumes: dict[str, float] = {}
    for r in records:
        if r["frame"].get("type") == "market_stats":
            volumes.update(volumes_of(r["frame"]["frame"]))
    assert write_markets(tmp_path, data, T0) == 79
    assert write_volumes(tmp_path, volumes, T0) == len(volumes) == 72
    got = names(tmp_path)
    assert got[:7] == ["BTC", "ETH", "SOXL", "ZEC", "ANT", "XAU", "SOL"] and "XYZ100" in got[:12]
    assert got[-6:] == ["AUD", "EUR", "GBP", "JPY", "USDCAD", "USDCHF"]  # no volume: by name


# ---- one read


def read(tmp_path, script, markets=None, **kw):
    async def go():
        log = RawLog(tmp_path, Clock(T0))
        async with FakeWs(script) as ws:
            got = await read_volumes(
                ws.url, FAKE_KEY, markets or [Market("binance", "BTCUSDT")], log, **kw
            )
            log.close()
            return got, ws

    return asyncio.run(go())


def test_the_volumes_are_read_once_and_the_connection_is_closed(tmp_path):
    closed = []

    async def script(ws, n):
        for _ in range(2):
            await answer(ws, json.loads(await ws.recv()))
        await ws.wait_closed()
        closed.append(n)

    markets = [Market("binance", "BTCUSDT"), Market("composite", "XYZ100")]
    (volumes, error), ws = read(tmp_path, script, markets)
    assert volumes == {"binance:BTCUSDT": 11.1e9, "composite:XYZ100": 608e6} and error is None
    assert closed == [0] and len(ws.requests) == 1
    assert ws.requests[0]["headers"]["authorization"] == f"Bearer {FAKE_KEY}"
    # every frame as received, and none of them a price
    (path,) = tmp_path.glob("events_*.jsonl")
    assert FAKE_KEY not in path.read_text("utf-8")
    frames = [m["frame"]["op"] for m in metas(path, "market_stats")]
    assert frames == ["sub_ok", "events", "snapshot_end"] * 2
    assert not list(tmp_path.glob("prices_*"))


@pytest.mark.parametrize("how", ["silent", "refused", "closed", "no server"])
def test_a_read_that_fails_says_why_and_raises_nothing(tmp_path, how):
    async def script(ws, n):
        msg = json.loads(await ws.recv())
        if how == "refused":
            await ws.send(json.dumps({"op": "sub_err", "id": msg["id"], "error": {}}))
        if how == "closed":
            await ws.close(4001, "invalid key")
        await ws.wait_closed()

    if how == "no server":
        log = RawLog(tmp_path, Clock(T0))
        market = [Market("binance", "BTCUSDT")]
        got = asyncio.run(read_volumes("ws://127.0.0.1:9/x", FAKE_KEY, market, log, wait_s=5))
        log.close()
    else:
        got, _ = read(tmp_path, script, wait_s=0.3)
    volumes, error = got
    assert volumes == {} and error and FAKE_KEY not in error


def test_when_the_volumes_are_read_again():
    now = T0
    assert wait_before(now - FRESH_MS + 1, now) is None  # a restart: they are fresh
    assert 0 <= wait_before(None, now) <= 60  # never read
    assert 0 <= wait_before(now - DAY, now) <= 600
    assert wait_before(now + DAY, now) is not None  # a time ahead of the clock is not trusted
    assert len({wait_before(None, now) for _ in range(20)}) > 1  # not all workers at once


# ---- the list the website offers


def test_the_most_traded_markets_come_first(tmp_path):
    write_markets(tmp_path, LIST, T0)
    assert names(tmp_path) == ["ADA", "AUD", "BTC", "ETH", "EUR", "XYZ100"]  # nothing read yet
    assert volumes_read_ms(tmp_path) is None
    volumes = {"binance:BTCUSDT": 11.1e9, "binance:ETHUSDT": 6.5e9, "composite:XYZ100": 608e6}
    assert write_volumes(tmp_path, {**volumes, "binance:GONEUSDT": 1e12}, T0 + 5) == 3
    assert names(tmp_path) == ["BTC", "ETH", "XYZ100", "ADA", "AUD", "EUR"]
    assert volumes_read_ms(tmp_path) == T0 + 5
    # a new list keeps them until they are read again
    write_markets(tmp_path, LIST[1:], T0 + DAY)
    assert names(tmp_path) == ["ETH", "XYZ100", "ADA", "AUD", "EUR"]
    assert volumes_read_ms(tmp_path) == T0 + 5
    # and a market the new read says nothing of keeps no old volume
    write_volumes(tmp_path, {"binance:ADAUSDT": 40e6}, T0 + DAY)
    assert names(tmp_path)[0] == "ADA" and names(tmp_path)[1:] == ["AUD", "ETH", "EUR", "XYZ100"]


def test_the_markets_of_the_last_sessions_stand_before_the_most_traded(tmp_path):
    write_markets(tmp_path, LIST, T0)
    write_volumes(tmp_path, {"binance:BTCUSDT": 11.1e9, "binance:ETHUSDT": 6.5e9}, T0)
    record_start(tmp_path, ["veranta:EURUSD", "binance:GONEUSDT"], T0 - 3 * DAY)
    record_start(tmp_path, ["composite:XYZ100"], T0 - DAY)
    record_start(tmp_path, ["composite:XYZ100", "veranta:EURUSD"], T0 - DAY + 1000)
    recent = ["composite:XYZ100", "veranta:EURUSD", "binance:GONEUSDT"]
    assert recent_markets(tmp_path) == recent
    assert names(tmp_path) == ["XYZ100", "EUR", "BTC", "ETH", "ADA", "AUD"]


def test_a_file_written_before_the_volumes_is_read(tmp_path):
    write_markets(tmp_path, LIST[:2], T0)
    path = tmp_path / "markets.json"
    old = json.loads(path.read_text("utf-8"))
    del old["volume_ms"]
    for m in old["markets"]:
        del m["day_volume_usd"]
    path.write_text(json.dumps(old), "utf-8")
    assert names(tmp_path) == ["ADA", "BTC"] and volumes_read_ms(tmp_path) is None
    write_volumes(tmp_path, {"binance:BTCUSDT": 1.0}, T0)
    assert names(tmp_path) == ["BTC", "ADA"]
    path.write_text("[]", "utf-8")
    assert read_markets(tmp_path) == [] and write_volumes(tmp_path, {}, T0) == 0


# ---- in the recorder


def recorded(tmp_path, market_script, until, **kw):
    async def account_script(ws, n):
        await handshake(ws)
        await idle(ws)

    statuses: list[str] = []

    async def go():
        routes = dict(rest_ok())
        routes["/v1/markets?venues=all"] = (200, json.dumps({"data": LIST}).encode())
        with FakeRest(routes) as rest:
            async with FakeWs(account_script) as account, FakeWs(market_script) as market:
                task = asyncio.create_task(
                    record(
                        env="sandbox", api_key=FAKE_KEY, data_dir=tmp_path, markets=[],
                        endpoints=Endpoints(account.url, market.url, rest.url),
                        status=statuses.append, sleep=no_sleep, **kw,
                    )
                )  # fmt: skip
                await wait_for(lambda: until(statuses))
                await stop(task)
                return len(market.requests)

    return asyncio.run(go()), statuses


async def every_volume(ws, n):
    while True:
        await answer(ws, json.loads(await ws.recv()))


def test_a_worker_reads_the_volumes_after_the_list(tmp_path):
    def done(statuses):
        return any(s.startswith("market volumes") for s in statuses) and volumes_read_ms(tmp_path)

    connections, statuses = recorded(tmp_path, every_volume, done, prices=True)
    assert connections == 1 and "market volumes: 4 read" in statuses
    assert names(tmp_path) == ["BTC", "ETH", "XYZ100", "ADA", "AUD", "EUR"]
    (path,) = tmp_path.glob("events_*.jsonl")
    assert metas(path, "market_volume") == [{"type": "market_volume", "markets": 4, "error": None}]


def test_a_read_that_keeps_failing_ends_and_leaves_the_list(tmp_path):
    async def refuse(ws, n):
        await ws.close(1011, "busy")

    connections, statuses = recorded(
        tmp_path, refuse, lambda s: sum(x.startswith("market volumes") for x in s) == 3, prices=True
    )
    assert connections == 3 and names(tmp_path) == ["ADA", "AUD", "BTC", "ETH", "EUR", "XYZ100"]
    assert any(s == "account stream: connected" or "account" in s for s in statuses)


def test_the_program_on_a_pc_reads_no_volumes(tmp_path):
    connections, _ = recorded(
        tmp_path, every_volume, lambda s: any(x.startswith("markets: ") for x in s)
    )
    assert connections == 0 and not (tmp_path / "markets.json").exists()

"""The prices as runs of many lines (D146) against the same day read line by line: the same order,
the same rebuild, the same recorder status."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from test_price_files import DAY, HOUR, RECORDED, START, lines_of, put, spread
from test_rebuild import closed, fill, heartbeat
from test_unattended import Clock

from blackbox.dashboard import LogTail, _Reader
from blackbox.logfiles import compress_day, compress_log, packed_path, price_parts
from blackbox.price_runs import PriceRun
from blackbox.rawlog import RawLog
from blackbox.rebuild import _Builder, fill_row, read_log, read_runs, trade_row
from blackbox.view import _Status

S = 1000
ONE = _Builder()  # reads one record at a time
SUBSCRIBED = "market_subs_2026-12-15"  # markets subscribed and dropped while recording


def written(folder: Path, name: str, hours: float | None = None) -> Path:
    """A recorded day in the files of today; `hours`: spread over so many."""
    folder.mkdir(exist_ok=True)
    log, lines = RawLog(folder), lines_of(name)
    for t, line in spread(lines, hours) if hours else ((None, x) for x in lines):
        put(log, line, t)
    path = log.path
    log.close()
    return path


def ticks_of(rec: dict) -> list[tuple]:
    """(provider, symbol, time, price) as the rebuild takes them from one record."""
    if rec["src"] != "market" or not isinstance(rec["frame"], dict):
        return []
    ONE.ticks = {}
    ONE.feed(rec)
    return [(*key, *x) for key, series in ONE.ticks.items() for x in series]


def in_order(records) -> list:
    """What was read, in order: each other record, and between two of them the prices by market."""
    out: list = [{}]
    for rec in records:
        if isinstance(rec, PriceRun):
            ticks = [(*k, *x) for k, v in rec.ticks.items() for x in zip(*v, strict=True)]
        else:
            ticks = ticks_of(rec)
            if not ticks:
                if rec["src"] != "market":  # a market line without a price has no place to keep
                    out += [rec, {}]
                continue
        for provider, symbol, t, price in ticks:
            out[-1].setdefault((provider, symbol), []).append((t, price))
    return out


def state(builder: _Builder, status: _Status) -> dict:
    """All that the prices leave behind, and the tables made of it."""
    kept = {
        "ticks": [(k, list(v)) for k, v in builder.ticks.items()],
        "gaps": list(builder.tick_gaps),
        "windows": repr(builder.windows),
        "waiting": set(builder.window_wait),
        "by market": dict(builder.market_tick),
        "last": (builder.last_tick, builder.market_down, builder.last_stream_time),
        "status": dict(vars(status)),
    }
    result = builder.snapshot().finish()
    kept["trades"] = [(trade_row(t), t.no_price) for t in result.trades]
    kept["fills"] = [fill_row(f) for f in result.fills]
    return kept


def fed(records) -> dict:
    builder, status = _Builder(), _Status()
    for rec in records:
        builder.feed(rec)
        status.feed(rec)
    return state(builder, status)


def assert_same(path: Path) -> None:
    assert in_order(read_runs(path)) == in_order(read_log(path))
    assert fed(read_runs(path)) == fed(read_log(path))


# --------------------------------------------------------------------------- recorded days


@pytest.mark.parametrize("name", [*RECORDED, SUBSCRIBED])
def test_a_recorded_day_gives_the_same(tmp_path, name):
    path = written(tmp_path / "day", name, hours=5)
    assert_same(path)
    whole = fed(read_runs(path))
    assert fed(read_runs(compress_day(path))) == whole


@pytest.mark.parametrize("name", [*RECORDED, SUBSCRIBED])
def test_every_recorded_price_is_read_the_quick_way(tmp_path, name):
    """A price line the expression does not know is read all the same, only slowly: this fails when
    the server's frames change and a new recording comes into the fixtures."""
    path = written(tmp_path / "day", name)
    records = list(read_runs(path))
    assert any(isinstance(r, PriceRun) for r in records)
    assert not [r for r in records if not isinstance(r, PriceRun) and ticks_of(r)]


def test_a_day_begun_with_the_prices_inside(tmp_path):
    """Days before D128 have the prices in the events file: read line by line, as they were."""
    lines = lines_of("scenario_2026-12-02")
    path = tmp_path / f"events_{DAY}.jsonl"
    path.write_bytes(b"".join(lines[:2000]))
    log = RawLog(tmp_path)
    for line in lines[2000:5000]:
        put(log, line)
    log.close()
    assert_same(path)


# --------------------------------------------------------------------------- made-up days


def price_text(rnd: random.Random, t: int) -> str:
    """The frame of a price line: mostly in the known form, now and then in another one."""

    def one(**other) -> dict:
        symbol = rnd.choice(["BTCUSDT", "XYZ100", "ETHUSDT"])
        time = t + rnd.choice([-2500, -40, 0, 0, 0, 700])  # goes back, or stays, now and then
        price = f"{rnd.uniform(1, 90000):.{rnd.choice([0, 1, 8])}f}"
        return {
            "type": "tick", "provider": "binance", "symbol": symbol, "kind": "mark",
            "price": price, "time": time, "receivedAt": "2026-12-02T20:02:19.543Z", **other,
        }  # fmt: skip

    sub = 'ticks {"symbols":["BTCUSDT"],"providers":["binance"]}'
    frame: object = {"op": "events", "sub": sub, "events": [one()]}
    kind = rnd.randrange(60)
    if kind < 6:
        frame["events"].append(one())
    elif kind == 6:
        frame["events"] += [one(), one()]
    elif kind == 7:
        frame["events"] = [one(price=rnd.choice(["1e3", "-5.5", ".5", "x", "", None, 12.5, 7]))]
    elif kind == 8:
        frame["events"] = [one(time=rnd.choice([None, 0, -1, 1.5, "17", True]))]
    elif kind == 9:
        frame["events"] = [one(symbol=rnd.choice(['A"B', "A\\B", "ÄÖ", "", "A B"]))]
    elif kind == 10:
        frame["events"] = [one(more={"type": "tick"})]
    elif kind == 11:
        frame = {"op": rnd.choice(["sub_ok", "snapshot_end", "draining"]), "id": 1}
    elif kind == 12:
        frame["sub"] = rnd.choice(["", "a\nb", "é", "\\"])
    elif kind == 13:
        frame = rnd.choice(["text", [1, 2], {"op": "events"}, {"op": "events", "events": [3]}])
    elif kind == 14:
        return json.dumps(frame, indent=1).replace("\n", " ")
    elif kind == 15:
        frame["events"][0].pop("receivedAt")
    return json.dumps(frame, separators=(",", ":"), ensure_ascii=rnd.random() < 0.5)


def made_up(seed: int):
    """(arrival, source, frame text) of a day with trades, gaps, restarts and all kinds of lines."""
    rnd = random.Random(seed)
    t, n = START + HOUR // 2, 0
    held = False
    yield t, "meta", json.dumps({"type": "start", "markets": ["binance:BTCUSDT"]})
    while t < START + 5 * HOUR // 2:
        t += rnd.choice([3, 80, 400, 20_000, 60_000])
        what = rnd.randrange(100)
        if what < 85:
            for _ in range(rnd.randrange(1, 12)):
                yield t, "market", price_text(rnd, t)
        elif what < 90:
            yield t, "account", json.dumps(heartbeat(0)["frame"] | {"time": t})
        elif what < 94:
            side, after, size = ("sell", "flat", 0.0) if held else ("buy", "long", 1.0)
            n += 1
            frames = [fill(n, 0, f"o{n}", side, 1.0, 100.0 + n, after, size)["frame"]]
            if held:
                frames.append(closed(n, 0, "user", 1.0)["frame"])
            for frame in frames:
                frame["time"] = t
                if "fill" in frame:
                    frame["fill"]["time"] = t
                yield t, "account", json.dumps(frame)
            held = not held
        else:
            kinds = ["disconnect", "subscribe", "unsubscribe", "idle", "start"]
            meta = {"type": rnd.choice(kinds), "stream": "market"}
            if meta["type"] in ("subscribe", "unsubscribe"):
                meta["market"] = rnd.choice(["binance:BTCUSDT", "binance:ETHUSDT"])
            yield t, "meta", json.dumps(meta)


@pytest.mark.parametrize("seed", range(12))
def test_a_made_up_day_gives_the_same(tmp_path, seed):
    log = RawLog(tmp_path)
    for t, src, text in made_up(seed):
        log.write_text(src, text, recv_ms=t)
    path = log.path
    log.close()
    records = list(read_runs(path))
    assert sum(isinstance(r, PriceRun) for r in records) > 20
    assert any(not isinstance(r, PriceRun) and ticks_of(r) for r in records)  # and other forms
    assert_same(path)
    rnd = random.Random(seed)
    parts = [p for _, p in price_parts(compress_day(path))]
    lost = rnd.choice(parts)
    if seed % 3 == 0:
        lost.unlink()
    else:  # damaged at some place, or cut there
        data = bytearray(lost.read_bytes())
        at = rnd.randrange(len(data))
        lost.write_bytes(data[:at] if seed % 3 == 1 else data[:at] + b"\x00" * (len(data) - at))
    assert_same(packed_path(path))


@pytest.mark.parametrize("seed", range(4))
def test_the_session_screen_reads_a_growing_day_the_same(tmp_path, seed):
    """Looked at now and then while it is written, with restarts, crashes in the middle of a line
    and hours compressed under way."""
    rnd = random.Random(seed)
    clock = Clock(START)
    log, path = RawLog(tmp_path, clock), tmp_path / f"events_{DAY}.jsonl"
    log.meta("start")
    reader = _Reader(path)
    for t, src, text in made_up(100 + seed):
        clock.t = t
        log.write_text(src, text, recv_ms=t)
        chance = rnd.random()
        if chance < 0.02:
            reader.tail.poll()
        elif chance < 0.03:
            for done in log.finished_prices():
                compress_log(done)
        elif chance < 0.033:
            log.close()
            for file in rnd.sample([path, price_parts(path)[-1][1]], rnd.randrange(3)):
                if file.suffix != ".gz":
                    with file.open("ab") as fh:
                        fh.write(b'{"recv_ms":1,"src":"mar')
            reader.tail.poll()
            log = RawLog(tmp_path, clock)
    log.close()
    reader.tail.poll()
    assert state(reader.builder, reader.status) == fed(read_log(path))
    assert reader.tail.poll() == 0


def test_a_price_ahead_of_the_events_waits(tmp_path):
    """A price is on the disk, the line written before it was not there when the events file was
    measured: the price waits for the next look."""
    log = RawLog(tmp_path, Clock(START))
    log.meta("start")
    line = next(x for x in lines_of("btc_2026-12-19") if b'"type":"tick"' in x)
    put(log, line, START)
    path = log.path
    size = path.stat().st_size
    tail = LogTail(path, runs=True)
    log.meta("disconnect", stream="market")
    put(log, line, START)
    log.close()
    whole = path.read_bytes()
    path.write_bytes(whole[:size])
    tail.poll()
    assert [len(x) for x in in_order(tail.records)[-1].values()] == [1]
    path.write_bytes(whole)
    assert tail.poll() == 2  # the disconnect and the price after it
    assert in_order(tail.records) == in_order(read_log(path))


def test_the_clock_follows_the_last_price_of_one_server_time(tmp_path):
    """Prices of one server time arrive one after another: the clock of the screen counts from the
    last of them, inside a run and from one run to the next."""
    log = RawLog(tmp_path, Clock(START))
    line = next(x for x in lines_of("btc_2026-12-19") if b'"type":"tick"' in x)
    put(log, line, START)
    put(log, line, START + 5)
    log.meta("subscribe", stream="market")
    put(log, line, START + 9)
    path = log.path
    log.close()
    runs = [r for r in read_runs(path) if isinstance(r, PriceRun)]
    assert [(r.newest_recv, r.recv) for r in runs] == [(START + 5, START + 5), (START + 9,) * 2]
    assert fed(read_runs(path))["status"]["server_time_recv"] == START + 9
    assert_same(path)

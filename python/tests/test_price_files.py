"""The prices of a day in files of an hour (D128): read back in the exact order of writing, also
while the day grows, after a crash, and with an hour lost."""

from __future__ import annotations

import asyncio
import gzip
import json
import random
import threading
from datetime import date
from pathlib import Path

import pytest
from test_anonymize import LINES
from test_midnight import DAY1, DAY2, NIGHT, S, overnight, write
from test_rebuild import T0, closed, fill, heartbeat, tick
from test_unattended import Box, Clock, make, running

from blackbox.anonymize import anonymize_file
from blackbox.dashboard import LogTail
from blackbox.days import trading_day_start_ms
from blackbox.logfiles import (
    CompressError,
    compare_copy,
    compress_day,
    compress_log,
    copy_path,
    day_lines,
    day_size,
    log_file,
    one_file,
    packed_path,
    part_path,
    price_parts,
)
from blackbox.rawlog import RawLog
from blackbox.rebuild import read_log, rebuild_file, rebuild_log, trade_row

FIXTURES = Path(__file__).parent / "fixtures"
RECORDED = ["scenario_2026-12-02", "scenario_2026-12-05", "btc_2026-12-19"]
HOUR = 3600 * S
DAY = date(2026, 12, 2)
START = trading_day_start_ms(DAY)


def lines_of(name: str) -> list[bytes]:
    return gzip.decompress((FIXTURES / f"{name}.jsonl.gz").read_bytes()).splitlines(keepends=True)


def put(log: RawLog, line: bytes, recv_ms: int | None = None) -> None:
    """A recorded line through the real writer, its frame's text untouched."""
    rec = json.loads(line)
    text = line.decode("utf-8").split(',"frame":', 1)[1].rstrip("\n")[:-1]
    log.write_text(rec["src"], text, recv_ms=rec["recv_ms"] if recv_ms is None else recv_ms)


def spread(lines: list[bytes], hours: float) -> list[tuple[int, bytes]]:
    """The arrival times of a recorded log drawn out over so many hours of DAY."""
    times = [json.loads(x)["recv_ms"] for x in lines]
    first, last = min(times), max(times)
    scale = hours * HOUR / (last - first)
    return [(START + HOUR + int((t - first) * scale), x) for t, x in zip(times, lines, strict=True)]


def records(folder: Path, day: date = DAY) -> list[dict]:
    return [r for r in read_log(log_file(folder, day)) if r["frame"].get("type") != "price_file"]


def market(n: int) -> str:
    return f'{{"n":{n}}}'


# --------------------------------------------------------------------------- the same log


@pytest.mark.parametrize("name", RECORDED)
def test_a_recorded_day_reads_back_byte_for_byte(tmp_path, name):
    lines, day = lines_of(name), name[-10:]
    log = RawLog(tmp_path)
    for line in lines:
        put(log, line)
    log.close()
    events = tmp_path / f"events_{day}.jsonl"
    assert b'"src":"market"' not in events.read_bytes()
    assert list(one_file(day_lines(events))) == lines
    whole, split = tmp_path / "whole", tmp_path / "split"
    whole.mkdir()
    (whole / events.name).write_bytes(b"".join(lines))
    rebuild_file(whole / events.name, whole, day)
    rebuild_file(events, split, day)
    packed = compress_day(events)
    assert not list(tmp_path.rglob("prices_*/*.jsonl"))
    assert list(one_file(day_lines(packed))) == lines
    rebuild_file(packed, tmp_path / "packed", day)
    for table in (f"trades_{day}.csv", f"fills_{day}.csv"):
        want = (whole / table).read_bytes()
        assert (split / table).read_bytes() == want == (tmp_path / "packed" / table).read_bytes()


@pytest.mark.parametrize("seed", range(4))
def test_a_growing_day_is_read_in_the_same_order(tmp_path, seed):
    """Looked at now and then, with a restart, and every hour compressed as soon as it is over."""
    rng = random.Random(seed)
    clock = Clock(START)
    log, seen = RawLog(tmp_path, clock), []
    tail = LogTail(tmp_path / f"events_{DAY}.jsonl", sink=seen.append)
    for t, line in spread(lines_of("scenario_2026-12-05")[:6000], 5):
        clock.t = t
        put(log, line, t)
        chance = rng.random()
        if chance < 0.01:
            tail.poll()
        elif chance < 0.02:
            for path in log.finished_prices():
                compress_log(path)
        elif chance < 0.0205:
            log.close()
            log = RawLog(tmp_path, clock)
    log.close()
    tail.poll()
    assert seen == list(read_log(tmp_path / f"events_{DAY}.jsonl"))
    assert len(price_parts(tmp_path / f"events_{DAY}.jsonl")) >= 5 and tail.poll() == 0


def test_reading_while_another_thread_writes(tmp_path):
    lines = spread(lines_of("scenario_2026-12-02")[:9000], 4)
    log, seen, done = RawLog(tmp_path), [], threading.Event()
    tail = LogTail(tmp_path / f"events_{DAY}.jsonl", sink=seen.append)

    def writing() -> None:
        try:
            for t, line in lines:
                put(log, line, t)
        finally:
            log.close()
            done.set()

    writer = threading.Thread(target=writing)
    writer.start()
    looks = 0
    while not done.is_set():
        looks += tail.poll() > 0
    writer.join()
    tail.poll()
    assert looks > 3
    assert seen == list(read_log(tmp_path / f"events_{DAY}.jsonl"))
    got = [r["frame"] for r in seen if r["frame"].get("type") != "price_file"]
    assert got == [json.loads(x)["frame"] for _, x in lines]


def test_a_day_begun_with_the_prices_inside(tmp_path):
    """The day of the update: its first part has the prices in the events file."""
    lines = lines_of("scenario_2026-12-02")
    path = tmp_path / f"events_{DAY}.jsonl"
    path.write_bytes(b"".join(lines[:9000]))
    tail = LogTail(path)
    tail.poll()
    log = RawLog(tmp_path)
    for line in lines[9000:]:
        put(log, line)
    log.close()
    tail.poll()
    assert list(one_file(day_lines(path))) == lines
    assert tail.records == list(read_log(path))


def test_without_the_prices_their_files_are_not_opened(tmp_path):
    log = RawLog(tmp_path, lambda: START)
    log.meta("start")
    log.write_frame("market", market(1))
    log.close()
    path = tmp_path / f"events_{DAY}.jsonl"
    part_path(path, 0).write_bytes(b"\x00 not a line")
    assert [r["frame"]["type"] for r in read_log(path, market=False)] == ["start", "price_file"]
    assert day_size(path) == path.stat().st_size + 12


# --------------------------------------------------------------------------- hours


def test_a_file_for_each_hour_of_the_day(tmp_path):
    log = RawLog(tmp_path)
    for hour in (0, 0, 1, 23):
        log.write_frame("market", market(hour), recv_ms=START + hour * HOUR + 5)
    log.close()
    path = tmp_path / f"events_{DAY}.jsonl"
    assert [n for n, _ in price_parts(path)] == [0, 1, 23]
    assert [r["frame"]["n"] for r in records(tmp_path)] == [0, 0, 1, 23]


def test_the_day_with_25_hours(tmp_path):
    fall = date(2026, 11, 1)
    log = RawLog(tmp_path)
    log.write_frame("market", market(1), recv_ms=trading_day_start_ms(fall) + 24 * HOUR + 5)
    log.close()
    assert [n for n, _ in price_parts(tmp_path / f"events_{fall}.jsonl")] == [24]


def test_a_compressed_hour_is_never_written_again(tmp_path):
    """The clock goes back over the hour, then the recorder starts again."""
    clock = Clock(START + 5 * HOUR - 10)
    log = RawLog(tmp_path, clock)
    log.write_frame("market", market(1))
    assert log.finished_prices() == []
    clock.t = START + 5 * HOUR
    (path,) = log.finished_prices()
    compress_log(path)
    clock.t -= 20
    log.write_frame("market", market(2))
    log.close()
    log = RawLog(tmp_path, clock)
    log.write_frame("market", market(3))
    log.close()
    parts = price_parts(tmp_path / f"events_{DAY}.jsonl")
    assert [p.name for _, p in parts] == ["04.jsonl.gz", "05.jsonl"]
    for name in ("05.jsonl",):  # the newest one compressed too: the next number
        compress_log(parts[0][1].with_name(name))
    log = RawLog(tmp_path, clock)
    log.write_frame("market", market(4))
    log.close()
    assert [r["frame"]["n"] for r in records(tmp_path)] == [1, 2, 3, 4]


def test_lines_of_one_moment_keep_their_order(tmp_path):
    log = RawLog(tmp_path, lambda: START)
    order = [1, "a", 2, 3, "b", "c", 4]
    for x in order:
        log.write_obj("market" if isinstance(x, int) else "account", {"n": x})
    log.close()
    assert [r["frame"]["n"] for r in records(tmp_path)] == order


# --------------------------------------------------------------------------- trouble


def test_lines_cut_by_a_crash(tmp_path):
    log = RawLog(tmp_path, lambda: START)
    log.meta("start")
    log.write_frame("market", market(1))
    log.close()
    path = tmp_path / f"events_{DAY}.jsonl"
    for file in (path, part_path(path, 0)):
        with file.open("ab") as fh:
            fh.write(b'{"recv_ms":1,"src":"mar')
    tail = LogTail(path)
    tail.poll()
    log = RawLog(tmp_path, lambda: START)
    log.meta("start", n=2)
    log.write_frame("market", market(2))
    log.close()
    tail.poll()
    frames = [r["frame"] for r in records(tmp_path)]
    assert frames == [{"type": "start"}, {"n": 1}, {"type": "start", "n": 2}, {"n": 2}]
    assert tail.records == list(read_log(path))


def test_prices_that_outlived_the_end_of_the_events_file(tmp_path):
    """A power cut: the prices reached the disk, the last events did not. The prices of that run
    stay before the next `start`, or the gap between the runs would not be seen."""
    log = RawLog(tmp_path, lambda: START)
    log.meta("start", n=1)
    log.write_frame("market", market(1))
    kept = (tmp_path / f"events_{DAY}.jsonl").stat().st_size
    for n in range(20):
        log.write_obj("account", {"lost": n})
        log.write_frame("market", market(2 + n))
    log.close()
    path = tmp_path / f"events_{DAY}.jsonl"
    path.write_bytes(path.read_bytes()[:kept])
    log = RawLog(tmp_path, lambda: START + HOUR)
    log.meta("start", n=2)
    log.write_frame("market", market(99))
    log.close()
    frames = [r["frame"] for r in records(tmp_path)]
    assert frames.index({"type": "start", "n": 2}) == 22
    assert frames[-2:] == [{"type": "start", "n": 2}, {"n": 99}]


def day_of_trades() -> list[dict]:
    """A trade in each of three hours, each with a tick before, inside and after."""
    out = []
    for k in range(3):
        t = k * HOUR
        out += [
            tick(t, 100.0),
            fill(4 * k + 1, t + 10 * S, f"a{k}", "buy", 1.0, 100.0, "long", 1.0),
            tick(t + 20 * S, 97.0),
            tick(t + 30 * S, 103.0),
            fill(4 * k + 2, t + 40 * S, f"b{k}", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
            closed(4 * k + 3, t + 40 * S, "user", 1.0),
            tick(t + 50 * S, 101.0),
            heartbeat(t + 60 * S),
        ]
    return out


@pytest.mark.parametrize("which", [0, 1, 2])
@pytest.mark.parametrize("how", ["gone", "damaged", "cut", "empty"])
def test_a_lost_hour_flags_its_trades_only(tmp_path, which, how):
    write(tmp_path, *day_of_trades())
    log = log_file(tmp_path, DAY1)
    parts = [p for _, p in price_parts(log)]
    assert len(parts) == 3
    whole = [trade_row(t) for t in rebuild_log(log).trades]
    assert [r["incomplete"] for r in whole] == ["", "", ""]
    packed = compress_day(log)
    path = packed_path(parts[which])
    data = path.read_bytes()
    if how == "gone":
        path.unlink()
    elif how == "damaged":
        path.write_bytes(b"\x00" * len(data))
    elif how == "cut":
        path.write_bytes(data[: len(data) // 3])
    else:
        path.write_bytes(b"")
    trades = rebuild_log(packed).trades
    same = ("trade_no", "entry_time_utc", "exit_time_utc", "avg_exit", "result_usd_net")
    assert [[trade_row(t)[k] for k in same] for t in trades] == [
        [r[k] for k in same] for r in whole
    ]
    flagged = [t.no - 1 for t in trades if t.incomplete & {"tick_gap", "no_ticks"}]
    assert flagged == [which]
    tail = LogTail(packed)
    tail.poll()
    assert tail.records == list(read_log(packed))


@pytest.mark.parametrize(("which", "minutes"), [(0, 39), (1, 70), (2, 49)])
def test_a_trade_held_through_a_lost_hour(tmp_path, which, minutes):
    """The dangerous one: it has prices of the other hours, so its MAE looks whole. `minutes`: how
    long it had none. The recording starts at 17:20 in New York, so an hour ends 40 and 100 minutes
    later; the tick on the hour belongs to the next one."""
    ticks = [tick(k * 10 * 60 * S, 100.0 + k) for k in range(15)]  # every 10 minutes to 2:20
    first, last = 60 * S, 140 * 60 * S - 60 * S
    entry = fill(1, first, "a", "buy", 1.0, 100.0, "long", 1.0)
    out = fill(2, last, "b", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0)
    write(tmp_path, ticks[0], entry, *ticks[1:14], out, closed(3, last, "user", 1.0), ticks[14])
    packed = compress_day(log_file(tmp_path, DAY1))
    (whole,) = rebuild_log(packed).trades
    assert whole.incomplete == set() and whole.no_price is None
    price_parts(packed)[which][1].unlink()
    (trade,) = rebuild_log(packed).trades
    assert trade.incomplete == {"tick_gap"}
    assert trade.no_price.ms == minutes * 60 * S


def test_a_damaged_hour_of_a_growing_day(tmp_path):
    """Seen by the day view too, which goes on with the next hour."""
    records_ = day_of_trades()
    write(tmp_path, *records_[:8])
    path = log_file(tmp_path, DAY1)
    first = price_parts(path)[0][1]
    compress_log(first)
    packed_path(first).write_bytes(b"damaged")
    write(tmp_path, *records_[8:])
    tail = LogTail(path)
    tail.poll()
    kinds = [r["frame"].get("type") for r in tail.records if r["src"] == "meta"]
    assert kinds.count("prices_lost") == 1
    assert tail.records == list(read_log(path))
    assert sum(r["src"] == "market" for r in tail.records) == 8


# --------------------------------------------------------------------------- closing


def test_hours_are_compressed_while_the_day_goes_on(tmp_path):
    clock = Clock(START + 3 * HOUR - 1000)
    log, statuses = RawLog(tmp_path, clock), []
    log.meta("start")
    log.write_frame("market", market(1))
    watch = make(tmp_path, clock, Box(), statuses)
    path = tmp_path / f"events_{DAY}.jsonl"

    async def go() -> None:
        def names() -> list[str]:
            return [p.name for _, p in price_parts(path)]

        async def later() -> None:
            await asyncio.sleep(0.1)
            assert names() == ["02.jsonl"]  # being written
            clock.t += 2000
            await asyncio.sleep(0.1)
            assert names() == ["02.jsonl"]  # a minute after the hour, not at once
            clock.t += 60_000

        step = asyncio.create_task(later())
        await running(watch, log, lambda: names() == ["02.jsonl.gz"])
        await step

    asyncio.run(go())
    log.write_frame("market", market(2))
    log.close()
    assert [p.name for _, p in price_parts(path)] == ["02.jsonl.gz", "03.jsonl"]
    assert [r["frame"].get("n") for r in records(tmp_path)] == [None, 1, 2]
    assert statuses == []


def test_an_hour_in_use_waits_for_the_next_time(tmp_path, monkeypatch):
    clock = Clock(START)
    log, statuses = RawLog(tmp_path, clock), []
    log.write_frame("market", market(1))
    clock.t += HOUR
    watch = make(tmp_path, clock, Box(), statuses)

    def busy(path):
        raise CompressError(f"{path.name} is in use")

    monkeypatch.setattr("blackbox.unattended.compress_log", busy)
    asyncio.run(watch.pack_prices(log))
    assert statuses == ["prices not compressed: 00.jsonl is in use"]
    monkeypatch.undo()
    asyncio.run(watch.pack_prices(log))
    log.close()
    assert [p.name for _, p in price_parts(tmp_path / f"events_{DAY}.jsonl")] == ["00.jsonl.gz"]


def with_copy(folder: Path) -> tuple[RawLog, Clock]:
    clock = Clock(T0)
    log = RawLog(folder, clock, copy=True)
    log.meta("unattended")
    log.keep("unattended")
    for rec in overnight():
        f = rec["frame"]
        clock.t = f["events"][0]["time"] if "events" in f else f["time"]
        log.write_obj(rec["src"], rec["frame"])
    return log, clock


def test_the_full_copy_is_compared_when_the_day_is_closed(tmp_path):
    log, clock = with_copy(tmp_path)
    copy = copy_path(tmp_path, DAY1)
    full = copy.read_bytes()
    assert full.count(b'"src":"market"') == 2 and b"price_file" not in full
    clock.t = T0 + NIGHT + HOUR
    statuses: list[str] = []
    box = Box()
    done = lambda: any("compressed" in s for s in statuses)  # noqa: E731
    asyncio.run(running(make(tmp_path, clock, box, statuses), log, done))
    log.close()
    count = full.count(b"\n")
    assert f"day {DAY1}: price files hold the same {count} lines as the full log" in statuses
    assert not copy.exists() and copy_path(tmp_path, DAY2).is_file()  # today goes on
    assert log_file(tmp_path, DAY1).suffix == ".gz"
    assert b"".join(one_file(day_lines(log_file(tmp_path, DAY1)))) == full


def test_a_difference_is_told_and_the_copy_stays(tmp_path):
    log, _ = with_copy(tmp_path)
    log.close()
    path = price_parts(log_file(tmp_path, DAY1))[0][1]
    path.write_bytes(path.read_bytes().replace(b"99.0", b"98.0"))
    text = compare_copy(tmp_path, DAY1.isoformat())
    assert text is not None and "DIFFER from the full log at line 3" in text
    assert copy_path(tmp_path, DAY1).is_file()


def test_no_copy_of_a_day_begun_without_one(tmp_path):
    write(tmp_path, *overnight()[:4])
    log = RawLog(tmp_path, lambda: T0, copy=True)
    log.meta("start")
    log.close()
    assert not (tmp_path / "check").exists()
    assert compare_copy(tmp_path, DAY1.isoformat()) is None


def test_a_fixture_is_one_file(tmp_path):
    log = RawLog(tmp_path, lambda: START)
    for n, text in enumerate(LINES):
        rec = json.loads(text)
        log.write_obj(rec["src"], rec["frame"])
        log.write_frame("market", market(n))
    log.close()
    anonymize_file(tmp_path / f"events_{DAY}.jsonl", tmp_path / "fixture.jsonl.gz")
    out = [r["frame"] for r in read_log(tmp_path / "fixture.jsonl.gz")]
    assert len(out) == 2 * len(LINES) and out[1::2] == [{"n": n} for n in range(len(LINES))]

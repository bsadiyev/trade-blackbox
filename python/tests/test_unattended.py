"""Stage H2 part B (D63): `record --unattended` closes days, reports trouble, rereads settings."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from datetime import timedelta
from functools import partial
from pathlib import Path

import pytest
from fakes import FAKE_KEY, FakeRest, FakeWs, frame, metas, wait_for
from test_midnight import DAY1, DAY2, NIGHT, S, overnight, write
from test_rebuild import T0, fill, heartbeat
from test_record import handshake, idle, no_sleep, rest_ok, stop

from blackbox.__main__ import _settings_of_new_day, main
from blackbox.alerts.live import LiveAlerts
from blackbox.alerts.lock import last_lock, lock_for_day, settings_for_new_day
from blackbox.alerts.settings import load, parse
from blackbox.logfiles import CompressError, log_file
from blackbox.rawlog import RawLog
from blackbox.rebuild import read_log
from blackbox.record import Endpoints, record
from blackbox.telegram import Telegram
from blackbox.unattended import (
    CLOSE_AFTER_MS,
    CLOSE_STEP_MS,
    Notices,
    Unattended,
    compress_day,
    in_process,
    open_days,
    rebuild_day,
)

CHAT, SECOND = "111", "222"
MIDNIGHT = T0 + NIGHT


class Box:
    """Stands in for the Telegram outbox: `up` = Telegram can be reached."""

    def __init__(self) -> None:
        self.up = True
        self.tries = 0
        self.sent: list[tuple[str, str]] = []
        self.last_error = "offline"

    def put(self, chat_id: str, text: str) -> bool:
        return self.deliver(chat_id, text)

    def deliver(self, chat_id: str, text: str) -> bool:
        self.tries += 1
        if self.up:
            self.sent.append((chat_id, text))
        return self.up


class Clock:
    def __init__(self, t: int) -> None:
        self.t = t

    def __call__(self) -> int:
        return self.t


async def inline(work, *args):
    return work(*args)


def make(tmp_path, clock, box, statuses=None, **kw) -> Unattended:
    telegram = Telegram(box, CHAT, kw.pop("second", ""), kw.pop("summary", True), True)
    out = statuses if statuses is not None else []
    options = {"run_work": inline, "check_sec": 0.01, "retry_sec": 0.02, **kw}
    return Unattended(tmp_path, telegram, status=out.append, clock=clock, **options)


def mark_unattended(folder: Path, day) -> None:
    path = log_file(folder, day)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    lines.insert(1, f'{{"recv_ms":{T0},"src":"meta","frame":{{"type":"unattended"}}}}\n')
    path.write_text("".join(lines), encoding="utf-8", newline="\n")


async def running(watch: Unattended, log: RawLog, until, timeout: float = 5.0) -> None:
    task = asyncio.create_task(watch.run(log))
    try:
        await wait_for(until, timeout)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


# --------------------------------------------------------------------------- finished days


def test_day_left_open_by_a_reboot_is_closed_at_the_start(tmp_path):
    write(tmp_path, *overnight())
    mark_unattended(tmp_path, DAY1)
    clock, box = Clock(MIDNIGHT + 3600 * S), Box()
    watch = make(tmp_path, clock, box, second=SECOND)
    asyncio.run(running(watch, RawLog(tmp_path, clock), lambda: len(box.sent) == 2))
    assert log_file(tmp_path, DAY1).suffix == ".gz"
    assert (tmp_path / f"trades_{DAY1}.csv").is_file()
    assert (tmp_path / f"report_{DAY1}.html").is_file()
    assert [c for c, _ in box.sent] == [CHAT, SECOND]
    assert f"day {DAY1} (New York): 1 trade closed, 1 still open" in box.sent[0][1]
    assert log_file(tmp_path, DAY2).suffix == ".jsonl"  # today goes on


def test_days_recorded_by_hand_are_left_alone(tmp_path):
    write(tmp_path, *overnight())
    later = (DAY2 + timedelta(days=5)).isoformat()
    assert open_days(tmp_path, later) == []
    mark_unattended(tmp_path, DAY2)
    assert open_days(tmp_path, later) == [DAY2.isoformat()]
    assert open_days(tmp_path, DAY2.isoformat()) == []  # not finished


def test_stopped_before_the_compression_the_day_is_closed_again(tmp_path):
    """A reboot in the middle of closing loses nothing: the plain log is the mark."""
    write(tmp_path, *overnight())
    mark_unattended(tmp_path, DAY1)
    rebuild_day(tmp_path, DAY1.isoformat())
    (tmp_path / f"events_{DAY1}.jsonl.gz.tmp").write_bytes(b"half")  # killed while writing
    assert open_days(tmp_path, DAY2.isoformat()) == [DAY1.isoformat()]
    compress_day(tmp_path, DAY1.isoformat())
    assert open_days(tmp_path, DAY2.isoformat()) == []
    assert not list(tmp_path.glob("*.tmp"))


def test_a_day_that_cannot_be_closed_is_told_and_kept(tmp_path):
    write(tmp_path, *overnight())
    mark_unattended(tmp_path, DAY1)

    async def broken(work, *args):
        if work is rebuild_day:
            raise ValueError("secret detail")
        return work(*args)

    clock, box = Clock(MIDNIGHT + 3600 * S), Box()
    watch = make(tmp_path, clock, box, run_work=broken)
    asyncio.run(running(watch, RawLog(tmp_path, clock), lambda: bool(box.sent)))
    assert f"Day {DAY1} could not be closed (ValueError)" in box.sent[0][1]
    assert "secret" not in box.sent[0][1]
    assert log_file(tmp_path, DAY1).suffix == ".jsonl"


def test_a_day_that_is_not_compressed_is_told_with_its_summary_once(tmp_path):
    write(tmp_path, *overnight())
    mark_unattended(tmp_path, DAY1)

    async def disk_full(work, *args):
        if work is compress_day:
            raise CompressError("no space")
        return work(*args)

    watch = make(tmp_path, Clock(MIDNIGHT + 3600 * S), Box(), second=SECOND, run_work=disk_full)

    async def two_nights():
        for _ in range(2):
            await watch.close_days(RawLog(tmp_path, watch.clock))

    asyncio.run(two_nights())
    texts = [n.text for n in watch.notices.pending]
    assert sum("1 trade closed" in x for x in texts) == 2  # to each of the two, once
    assert sum("was not compressed" in x for x in texts) == 2  # every night


def test_the_days_of_one_server_are_closed_in_turn(tmp_path):
    """D131: the fourth trader waits three steps, after midnight and at a start."""
    turn = CLOSE_AFTER_MS + 3 * CLOSE_STEP_MS
    write(tmp_path, *overnight())
    mark_unattended(tmp_path, DAY1)
    clock, box = Clock(MIDNIGHT - 3600 * S), Box()
    watch = make(tmp_path, clock, box, place=3)
    assert watch.close_at == clock.t + 3 * CLOSE_STEP_MS  # what a restart left open
    watch.close_at = watch._night(clock.t)
    assert watch.close_at == MIDNIGHT + turn

    async def go():
        log = RawLog(tmp_path, clock)
        task = asyncio.create_task(watch.run(log))
        clock.t = MIDNIGHT + turn - 1
        watch.on_frame({})  # the stream is up
        await asyncio.sleep(0.1)
        assert box.sent == [] and log_file(tmp_path, DAY1).suffix == ".jsonl"
        clock.t += 1
        await wait_for(lambda: bool(box.sent))
        assert watch.close_at == MIDNIGHT + 24 * 3600 * S + turn
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        log.close()

    asyncio.run(go())


def test_a_start_shortly_before_midnight_does_not_close_the_day_early(tmp_path):
    """The turn would come right after midnight, before the late frames are written."""
    clock = Clock(MIDNIGHT - 30 * S)
    assert make(tmp_path, clock, Box(), place=3).close_at == (
        MIDNIGHT + CLOSE_AFTER_MS + 3 * CLOSE_STEP_MS
    )
    assert make(tmp_path, clock, Box()).close_at == clock.t  # the first one looks at once


def test_the_work_runs_in_a_process_of_its_own(tmp_path):
    write(tmp_path, *overnight())
    lines, notes = asyncio.run(in_process(rebuild_day, tmp_path, DAY1.isoformat()))
    assert lines[0].startswith(f"day {DAY1}") and notes == []


def test_day_without_a_frame_since_midnight_leaves_the_old_file(tmp_path):
    """Offline over midnight: the old log is closed before it is compressed."""
    clock = Clock(MIDNIGHT - 60 * S)
    log = RawLog(tmp_path, clock)
    log.meta("unattended")
    log.keep("unattended")
    clock.t = MIDNIGHT + CLOSE_AFTER_MS
    box = Box()
    asyncio.run(running(make(tmp_path, clock, box), log, lambda: bool(box.sent)))
    log.meta("later")
    log.close()
    assert "no trades" in box.sent[0][1]  # the summary comes on a day without trades too
    old = [r["frame"]["type"] for r in read_log(log_file(tmp_path, DAY1))]
    new = [r["frame"]["type"] for r in read_log(log_file(tmp_path, DAY2))]
    assert old == ["unattended", "rotate"]
    assert new == ["rotate", "unattended", "midnight", "later"]


# --------------------------------------------------------------------------- trouble


def test_silence_is_told_once_and_so_is_the_return(tmp_path):
    clock, box = Clock(T0), Box()
    watch = make(tmp_path, clock, box)
    watch.close_at = T0 + 10**12

    async def go():
        sender = asyncio.create_task(watch.notices.run())
        clock.t += 299 * S
        watch.check_stream()
        assert watch.notices.pending == []
        clock.t += 1 * S
        watch.check_stream()
        watch.check_stream()
        await wait_for(lambda: len(box.sent) == 1)
        clock.t += 600 * S
        watch.on_frame({})
        watch.on_frame({})
        await wait_for(lambda: len(box.sent) == 2)
        sender.cancel()

    asyncio.run(go())
    down, back = (text for _, text in box.sent)
    assert "No connection to the account stream since" in down
    assert "back after 15 min" in back


def test_the_supervisor_is_told_whether_the_stream_is_up(tmp_path):
    """The two lines of the worker contract (D132), said once at each change."""
    from blackbox.site.workers import STREAM

    clock, lines = Clock(T0), []
    watch = make(tmp_path, clock, Box(), lines)

    def said() -> list[tuple[str, str | None]]:
        found = [(x, STREAM.search(x)) for x in lines]
        lines.clear()
        return [(x, m.group(1)) for x, m in found if m]

    watch.check_stream()
    assert said() == []  # nothing came yet: not up, and not 5 minutes
    watch.on_frame({})
    watch.on_frame({})
    assert said() == [("account stream: up", None)]
    clock.t += 300 * S
    watch.check_stream()
    watch.check_stream()
    assert said() == [(f"account stream: down since {T0}", str(T0))]
    watch.on_frame({})
    assert said() == [("account stream: up", None)]


def test_whole_connection_down_gives_one_message_afterwards(tmp_path):
    """Telegram is unreachable too: the trader gets one message once the line is back."""
    clock, box = Clock(T0), Box()
    box.up = False
    watch = make(tmp_path, clock, box)

    async def go():
        sender = asyncio.create_task(watch.notices.run())
        clock.t += 400 * S
        watch.check_stream()
        await wait_for(lambda: box.tries >= 2)
        # between two tries: the message is not being sent right now
        await wait_for(lambda: not watch.notices.pending[0].sending)
        box.up = True
        watch.on_frame({})
        await wait_for(lambda: bool(box.sent))
        await asyncio.sleep(0.1)
        sender.cancel()

    asyncio.run(go())
    (only,) = box.sent
    assert "There was no connection to the account stream from" in only[1]
    assert watch.notices.pending == []


def test_one_recipient_that_fails_does_not_hold_the_other(tmp_path):
    class Half(Box):
        def deliver(self, chat_id, text):
            return chat_id == SECOND and super().deliver(chat_id, text)

    box, now = Half(), [0.0]
    notices = Notices(
        Telegram(box, CHAT, SECOND, True, True),
        status=lambda _: None,
        retry_sec=0.01,
        clock=lambda: now[0],
    )

    async def go():
        sender = asyncio.create_task(notices.run())
        notices.add(CHAT, "a")
        notices.add(SECOND, "b")
        await wait_for(lambda: bool(box.sent))
        assert len(notices.pending) == 1
        now[0] = 25 * 3600.0  # given up after a day
        await wait_for(lambda: not notices.pending)
        sender.cancel()

    asyncio.run(go())
    assert box.sent == [(SECOND, "b")]


# --------------------------------------------------------------------------- inside `record`


def test_record_runs_through_midnight_unattended(tmp_path, monkeypatch):
    """The whole of it: a day ends while recording, the rules of the new day come into force, the
    old day is closed, recording goes on. The account that holds a position is read once (D168)."""
    monkeypatch.setattr("blackbox.risk_poll.AFTER_MIDNIGHT_S", 0.05)
    toml = tmp_path / "alerts.toml"
    toml.write_text("[rules.no_stop]\nalert_sec = 60\n", encoding="utf-8")
    data = tmp_path / "data"
    clock, box, statuses = Clock(MIDNIGHT - 60 * S), Box(), []

    async def account_script(ws, n):
        await handshake(ws)
        for record_ in overnight()[3:5]:  # a position opened before midnight, with its stop
            await ws.send(json.dumps(record_["frame"]))
        position = {"type": "position", "account_id": "acc_1", "event": "opened", "time": clock.t}
        await ws.send(frame(position))
        while True:
            await ws.send(frame({"type": "heartbeat", "time": clock.t}))
            await asyncio.sleep(0.02)

    async def go():
        watch = make(data, clock, box, statuses)
        settings, lock = lock_for_day(load(toml), data / f"events_{DAY1}.jsonl")
        live = LiveAlerts(
            settings, data, status=statuses.append, clock=clock, lock_record=lock,
            telegram=watch.telegram,
        )  # fmt: skip
        live.day_settings = partial(_settings_of_new_day, str(toml), None, data, watch)
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    record(
                        env="sandbox", api_key=FAKE_KEY, data_dir=data, markets=[],
                        endpoints=Endpoints(account.url, "ws://unused", rest.url),
                        status=statuses.append, sleep=no_sleep, alerts=live,
                        unattended=watch, clock=clock,
                    )
                )  # fmt: skip
                await wait_for(lambda: live.session.builder.batch)
                clock.t += 5 * S  # the next heartbeat carries a later time
                await wait_for(lambda: live.session.builder.trades and live.session.engine.now)
                # looser: waits for the new day
                toml.write_text("[rules.no_stop]\nalert_sec = 90\n", encoding="utf-8")
                clock.t = MIDNIGHT + 10 * S
                await wait_for(lambda: any("settings of" in s for s in statuses))
                clock.t = MIDNIGHT + CLOSE_AFTER_MS + S
                await wait_for(lambda: any("day summary" in t for _, t in box.sent))
                await wait_for(lambda: log_file(data, DAY1).suffix == ".gz")
                before = log_file(data, DAY2).stat().st_size
                await wait_for(lambda: log_file(data, DAY2).stat().st_size > before)
                await stop(task)
        assert not live.failed
        return [r["path"] for r in rest.requests]

    paths = asyncio.run(go())
    assert paths.count("/v1/accounts/acc_1") == 1 and "/v1/accounts" in paths
    assert "1 still open" in box.sent[0][1]

    old, new = (list(read_log(log_file(data, d))) for d in (DAY1, DAY2))
    assert last_lock(old)["effective"]["rules"]["no_stop"]["params"]["alert_sec"] == 60
    now = last_lock(new)
    assert now["effective"]["rules"]["no_stop"]["params"]["alert_sec"] == 90
    assert now["first"] is True and now["changes"] == []
    assert len(metas(new, "unattended")) == 1
    # a restart on the new day is locked against the new day's settings
    toml.write_text("[rules.no_stop]\nalert_sec = 120\n", encoding="utf-8")
    settings, _ = lock_for_day(load(toml), log_file(data, DAY2))
    assert {s.name: s for s in settings.rules}["no_stop"].settings["alert_sec"] == 90


def test_entry_in_the_first_second_of_the_day_is_judged_by_its_settings(tmp_path):
    """The entry comes before the clock was looked at: the new settings are read first."""
    old, new = (parse({"rules": {"no_stop": {"alert_sec": sec}}}) for sec in (60, 90))
    clock = Clock(T0 + NIGHT - 60 * S)
    log = RawLog(tmp_path, clock)
    live = LiveAlerts(old, tmp_path, status=lambda _: None, clock=clock)
    live.day_settings = lambda day: settings_for_new_day(new, log_file(tmp_path, day))
    live.on_settings = lambda record_: log.meta("alert_settings", **record_)
    log.listener = live.on_record

    def arrive(rec):
        f = rec["frame"]
        clock.t = int(f["events"][0]["time"] if "events" in f else f["time"])
        log.write_obj(rec["src"], f)

    arrive(heartbeat(NIGHT - 60 * S))
    arrive(fill(1, NIGHT + 200, "a1", "buy", 1.0, 100.0, "long", 1.0))
    arrive(heartbeat(NIGHT + 15 * S))
    log.close()
    assert not live.failed
    (day,) = live.session.engine.days.values()
    assert {r.name: r.p["alert_sec"] for r in day.rules if r.name == "no_stop"} == {"no_stop": 90}
    assert last_lock(read_log(log_file(tmp_path, DAY2)))["first"] is True
    live.close()


def test_broken_settings_at_midnight_keep_the_rules(tmp_path, capsys):
    toml = tmp_path / "alerts.toml"
    toml.write_text("[rules.no_stop\n", encoding="utf-8")
    box = Box()
    watch = make(tmp_path, Clock(T0), box)
    assert _settings_of_new_day(str(toml), None, tmp_path, watch, DAY2.isoformat()) is None
    assert "rules of the day before stay in force" in watch.notices.pending[0].text


def test_prices_refused_is_told(tmp_path):
    async def account_script(ws, n):
        await handshake(ws)
        await idle(ws)

    async def market_script(ws, n):
        await ws.close(4001, "invalid key")

    from blackbox.market_stream import parse_market

    box = Box()

    async def go():
        watch = make(tmp_path, Clock(T0), box)
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account, FakeWs(market_script) as market:
                task = asyncio.create_task(
                    record(
                        env="sandbox", api_key=FAKE_KEY, data_dir=tmp_path,
                        markets=[parse_market("binance:BTCUSDT")],
                        endpoints=Endpoints(account.url, market.url, rest.url),
                        status=lambda _: None, sleep=no_sleep, unattended=watch,
                    )
                )  # fmt: skip
                await wait_for(lambda: bool(box.sent))
                await stop(task)

    asyncio.run(go())
    assert "prices are no longer recorded" in box.sent[0][1]


def test_stopping_is_no_price_trouble(tmp_path):
    async def script(ws, n):
        await handshake(ws)
        await idle(ws)

    from blackbox.market_stream import parse_market

    box, statuses = Box(), []

    async def go():
        watch = make(tmp_path, Clock(T0), box, statuses)
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(script) as account, FakeWs(idle_market) as market:
                task = asyncio.create_task(
                    record(
                        env="sandbox", api_key=FAKE_KEY, data_dir=tmp_path,
                        markets=[parse_market("binance:BTCUSDT")],
                        endpoints=Endpoints(account.url, market.url, rest.url),
                        status=statuses.append, sleep=no_sleep, unattended=watch,
                    )
                )  # fmt: skip
                await wait_for(lambda: "market data: connected" in statuses)
                await stop(task)
        return watch

    async def idle_market(ws, n):
        await idle(ws)

    watch = asyncio.run(go())
    assert box.sent == [] and watch.notices.pending == []


def test_command_line(tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        main(["record", "--unattended", "--no-rebuild"])
    assert "does not go with" in capsys.readouterr().err
    out = subprocess.run(
        [sys.executable, "-m", "blackbox", "record", "--help"], capture_output=True, text=True
    )
    assert "--unattended" in out.stdout


def test_status_counts_open_trades_also_from_the_day_before(tmp_path, monkeypatch, capsys):
    write(tmp_path, *overnight()[:8])  # trade 2 open over midnight, no fill of it on day 2 yet
    mark_unattended(tmp_path, DAY1)
    monkeypatch.setenv("FP_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("time.time", lambda: (MIDNIGHT + 30 * S) / 1000)
    assert main(["status"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert f"today {DAY2}: log" in out[1] and "last account frame" in out[1]
    assert out[2:] == ["open trades: 1", f"days not closed: {DAY1}"]


def test_status_without_a_log(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FP_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert main(["status"]) == 0
    assert capsys.readouterr().out.splitlines()[2:] == ["open trades: 0", "days not closed: none"]


def test_an_error_of_the_work_comes_back_as_it_was_raised():
    with pytest.raises(ValueError, match="invalid literal"):
        asyncio.run(in_process(int, "not a number"))


def test_stopped_work_is_over_when_the_recorder_goes_on(monkeypatch):
    started, start = [], asyncio.create_subprocess_exec

    async def watched(*args, **kw):
        started.append(await start(*args, **kw))
        return started[-1]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", watched)

    async def go():
        task = asyncio.create_task(in_process(time.sleep, 60))
        await wait_for(lambda: bool(started), 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert started[0].returncode is not None

    asyncio.run(go())


def test_what_the_work_prints_does_not_spoil_its_answer(capfd):
    assert asyncio.run(in_process(print, "a line from the work")) is None
    assert "a line from the work" in capfd.readouterr().err


def test_no_helper_process_stays_after_the_work():
    """multiprocessing kept a resource tracker of about 15 MB beside every recorder (D74)."""
    import multiprocessing
    from multiprocessing import resource_tracker

    assert asyncio.run(in_process(len, "abc")) == 3
    assert multiprocessing.active_children() == []
    assert resource_tracker._resource_tracker._pid is None

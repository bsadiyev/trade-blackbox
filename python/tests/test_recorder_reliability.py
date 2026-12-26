"""The recorder goes on, and its log and alert file stay whole, when something around it does not
behave: a server that repeats itself, the PC clock set back, an unreadable line, two writers."""

from __future__ import annotations

import asyncio
import json
import math
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fakes import FAKE_KEY
from test_live_alerts import S, arrived, make
from test_marked_day import BEFORE, DAY, rules, yesterday
from test_midnight import DAY1, DAY2, NIGHT, overnight, write
from test_rebuild import T0, fill, heartbeat

from blackbox.account_stream import AccountStream
from blackbox.alerts.lock import lock_for_day
from blackbox.alerts.params import SettingsError
from blackbox.alerts.settings import parse
from blackbox.alerts.signals import SOUNDS
from blackbox.app import App, Console, Recorder
from blackbox.appstore import AppStore
from blackbox.config import ConfigError, load_config
from blackbox.files import write_whole
from blackbox.logfiles import compress_log, log_file, packed_path, part_path, price_parts
from blackbox.prices import Prices
from blackbox.rawlog import RawLog
from blackbox.rebuild import _Builder, read_log, rebuild
from blackbox.reconnect import Backoff, scrub
from blackbox.rest import RestReader
from blackbox.unattended import Notices

# ---- the key


@pytest.mark.parametrize("bad", ["\n", " ", "\u0435", "\x7f"])
def test_a_key_that_cannot_be_a_header_is_refused_without_showing_it(bad):
    key = FAKE_KEY[:12] + bad + FAKE_KEY[12:]
    with pytest.raises(ConfigError) as err:
        load_config({"FP_ENV": "sandbox", "FP_API_KEY": key})
    assert FAKE_KEY[:12] not in str(err.value) and FAKE_KEY[12:] not in str(err.value)


def test_the_text_of_an_error_never_carries_the_key(tmp_path):
    headers = {"Authorization": f"Bearer {FAKE_KEY}"}
    assert scrub(f"bad header 'Bearer {FAKE_KEY}'", headers) == "bad header 'Bearer ***'"
    log = RawLog(tmp_path, clock=lambda: T0)
    # a key past the check of the settings: the HTTP library quotes the header it refuses
    rest = RestReader("http://127.0.0.1:9", FAKE_KEY + "\n", log)

    async def read():
        await rest.get("/accounts")
        await rest.aclose()

    asyncio.run(read())
    log.close()
    text = log_file(tmp_path, DAY1).read_text(encoding="utf-8")
    assert '"error"' in text and FAKE_KEY not in text


# ---- reconnecting


def test_the_wait_between_tries_never_overflows():
    backoff = Backoff()
    backoff.attempt = 5000
    assert backoff.next_delay() <= 30


def test_a_server_that_closes_after_every_hello_is_not_hammered(tmp_path):
    said = []
    stream = AccountStream("ws://x", FAKE_KEY, RawLog(tmp_path), status=said.append)

    def connection(*frames, code):
        stream._got_hello = False
        for frame in frames:
            stream._handle(frame)
        return stream._decide(code, None)[1]

    hello = {"type": "hello", "stream_id": "s"}
    whole = (hello, {"type": "snapshot_end", "seq": 1})
    assert connection(*whole, code=1012) == 0  # a restart of the server: back at once
    delays = [connection(hello, code=1012) for _ in range(6)]
    assert all(d > 0 for d in delays) and delays[-1] >= 15
    failed = [connection(hello, code=1011) for _ in range(3)]
    assert min(failed) >= 15  # the hello before a failed snapshot does not start it over
    assert connection(*whole, code=1012) == 0
    stream.backoff.attempt = 4
    assert connection({**hello, "resumed": True}, code=4008) == 0


def test_a_failing_observer_does_not_end_the_stream(tmp_path):
    def broken(_frame):
        raise RuntimeError("private text")

    said = []
    stream = AccountStream("ws://x", "k", RawLog(tmp_path), on_frame=broken, status=said.append)
    stream._handle({"type": "heartbeat", "time": T0})
    assert stream.state.heard == T0
    assert said == ["account stream: an observer failed (RuntimeError)"]


# ---- the files


def test_a_closed_day_is_not_opened_again_when_the_clock_goes_back(tmp_path):
    write(tmp_path, *overnight()[:4])
    log = RawLog(tmp_path, clock=lambda: T0)
    log.write_obj("meta", {"type": "a"}, recv_ms=T0 + NIGHT + 10)
    compress_log(log_file(tmp_path, DAY1))
    before = packed_path(tmp_path / f"events_{DAY1}.jsonl").read_bytes()
    log.write_obj("meta", {"type": "b"}, recv_ms=T0 + NIGHT - 5)
    log.write_obj("market", {"op": "events", "events": []}, recv_ms=T0 + NIGHT - 4)
    log.write_obj("meta", {"type": "c"}, recv_ms=T0 + NIGHT + 20)
    log.close()
    assert not (tmp_path / f"events_{DAY1}.jsonl").exists()
    assert packed_path(tmp_path / f"events_{DAY1}.jsonl").read_bytes() == before
    kinds = [r["frame"].get("type") for r in read_log(log_file(tmp_path, DAY2), market=False)]
    assert [k for k in kinds if k in ("a", "b", "c")] == ["a", "b", "c"]


def test_price_files_past_ninety_nine_are_read(tmp_path):
    log = tmp_path / f"events_{DAY1}.jsonl"
    for part in (7, 99, 100):
        part_path(log, part).parent.mkdir(exist_ok=True)
        part_path(log, part).write_text("")
    assert [n for n, _ in price_parts(log)] == [7, 99, 100]


def test_two_writers_of_one_file_leave_one_whole_text(tmp_path):
    path = tmp_path / "x.json"
    texts = [str(n) * 20_000 for n in range(6)]
    errors = []

    def writer(text):
        for _ in range(10):
            try:
                write_whole(path, text)
            except PermissionError:  # Windows: replaced by the other writer this very moment
                pass
            except Exception as exc:
                errors.append(exc)

    threads = [threading.Thread(target=writer, args=(t,)) for t in texts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and path.read_text() in texts
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


# ---- the alerts


def test_a_late_row_after_midnight_keeps_the_day_before(tmp_path):
    live, _ = make(tmp_path)
    first, second = DAY1.isoformat(), DAY2.isoformat()
    live._file(first).write('{"type": "alert", "n": 1}\n')
    live._file(second)
    live._file(first).write('{"type": "alert", "n": 2}\n')
    live.close()
    rows = (tmp_path / f"alerts_{first}.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(r).get("n") for r in rows] == [None, 1, 2]


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, 10**400])
def test_a_limit_is_a_finite_number(value):
    with pytest.raises(SettingsError):
        parse({"rules": {"d": {"template": "daily_limit", "count": "loss_usd", "max": value}}})


def test_a_sound_file_with_an_impossible_path_is_a_wrong_setting():
    for path in ("x" * 5000 + ".wav", "a\0b.wav"):
        with pytest.raises(SettingsError):
            parse({"sound": {SOUNDS[0]: path}, "rules": {}})


def test_one_unreadable_line_does_not_release_the_day_after_violations(tmp_path):
    yesterday(tmp_path, ["no_stop"] * 3)
    path = tmp_path / f"alerts_{BEFORE}.jsonl"
    with open(path, "ab") as fh:
        fh.write(b'{"type": "settings", "rules": {"cut\xff\n')
    effective, _ = lock_for_day(rules(enabled=False), tmp_path / f"events_{DAY}.jsonl")
    held = next(s for s in effective.rules if s.name == "after_violations")
    assert held.settings["enabled"]


# ---- the trades


def test_a_copy_of_the_model_knows_the_trades_held_over_midnight():
    builder = _Builder()
    for rec in [
        fill(1, NIGHT - 60 * S, "a", "buy", 1.0, 100.0, "long", 1.0),
        {"recv_ms": T0 + NIGHT, "src": "meta", "frame": _rotate()},
        heartbeat(NIGHT + 1 * S),
    ]:
        builder.feed(rec)
    copy = builder.snapshot()
    copy.feed(fill(2, NIGHT + 5 * S, "b", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0))
    assert [t.no for t in copy.finish().trades] == [1]
    assert builder.trades == []


def _rotate() -> dict:
    return {"type": "rotate", "from_day": DAY1.isoformat(), "to_day": DAY2.isoformat()}


def test_a_fill_of_nothing_changes_nothing():
    whole = [
        fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0),
        fill(3, 9 * S, "b", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
    ]
    empty = fill(2, 10 * S, "c", "buy", 0.0, 100.0, "flat", 0.0)
    trades = rebuild([*whole, empty, heartbeat(20 * S)]).trades
    assert len(trades) == 1 and trades[0].exit_time is not None


@pytest.mark.parametrize("path", ["/v1/fills?account_id=a&limit=100", "/fills?account_id=a"])
def test_fills_read_with_or_without_v1_are_used(path):
    builder = _Builder()
    item = {"id": "f1"}
    frame = {"method": "GET", "path": path, "status": 200, "body": {"data": [item]}}
    builder.feed({"recv_ms": T0, "src": "rest", "frame": frame})
    assert builder.rest_fills == {"f1": item}


def test_the_price_model_lets_the_trades_of_yesterday_go(tmp_path):
    stream = SimpleNamespace(want=lambda *a, **k: None)
    prices = Prices(tmp_path, stream, status=lambda _m: None, clock=lambda: T0 + NIGHT + 9 * S)
    prices.builder = _Builder(keep_ticks=False)
    for rec in [
        arrived(fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)),
        arrived(fill(2, 5 * S, "b", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0)),
        arrived(fill(3, 9 * S, "c", "buy", 1.0, 100.0, "long", 1.0)),
        {"recv_ms": T0 + NIGHT, "src": "meta", "frame": _rotate()},
        {"recv_ms": T0 + NIGHT, "src": "meta", "frame": _rotate()},
        arrived(heartbeat(NIGHT + 1 * S)),
    ]:
        prices.on_record(rec)
    prices.builder.flush()
    assert prices.builder.trades == [] and len(prices.builder.open) == 1
    prices.on_record(arrived(fill(4, NIGHT + 2 * S, "d", "sell", 1.0, 99.0, "flat", 0.0, pnl=-1.0)))
    prices.builder.flush()
    assert len(prices._traded(T0 + NIGHT + 9 * S)) == 1  # closed today: recorded until midnight


# ---- messages, the PC program


def test_a_message_that_fails_oddly_does_not_stop_the_next_ones():
    sent, said = [], []

    def deliver(chat_id, text):
        if text == "bad":
            raise RuntimeError("private text")
        sent.append(text)
        return True

    async def main():
        telegram = SimpleNamespace(outbox=SimpleNamespace(deliver=deliver), chat_id="1")
        notices = Notices(telegram, status=said.append, retry_sec=60)
        task = asyncio.create_task(notices.run())
        notices.add("1", "bad")
        notices.add("1", "good")
        while not sent:
            await asyncio.sleep(0.01)
        assert not task.done()
        task.cancel()

    asyncio.run(asyncio.wait_for(main(), 10))
    assert sent == ["good"] and said == ["telegram: message not sent (RuntimeError)"]


@pytest.mark.parametrize("markets", ["binance:BTCUSDT", {"a": 1}, [1], None])
def test_the_markets_of_the_setup_are_a_list_of_names(tmp_path, markets):
    store = AppStore(tmp_path)
    app = App(store, Console(), recorder=Recorder(store, run=lambda *a: 0))
    assert app.save_setup({"markets": markets}) == (
        False,
        "markets must be a list of provider:SYMBOL",
    )


def test_days_used_here_follow_each_other():
    assert DAY2 - DAY1 == timedelta(days=1)

"""A position held for many days (D177): followed however long, said when it cannot be, and what
happens to it makes no later session longer."""

from __future__ import annotations

from datetime import timedelta

import pytest
from test_midnight import DAY1, NIGHT, S
from test_over_midnight import RULES, M, add, held, new, out, rules, when
from test_rebuild import T0, fill, heartbeat, hello_rec, stop_order, tick

from blackbox.alerts import replay
from blackbox.alerts.held import held_before
from blackbox.alerts.live import LiveAlerts, read_alert_rows
from blackbox.alerts.lock import lock_for_day, settings_for_new_day
from blackbox.days import trading_day_start_ms
from blackbox.logfiles import log_file
from blackbox.rawlog import RawLog
from blackbox.rebuild import MAX_DAYS_BACK, builder_for, logs_before, read_log, rebuild_log
from blackbox.sessions import sessions_before
from blackbox.view import day_view

LONG = MAX_DAYS_BACK + 3


def day(n: int):
    return DAY1 + timedelta(days=n)


def begin(n: int) -> int:
    """Midnight at the start of day `n`, in ms after T0."""
    return trading_day_start_ms(day(n)) - T0


def quiet(days: int) -> list[dict]:
    """The position of `held`, and a price before every midnight."""
    records = held()
    for n in range(2, days + 1):
        records += [tick(begin(n) - 2 * S, 100.0 + n), heartbeat(begin(n) - S)]
        records.append(heartbeat(begin(n) + S))
    return records


def record(folder, records, settings, start=()) -> None:
    """A recorder with its alerts that runs through every midnight."""
    now = [T0]
    log = RawLog(folder, clock=lambda: now[0])
    effective, change = lock_for_day(settings, folder / f"events_{DAY1}.jsonl")
    live = LiveAlerts(
        effective, folder, status=lambda _: None, clock=lambda: now[0], lock_record=change
    )

    def put(row: dict) -> None:
        log.meta("alert_settings", **row)
        log.keep("alert_settings", effective=row["effective"], first=False, changes=[])

    live.day_settings = lambda d: settings_for_new_day(settings, folder / f"events_{d}.jsonl")
    live.on_settings = put
    log.listener = live.on_record
    log.meta("start")
    put(live.lock_record)
    for frame in start:
        log.write_obj("account", frame)
    for rec in sorted(records, key=when):
        now[0] = when(rec)
        live.tick()
        log.write_obj(rec["src"], rec["frame"])
    live.close()
    log.close()
    assert not live.failed


def told(folder, n: int, settings) -> list[tuple]:
    """The alerts of day `n`: the same live and in a replay of its log."""
    path = log_file(folder, day(n))
    file = folder / f"alerts_{day(n)}.jsonl"
    rows = read_alert_rows(file) if file.is_file() else []
    live = [(r["code"], r["trade_no"]) for r in rows if r["type"] == "alert"]
    again = replay(
        read_log(path), settings, before=held_before(path, settings),
        sessions=sessions_before(folder, day(n).isoformat()),
    )  # fmt: skip
    assert [(a.code, a.trade_no) for a in again] == live
    return live


def view(folder, n: int, at: int) -> dict:
    path = log_file(folder, day(n))
    return day_view(
        read_log(path), day(n).isoformat(), pc_now_ms=T0 + at, alerts=RULES | {"feed": []},
        builder=builder_for(path),
    )  # fmt: skip


def test_a_position_is_followed_however_long_it_is_held(tmp_path):
    end = begin(LONG)
    records = [*quiet(LONG), add(end + M, 111.0), out(end + 2 * M, 108.0, 2.0),
               heartbeat(end + 3 * M)]  # fmt: skip
    settings = rules(size_increase={})
    record(tmp_path, records, settings)
    path = log_file(tmp_path, day(LONG))
    assert len(logs_before(path)) == LONG
    (trade,) = rebuild_log(path).trades
    assert trade.entry_known and trade.day_base == pytest.approx(LONG)
    assert told(tmp_path, LONG, settings) == [("size_increase", 1)]
    seen = view(tmp_path, LONG - 1, begin(LONG - 1) + M)
    assert [p["symbol"] for p in seen["positions"]] == ["X"] and seen["unfollowed"] == []


def test_a_position_first_seen_without_its_entry_stays_on_the_screen(tmp_path):
    """Recording began while it was open: no earlier log says more, and it was gone after
    midnight."""
    beats = [heartbeat(begin(n) + at) for n in (1, 2, 3) for at in (-S, S)]
    seen_first = fill(4, 0, "b3", "buy", 1.0, 104.0, "long", 2.0, fee=0.0)
    record(tmp_path, [seen_first, *beats], rules())
    assert len(logs_before(log_file(tmp_path, day(3)))) == 3
    seen = view(tmp_path, 3, begin(3) + M)
    assert [p["symbol"] for p in seen["positions"]] == ["X"] and seen["unfollowed"] == []


def test_a_snapshot_that_says_too_little_is_no_trade_and_is_said(tmp_path):
    position = {"market_id": "p|X", "symbol": "X", "side": "long", "size": 1.0}
    start = [
        hello_rec(0)["frame"],
        {"type": "snapshot", "account_id": "acc_1", "positions": [position], "orders": [],
         "seq": 1},
        {"type": "snapshot_end", "seq": 2, "time": T0, "accounts": 1},
    ]  # fmt: skip
    beats = [heartbeat(begin(n) + at) for n in (1, 2) for at in (-S, S)]
    record(tmp_path, beats, rules(), start)
    seen = view(tmp_path, 2, begin(2) + M)
    assert seen["positions"] == [] and [p["symbol"] for p in seen["unfollowed"]] == ["X"]


@pytest.mark.parametrize("told_again", ["fill", "exit", "snapshot"])
def test_a_position_whose_entry_is_not_here_is_said(tmp_path, told_again):
    record(tmp_path, [*quiet(2), heartbeat(begin(2) + M)], rules())
    for n in (0, 1):
        log_file(tmp_path, day(n)).unlink()
    seen = view(tmp_path, 2, begin(2) + M)
    assert [(p["symbol"], p["account"]) for p in seen["unfollowed"]] == [("X", 1)]
    signal = seen["session"]["signal"]
    assert (signal["level"], signal["phrase"]) == (
        "pause", "A position from an earlier day is not followed.",
    )  # fmt: skip
    (tile,) = seen["session"]["accounts"]
    assert (tile["state"], tile["lines"][0]) == ("Not followed", "position open")

    builder = builder_for(log_file(tmp_path, day(2)))
    for rec in read_log(log_file(tmp_path, day(2))):
        builder.feed(rec)
    assert builder.unfollowed == {("acc_1", "p|X")}
    at = begin(2) + 2 * M
    more = {
        "fill": [fill(4, at, "b3", "buy", 1.0, 104.0, "long", 2.0)],
        "exit": [out(at, 104.0)],
        "snapshot": [hello_rec(at), {"src": "account", "frame": {
            "type": "snapshot", "account_id": "acc_1", "positions": [], "orders": [], "seq": 1}}],
    }[told_again]  # fmt: skip
    for rec in more:
        builder.feed(rec)
    builder.flush()
    assert builder.unfollowed == set()


DEADLINE = {"session_deadline": {"minutes": 120}}


@pytest.mark.parametrize("what", ["add", "part", "stop"])
def test_what_happens_to_an_old_position_makes_no_session_longer(tmp_path, what):
    """D93: a position held for days does not hold every later day. A session of day 2 with a
    trade of its own; the old position is changed in it; the first entry of day 3 is a new
    session."""
    at = begin(2) + 30 * M
    change = {
        "add": add(at, 111.0),
        "part": fill(4, at, "b3", "sell", 0.4, 111.0, "long", 0.6, pnl=4.4, fee=0.0),
        "stop": stop_order(4, at, "s2", "sell", 1.0, 95.0),
    }[what]
    records = [
        *quiet(3), *new(begin(2) + 10 * M, "c"), change, *new(begin(3) + 10 * M, "d"),
        heartbeat(begin(3) + 20 * M),
    ]  # fmt: skip
    settings = rules(**DEADLINE)
    record(tmp_path, records, settings)
    assert "entry_after_deadline" not in [code for code, _ in told(tmp_path, 3, settings)]


def test_a_position_of_the_session_still_holds_the_next_day(tmp_path):
    """As agreed in D93: only over one midnight."""
    noon = NIGHT - 12 * 60 * M
    records = [
        fill(1, noon, "b1", "buy", 1.0, 100.0, "long", 1.0, fee=0.0),
        stop_order(2, noon, "s1", "sell", 1.0, 90.0), heartbeat(noon + 180 * M),
        *[r for r in quiet(2) if "fill" not in r["frame"] and "order" not in r["frame"]],
        *new(begin(1) + 900 * M, "c"), *new(begin(2) + 900 * M, "d"),
        heartbeat(begin(2) + 901 * M),
    ]  # fmt: skip
    settings = rules(**DEADLINE)
    record(tmp_path, records, settings)
    assert "entry_after_deadline" in [code for code, _ in told(tmp_path, 1, settings)]
    assert "entry_after_deadline" not in [code for code, _ in told(tmp_path, 2, settings)]

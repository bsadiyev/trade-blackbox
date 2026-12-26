"""Stage H2 part A (D62): compressed logs, and a trade open across New York midnight."""

from __future__ import annotations

import csv
import gzip
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from test_rebuild import T0, closed, fill, heartbeat, stop_order, tick

from blackbox.__main__ import main
from blackbox.alerts import parse, replay
from blackbox.alerts.live import LiveAlerts
from blackbox.alerts.plan import first_entry_ms
from blackbox.chronology import day_ends
from blackbox.dashboard import LogTail, write_report
from blackbox.days import trading_day, trading_day_start_ms
from blackbox.logfiles import CompressError, compress_log, log_file, packed_path
from blackbox.rawlog import RawLog
from blackbox.rebuild import builder_for, logs_before, read_log, rebuild, rebuild_log, trade_row
from blackbox.sessions import sessions_before
from blackbox.view import day_view

FIXTURES = Path(__file__).parent / "fixtures"
DAY1 = trading_day(T0)
DAY2, DAY3 = DAY1 + timedelta(days=1), DAY1 + timedelta(days=2)
NIGHT = trading_day_start_ms(DAY2) - T0  # ms after T0
NIGHT2 = trading_day_start_ms(DAY3) - T0
S = 1000


def write(folder: Path, *records: dict, restart_at: int | None = None) -> None:
    """The records through the real `RawLog`, so the files rotate as they do in `record`.
    Each record arrives at its own server time. `restart_at`: the recorder stops and starts."""

    def at(rec: dict) -> int:
        f = rec["frame"]
        t = f["events"][0]["time"] if "events" in f else f["time"]
        return int(t)

    log = RawLog(folder, clock=lambda: T0)
    for rec in records:
        if restart_at is not None and at(rec) >= T0 + restart_at:
            log.close()
            log = RawLog(folder, clock=lambda: T0)
            log.write_obj("meta", {"type": "start"}, recv_ms=T0 + restart_at)
            restart_at = None
        log.write_obj(rec["src"], rec["frame"], recv_ms=at(rec))
    log.close()


def overnight() -> list[dict]:
    """Trade 1 opens and closes on day 1; trade 2 is held over midnight; trade 3 is day 2 only."""
    return [
        fill(1, 0, "a1", "buy", 1.0, 100.0, "long", 1.0),
        tick(1 * S, 99.0),
        fill(2, 2 * S, "a2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        fill(3, NIGHT - 60 * S, "b1", "buy", 2.0, 100.0, "long", 2.0),
        stop_order(4, NIGHT - 60 * S, "s1", "sell", 2.0, 95.0),
        tick(NIGHT - 30 * S, 97.0),  # the worst price, before midnight
        heartbeat(NIGHT - 10 * S),
        tick(NIGHT + 30 * S, 106.0),  # the best one, after it
        fill(5, NIGHT + 60 * S, "b2", "sell", 2.0, 104.0, "flat", 0.0, pnl=8.0),
        closed(6, NIGHT + 60 * S, "user", 8.0),
        fill(7, NIGHT + 90 * S, "c1", "sell", 1.0, 104.0, "short", 1.0),
        tick(NIGHT + 91 * S, 105.0),
        fill(8, NIGHT + 120 * S, "c2", "buy", 1.0, 103.0, "flat", 0.0, pnl=1.0),
        heartbeat(NIGHT + 130 * S),
    ]


def rows(folder: Path, day: date) -> list[dict[str, str]]:
    return [trade_row(t) for t in rebuild_log(log_file(folder, day)).trades]


# --------------------------------------------------------------------------- across midnight


def test_trade_across_midnight_is_whole_on_the_day_it_closed(tmp_path):
    write(tmp_path, *overnight())
    first = rows(tmp_path, DAY1)
    assert [r["trade_no"] for r in first] == ["1", "2"]
    assert first[1]["incomplete"] == "open" and first[1]["exit_time_utc"] == ""

    result = rebuild_log(log_file(tmp_path, DAY2))
    held, own = (trade_row(t) for t in result.trades)
    assert (held["trade_no"], own["trade_no"]) == ("1", "2")
    assert held["incomplete"] == "" and held["trading_day"] == DAY1.isoformat()
    assert held["entry_order_id"] == "b1" and held["duration_sec"] == "120"
    assert float(held["mae_usd"]) == pytest.approx(6.0)  # 97, seen on day 1
    assert float(held["mfe_usd"]) == pytest.approx(12.0)  # 106, seen on day 2
    assert float(held["initial_risk_usd"]) == pytest.approx(10.0)
    assert float(held["fees_usd"]) == pytest.approx(0.2)  # both fills
    assert held["no_stop_sec"] == "0"
    assert own["trading_day"] == DAY2.isoformat() and own["incomplete"] == ""
    # only the fills of day 2, under the numbers of day 2
    assert [(f.fill_id, f.trade_no) for f in result.fills] == [("b2", 1), ("c1", 2), ("c2", 2)]


@pytest.mark.parametrize("name", ["scenario_2026-12-02.jsonl.gz", "scenario_2026-12-05.jsonl.gz"])
def test_recorded_day_cut_inside_each_trade_gives_the_same_trades(tmp_path, name):
    """A sandbox log cut in two where a trade is open, as midnight would do it: the joined trade
    has every number of the uncut log."""
    records = list(read_log(FIXTURES / name))
    whole = [trade_row(t) for t in rebuild(records).trades]
    cuts = 0
    for row, trade in zip(whole, rebuild(records).trades, strict=True):
        if trade.exit_time is None or trade.entry_order_id is None or "gap" in trade.incomplete:
            continue
        middle = (trade.entry_time + trade.exit_time) / 2
        cut = next(
            i
            for i, r in enumerate(records)
            if r["src"] == "account" and (r["frame"].get("time") or 0) > middle
        )
        folder = tmp_path / str(trade.no)
        folder.mkdir()
        rotate = {"type": "rotate", "from_day": "2026-12-02", "to_day": "2026-12-03"}
        line = {"recv_ms": records[cut]["recv_ms"], "src": "meta", "frame": rotate}
        for day, part in (
            ("2026-12-02", [*records[:cut], line]),
            ("2026-12-03", [line, *records[cut:]]),
        ):
            text = "".join(json.dumps(r) + "\n" for r in part)
            (folder / f"events_{day}.jsonl").write_text(text, encoding="utf-8")
        result = rebuild_log(folder / "events_2026-12-03.jsonl")
        joined = {t.entry_order_id: trade_row(t) for t in result.trades}[row["entry_order_id"]]
        assert {**joined, "trade_no": row["trade_no"]} == row
        cuts += 1
    assert cuts >= 2


def test_both_days_give_the_same_tables_compressed(tmp_path):
    write(tmp_path, *overnight())
    before = [rows(tmp_path, d) for d in (DAY1, DAY2)]
    for d in (DAY1, DAY2):
        compress_log(log_file(tmp_path, d))
    assert not list(tmp_path.glob("*.jsonl"))
    assert [rows(tmp_path, d) for d in (DAY1, DAY2)] == before


def test_held_over_two_midnights_without_a_fill_in_between(tmp_path):
    write(
        tmp_path,
        fill(1, 0, "b1", "buy", 1.0, 100.0, "long", 1.0),
        tick(NIGHT + 50 * S, 90.0),
        heartbeat(NIGHT + 60 * S),
        fill(2, NIGHT2 + 60 * S, "b2", "sell", 1.0, 104.0, "flat", 0.0, pnl=4.0),
        heartbeat(NIGHT2 + 70 * S),
    )
    assert [p.name for p in logs_before(log_file(tmp_path, DAY3))] == [
        f"events_{d}.jsonl" for d in (DAY1, DAY2)
    ]
    (held,) = rows(tmp_path, DAY2)  # open all day: it is in the day's table (D168)
    assert held["entry_order_id"] == "b1" and held["incomplete"] == "open"
    (trade,) = rows(tmp_path, DAY3)
    assert trade["entry_order_id"] == "b1" and float(trade["mae_usd"]) == pytest.approx(10.0)


@pytest.mark.parametrize("part", [1.0, 2.0])  # part of the trade is closed, or all of it
def test_closing_yesterdays_trade_is_not_the_first_entry_of_the_day(tmp_path, part):
    """D166: until an entry of its own the day's plan is free."""
    out = fill(5, NIGHT + 60 * S, "b2", "sell", part, 104.0, *(
        ("flat", 0.0) if part == 2.0 else ("long", 1.0)), pnl=4.0 * part)  # fmt: skip
    held = [fill(3, NIGHT - 60 * S, "b1", "buy", 2.0, 100.0, "long", 2.0), out]
    add = fill(6, NIGHT + 70 * S, "b3", "buy", 1.0, 104.0, "long", 2.0)
    write(tmp_path / "a", *held, *([add] if part == 1.0 else []), heartbeat(NIGHT + 80 * S))
    assert first_entry_ms(log_file(tmp_path / "a", DAY2)) is None
    new = fill(7, NIGHT + 90 * S, "c1", "sell", 1.0, 50.0, "short", 1.0)
    new["frame"]["fill"] |= {"market_id": "p|Y", "symbol": "Y", "coin": "Y"}
    write(tmp_path / "b", *held, new, heartbeat(NIGHT + 100 * S))
    at = first_entry_ms(log_file(tmp_path / "b", DAY2))
    assert at is not None and at >= T0 + NIGHT + 90 * S


def test_turning_yesterdays_trade_around_is_an_entry(tmp_path):
    held = fill(1, NIGHT - 60 * S, "b1", "buy", 1.0, 100.0, "long", 1.0)
    turned = fill(2, NIGHT + 60 * S, "b2", "sell", 2.0, 104.0, "short", 1.0, pnl=4.0)
    write(tmp_path, held, turned, heartbeat(NIGHT + 70 * S))
    assert first_entry_ms(log_file(tmp_path, DAY2)) is not None


def test_a_trade_of_unknown_entry_keeps_the_plan_strict(tmp_path):
    """The recorder was started after midnight, the firm told no entry time: it may be today's."""
    write(tmp_path, *overnight()[3:9], heartbeat(NIGHT + 70 * S), restart_at=NIGHT + 10 * S)
    assert first_entry_ms(log_file(tmp_path, DAY2)) is not None


def test_recorder_stopped_over_midnight_joins_nothing(tmp_path):
    """What happened while nothing was recorded is unknown: the part stays flagged, as before."""
    write(tmp_path, *overnight(), restart_at=NIGHT + 10 * S)
    assert logs_before(log_file(tmp_path, DAY2)) == []
    held, own = rows(tmp_path, DAY2)
    assert "restart" in held["incomplete"] and held["entry_order_id"] == ""
    assert own["incomplete"] == ""


def test_day_before_is_gone(tmp_path):
    write(tmp_path, *overnight())
    log_file(tmp_path, DAY1).unlink()
    held, _ = rows(tmp_path, DAY2)
    assert held["incomplete"] == "restart"


def test_nothing_open_at_midnight_reads_no_other_day(tmp_path):
    records = overnight()
    write(tmp_path, *records[:3], *records[10:])
    assert logs_before(log_file(tmp_path, DAY2)) == []
    assert [r["trade_no"] for r in rows(tmp_path, DAY2)] == ["1"]


def test_closed_unseen_in_a_gap_after_midnight(tmp_path):
    """No fill of it in the new day's log: without the day before it would vanish."""
    hello = {"type": "hello", "server_time": T0 + NIGHT + 300 * S, "time": T0 + NIGHT + 300 * S}
    snapshot = {
        "type": "snapshot", "account_id": "acc_1", "positions": [], "orders": [],
        "time": T0 + NIGHT + 300 * S,
    }  # fmt: skip
    write(
        tmp_path,
        fill(1, 0, "b1", "buy", 1.0, 100.0, "long", 1.0),
        heartbeat(NIGHT + 60 * S),
        {"src": "account", "frame": hello},
        {"src": "account", "frame": snapshot},
        heartbeat(NIGHT + 310 * S),
    )
    (trade,) = rows(tmp_path, DAY2)
    assert trade["trade_no"] == "1" and "gap" in trade["incomplete"]


def test_report_and_past_days(tmp_path):
    write(tmp_path, *overnight())
    log = log_file(tmp_path, DAY2)
    view = day_view(read_log(log), DAY2.isoformat(), builder=builder_for(log))
    assert [t["carried"] for t in view["trades"]] == [True, False]
    html = write_report(log, tmp_path, DAY2.isoformat()).read_text(encoding="utf-8")
    start = html.index('type="application/json">') + len('type="application/json">')
    data = json.loads(html[start : html.index("</script>", start)])
    chron = data["accounts"][0]["chronology"]
    assert chron["trades"] == 1 and chron["start_ms"] == T0 + NIGHT + 90 * S
    assert chron["result"] == pytest.approx(8.0 - 0.2 + 1.0 - 0.2)  # both closed that day
    compress_log(log_file(tmp_path, DAY1))
    ends = day_ends(tmp_path, DAY2.isoformat(), [1], view["trades"], None)
    assert ends["missing"] == [DAY1.isoformat()]


def test_live_view_carries_the_trade_open_at_midnight(tmp_path):
    from blackbox.dashboard import LiveView

    write(tmp_path, *overnight())
    log = log_file(tmp_path, DAY2)
    now = T0 + NIGHT + 200 * S
    live = LiveView(tmp_path, clock=lambda: now).current()
    report = day_view(read_log(log), DAY2.isoformat(), pc_now_ms=now, builder=builder_for(log))
    assert live["day"] == DAY2.isoformat()
    assert [t["carried"] for t in live["trades"]] == [True, False]
    assert live["trades"][0]["entry_known"] and live["trades"] == report["trades"]


def test_live_alerts_past_midnight_number_trades_as_the_table_does(tmp_path):
    """The engine runs on through midnight; its numbers must match the new day's table."""
    records = overnight()
    again = fill(9, NIGHT + 125 * S, "d1", "sell", 1.0, 103.0, "short", 1.0)
    records.insert(-1, again)  # 5 s after a win: no re-entry rule; left without a stop
    records.append(heartbeat(NIGHT + 600 * S))
    write(tmp_path, *records)
    live = LiveAlerts(parse({}), tmp_path / "live", status=print, clock=lambda: T0)
    for day in (DAY1, DAY2):
        for rec in read_log(log_file(tmp_path, day)):
            live.on_record(rec)
    live.close()
    assert not live.failed
    sessions = sessions_before(tmp_path, DAY2.isoformat())
    alone = replay(read_log(log_file(tmp_path, DAY2)), parse({}), sessions=sessions)
    path = tmp_path / "live" / f"alerts_{DAY2}.jsonl"
    found = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    found = [row for row in found if row["type"] == "alert"]
    key = ("time_utc", "account", "code", "trade_no", "message")
    assert found and [[a[k] for k in key] for a in found] == [
        [a.as_dict()[k] for k in key] for a in alone
    ]
    assert {a["trade_no"] for a in found} <= {2, 3}


def late_session() -> list[dict]:
    """A trade 34 min before midnight, nothing until 12:30 the next day, then two entries."""
    m = 60 * S
    return [
        fill(1, NIGHT - 34 * m, "a1", "buy", 1.0, 100.0, "long", 1.0),
        fill(2, NIGHT - 33 * m, "a2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        *(heartbeat(NIGHT + i * m) for i in (-1, 1, 86, 100)),
        fill(3, NIGHT + 750 * m, "b1", "buy", 1.0, 100.0, "long", 1.0),
        fill(4, NIGHT + 751 * m, "b2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        heartbeat(NIGHT + 871 * m),
        fill(5, NIGHT + 875 * m, "c1", "buy", 1.0, 100.0, "long", 1.0),
        fill(6, NIGHT + 876 * m, "c2", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        heartbeat(NIGHT + 877 * m),
    ]


def minutes_of(alerts, *codes: str) -> list[tuple[str, float]]:
    return [(a.code, (a.time - T0 - NIGHT) / 60_000) for a in alerts if a.code in codes]


def test_session_deadline_ends_at_midnight():
    """TB-06: yesterday's deadline closed the new day at 01:26, before its first trade (D92)."""
    settings = parse({"rules": {"session_deadline": {"minutes": 120}}})
    found = minutes_of(replay(late_session(), settings), "session_deadline", "entry_after_deadline")
    assert found == [("session_deadline", 870.0), ("entry_after_deadline", 875.0)]
    # due before midnight: still reported on its own day
    settings = parse({"rules": {"session_deadline": {"minutes": 30}}})
    found = minutes_of(replay(late_session(), settings), "session_deadline")
    assert found == [("session_deadline", -4.0), ("session_deadline", 780.0)]


def test_scheduled_break_ends_at_midnight():
    settings = parse({"rules": {"scheduled_break": {"enabled": True, "after_min": 60}}})
    found = minutes_of(replay(late_session(), settings), "scheduled_break")
    assert found == [("scheduled_break", 810.0)]


def test_position_without_a_stop_is_still_reported_after_midnight():
    """The timer belongs to the open position, not to the day's session."""
    records = [
        fill(1, NIGHT - 30 * S, "a1", "buy", 1.0, 100.0, "long", 1.0),
        heartbeat(NIGHT - 1 * S),
        heartbeat(NIGHT + 120 * S),
    ]
    settings = parse({"rules": {"no_stop": {"alert_sec": 60}}})
    assert minutes_of(replay(records, settings), "no_stop") == [("no_stop", 0.5)]


def test_live_alerts_start_the_new_day_without_yesterdays_deadline(tmp_path):
    settings = parse({"rules": {"session_deadline": {"minutes": 120}}})
    write(tmp_path, *late_session())
    live = LiveAlerts(settings, tmp_path / "live", status=print, clock=lambda: T0)
    for day in (DAY1, DAY2):
        for rec in read_log(log_file(tmp_path, day)):
            live.on_record(rec)
    live.close()
    assert not live.failed
    lines = (tmp_path / "live" / f"alerts_{DAY2}.jsonl").read_text("utf-8").splitlines()
    rows_ = [json.loads(line) for line in lines]
    assert [r["code"] for r in rows_ if r.get("code") == "session_deadline"] == ["session_deadline"]


def test_rebuild_of_the_old_day_keeps_its_trades(tmp_path):
    """The closing `rotate` line of a log must not empty that day's tables."""
    write(tmp_path, *overnight())
    records = list(read_log(log_file(tmp_path, DAY1)))
    assert records[-1]["frame"]["type"] == "rotate"
    assert len(rebuild(records).trades) == 2


def test_pc_clock_set_back_over_midnight(tmp_path):
    """A time correction of a few ms at midnight rotates forth, back and forth again."""
    records = overnight()
    log = RawLog(tmp_path, clock=lambda: T0)
    for i, rec in enumerate(records):
        f = rec["frame"]
        t = f["events"][0]["time"] if "events" in f else f["time"]
        if i == 6:  # the last heartbeat of day 1 comes between the two rotations
            log.write_obj("account", {"type": "heartbeat", "time": t}, recv_ms=T0 + NIGHT + 5)
            t = T0 + NIGHT - 5
        log.write_obj(rec["src"], f, recv_ms=t)
    log.close()
    assert [r["entry_order_id"] for r in rows(tmp_path, DAY1)] == ["a1", "b1"]
    held, own = rows(tmp_path, DAY2)
    assert held["entry_order_id"] == "b1" and held["incomplete"] == "" and own["trade_no"] == "2"


# --------------------------------------------------------------------------- compressed logs


def test_compress_keeps_every_byte(tmp_path):
    raw = gzip.decompress((FIXTURES / "scenario_2026-12-02.jsonl.gz").read_bytes())
    plain = tmp_path / "events_2026-12-02.jsonl"
    plain.write_bytes(raw)
    packed = compress_log(plain)
    assert packed == packed_path(plain) == log_file(tmp_path, "2026-12-02")
    assert gzip.decompress(packed.read_bytes()) == raw
    assert [p.name for p in tmp_path.iterdir()] == [packed.name]
    tail = LogTail(packed)
    assert tail.poll() == len(list(read_log(packed))) and tail.poll() == 0


def test_compress_never_overwrites_another_recording(tmp_path):
    plain = tmp_path / "events_2026-12-02.jsonl"
    plain.write_bytes(b"one\n")
    compress_log(plain)
    plain.write_bytes(b"one\n")  # the delete did not happen last time
    compress_log(plain)
    assert not plain.exists()
    plain.write_bytes(b"two\n")
    with pytest.raises(CompressError, match="differs"):
        compress_log(plain)
    assert plain.read_bytes() == b"two\n"
    assert log_file(tmp_path, "2026-12-02") == plain  # the plain file goes first


def test_read_log_without_market_data():
    path = FIXTURES / "scenario_2026-12-05.jsonl.gz"
    records = list(read_log(path))
    assert list(read_log(path, market=False)) == [r for r in records if r["src"] != "market"]


def test_compress_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FP_DATA_DIR", str(tmp_path))
    today = trading_day(__import__("time").time_ns() // 1_000_000)
    for name in (f"events_{DAY1}.jsonl", f"events_{today}.jsonl", "events_copy.jsonl"):
        (tmp_path / name).write_text('{"recv_ms":1,"src":"meta","frame":{}}\n', encoding="utf-8")
    assert main(["compress", "--day", today.isoformat()]) == 2
    if DAY1 < today:
        assert main(["compress"]) == 0
        assert main(["compress", "--day", DAY1.isoformat()]) == 0
        assert "already compressed" in capsys.readouterr().out
        assert log_file(tmp_path, DAY1).suffix == ".gz"
    assert (tmp_path / f"events_{today}.jsonl").is_file()
    assert (tmp_path / "events_copy.jsonl").is_file()


def test_rebuild_command_reads_a_compressed_day(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FP_DATA_DIR", str(tmp_path))
    write(tmp_path, *overnight())
    compress_log(log_file(tmp_path, DAY1))
    assert main(["rebuild", "--day", DAY1.isoformat()]) == 0
    assert main(["rebuild", "--day", DAY2.isoformat()]) == 0
    assert main(["alerts", "--replay", "--day", DAY1.isoformat()]) == 0
    with open(tmp_path / f"trades_{DAY2}.csv", encoding="utf-8", newline="") as fh:
        assert [r["entry_order_id"] for r in csv.DictReader(fh)] == ["b1", "c1"]

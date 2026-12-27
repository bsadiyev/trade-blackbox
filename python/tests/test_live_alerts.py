"""Live alerts (stage 7, D34): the engine inside `record`, its PC-clock timers, restart catch-up,
channels, sound and the dashboard feed."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path

import pytest
from fakes import FakeRest, FakeWs, wait_for
from test_alerts import long_trade, loss
from test_midnight import NIGHT
from test_rebuild import T0, fill, heartbeat
from test_record import handshake, idle, rest_ok, run_record, stop

from blackbox.alerts import parse, replay
from blackbox.alerts.live import LiveAlerts, console_line, feed, read_alert_file, read_alert_rows
from blackbox.alerts.sound import Sound, sound_of
from blackbox.days import trading_day, trading_day_start_ms
from blackbox.logfiles import log_file
from blackbox.rawlog import RawLog, now_ms
from blackbox.rebuild import _Builder, read_log, rebuild
from blackbox.view import day_view

FIXTURES = Path(__file__).parent / "fixtures"
S = 1000
LATENCY = 80  # ms from server time to arrival


class Clock:
    def __init__(self, t: int = T0) -> None:
        self.t = t

    def __call__(self) -> int:
        return self.t


def arrived(rec: dict, latency: int = LATENCY) -> dict:
    """The record as it reaches the recorder: arrival = server time + latency."""
    frame = rec["frame"]
    t = frame.get("time") if isinstance(frame, dict) else None
    if isinstance(t, (int, float)) and rec["src"] == "account":
        return {**rec, "recv_ms": int(t) + latency}
    return rec


def make(tmp_path, rules=None, clock=None, sound=None):
    statuses: list[str] = []
    live = LiveAlerts(
        parse({"rules": rules or {}}),
        tmp_path,
        status=statuses.append,
        sound=sound,
        clock=clock or Clock(),
    )
    return live, statuses


def file_alerts(tmp_path) -> list[dict]:
    rows = []
    for path in sorted(tmp_path.glob("alerts_*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if r["type"] == "alert"]


def run_live(live: LiveAlerts, clock: Clock, records, step: int = 250) -> None:
    """Feed records at their arrival time, ticking every `step` ms of PC time in between."""
    for rec in records:
        while clock.t + step < rec["recv_ms"]:
            clock.t += step
            live.tick()
        clock.t = max(clock.t, rec["recv_ms"])
        live.on_record(rec)
    for _ in range(8):
        clock.t += step
        live.tick()


def key(row: dict) -> tuple:
    return (row["time_utc"], row["rule"], row["code"], row["trade_no"], row["message"])


# --------------------------------------------------------------------------- equal to replay


@pytest.mark.parametrize("name", ["scenario_2026-12-02.jsonl.gz", "scenario_2026-12-05.jsonl.gz"])
def test_live_run_gives_the_replay_alerts(tmp_path, name):
    records = list(read_log(FIXTURES / name))
    settings = parse({})
    expected = [a.as_dict() for a in replay(records, settings)]
    assert expected  # the fixtures do raise alerts
    first = next(r["recv_ms"] for r in records)
    clock = Clock(first - 1)
    live, _ = make(tmp_path, clock=clock)
    live.notify_from = 0
    run_live(live, clock, records)
    live.close()
    assert sorted(map(key, file_alerts(tmp_path))) == sorted(map(key, expected))
    assert not live.failed


def test_price_ticks_are_not_kept_in_memory(tmp_path):
    """Recording around the clock: a day of prices must not stay in the alert engine."""
    records = list(read_log(FIXTURES / "scenario_2026-12-05.jsonl.gz"))
    assert rebuild(records).trades
    kept = _Builder()
    for rec in records:
        kept.feed(rec)
    assert sum(map(len, kept.ticks.values())) > 100  # the log does carry prices
    clock = Clock(records[0]["recv_ms"] - 1)
    live, _ = make(tmp_path, clock=clock)
    run_live(live, clock, records)
    live.close()
    builder = live.session.builder
    assert not live.failed and builder.trades
    assert builder.ticks == {}
    with pytest.raises(RuntimeError, match="no MAE/MFE"):
        builder.finish()


# --------------------------------------------------------------------------- timing


def test_no_stop_fires_on_the_pc_clock_before_the_next_heartbeat(tmp_path):
    clock = Clock(T0)
    live, statuses = make(tmp_path, clock=clock)
    live.notify_from = 0
    entry = arrived(fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0))
    run_live(live, clock, [entry, arrived(heartbeat(15 * S))])
    clock.t = T0 + LATENCY + 60 * S + 900  # inside the 1 s margin: not yet
    live.tick()
    assert file_alerts(tmp_path) == []
    clock.t += 200
    live.tick()
    (row,) = file_alerts(tmp_path)
    assert row["code"] == "no_stop" and row["trade_no"] == 1
    assert any(s.startswith("ALERT VIOLATION no_stop") for s in statuses)


def test_entry_is_judged_once_its_batch_is_quiet(tmp_path):
    clock = Clock(T0)
    live, _ = make(tmp_path, clock=clock)
    live.notify_from = 0
    records = [arrived(r) for r in [*loss(0, "a"), *long_trade(25 * S, "b", 60 * S)]]
    entry_b = records[2]
    for rec in records[:3]:
        clock.t = rec["recv_ms"]
        live.on_record(rec)
    assert "fast_reentry" not in [r["code"] for r in file_alerts(tmp_path)]
    clock.t = entry_b["recv_ms"] + 499
    live.tick()
    assert "fast_reentry" not in [r["code"] for r in file_alerts(tmp_path)]
    clock.t += 1
    live.tick()
    assert "fast_reentry" in [r["code"] for r in file_alerts(tmp_path)]


# --------------------------------------------------------------------------- restart


def test_restart_replays_the_day_silently_then_goes_live(tmp_path):
    day = trading_day(T0).isoformat()
    log_path = tmp_path / f"events_{day}.jsonl"
    earlier = [arrived(r) for r in [*loss(0, "a"), *loss(30 * S, "b")]]
    with open(log_path, "w", encoding="utf-8") as fh:
        for rec in earlier:
            fh.write(json.dumps(rec) + "\n")
    (tmp_path / f"alerts_{day}.jsonl").write_text('{"type":"stale"}\n', encoding="utf-8")

    clock = Clock(T0 + 40 * S)
    live, statuses = make(tmp_path, {"fast_reentry": {"enabled": False}}, clock)
    assert live.catch_up(log_path, day) == 1  # loss_streak, from the log's last batch
    assert statuses == []
    later = [arrived(r) for r in long_trade(100 * S, "c", S)]
    run_live(live, clock, later)
    live.close()

    codes = [r["code"] for r in file_alerts(tmp_path)]
    assert codes == ["loss_streak", "entry_in_countdown"]
    lines = (tmp_path / f"alerts_{day}.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["type"] == "config"  # rewritten, the stale line is gone
    assert [s.split(":")[0] for s in statuses] == ["ALERT VIOLATION entry_in_countdown"]


def late_start(tmp_path):
    """Three losing trades with their alerts on day 1; recording starts again after midnight, and
    the firm sends two more trades of day 1. Returns the function that starts a run."""

    def write(records, now):
        log = RawLog(tmp_path, clock=lambda: now)
        log.meta("start")
        for rec in records:
            log.write_obj("account", rec["frame"])
        log.close()

    def start(now):
        live, _ = make(tmp_path, clock=Clock(now))
        day = trading_day(now)
        live.catch_up(log_file(tmp_path, day), day.isoformat())
        assert not live.failed
        return live

    day1 = [rec for i in range(3) for rec in loss(i * 20 * S, f"o{i}")]
    write([*day1, heartbeat(200 * S)], T0 + 200 * S)
    start(T0 + 300 * S).close()
    after = T0 + NIGHT + 600 * S
    late = [*loss(3 * 3600 * S, "late1"), *loss(4 * 3600 * S, "late2")]
    write([*late, heartbeat(NIGHT + 600 * S)], after)
    return lambda: start(after + S)


def test_late_trades_of_the_day_before_leave_its_alerts(tmp_path):
    start = late_start(tmp_path)
    path = tmp_path / f"alerts_{trading_day(T0)}.jsonl"
    before = path.read_text(encoding="utf-8")
    assert before.count('"type": "alert"') == 5
    start().close()
    once = path.read_text(encoding="utf-8")
    added = [json.loads(line) for line in once.removeprefix(before).splitlines()]
    assert once.startswith(before) and {r["type"] for r in added} == {"alert"}
    assert [r["code"] for r in added] == [
        "entry_after_deadline", "session_deadline", "entry_after_deadline", "loss_streak",
    ]  # fmt: skip
    assert {r["trade_no"] for r in added} == {None}  # 1 and 2 are other trades of that day
    live = start()
    assert path.read_text(encoding="utf-8") == once  # the same after another start
    live.reload(parse({}), {}, log_file(tmp_path, trading_day(live.clock())))
    live.close()
    assert not live.failed and path.read_text(encoding="utf-8") == once  # and after a save


def test_late_trades_go_on_after_a_line_cut_short(tmp_path):
    start = late_start(tmp_path)
    path = tmp_path / f"alerts_{trading_day(T0)}.jsonl"
    before = path.read_text(encoding="utf-8")
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write('{"type": "ale')
    start().close()
    rows = read_alert_rows(path)
    assert len(rows) == len(before.splitlines()) + 4
    start().close()
    assert read_alert_rows(path) == rows


def test_late_trades_without_a_file_of_their_day(tmp_path):
    start = late_start(tmp_path)
    path = tmp_path / f"alerts_{trading_day(T0)}.jsonl"
    path.unlink()
    for _ in range(2):
        start().close()
        rows = read_alert_rows(path)
        assert [r["type"] for r in rows] == ["config"] + ["alert"] * 4


def test_catch_up_without_a_log_writes_the_config_line(tmp_path):
    live, _ = make(tmp_path)
    assert live.catch_up(tmp_path / "events_2026-12-02.jsonl", "2026-12-02") == 0
    live.close()
    (line,) = (tmp_path / "alerts_2026-12-02.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["type"] == "config"


# --------------------------------------------------------------------------- failure, channels


def test_an_engine_error_stops_alerts_not_the_caller(tmp_path):
    live, statuses = make(tmp_path)

    def broken(rec):
        raise RuntimeError("boom")

    live.session.feed = broken
    live.on_record(arrived(heartbeat(0)))  # must not raise
    live.tick()
    live.on_record(arrived(heartbeat(S)))
    assert live.failed
    assert len(statuses) == 1 and statuses[0].startswith("alerts stopped: RuntimeError: boom")


def test_channels_decide_console_and_sound(tmp_path):
    played: list[bytes] = []
    sound = Sound(player=played.append)
    clock = Clock(T0)
    rules = {"fast_reentry": {"channels": ["sound"]}, "loss_streak": {"channels": ["dashboard"]}}
    live, statuses = make(tmp_path, rules, clock, sound)
    live.notify_from = 0
    recs = [arrived(r) for r in [*loss(0, "a"), *loss(10 * S, "b"), *long_trade(45 * S, "c", S)]]
    run_live(live, clock, recs)
    live.close()  # what waits is still played
    codes = [r["code"] for r in file_alerts(tmp_path)]
    assert "fast_reentry" in codes and "loss_streak" in codes  # the file holds every alert
    assert not any("fast_reentry" in s or "loss_streak" in s for s in statuses)
    assert set(played) == {sound_of("pause", sound.settings)}


def test_console_line_has_no_ids():
    alerts = replay([*loss(0, "a"), *long_trade(25 * S, "b", S)], parse({}))
    line = console_line(next(a for a in alerts if a.code == "fast_reentry"))
    assert line.startswith("ALERT PAUSE fast_reentry: ") and line.endswith("(account 1, trade 2)")
    assert "acc_1" not in line


# --------------------------------------------------------------------------- dashboard feed


def test_feed_keeps_dashboard_rules_only(tmp_path):
    clock = Clock(T0)
    live, _ = make(tmp_path, {"fast_reentry": {"channels": ["console"]}}, clock)
    day = trading_day(T0).isoformat()
    live.catch_up(tmp_path / "none.jsonl", day)
    recs = [arrived(r) for r in [*loss(0, "a"), *loss(10 * S, "b"), *long_trade(45 * S, "c", S)]]
    run_live(live, clock, recs)
    live.close()
    items = read_alert_file(tmp_path / f"alerts_{day}.jsonl")["feed"]
    assert [i["code"] for i in items] == ["loss_streak", "entry_in_countdown"]
    assert items[0]["time_ms"] == T0 + 15 * S  # server time of the second losing exit
    assert items[0]["account"] == 1 and "acc_1" not in json.dumps(items)
    assert read_alert_file(tmp_path / "alerts_1999-01-01.jsonl") is None
    assert feed([{"type": "alert", "rule": "x"}]) == []  # no config line: nothing is shown


def test_view_and_live_page_carry_the_feed(tmp_path):
    from blackbox.dashboard import LiveView

    file = {"feed": [{"code": "x"}], "outcome": None, "trade_limit": 8, "stop_within_sec": 30}
    view = day_view([], "2026-12-02", alerts=file)
    assert view["alerts"] == [{"code": "x"}]
    assert view["rules"] == {
        "trade_limit": 8,
        "stop_within_sec": 30,
        "break_limit": None,
        "no_stop_alert_sec": None,
        "base_risk_usd": None,
        "risk_limit_usd": None,
        "cross_account": False,
        "day_closed": False,
        "reentry_sec": None,
        "on": 0,
        "watch": None,  # a file that does not say it: not known (D161)
        "marked": None,
        "session_minutes": None,
        "sessions": [],
    }
    assert day_view([], "2026-12-02")["alerts"] is None
    clock = Clock(T0)
    day = trading_day(T0)
    assert LiveView(tmp_path, day, clock=clock).current()["alerts"] is None
    live, _ = make(tmp_path, clock=clock)
    live.catch_up(tmp_path / "none.jsonl", day.isoformat())
    live.close()
    assert LiveView(tmp_path, day, clock=clock).current()["alerts"] == []


# --------------------------------------------------------------------------- inside record


def test_record_runs_the_alerts(tmp_path):
    delta = (
        now_ms() - T0 - 25 * S
    )  # the entry is now in server time, so the alert is new enough to notify
    frames = []
    for r in [*loss(0, "a"), *long_trade(25 * S, "b", 60 * S)][:3]:
        f = json.loads(json.dumps(r["frame"]))
        f["time"] += delta
        f["fill"]["time"] += delta
        frames.append(f)

    async def account_script(ws, n):
        seq = await handshake(ws)
        for i, f in enumerate(frames):
            await ws.send(json.dumps({**f, "seq": seq + 1 + i}))
        await idle(ws)

    statuses: list[str] = []
    live = LiveAlerts(parse({}), tmp_path, status=statuses.append)

    async def main():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(
                        tmp_path,
                        account.url,
                        "ws://unused",
                        rest.url,
                        statuses=statuses,
                        alerts=live,
                    )  # fmt: skip
                )
                await wait_for(lambda: any(s.startswith("ALERT") for s in statuses))
                await stop(task)

    asyncio.run(main())
    assert any(s.startswith("ALERT PAUSE fast_reentry") for s in statuses)
    assert "fast_reentry" in [r["code"] for r in file_alerts(tmp_path)]
    assert not live.failed and live._files == {}  # closed with the log


def test_rules_view_reads_the_trader_limits():
    from blackbox.alerts.live import rules_view

    rules = {
        "five": {"template": "daily_limit", "count": "trades", "max": 5},
        "three": {"template": "daily_limit", "count": "trades", "max": 3, "enabled": False},
        "losses": {"template": "daily_limit", "count": "losses", "max": 2},
        "stop": {"template": "stop_within", "seconds": 30},
    }
    config = parse({"rules": rules, "outcome": {"r_band": 0.2}}).config_record()
    got = rules_view([config])
    assert got["trade_limit"] == 5 and got["stop_within_sec"] == 30
    assert got["outcome"]["r_band"] == 0.2
    assert rules_view([]) == {
        "outcome": None,
        "trade_limit": None,
        "stop_within_sec": None,
        "cross_account": False,
        "day_closed": False,
        "reentry_sec": None,
        "on": 0,
        "watch": None,
        "marked": None,
        "marks": [],
        "session_minutes": None,
        "sessions": [],
        "break_limit": None,
        "no_stop_alert_sec": None,
        "base_risk_usd": None,
        "risk_limit_usd": None,
        "judged_since": {},
        "plan": [],
        "loosened": [],
        "locked": True,
    }


def test_trades_carry_their_outcome_with_the_file_bands():
    from blackbox.alerts.engine import OUTCOME_PARAMS

    recs = [*loss(0, "a"), *long_trade(20 * S, "s", 5 * S, exit_price=100.1)]
    trades = day_view(recs, "2026-12-02")["trades"]
    assert [t["outcome"] for t in trades] == ["loss", "scratch"]
    wide = {p.name: p.default for p in OUTCOME_PARAMS} | {"scratch_mode": "usd", "usd_band": 2.0}
    file = {"feed": [], "outcome": wide, "trade_limit": None, "stop_within_sec": None}
    trades = day_view(recs, "2026-12-02", alerts=file)["trades"]
    assert [t["outcome"] for t in trades] == ["scratch", "scratch"]


def test_a_quiet_day_after_midnight_has_its_alert_file(tmp_path):
    """Without one every screen said that the alerts had not run, until the first alert came."""
    night = trading_day_start_ms(trading_day(T0) + timedelta(days=1))
    days = [trading_day(night - 1).isoformat(), trading_day(night).isoformat()]
    clock = Clock(night - 20 * S)
    live, _ = make(tmp_path, clock=clock)
    live.catch_up(tmp_path / f"events_{days[0]}.jsonl", days[0])
    run_live(live, clock, [arrived(heartbeat(night - T0 + t * S)) for t in range(-15, 30, 5)])
    live.close()
    for day in days:
        rows = (tmp_path / f"alerts_{day}.jsonl").read_text("utf-8").splitlines()
        assert [json.loads(r)["type"] for r in rows] == ["config"]

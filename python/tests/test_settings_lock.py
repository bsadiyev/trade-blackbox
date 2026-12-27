"""Settings lock (D38): loosening waits for the next trading day, tightening applies at once;
the settings in force and every change are logged as `meta` records and shown in the report."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import pytest
from fakes import FakeRest, FakeWs, earlier_trade, wait_for
from test_alerts import FIXTURES
from test_rawlog import lines_of
from test_record import handshake, idle, rest_ok, run_record, stop

from blackbox.__main__ import main
from blackbox.alerts import parse
from blackbox.alerts.live import LiveAlerts
from blackbox.alerts.lock import (
    apply_lock,
    describe_change,
    last_lock,
    lock_for_day,
    settings_from_record,
)
from blackbox.alerts.params import Param, compare
from blackbox.days import trading_day_start_ms
from blackbox.rawlog import RawLog
from blackbox.rebuild import read_log
from blackbox.view import day_view

LIMIT = {"template": "daily_limit", "count": "trades", "max": 5}


def specs(settings):
    return {s.name: s.settings for s in settings.rules}


def lock(old: dict, new: dict):
    return apply_lock(parse(old), parse(new))


# --------------------------------------------------------------------------- direction


def test_compare_by_the_declared_direction():
    lower = Param("max", "float", 5, "", tighter="lower")
    assert compare(lower, 5, 3) == "tighter" and compare(lower, 5, 8) == "looser"
    assert compare(lower, 5, 5) == "same"
    higher = Param("countdown", "int", 120, "", tighter="higher")
    assert compare(higher, 120, 300) == "tighter" and compare(higher, 120, 60) == "looser"
    off = Param("base", "float", 0.0, "", tighter="lower", off=0)
    assert compare(off, 0, 100) == "tighter" and compare(off, 100, 0) == "looser"
    assert compare(off, 100, 50) == "tighter"
    sev = Param(
        "severity", "choice", "pause", "", choices=("info", "pause", "limit"), tighter="higher"
    )
    assert compare(sev, "pause", "limit") == "tighter" and compare(sev, "pause", "info") == "looser"
    more = Param("channels", "choices", ["a"], "", choices=("a", "b"), tighter="more")
    assert (
        compare(more, ["a"], ["a", "b"]) == "tighter"
        and compare(more, ["a", "b"], ["b"]) == "looser"
    )
    unordered = Param("start", "time", "09:30", "")
    assert compare(unordered, "09:30", "10:00") == "looser"
    assert compare(Param("enabled", "bool", True, "", tighter="higher"), True, False) == "looser"


# --------------------------------------------------------------------------- lock


def test_loosening_waits_and_tightening_applies():
    effective, changes = lock({}, {"rules": {"fast_reentry": {"window_sec": 30}}})
    assert specs(effective)["fast_reentry"]["window_sec"] == 60  # locked
    assert changes == [
        {"rule": "fast_reentry", "param": "window_sec", "old": 60, "new": 30,
         "direction": "looser", "applied": False},
    ]  # fmt: skip
    effective, changes = lock({}, {"rules": {"fast_reentry": {"window_sec": 90}}})
    assert specs(effective)["fast_reentry"]["window_sec"] == 90
    assert changes[0]["direction"] == "tighter" and changes[0]["applied"]


def test_a_rule_moves_as_a_whole():
    new = {"rules": {"loss_streak": {"losses": 3, "countdown_sec": 300}}}  # looser + tighter
    effective, changes = lock({}, new)
    assert specs(effective)["loss_streak"] == specs(parse({}))["loss_streak"]
    assert [(c["param"], c["direction"], c["applied"]) for c in changes] == [
        ("losses", "looser", False), ("countdown_sec", "tighter", False),
    ]  # fmt: skip


def test_turning_off_or_removing_waits_turning_on_or_adding_applies():
    effective, changes = lock(
        {"rules": {"mine": LIMIT}}, {"rules": {"no_stop": {"enabled": False}}}
    )
    assert specs(effective)["no_stop"]["enabled"] is True
    assert "mine" in specs(effective)  # removed: kept until the next day
    assert {(c["rule"], c["applied"]) for c in changes} == {("no_stop", False), ("mine", False)}

    effective, changes = lock({}, {"rules": {"mine": LIMIT, "warmup": {"enabled": True}}})
    assert specs(effective)["warmup"]["enabled"] and "mine" in specs(effective)
    assert all(c["applied"] and c["direction"] == "tighter" for c in changes)
    assert describe_change(changes[-1]) == "mine added (tighter): now"


def test_a_rule_off_in_the_lock_takes_any_new_settings():
    old = {"rules": {"mine": {**LIMIT, "enabled": False}}}
    effective, changes = lock(old, {"rules": {"mine": {**LIMIT, "max": 50}}})
    assert specs(effective)["mine"]["max"] == 50 and specs(effective)["mine"]["enabled"]
    effective, changes = lock(old, {"rules": {"mine": {**LIMIT, "max": 50, "enabled": False}}})
    assert specs(effective)["mine"]["max"] == 50 and changes == []


def test_outcome_changes_wait_and_sounds_apply(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    effective, changes = lock({}, {"outcome": {"r_band": 0.3}, "sound": {"pause": str(wav)}})
    assert effective.outcome["r_band"] == 0.1 and effective.sound["pause"] == str(wav)
    assert changes == [
        {"rule": None, "param": "r_band", "old": 0.1, "new": 0.3,
         "direction": "looser", "applied": False},
    ]  # fmt: skip
    assert (
        describe_change(changes[0])
        == "outcome.r_band 0.1 -> 0.3 (looser): from the next trading day"
    )


def test_lock_for_day_reads_the_last_settings_of_the_log(tmp_path):
    log_path = tmp_path / "events_2026-12-09.jsonl"
    earlier_trade(tmp_path)
    first, record = lock_for_day(parse({}), log_path)  # no log yet: nothing to lock against
    assert record["first"] and record["changes"] == []
    assert "type" not in record["effective"]

    log = RawLog(tmp_path, clock=lambda: trading_day_start_ms(date(2026, 12, 9)) + 1)
    log.meta("alert_settings", **record)
    tightened, record2 = lock_for_day(parse({"rules": {"no_stop": {"alert_sec": 30}}}), log_path)
    log.meta("alert_settings", **record2)
    log.close()
    # back to the defaults: looser than the 30 s now in force
    effective, record3 = lock_for_day(parse({}), log_path)
    assert specs(effective)["no_stop"]["alert_sec"] == 30 and not record3["first"]
    assert record3["changes"][0]["new"] == 60 and not record3["changes"][0]["applied"]
    by_name = {s.name: s.params_id for s in effective.rules}
    assert by_name["no_stop"] == {s.name: s.params_id for s in tightened.rules}["no_stop"]


def test_a_record_that_no_longer_parses_locks_nothing():
    assert settings_from_record({"rules": {"x": {"template": "gone", "params": {}}}}) is None
    good = parse({"rules": {"mine": LIMIT}}).config_record()
    assert specs(settings_from_record(good)) == specs(parse({"rules": {"mine": LIMIT}}))


# --------------------------------------------------------------------------- raw log and record


def test_kept_meta_is_repeated_after_a_rotation(tmp_path):
    boundary = trading_day_start_ms(date(2026, 12, 10))
    log = RawLog(tmp_path)
    log.write_obj("meta", {"type": "start"}, recv_ms=boundary - 10)
    log.keep("alert_settings", effective={"rules": {}}, first=False, changes=[])
    log.write_frame("market", '{"n":2}', recv_ms=boundary)
    log.close()
    frames = [ln["frame"] for ln in lines_of(tmp_path / "events_2026-12-10.jsonl")]
    assert frames[1] == {
        "type": "alert_settings", "effective": {"rules": {}}, "first": False, "changes": [],
        "carried": True,
    }  # fmt: skip
    assert frames[2]["type"] == "midnight"
    assert frames[3] == {"type": "price_file", "part": 0}  # the prices are in their own file


def _record_once(tmp_path, **kw):
    async def account_script(ws, n):
        await handshake(ws)
        await idle(ws)

    statuses: list[str] = []

    async def go():
        with FakeRest(rest_ok()) as rest:
            async with FakeWs(account_script) as account:
                task = asyncio.create_task(
                    run_record(
                        tmp_path, account.url, "ws://unused", rest.url, statuses=statuses, **kw
                    )
                )
                await wait_for(lambda: any(s.startswith("recording to") for s in statuses))
                await stop(task)

    asyncio.run(go())
    (log,) = tmp_path.glob("events_*.jsonl")
    return [r["frame"] for r in read_log(log) if r["src"] == "meta"]


def test_record_logs_the_settings_in_force(tmp_path):
    settings = parse({})
    _, record = lock_for_day(settings, tmp_path / "none.jsonl")
    live = LiveAlerts(settings, tmp_path, status=lambda _: None, lock_record=record)
    meta = _record_once(tmp_path, alerts=live)
    kinds = [m["type"] for m in meta]
    assert kinds[:2] == ["start", "alert_settings"]
    assert meta[1]["first"] is True and meta[1]["effective"]["rules"]["no_stop"]["params_id"]


def test_record_logs_a_start_without_alerts(tmp_path):
    meta = _record_once(tmp_path, alerts_off=True)
    assert [m["type"] for m in meta][:2] == ["start", "alerts_off"]


# --------------------------------------------------------------------------- report and replay


def test_report_shows_changes_and_starts_without_alerts():
    change = {"rule": "no_stop", "param": "alert_sec", "old": 60, "new": 90,
              "direction": "looser", "applied": False}  # fmt: skip
    recs = [
        {"recv_ms": 1000, "src": "meta", "frame": {"type": "alert_settings", "first": True,
                                                   "changes": [], "effective": {}}},
        {"recv_ms": 2000, "src": "meta", "frame": {"type": "alert_settings", "first": False,
                                                   "changes": [change], "effective": {}}},
        {"recv_ms": 3000, "src": "meta", "frame": {"type": "alert_settings", "carried": True,
                                                   "changes": [change], "effective": {}}},
        {"recv_ms": 4000, "src": "meta", "frame": {"type": "alerts_off"}},
    ]  # fmt: skip
    view = day_view(recs, "2026-12-09")
    assert view["settings"]["alerts_off"] == [4000]
    (shown,) = view["settings"]["changes"]
    assert shown["time_ms"] == 2000
    text = "Position without a stop, alert after: 1 min → 90 s (looser): from the next trading day"
    assert shown["text"] == text


def test_a_waiting_change_written_at_every_start_is_listed_once():
    """A held change is in the record of each later start of the day (a worker restarted by an
    update): the report lists it once, and again only when it changes."""
    held = {"rule": "breaks", "param": "max", "old": 6, "new": 7,
            "direction": "looser", "applied": False}  # fmt: skip
    back = {**held, "old": 6, "new": 5, "direction": "tighter", "applied": True}

    def rec(ms, *changes):
        frame = {"type": "alert_settings", "first": False, "changes": list(changes),
                 "effective": {}}  # fmt: skip
        return {"recv_ms": ms, "src": "meta", "frame": frame}

    recs = [rec(1000, held), rec(2000, held), rec(3000, back), rec(4000, held), rec(5000, held)]
    shown = day_view(recs, "2026-12-09")["settings"]["changes"]
    assert [(c["time_ms"], c["new"]) for c in shown] == [(1000, 7), (3000, 5), (4000, 7)]


@pytest.fixture
def logged_day(tmp_path):
    """Sandbox fixture 1 with settings logged at the start: loss_streak off."""
    effective = parse({"rules": {"loss_streak": {"enabled": False}}}).config_record()
    del effective["type"]
    frame = {"type": "alert_settings", "first": True, "changes": [], "effective": effective}
    head = {"recv_ms": 0, "src": "meta", "frame": frame}
    path = tmp_path / "events_2026-12-02.jsonl"
    with open(path, "w", encoding="utf-8") as fh:
        for rec in [head, *read_log(FIXTURES / "scenario_2026-12-02.jsonl.gz")]:
            fh.write(json.dumps(rec) + "\n")
    return path


def test_replay_uses_the_settings_logged_that_day(logged_day, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert last_lock(read_log(logged_day)) is not None
    assert main(["alerts", "--replay", "--file", str(logged_day), "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert (
        "settings: the log" in out and "loss_streak" not in out and "entry_in_countdown" not in out
    )


def test_replay_with_config_uses_the_file(logged_day, tmp_path, capsys):
    config = tmp_path / "alerts.toml"
    config.write_text("", encoding="utf-8")
    args = ["alerts", "--replay", "--file", str(logged_day), "--out", str(tmp_path)]
    assert main([*args, "--config", str(config)]) == 0
    assert "loss_streak" in capsys.readouterr().out


def test_paths_are_not_in_the_lock_record(tmp_path):
    _, record = lock_for_day(parse({}), Path(tmp_path) / "none.jsonl")
    assert set(record["effective"]) == {
        "source",
        "outcome",
        "rules",
        "telegram",
        "lock",
    }  # no .wav paths
    assert set(record["effective"]["telegram"]) == {"summary", "second_recipient"}  # no chat ids

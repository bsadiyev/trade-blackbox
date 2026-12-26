"""An entry without a day plan (D133): a reminder at the day's first entry, no rule break."""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from importlib.resources import files

import pytest
from test_after_session import DAY, screen, write_day
from test_alerts import S, long_trade, win
from test_alerts_beyond_loss import on_account
from test_live_alerts import Clock, arrived, file_alerts, key, make, run_live
from test_rebuild import T0, fill, heartbeat
from test_settings_lock import _record_once

from blackbox.accounts import set_display
from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.live import LiveAlerts
from blackbox.alerts.plan import day_plan_on, plan_path, read_plans, save, save_no_session
from blackbox.breaks import STATE_CODES
from blackbox.checkout import facts
from blackbox.days import trading_day_start_ms
from blackbox.rawlog import RawLog
from blackbox.rebuild import read_log

PLAN = {"rules": {}, "start": None, "state": {}}


def setting(on: bool, at: int = T0 - S) -> dict:
    return {"recv_ms": at, "src": "meta", "frame": {"type": "day_plan", "on": on}}


def timed(*records) -> list[dict]:
    return [arrived(r, 0) for r in records]


DAY_OF_TWO = timed(*win(0, "a"), *win(60 * S, "b"), heartbeat(120 * S))


def told(records, plans=(), rules=None) -> list:
    alerts = replay(records, parse({"rules": rules or {}}), plans)
    return [a for a in alerts if a.rule == "no_plan"]


# --------------------------------------------------------------------------- the rule


def test_the_first_entry_of_a_day_without_a_plan_is_told_once():
    (a,) = told([setting(True), *DAY_OF_TWO])
    assert (a.code, a.trade_no, a.time, a.severity) == ("no_plan", 1, T0, "pause")
    assert a.message == "Entry without a day plan"
    copies = [setting(True), *DAY_OF_TWO, *timed(*on_account(win(S, "c"), "acc_2"))]
    assert len(told(sorted(copies, key=lambda r: r["recv_ms"]))) == 1  # once for all accounts


def test_it_is_silent_when_the_plan_is_off_or_nobody_knows():
    assert told(DAY_OF_TWO) == []  # a day recorded before, or `record` started by hand
    assert told([setting(False), *DAY_OF_TWO]) == []
    assert told([setting(True), setting(False), *DAY_OF_TWO]) == []
    late = [DAY_OF_TWO[0], setting(True, T0 + 30 * S), *DAY_OF_TWO[1:]]
    assert told(sorted(late, key=lambda r: r["recv_ms"])) == []  # turned on after the first entry


def test_a_plan_saved_before_the_entry_silences_it_one_saved_after_does_not():
    def plan(at):
        return [{"recv_ms": at, "day": DAY, "rules": {}, "start": None}]

    assert told([setting(True), *DAY_OF_TWO], plan(T0 - 10)) == []
    assert len(told([setting(True), *DAY_OF_TWO], plan(T0 + 10))) == 1


def test_no_session_today_is_not_a_plan(tmp_path):
    save_no_session(tmp_path, T0 - 10)
    assert len(told([setting(True), *DAY_OF_TWO], read_plans(plan_path(tmp_path, DAY)))) == 1


def test_a_position_carried_over_midnight_is_not_an_entry():
    midnight = trading_day_start_ms(date.fromisoformat(DAY) + timedelta(days=1)) - T0
    entry, out = long_trade(0, "a", midnight + 200 * S)
    more = fill(2, midnight + 100 * S, "b", "buy", 1.0, 100.0, "long", 2.0)
    held = [entry, heartbeat(midnight + 50 * S), more, out]
    assert [a.time for a in told([setting(True), *timed(*held)])] == [T0]
    after = timed(*held, *win(midnight + 300 * S, "c"))
    assert [a.time - T0 for a in told([setting(True), *after])] == [0, midnight + 300 * S]


# --------------------------------------------------------------------------- not a rule break


def test_it_counts_towards_no_limit_and_the_trade_is_by_the_rules(tmp_path):
    rules = {"most": {"template": "daily_limit", "count": "breaks", "max": 1}}
    records = [setting(True), *DAY_OF_TWO]
    settings = parse({"rules": rules})
    alerts = replay(records, settings)
    assert {a.code for a in alerts if a.severity != "info"} == {"no_plan"}  # the day goes on
    so_far = [r for r in records if r["recv_ms"] <= T0 + 5 * S]
    write_day(tmp_path, so_far, close_ms=None)
    write_alerts(tmp_path / f"alerts_{DAY}.jsonl", settings, replay(so_far, settings))
    view = screen(tmp_path, T0 + 5 * S)
    sig = view["session"]["signal"]
    assert (sig["level"], sig["label"]) == ("pause", "Reminder · entry without a day plan")
    assert sig["sub"][1] == "Not a rule break. You can still set today's plan."
    assert [a.get("word") for a in view["session"]["alerts"]] == ["Reminder"]
    write_day(tmp_path, records, close_ms=None)
    write_alerts(tmp_path / f"alerts_{DAY}.jsonl", settings, alerts)
    view = screen(tmp_path, T0 + 300 * S)
    day = facts(view, [])
    assert day["broken"]["count"] == 0
    assert {k["key"]: k["value"] for k in day["kept"]}["rules"] == "2 of 2"
    assert "no_plan" in [a["code"] for a in view["alerts"]]  # still on the day's record


def test_the_report_page_counts_the_same_codes_as_no_breaks():
    page = files("blackbox").joinpath("web/dashboard.html").read_text("utf-8")
    listed = re.search(r"const STATE = new Set\((\[.*?\])\)", page)[1]
    assert set(json.loads(listed)) == STATE_CODES


# --------------------------------------------------------------------------- live


@pytest.mark.parametrize("planned", [False, True])
def test_live_and_a_replay_of_its_log_agree(tmp_path, planned):
    """The recorder logs the setting; the rule goes by the log, live and in a replay."""
    clock = Clock(T0 - 20 * S)
    log = RawLog(tmp_path, clock)
    live, _ = make(tmp_path, clock=clock)
    live.catch_up(tmp_path / "none.jsonl", DAY)
    live.notify_from = 0
    log.listener = live.on_record

    def note(on):
        log.meta("day_plan", on=on)
        log.keep("day_plan", on=on)

    live.day_plan, live.on_day_plan = (lambda: day_plan_on(tmp_path)), note
    live.look_at_day_plan()  # nothing says whether the trader plans the day
    set_display(tmp_path, "day_plan", False)
    live.look_at_day_plan()
    set_display(tmp_path, "day_plan", True)
    if planned:
        save(tmp_path, PLAN, T0 - 10 * S)
    for rec in DAY_OF_TWO:
        while clock.t + 250 < rec["recv_ms"]:
            clock.t += 250
            live.tick()
        clock.t = rec["recv_ms"]
        log.write_obj(rec["src"], rec["frame"], rec["recv_ms"])
    run_live(live, clock, [])
    live.close()
    log.close()
    assert not live.failed
    records = list(read_log(tmp_path / f"events_{DAY}.jsonl"))
    noted = [r["frame"]["on"] for r in records if r["frame"].get("type") == "day_plan"]
    assert noted == [False, True]  # at the start and at the change, not every second
    again = replay(records, parse({}), read_plans(plan_path(tmp_path, DAY)))
    assert sorted(map(key, file_alerts(tmp_path))) == sorted(key(a.as_dict()) for a in again)
    assert ("no_plan" in {a.code for a in again}) is not planned


def test_the_recorder_logs_the_setting_at_its_start(tmp_path):
    for name, says, logged in (
        ("on", True, [True]),
        ("off", False, [False]),
        ("by_hand", None, []),
    ):
        (folder := tmp_path / name).mkdir()
        live = LiveAlerts(parse({}), folder, status=lambda _: None)
        live.day_plan = lambda says=says: says
        metas = _record_once(folder, alerts=live)
        assert [m["on"] for m in metas if m["type"] == "day_plan"] == logged, name


def test_the_setting_opens_every_new_day_file(tmp_path):
    clock = Clock(T0)
    log = RawLog(tmp_path, clock)
    log.meta("day_plan", on=True)
    log.keep("day_plan", on=True)
    clock.t += 24 * 3600 * S
    log.write_obj("account", {"type": "heartbeat", "time": clock.t})
    path = log.path
    log.close()
    kinds = [r["frame"]["type"] for r in read_log(path)]
    assert kinds == ["rotate", "day_plan", "midnight", "heartbeat"]  # before the first frame


def test_what_the_file_says_wins_over_the_default(tmp_path):
    assert day_plan_on(tmp_path) is None and day_plan_on(tmp_path, True) is True
    set_display(tmp_path, "hide_accounts", True)
    assert day_plan_on(tmp_path, True) is True
    set_display(tmp_path, "day_plan", False)
    assert day_plan_on(tmp_path, True) is False

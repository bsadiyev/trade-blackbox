"""Stage 10b (D55): the risk zone, the break on schedule and the day plan over the rules."""

from __future__ import annotations

import json
import time as clock
from datetime import UTC, date, datetime, timedelta
from importlib import resources
from zoneinfo import ZoneInfo

import pytest
from test_alerts import S, long_trade, run, win
from test_app import _cookie, _post, _setup, _used, served  # noqa: F401 (pytest fixture)
from test_live_alerts import Clock, arrived, make, run_live
from test_rebuild import T0, heartbeat

from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.editor import lock_records
from blackbox.alerts.live import plan_chips, read_alert_file
from blackbox.alerts.plan import (
    check,
    day_plan_on,
    first_entry_ms,
    form,
    last_plan,
    merge,
    no_session,
    no_session_ms,
    page_state,
    parse_start,
    plan_path,
    read_plans,
    rule_start,
    save,
    save_no_session,
)
from blackbox.alerts.rules import session_start
from blackbox.days import trading_day
from blackbox.logfiles import compress_log
from blackbox.session import mark_pause_entries, pauses, signal

MAX5 = {"max_trades": {"template": "daily_limit", "count": "trades", "max": 5}}
ZONE = {"risk_zone": {"enabled": True, "threshold": 1.5}}
BREAK = {"scheduled_break": {"enabled": True, "after_min": 1, "minutes": 1}}
NY = ZoneInfo("America/New_York")
T0_NY = datetime.fromtimestamp(T0 / 1000, UTC).astimezone(NY).strftime("%H:%M")  # T0 is on a minute


def only(alerts, rule):
    return [a for a in alerts if a.rule == rule]


def timed(records):
    """Records arriving at their server time, so a plan saved between them applies in order."""
    return [arrived(r, 0) for r in records]


def version(at_ms, rules, day=None, start=None):
    day = day or trading_day(at_ms).isoformat()
    return {"recv_ms": at_ms, "day": day, "rules": rules, "start": start}


# --------------------------------------------------------------------------- risk zone


def test_risk_zone_once_when_the_day_reaches_a_typical_good_day():
    recs = [*win(0, "a"), *win(60 * S, "b"), *win(120 * S, "c")]  # +0.8 USD each
    (a,) = only(run(recs, ZONE), "risk_zone")
    assert a.trade_no == 2 and a.severity == "info"
    assert a.data["result"] == pytest.approx(1.6) and a.data["threshold"] == 1.5
    assert a.message == "Past your good-day mark ($1.50). Risk zone"
    assert only(run(recs), "risk_zone") == []  # off by default


def test_risk_zone_when_the_day_is_exactly_a_typical_good_day():
    """Three wins of 2.3 add up to 6.8999999999999995."""
    recs = [r for n in range(3) for r in long_trade(n * 60 * S, f"w{n}", 5 * S, exit_price=102.5)]
    for threshold, told in ((6.9, [3]), (6.91, [])):
        rules = {"risk_zone": {"enabled": True, "threshold": threshold}}
        assert [a.trade_no for a in only(run(recs, rules), "risk_zone")] == told


# --------------------------------------------------------------------------- scheduled break


def break_day():
    return [
        *long_trade(0, "a", 5 * S),  # first fill: the session starts
        *long_trade(90 * S, "b", 5 * S),  # inside the break (60-120 s)
        heartbeat(200 * S),
    ]


def test_scheduled_break_holds_a_pause_and_reports_an_entry_in_it():
    alerts = run(break_day(), BREAK)
    brk, entry = only(alerts, "scheduled_break")
    assert (brk.code, brk.time, brk.severity) == ("scheduled_break", T0 + 60 * S, "pause")
    assert brk.data["countdown_sec"] == 60 and brk.message == "Break on schedule · countdown 1:00"
    assert (entry.code, entry.trade_no, entry.severity) == ("entry_in_break", 2, "pause")
    assert entry.data["left_sec"] == pytest.approx(30)
    assert only(run(break_day()), "scheduled_break") == []  # off by default


def test_scheduled_break_on_the_session_screen():
    row = {"time_ms": T0 + 60 * S, "code": "scheduled_break", "account": 1,
           "severity": "pause", "data": {"countdown_sec": 600, "after_min": 60}}  # fmt: skip
    zone = {"time_ms": T0 + 30 * S, "code": "risk_zone", "account": 1, "severity": "info",
            "data": {"threshold": 300.0}}  # fmt: skip
    (p,) = pauses([row], [], 0)
    assert p["kind"] == "break" and p["minutes"] == 10 and p["released_ms"] is None
    accounts = [{"no": 1}, {"no": 2}]
    view = {"alerts": [zone, row], "plan": [], "positions": [], "accounts": [], "trades": []}
    sig = signal({**view, "accounts": [a | {"summary": {"closed": 0}} for a in accounts]},
                 [p], set(), T0 + 61 * S)  # fmt: skip
    assert sig["level"] == "pause" and sig["label"] == "Break · on schedule"
    assert sig["phrase"] == "Break. Step away from the desk." and sig["pause"]["kind"] == "break"
    assert sig["sub"] == [
        "Your plan: a break 60 min after the session start, countdown 10:00. "
        "It covers all 2 accounts."
    ]
    assert sig["zone"] == {"threshold": 300.0, "at_ms": T0 + 30 * S}  # stays for the day
    trades = [{"entry_ms": T0 + 700 * S}]  # after the countdown, before "I'm back"
    mark_pause_entries(trades, [p], True)
    assert trades[0]["pause_entry"] == "break"


# --------------------------------------------------------------------------- the plan's form


RULES = {
    **MAX5,
    "loss_r": {"template": "daily_limit", "count": "loss_r", "max": 3},
    "size_vs_base": {"base_usd": 100.0},
    **{k: {**v, "after_min": 60, "minutes": 10} for k, v in BREAK.items()},
    "risk_zone": {"enabled": True, "threshold": 300.0},
}


def test_plan_form_rows_in_the_order_of_the_page():
    ceiling = parse({"rules": RULES}).rules
    rows = form(ceiling, None, None, False, day=date(2026, 12, 24))
    assert [r["key"] for r in rows] == [
        "base", "limit.loss_r", "limit.max_trades", "session", "start", "break", "pause",
        "risk_zone",
    ]  # fmt: skip
    got = {r["key"]: r for r in rows}
    assert got["limit.max_trades"]["name"] == "Max trades per day"
    assert got["base"]["inputs"] == [
        {
            "id": "size_vs_base.base_usd", "rule": "size_vs_base", "param": "base_usd",
            "kind": "float", "min": 0, "max": None, "above": False, "whole": False,
            "seconds": False, "prefix": "$", "unit": "", "tighter": "lower", "off": 0,
            "value": 100.0, "ceiling": 100.0, "setting": 100.0,
        }
    ]  # fmt: skip
    base = got["base"]
    assert (base["name"], base["k"], base["quiet"]) == ("Usual risk", 1.5, False)
    # two numbers of one rule stand in one row, each with its word
    assert got["break"]["words"] == ["after", "for"] and got["pause"]["words"] == ["after", "pause"]
    assert [(i["param"], i["value"], i["seconds"]) for i in got["pause"]["inputs"]] == [
        ("losses", 2, False), ("countdown_sec", 120, True),
    ]  # fmt: skip
    # the start is a time of day, no number: it has nothing stricter
    assert got["start"] == {
        "key": "start", "name": "Session start", "inputs": [], "value": None, "fixed": None,
        "counts": ["session", "break"],
    }  # fmt: skip
    assert all(i["rule"] != "stop_within" for r in rows for i in r["inputs"])  # settings only


def test_the_start_of_the_rules_is_given_in_new_york_time():
    """The rules may have the start by the clock, in a time zone of their own; the page and the
    plan file speak of New York (D145)."""
    timed = {"enabled": True, "mode": "time", "start": "14:30", "timezone": "Europe/London"}
    (spec,) = [
        s for s in parse({"rules": {"session_deadline": timed}}).rules
        if s.template == "session_deadline"
    ]  # fmt: skip
    assert rule_start(spec, date(2026, 12, 24)) == "09:30"
    # two weeks of March New York has summer time and London has not
    assert rule_start(spec, date(2026, 3, 16)) == "10:30"
    row = next(r for r in form([spec], None, None, False) if r["key"] == "start")
    assert row["fixed"] is not None and row["value"] is None and row["counts"] == ["session"]


def test_plan_form_prefills_from_the_last_plan_and_tightens_after_the_entry():
    ceiling = parse({"rules": RULES}).rules
    three = lambda i: (i["value"], i["ceiling"], i["setting"])  # noqa: E731
    last = version(T0 - 86_400_000, {"loss_r": {"max": 2}, "max_trades": {"max": 9}}, start="09:30")
    rows = {r["key"]: r for r in form(ceiling, None, last, False)}
    assert three(rows["limit.loss_r"]["inputs"][0]) == (2.0, 3.0, 3.0)
    assert rows["limit.max_trades"]["inputs"][0]["value"] == 5  # 9 is looser: the rule
    assert rows["start"]["value"] == "09:30"
    today = version(T0, {"loss_r": {"max": 1}}, start="10:00")
    rows = {r["key"]: r for r in form(ceiling, today, last, True)}
    # today's plan is the ceiling now; the rule is still there to compare with
    assert three(rows["limit.loss_r"]["inputs"][0]) == (1.0, 1.0, 3.0)
    assert rows["start"]["value"] == "10:00"
    # an entry without a plan: the rules hold, so nothing of the last plan is offered
    rows = {r["key"]: r for r in form(ceiling, None, last, True)}
    assert three(rows["limit.loss_r"]["inputs"][0]) == (3.0, 3.0, 3.0)
    assert rows["start"]["value"] is None


def test_plan_form_a_rule_off_in_the_settings_may_be_turned_on_for_the_day():
    # base_usd = 0 turns size_vs_base off: any base in the plan is stricter, not "above the rule"
    ceiling = parse({"rules": {"size_vs_base": {"base_usd": 0}}}).rules
    (row,) = [r for r in form(ceiling, None, None, False) if r["key"] == "base"]
    assert row["inputs"][0]["off"] == 0 and row["inputs"][0]["ceiling"] == 0
    plan, errors = check(ceiling, {"rules": {"size_vs_base": {"base_usd": 25}}}, None, False)
    assert errors == [] and plan["rules"] == {"size_vs_base": {"base_usd": 25.0}}
    specs, applied = merge(ceiling, plan["rules"])
    assert applied == {"size_vs_base": {"base_usd": 25.0}}


# --------------------------------------------------------------------------- the plan's checks


def test_plan_may_match_or_tighten_the_rules_never_loosen():
    ceiling = parse({"rules": MAX5}).rules
    plan, errors = check(ceiling, {"rules": {"max_trades": {"max": 3}}}, None, False)
    assert errors == [] and plan["rules"] == {"max_trades": {"max": 3.0}}
    plan, errors = check(ceiling, {"rules": {"max_trades": {"max": 5}}}, None, False)
    assert errors == [] and plan["rules"] == {}  # equal to the rules: nothing to store
    _, errors = check(ceiling, {"rules": {"max_trades": {"max": 8}}}, None, False)
    assert len(errors) == 1 and "above your rule" in errors[0]
    _, errors = check(ceiling, {"rules": {"fast_reentry": {"window_sec": 99}}}, None, False)
    assert "not part of the day plan" in errors[0]
    stop = parse({"rules": {"stop": {"template": "stop_within", "seconds": 30}}}).rules
    _, errors = check(stop, {"rules": {"stop": {"seconds": 10}}}, None, False)
    assert "not part of the day plan" in errors[0]  # set in the settings only
    _, errors = check(ceiling, {"rules": {"risk_zone": {"threshold": 1}}}, None, False)
    assert "not a rule in force" in errors[0]  # off by default: the plan does not turn it on


def test_after_the_first_entry_the_plan_only_tightens_and_the_start_stays():
    ceiling = parse({"rules": MAX5}).rules
    before = {"rules": {"max_trades": {"max": 3.0}}, "start": "09:30"}
    _, errors = check(ceiling, {"rules": {"max_trades": {"max": 4}}}, before, True)
    assert "only be tightened" in errors[0]
    plan, errors = check(ceiling, {"rules": {"max_trades": {"max": 2}}}, before, True)
    assert errors == [] and plan["rules"] == {"max_trades": {"max": 2.0}}
    assert plan["start"] == "09:30"  # not posted: kept
    plan, errors = check(ceiling, {"rules": {}}, before, True)  # left out: kept, not loosened
    assert errors == [] and plan["rules"] == {"max_trades": {"max": 3.0}}
    _, errors = check(ceiling, {"start": "10:00"}, before, True)
    assert "can't move after the first entry" in errors[0]
    plan, errors = check(
        ceiling, {"rules": {"max_trades": {"max": 4}}, "start": "9:45"}, None, False
    )
    assert errors == [] and plan["start"] == "09:45"  # before the first entry: free


def test_plan_start_and_state_scales():
    assert parse_start("9:30") == "09:30" and parse_start("") is None and parse_start(None) is None
    for bad in ("24:00", "9.30", "nine", 930):
        with pytest.raises(ValueError):
            parse_start(bad)
    ceiling = parse({}).rules
    _, errors = check(ceiling, {"start": "25:00"}, None, False)
    assert errors[0].startswith("session start")
    plan, errors = check(ceiling, {"state": {"sleep": 4, "pressure": None}}, None, False)
    assert errors == [] and plan["state"] == {"sleep": 4, "pressure": None, "composure": None}
    _, errors = check(ceiling, {"state": {"composure": 6}}, None, False)
    assert errors and errors[0].startswith("composure")
    _, errors = check(ceiling, {"state": {"composure": True}}, None, False)
    assert errors


def test_merge_ignores_a_looser_value_and_sets_one_session_start():
    specs = parse({"rules": {**MAX5, **BREAK, "warmup": {"enabled": True}}}).rules
    merged, applied = merge(specs, {"max_trades": {"max": 9}, "fast_reentry": {"window_sec": 1}})
    assert applied == {} and merged == specs
    merged, applied = merge(specs, {"max_trades": {"max": 2}}, "9:30")
    (spec,) = [s for s in merged if s.name == "max_trades"]
    assert spec.settings["max"] == 2.0 and applied["max_trades"] == {"max": 2.0}
    assert spec.params_id != next(s for s in specs if s.name == "max_trades").params_id
    session = {"mode": "time", "start": "09:30", "timezone": "America/New_York"}
    for name in ("session_deadline", "scheduled_break", "warmup"):
        assert applied[name] == session
        assert {
            k: next(s for s in merged if s.name == name).settings[k] for k in session
        } == session


def test_the_plan_start_moves_the_session_deadline():
    settings = parse({"rules": {"session_deadline": {"minutes": 10}}})
    recs = timed([*long_trade(5 * 60 * S, "a", 5 * S), heartbeat(16 * 60 * S)])
    (by_fill,) = only(replay(recs, settings), "session_deadline")
    assert by_fill.time == T0 + 15 * 60 * S and "since the first fill" in by_fill.message
    plans = [version(T0 - 60 * S, {}, start=T0_NY)]
    (by_plan,) = only(replay(recs, settings, plans), "session_deadline")
    assert by_plan.time == T0 + 10 * 60 * S and "since the session start" in by_plan.message


def test_plan_file_round_trip_no_session_and_first_fill(tmp_path):
    at = T0 + 30 * S
    plan = {"rules": {"max_trades": {"max": 3.0}}, "start": "09:30", "state": {"sleep": 2}}
    row = save(tmp_path, plan, at)
    path = plan_path(tmp_path, trading_day(at).isoformat())
    assert no_session_ms(path) is None
    save_no_session(tmp_path, at + S)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("not json\n")
    (v,) = read_plans(path)  # "No session today" is not a plan
    assert v["recv_ms"] == at and v["rules"] == row["rules"] and v["start"] == "09:30"
    assert v["state"] == {"sleep": 2, "pressure": None, "composure": None}
    assert no_session_ms(path) == at + S
    assert read_plans(tmp_path / "plan_1999-01-01.jsonl") == []
    later = trading_day(at) + timedelta(days=3)
    assert last_plan(tmp_path, later)["recv_ms"] == at
    assert last_plan(tmp_path, trading_day(at) + timedelta(days=30)) is None  # too far back

    log = tmp_path / "events.jsonl"
    assert first_entry_ms(log) is None
    log.write_text(json.dumps(heartbeat(0)) + "\n", encoding="utf-8")
    assert first_entry_ms(log) is None
    recs = [heartbeat(0), *long_trade(10 * S, "a", 5 * S)]
    log.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    assert first_entry_ms(log) is not None
    recs = [arrived(r, 0) for r in long_trade(10 * S, "a", 5 * S)[:1]]  # its batch is still open
    log.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    assert first_entry_ms(log) == recs[0]["recv_ms"]


def test_no_session_today_keeps_the_answers_only_when_there_are_any(tmp_path):
    at = T0 + 30 * S
    path = plan_path(tmp_path, trading_day(at).isoformat())
    empty = {"sleep": None, "pressure": None, "composure": None}
    save_no_session(tmp_path, at, empty)
    assert json.loads(path.read_text("utf-8")) == {"type": "no_session", "recv_ms": at}
    assert no_session(path) == {"recv_ms": at, "state": empty}
    save_no_session(tmp_path, at + S, empty | {"sleep": 2})
    assert no_session(path) == {"recv_ms": at + S, "state": empty | {"sleep": 2}}

    def shown():
        return page_state([], True, trading_day(at), path, None, None, None)["state"]["sleep"]

    assert shown() == 2
    save(tmp_path, {"rules": {}, "start": None, "state": {"sleep": 5}}, at + 2 * S)
    assert shown() == 5  # what was said last


# --------------------------------------------------------------------------- the app


def test_app_plan_screen_save_and_switch(served):  # noqa: F811 (pytest fixture)
    app, client, run_, tmp_path = served
    _setup(app, client, tmp_path)
    app.store.alerts_path.write_text(
        '[rules.max_trades]\ntemplate = "daily_limit"\ncount = "trades"\nmax = 5\n',
        encoding="utf-8",
    )
    h = _cookie(app)
    page = client.get("/plan/", headers=h)
    assert page.status_code == 200 and "Today's plan" in page.text
    assert "__BLACKBOX_ASSETS__" not in page.text
    state = client.get("/api/plan", headers=h).json()
    assert state["enabled"] is True and state["saved_ms"] is None and state["entered"] is False
    assert state["source"] == "settings" and state["no_session_ms"] is None
    row = next(r for r in state["rows"] if r["key"] == "limit.max_trades")
    assert row["inputs"][0]["ceiling"] == 5 and row["inputs"][0]["value"] == 5

    r = _post(app, client, "/api/plan/save", {"rules": {"max_trades": {"max": 7}}})
    assert r.status_code == 400 and "above your rule" in r.json()["message"]
    body = {"rules": {"max_trades": {"max": 3}}, "start": "09:30", "state": {"sleep": 3}}
    assert _post(app, client, "/api/plan/save", body).json()["ok"] is True
    state = client.get("/api/plan", headers=h).json()
    assert state["source"] == "today" and state["state"]["sleep"] == 3
    row = next(r for r in state["rows"] if r["key"] == "limit.max_trades")
    assert row["inputs"][0]["value"] == 3.0
    assert next(r for r in state["rows"] if r["key"] == "start")["value"] == "09:30"
    assert not run_.calls  # saving alone starts nothing

    data = app.store.settings().data_path()
    assert _post(app, client, "/api/display", {"day_plan": False}).json()["ok"] is True
    assert app.store.settings().day_plan is False and day_plan_on(data) is False  # `record` knows
    assert client.get("/api/state", headers=h).json()["settings"]["day_plan"] is False
    assert _post(app, client, "/api/display", {"day_plan": "no"}).status_code == 400


def test_app_no_session_today_and_start_opens_the_plan_again(served):  # noqa: F811
    app, client, run_, tmp_path = served
    _setup(app, client, tmp_path)
    _used(app)
    r = _post(app, client, "/api/plan/no-session", {"state": {"sleep": 9}})
    assert r.status_code == 400 and "sleep" in r.json()["message"]
    r = _post(app, client, "/api/plan/no-session", {"state": {"sleep": 2}})
    assert r.json()["ok"] is True and isinstance(r.json()["at_ms"], int)
    state = client.get("/api/plan", headers=_cookie(app)).json()
    assert state["no_session_ms"] == r.json()["at_ms"] and state["saved_ms"] is None
    assert state["state"]["sleep"] == 2  # the answers are kept with it (D145)
    r = _post(app, client, "/api/record/start")
    assert r.status_code == 409 and r.json()["need_plan"] is True  # the day can still start
    assert _post(app, client, "/api/plan/save", {"record": True}).json()["ok"] is True
    assert run_.started.wait(5)
    assert day_plan_on(app.store.settings().data_path()) is True  # `record` knows the switch


def test_app_after_the_end_of_the_day_the_plan_is_read_only(served):  # noqa: F811
    from blackbox.presses import record_press

    app, client, run_, tmp_path = served
    _setup(app, client, tmp_path)
    h = _cookie(app)
    assert _post(app, client, "/api/plan/save", {"state": {"sleep": 4}}).json()["ok"] is True
    s = app.store.settings()
    day = client.get("/api/plan", headers=h).json()["day"]
    now = int(datetime.now(UTC).timestamp() * 1000)
    record_press(s.data_path(), "close", now, None, env=s.env)
    state = client.get("/api/plan", headers=h).json()
    assert state["closed_ms"] == now and state["closed_by_limit"] is False
    assert state["state"]["sleep"] == 4  # what held is still shown
    path = plan_path(s.data_path(), day)
    before = path.read_bytes()
    r = _post(app, client, "/api/plan/save", {"state": {"sleep": 1}})
    assert r.status_code == 409 and r.json()["message"] == "The day is ended."
    assert path.read_bytes() == before


def test_app_the_first_start_asks_for_no_plan_on_a_day_that_is_ended(served):  # noqa: F811
    from blackbox.presses import record_press

    app, client, run_, tmp_path = served
    _setup(app, client, tmp_path)
    _used(app)
    assert _post(app, client, "/api/record/start").json()["need_plan"] is True
    s = app.store.settings()
    now = int(datetime.now(UTC).timestamp() * 1000)
    record_press(s.data_path(), "close", now, None, env=s.env)
    assert _post(app, client, "/api/record/start").json()["ok"] is True  # it has none to make
    assert run_.started.wait(5)


def test_app_start_without_a_plan_when_the_switch_is_off(served):  # noqa: F811
    app, client, run_, tmp_path = served
    _setup(app, client, tmp_path)
    assert _post(app, client, "/api/display", {"day_plan": False}).json()["ok"] is True
    assert _post(app, client, "/api/record/start").json()["ok"] is True
    assert run_.started.wait(5)


# --------------------------------------------------------------------------- the engine


def three_trades():
    return timed([*long_trade(0, "a", 5 * S), *long_trade(60 * S, "b", 5 * S),
                  *long_trade(120 * S, "c", 5 * S), heartbeat(200 * S)])  # fmt: skip


def test_plan_applies_from_the_time_it_was_saved():
    settings = parse({"rules": MAX5})
    assert only(replay(three_trades(), settings), "max_trades") == []
    plans = [version(T0 + 50 * S, {"max_trades": {"max": 2}})]
    reached, over = only(replay(three_trades(), settings, plans), "max_trades")
    assert (reached.code, reached.trade_no) == ("daily_limit", 2)
    assert (over.code, over.trade_no) == ("entry_over_limit", 3)
    ceiling_id = next(s.params_id for s in settings.rules if s.name == "max_trades")
    assert reached.params_id != ceiling_id  # the alert names the settings it was made with
    late = [version(T0 + 130 * S, {"max_trades": {"max": 2}})]  # after the third entry
    (passed,) = only(replay(three_trades(), settings, late), "max_trades")  # the day is over (D156)
    assert (passed.code, passed.time, passed.trade_no) == ("daily_limit", T0 + 130 * S, None)


def test_plan_of_another_day_and_a_looser_plan_change_nothing():
    settings = parse({"rules": MAX5})
    other = [version(T0 + 50 * S, {"max_trades": {"max": 1}}, day="1999-01-01")]
    assert only(replay(three_trades(), settings, other), "max_trades") == []
    looser = [version(T0 + 50 * S, {"max_trades": {"max": 9}})]
    assert only(replay(three_trades(), settings, looser), "max_trades") == []


def test_alert_file_carries_the_plan_and_the_screen_chips_follow_it(tmp_path):
    brk = {"scheduled_break": {**BREAK["scheduled_break"], "after_min": 60}}
    settings = parse({"rules": {**MAX5, **brk}})
    plans = [version(T0 + 50 * S, {"max_trades": {"max": 2}, "scheduled_break": {"after_min": 45}})]
    path = tmp_path / "alerts.jsonl"
    lines: list = []
    replay(three_trades(), settings, plans, rows=lines)
    write_alerts(path, settings, lines)
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert rows[1]["type"] == "plan" and rows[1]["rules"]["max_trades"] == {"max": 2.0}
    view = read_alert_file(path)
    assert view["trade_limit"] == 2.0
    chips = {c["label"]: c["value"] for c in view["plan"]}
    assert chips["Trade limit"] == "2" and chips["Break"] == "1 min after 45 min"


def test_chips_with_the_plan_start_show_the_session_and_the_break_as_times():
    rules = {
        "d": {"template": "session_deadline",
              "params": {"minutes": 120, "mode": "time", "start": "09:30"}},
        "b": {"template": "scheduled_break",
              "params": {"after_min": 60, "minutes": 10, "mode": "time", "start": "09:30"}},
        "z": {"template": "risk_zone", "params": {"threshold": 300.0}},
        "l": {"template": "daily_limit", "params": {"count": "loss_r", "max": 2}},
    }  # fmt: skip
    chips = [(c["label"], c["value"]) for c in plan_chips(rules)]
    assert chips == [
        ("Daily limit", "2 R"),
        ("Session", "09:30–11:30"),
        ("Break", "10:30–10:40"),
        ("Risk zone", "$300"),
    ]


def test_live_alerts_pick_up_a_plan_saved_during_the_session(tmp_path):
    clock = Clock(T0 - 1)
    live, statuses = make(tmp_path, rules=MAX5, clock=clock)
    day = trading_day(T0).isoformat()
    live.catch_up(tmp_path / "none.jsonl", day)
    live.notify_from = 0
    records = three_trades()
    run_live(live, clock, records[:2])  # the first trade
    save(tmp_path, {"rules": {"max_trades": {"max": 2}}, "state": {}}, clock.t)
    run_live(live, clock, records[2:])
    live.close()
    text = (tmp_path / f"alerts_{day}.jsonl").read_text("utf-8")
    rows = [json.loads(x) for x in text.splitlines()]
    assert [r["type"] for r in rows][:2] == ["config", "plan"]
    codes = [r["code"] for r in rows if r["type"] == "alert" and r["rule"] == "max_trades"]
    assert codes == ["daily_limit", "entry_over_limit"]
    assert any(s.startswith("day plan applied: max_trades.max 2") for s in statuses)
    assert not live.failed


def test_a_looser_value_is_offered_what_holds():
    """The plan page says what today allows and offers "Use $50"; it sends no one to the settings
    to get round the lock, which only loosens from the next trading day (D38)."""
    page = resources.files("blackbox").joinpath("web/plan.html").read_text("utf-8")
    assert "Change it in settings" not in page
    assert "data-use=" in page and "a number can only get stricter" in page
    says = page.split("function says()")[1].split("const PANE")[0]  # what it says of the lock
    assert "#rules" not in says and "<a " not in says


def test_the_plan_page_counts_from_the_same_answer_as_its_rows():
    """The menu, the bar and the rows of the plan page once could say different things about one
    number: all three ask `status` (D145)."""
    page = resources.files("blackbox").joinpath("web/plan.html").read_text("utf-8")
    parts = {name: page.split(f"function {name}(")[1].split("\n}")[0] for name in
             ("status", "barText", "update")}  # fmt: skip
    assert "const wrongRow = () => plan.rows.find((r) => status(r).bad);" in page
    assert "const count = (kind) => plan.rows.filter((r) => status(r).kind === kind)" in page
    for name in ("barText", "update"):
        assert "wrongRow()" in parts[name] and "count(" in parts[name]
    assert "direction(" in parts["status"] and "badNumber(" in parts["status"]
    assert "direction(" not in parts["barText"] and "badNumber(" not in parts["barText"]


def test_the_limit_on_rule_breaks_is_a_row_that_can_only_be_lowered():
    rule = {"max_rule_breaks": {"template": "daily_limit", "count": "breaks", "max": 3}}
    specs = parse({"rules": rule}).rules
    row = next(r for r in form(specs, None, None, False) if r["key"] == "limit.max_rule_breaks")
    assert row["name"] == "Max rule breaks per day" and row["inputs"][0]["ceiling"] == 3
    assert check(specs, {"rules": {"max_rule_breaks": {"max": 2}}}, None, False)[1] == []
    assert check(specs, {"rules": {"max_rule_breaks": {"max": 4}}}, None, False)[1] != []


@pytest.mark.skipif(
    not hasattr(clock, "tzset"), reason="the time zone of a process: not on Windows"
)
@pytest.mark.parametrize("day", [date(2026, 11, 1), date(2027, 3, 14), date(2026, 12, 2)])
def test_a_local_start_on_a_day_the_clocks_change(day, monkeypatch):
    """09:30 is 09:30 by the clock on the wall, also asked for before the clocks change at 2:00."""
    monkeypatch.setenv("TZ", "America/New_York")
    clock.tzset()
    try:
        for asked in (0, 1, 5, 12):  # the hour
            t = datetime(day.year, day.month, day.day, asked, 30, tzinfo=NY).timestamp() * 1000
            start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=NY).timestamp() * 1000
            for zone in ("local", "America/New_York"):
                p = {"mode": "time", "timezone": zone, "start": "09:30"}
                assert session_start(p, t, None) == start, (asked, zone)
    finally:
        monkeypatch.undo()
        clock.tzset()


def test_a_compressed_log_is_read_as_well(tmp_path):
    log = tmp_path / "events_2026-12-02.jsonl"
    lines = [
        {"recv_ms": T0, "src": "meta", "frame": {"type": "alert_settings", "applied": {}}},
        *long_trade(10 * S, "a", 5 * S),
    ]
    log.write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in lines), "utf-8")
    first, records = first_entry_ms(log), list(lock_records(log))
    assert first is not None and records == lines[:1]
    packed = compress_log(log)
    assert packed.suffix == ".gz" and not log.exists()
    assert (first_entry_ms(packed), list(lock_records(packed))) == (first, records)

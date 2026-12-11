"""Stage 10b (D55): the risk zone, the break on schedule and the day plan over the rules."""

from __future__ import annotations

import json

import pytest
from test_alerts import S, long_trade, run, win
from test_app import _cookie, _post, _setup, served  # noqa: F401 (pytest fixture)
from test_live_alerts import Clock, arrived, make, run_live
from test_rebuild import T0, heartbeat

from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.live import read_alert_file
from blackbox.alerts.plan import (
    check,
    fields,
    first_fill_ms,
    merge,
    plan_path,
    read_plans,
    save,
)
from blackbox.days import trading_day
from blackbox.session import pauses, signal

MAX5 = {"max_trades": {"template": "daily_limit", "count": "trades", "max": 5}}


def only(alerts, rule):
    return [a for a in alerts if a.rule == rule]


def timed(records):
    """Records arriving at their server time, so a plan saved between them applies in order."""
    return [arrived(r, 0) for r in records]


def version(at_ms, rules, day=None):
    return {"recv_ms": at_ms, "day": day or trading_day(at_ms).isoformat(), "rules": rules}


# --------------------------------------------------------------------------- risk zone


def test_risk_zone_once_when_the_day_reaches_a_typical_good_day():
    recs = [*win(0, "a"), *win(60 * S, "b"), *win(120 * S, "c")]  # +0.8 USD each
    (a,) = only(run(recs, {"risk_zone": {"threshold": 1.5}}), "risk_zone")
    assert a.trade_no == 2 and a.severity == "info"
    assert a.data["result"] == pytest.approx(1.6) and a.data["threshold"] == 1.5
    assert "Risk zone" in a.message and "congrat" not in a.message.lower()
    assert only(run(recs), "risk_zone") == []  # threshold 0: silent


# --------------------------------------------------------------------------- scheduled break


def break_day():
    return [
        *long_trade(0, "a", 5 * S),  # first fill: the session starts
        *long_trade(90 * S, "b", 5 * S),  # inside the break (60-120 s)
        heartbeat(200 * S),
    ]


def test_scheduled_break_holds_a_pause_and_reports_an_entry_in_it():
    alerts = run(break_day(), {"scheduled_break": {"after_min": 1, "minutes": 1}})
    brk, entry = only(alerts, "scheduled_break")
    assert (brk.code, brk.time, brk.severity) == ("scheduled_break", T0 + 60 * S, "pause")
    assert brk.data["countdown_sec"] == 60
    assert (entry.code, entry.trade_no, entry.severity) == ("entry_in_break", 2, "violation")
    assert entry.data["left_sec"] == pytest.approx(30)
    assert only(run(break_day()), "scheduled_break") == []  # after_min 0: off


def test_scheduled_break_on_the_session_screen():
    row = {"time_ms": T0 + 60 * S, "code": "scheduled_break", "account": 1,
           "severity": "pause", "data": {"countdown_sec": 600}}  # fmt: skip
    (p,) = pauses([row], [], 0)
    assert p["kind"] == "break" and p["minutes"] == 10 and p["released_ms"] is None
    view = {"alerts": [row], "plan": [], "positions": [], "accounts": [], "trades": []}
    sig = signal(view, [p], set(), T0 + 61 * S)
    assert sig["level"] == "pause" and sig["label"] == "Pause · scheduled break"


# --------------------------------------------------------------------------- the plan's checks


def test_plan_fields_show_the_ceiling_of_rules_in_force():
    ceiling = parse({"rules": {**MAX5, "size_vs_base": {"base_usd": 50.0}}}).rules
    got = {(f["rule"], f["param"]): f for f in fields(ceiling)}
    assert got[("max_trades", "max")]["ceiling"] == 5 and got[("max_trades", "max")]["label"]
    assert got[("size_vs_base", "base_usd")]["ceiling"] == 50.0
    assert ("risk_zone", "threshold") in got and ("scheduled_break", "after_min") in got
    off = parse({"rules": {**MAX5, "max_trades": {**MAX5["max_trades"], "enabled": False}}})
    assert ("max_trades", "max") not in {(f["rule"], f["param"]) for f in fields(off.rules)}


def test_plan_may_match_or_tighten_the_rules_never_loosen():
    ceiling = parse({"rules": MAX5}).rules
    plan, errors = check(ceiling, {"rules": {"max_trades": {"max": 3}}}, None, False)
    assert errors == [] and plan["rules"] == {"max_trades": {"max": 3.0}}
    plan, errors = check(ceiling, {"rules": {"max_trades": {"max": 5}}}, None, False)
    assert errors == [] and plan["rules"] == {}  # equal to the rules: nothing to store
    _, errors = check(ceiling, {"rules": {"max_trades": {"max": 8}}}, None, False)
    assert len(errors) == 1 and "looser than your rules" in errors[0]
    _, errors = check(ceiling, {"rules": {"fast_reentry": {"window_sec": 99}}}, None, False)
    assert "not part of the day plan" in errors[0]
    _, errors = check(ceiling, {"rules": {"nope": {"max": 1}}}, None, False)
    assert "not a rule in force" in errors[0]


def test_plan_turns_on_a_rule_that_is_off_by_its_zero():
    ceiling = parse({}).rules
    body = {"rules": {"risk_zone": {"threshold": 400}, "scheduled_break": {"after_min": 90}}}
    plan, errors = check(ceiling, body, None, False)
    assert errors == []
    assert plan["rules"] == {
        "risk_zone": {"threshold": 400.0},
        "scheduled_break": {"after_min": 90},
    }


def test_after_the_first_entry_the_plan_only_tightens():
    ceiling = parse({"rules": MAX5}).rules
    before = {"rules": {"max_trades": {"max": 3.0}}}
    _, errors = check(ceiling, {"rules": {"max_trades": {"max": 4}}}, before, True)
    assert "only be tightened" in errors[0]
    plan, errors = check(ceiling, {"rules": {"max_trades": {"max": 2}}}, before, True)
    assert errors == [] and plan["rules"] == {"max_trades": {"max": 2.0}}
    plan, errors = check(ceiling, {"rules": {}}, before, True)  # left out: kept, not loosened
    assert errors == [] and plan["rules"] == {"max_trades": {"max": 3.0}}
    plan, errors = check(ceiling, {"rules": {"max_trades": {"max": 4}}}, before, False)
    assert errors == []  # before the first entry: free within the rules


def test_plan_state_scales_are_optional_whole_numbers_one_to_five():
    ceiling = parse({}).rules
    plan, errors = check(ceiling, {"state": {"sleep": 4, "stress": None}}, None, False)
    assert errors == [] and plan["state"] == {"sleep": 4, "stress": None, "mood": None}
    _, errors = check(ceiling, {"state": {"mood": 6}}, None, False)
    assert errors and errors[0].startswith("mood")
    _, errors = check(ceiling, {"state": {"mood": True}}, None, False)
    assert errors


def test_merge_ignores_a_looser_value_whatever_the_file_says():
    specs = parse({"rules": MAX5}).rules
    merged, applied = merge(specs, {"max_trades": {"max": 9}, "fast_reentry": {"window_sec": 1}})
    assert applied == {} and merged == specs
    merged, applied = merge(specs, {"max_trades": {"max": 2}})
    (spec,) = [s for s in merged if s.name == "max_trades"]
    assert spec.settings["max"] == 2.0 and applied == {"max_trades": {"max": 2.0}}
    assert spec.params_id != next(s for s in specs if s.name == "max_trades").params_id


def test_plan_file_round_trip_and_first_fill(tmp_path):
    at = T0 + 30 * S
    row = save(tmp_path, {"rules": {"max_trades": {"max": 3.0}}, "state": {"sleep": 2}}, at)
    path = plan_path(tmp_path, trading_day(at).isoformat())
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("not json\n")
    (v,) = read_plans(path)
    assert v["recv_ms"] == at and v["rules"] == row["rules"]
    assert v["state"] == {"sleep": 2, "stress": None, "mood": None}
    assert read_plans(tmp_path / "plan_1999-01-01.jsonl") == []

    log = tmp_path / "events.jsonl"
    assert first_fill_ms(log) is None
    log.write_text(json.dumps(heartbeat(0)) + "\n", encoding="utf-8")
    assert first_fill_ms(log) is None
    recs = [heartbeat(0), *long_trade(10 * S, "a", 5 * S)]
    log.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    assert first_fill_ms(log) is not None


# --------------------------------------------------------------------------- the app page


def test_app_plan_form_save_and_switch(served):  # noqa: F811 (pytest fixture)
    app, client, run_, tmp_path = served
    _setup(app, client, tmp_path)
    app.store.alerts_path.write_text(
        '[rules.max_trades]\ntemplate = "daily_limit"\ncount = "trades"\nmax = 5\n',
        encoding="utf-8",
    )
    h = _cookie(app)
    state = client.get("/api/plan", headers=h).json()
    assert state["enabled"] is True and state["saved"] is False and state["entered"] is False
    field = next(f for f in state["fields"] if f["rule"] == "max_trades")
    assert field["ceiling"] == 5 and field["value"] == 5

    r = _post(app, client, "/api/plan/save", {"rules": {"max_trades": {"max": 7}}})
    assert r.status_code == 400 and "looser" in r.json()["message"]
    body = {"rules": {"max_trades": {"max": 3}}, "state": {"sleep": 3}}
    assert _post(app, client, "/api/plan/save", body).json()["ok"] is True
    state = client.get("/api/plan", headers=h).json()
    assert state["saved"] is True and state["state"]["sleep"] == 3
    assert next(f for f in state["fields"] if f["rule"] == "max_trades")["value"] == 3.0
    assert not run_.calls  # saving alone starts nothing

    assert _post(app, client, "/api/display", {"day_plan": False}).json()["ok"] is True
    assert app.store.settings().day_plan is False
    assert client.get("/api/state", headers=h).json()["settings"]["day_plan"] is False
    assert _post(app, client, "/api/display", {"day_plan": "no"}).status_code == 400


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
    assert only(replay(three_trades(), settings, late), "max_trades") == []


def test_plan_of_another_day_and_a_looser_plan_change_nothing():
    settings = parse({"rules": MAX5})
    other = [version(T0 + 50 * S, {"max_trades": {"max": 1}}, day="1999-01-01")]
    assert only(replay(three_trades(), settings, other), "max_trades") == []
    looser = [version(T0 + 50 * S, {"max_trades": {"max": 9}})]
    assert only(replay(three_trades(), settings, looser), "max_trades") == []


def test_alert_file_carries_the_plan_and_the_screen_chips_follow_it(tmp_path):
    settings = parse({"rules": {**MAX5, "scheduled_break": {"after_min": 0}}})
    plans = [version(T0 + 50 * S, {"max_trades": {"max": 2}, "scheduled_break": {"after_min": 45}})]
    path = tmp_path / "alerts.jsonl"
    write_alerts(path, settings, replay(three_trades(), settings, plans), plans)
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert rows[1]["type"] == "plan" and rows[1]["rules"]["max_trades"] == {"max": 2.0}
    view = read_alert_file(path)
    assert view["trade_limit"] == 2.0
    chips = {c["label"]: c["value"] for c in view["plan"]}
    assert chips["Daily limit"] == "2 trades" and chips["Break after 45:00"] == "10 min"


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

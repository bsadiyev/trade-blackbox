"""The settings lock as the trader's option (D105): without it a looser rule or plan counts from the
moment it applies, what was broken before stays, and the day's record shows the change."""

from __future__ import annotations

import json

from fakes import earlier_trade
from test_alerts import S, long_trade
from test_day_plan import only, timed, version
from test_live_alerts import Clock, file_alerts, run_live
from test_rebuild import T0, fill, heartbeat

from blackbox.__main__ import main
from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.editor import dumps, lock_records
from blackbox.alerts.live import LiveAlerts, read_alert_file
from blackbox.alerts.lock import (
    apply_lock,
    day_versions,
    describe_change,
    lock_for_day,
    settings_for_new_day,
)
from blackbox.alerts.plan import check, form, save
from blackbox.alerts.words import loosened_text
from blackbox.checkout import facts
from blackbox.chronology import chronology
from blackbox.days import trading_day
from blackbox.rebuild import read_log
from blackbox.telegram import session_notes
from blackbox.view import day_view

DAY = trading_day(T0).isoformat()
OFF = {"lock": {"enabled": False}}


def trades(n, lock=OFF):
    """Settings with a limit of `n` trades a day."""
    rule = {"template": "daily_limit", "count": "trades", "max": n}
    return parse({"rules": {"max_trades": rule}, **lock})


def record(at_ms, settings, changes=(), first=False):
    effective = settings.config_record()
    del effective["type"]
    frame = {"type": "alert_settings", "first": first, "changes": list(changes)}
    return {"recv_ms": at_ms, "src": "meta", "frame": {**frame, "effective": effective}}


def four_trades():
    out = [r for i in range(4) for r in long_trade(i * 60 * S, "abcd"[i], 5 * S)]
    return timed([*out, heartbeat(300 * S)])


def codes(alerts, rule="max_trades"):
    return [(a.code, a.trade_no) for a in only(alerts, rule)]


# --------------------------------------------------------------------------- what the lock holds


def test_turning_the_lock_off_waits_and_turning_it_on_holds_at_once():
    on = {"lock": {"enabled": True}}
    effective, changes = apply_lock(trades(2, on), trades(5))
    assert effective.locked and effective.rules[-1].settings["max"] == 2
    assert [(c.get("section"), c["applied"]) for c in changes] == [("lock", False), (None, False)]
    assert describe_change(changes[0]) == "settings lock off (looser): from the next trading day"
    effective, changes = apply_lock(trades(2), trades(5, on))  # on, and looser in the same save
    assert effective.locked and effective.rules[-1].settings["max"] == 2
    assert [c["applied"] for c in changes] == [True, False]


def test_without_the_lock_a_looser_rule_applies_but_three_things_wait():
    old = parse({**OFF, "telegram": {"second_recipient": True},
                 "rules": {"after_violations": {"enabled": True}}})  # fmt: skip
    new = parse({**OFF, "outcome": {"r_band": 0.3}, "rules": {"no_stop": {"enabled": False}}})
    effective, changes = apply_lock(old, new)
    now = {s.name: s.settings["enabled"] for s in effective.rules}
    assert now["no_stop"] is False and now["after_violations"] is True
    assert effective.telegram["second_recipient"] is True
    assert effective.outcome == old.outcome
    assert [c["rule"] for c in changes if c["applied"]] == ["no_stop"]


def test_an_older_record_without_the_lock_was_locked(tmp_path):
    log = tmp_path / f"events_{DAY}.jsonl"
    old = record(T0, trades(2))
    del old["frame"]["effective"]["lock"]
    log.write_text(json.dumps(old) + "\n", encoding="utf-8")
    earlier_trade(tmp_path)
    effective, _ = lock_for_day(trades(5), log)
    assert effective.locked and effective.rules[-1].settings["max"] == 2
    effective, _ = settings_for_new_day(trades(5), log)  # the next trading day
    assert not effective.locked and effective.rules[-1].settings["max"] == 5


def test_the_lock_is_on_by_default_and_the_file_says_when_it_is_off():
    assert parse({}).locked and "[lock]" not in dumps(parse({}), "2026-12-20")
    text = dumps(trades(5), "2026-12-20")
    assert "[lock]\nenabled = false" in text and "waits for the next day" not in text


# --------------------------------------------------------------------------- the day so far stays


def test_a_stricter_rule_begins_a_version_as_a_looser_one_does():
    _, tighter = apply_lock(trades(5), trades(3))
    _, looser = apply_lock(trades(3), trades(4))
    _, back = apply_lock(trades(4), trades(2))
    log = [record(T0, trades(5), first=True), record(T0 + S, trades(3), tighter)]
    log += [record(T0 + 2 * S, trades(4), looser), record(T0 + 3 * S, trades(2), back)]
    got = [(t - T0, s.rules[-1].settings["max"]) for t, s in day_versions(log)]
    assert got == [(0, 5), (S, 3), (2 * S, 4), (3 * S, 2)]  # each counts from its save (D156)


def test_a_limit_loosened_before_it_is_reached_counts_from_then_on():
    versions = [(T0 + 10 * S, trades(3))]
    assert codes(replay(four_trades(), trades(2), versions=versions)) == [
        ("daily_limit", 3),
        ("entry_over_limit", 4),
    ]


def test_a_limit_already_reached_stays_for_the_day():
    rows: list = []
    late = [(T0 + 130 * S, trades(9))]  # after the third entry, the first over the limit of 2
    alerts = replay(four_trades(), trades(2), versions=late, rows=rows)
    assert codes(alerts) == codes(replay(four_trades(), trades(2)))
    assert "limit of 2 trades" in only(alerts, "max_trades")[-1].message
    (row,) = [r for r in rows if isinstance(r, dict)]
    assert row["rules"]["max_trades"]["params"]["max"] == 2 and row["loosened"] == []
    off = [(T0 + 130 * S, parse(OFF))]  # the rule removed
    assert codes(replay(four_trades(), trades(2), versions=off)) == codes(alerts)


def test_a_closed_day_stays_closed():
    """The rule on it has no switch (D161): turned off in the file before the press it still
    reports, in amber; after the press nothing makes it quieter."""
    off = parse({**OFF, "rules": {"day_closed": {"enabled": False}}})
    closes = {DAY: T0 + 50 * S}
    for at, level in ((45, "pause"), (55, "violation")):
        found = replay(four_trades(), parse(OFF), closes=closes, versions=[(T0 + at * S, off)])
        assert [a.severity for a in only(found, "day_closed")] == [level] * 3


def test_a_rule_turned_off_stops_and_what_it_reported_stays():
    off = parse({**OFF, "rules": {"no_stop": {"enabled": False}}})
    naked = [fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)]
    records = timed([*naked, heartbeat(100 * S), heartbeat(900 * S)])
    before = only(replay(records, parse(OFF)), "no_stop")
    assert before
    assert only(replay(records, parse(OFF), versions=[(T0 + 30 * S, off)]), "no_stop") == []
    after = only(replay(records, parse(OFF), versions=[(T0 + 200 * S, off)]), "no_stop")
    assert after and after == before[: len(after)]


# --------------------------------------------------------------------------- the day plan


def test_a_plan_may_be_looser_without_the_lock():
    ceiling = trades(2).rules
    body = {"rules": {"max_trades": {"max": 4}}}
    assert check(ceiling, body, None, False)[1]
    plan, errors = check(ceiling, body, {"rules": {}}, True, locked=False)
    assert errors == [] and plan["rules"] == {"max_trades": {"max": 4.0}}
    today = {**version(T0, plan["rules"]), "state": {}}
    (row,) = [r for r in form(ceiling, today, None, True, False) if r["key"] == "limit.max_trades"]
    assert row["inputs"][0]["value"] == 4


def test_a_looser_plan_is_marked_and_a_change_within_the_rules_before_the_entry_is_not():
    def marks(settings, *plans):
        rows: list = []
        replay(four_trades(), settings, plans, rows=rows)
        return [loosened_text(c) for r in rows if isinstance(r, dict) for c in r["loosened"]]

    two, three = {"max_trades": {"max": 2}}, {"max_trades": {"max": 3}}
    before = [version(T0 - 20 * S, two), version(T0 - 10 * S, three)]
    assert marks(trades(5), *before) == []
    assert marks(trades(2), version(T0 - 10 * S, three)) == ["Max trades per day: 2 → 3"]
    after = [version(T0 - 20 * S, two), version(T0 + 10 * S, three)]
    assert marks(trades(5), *after) == ["Max trades per day: 2 → 3"]


def test_a_looser_plan_judges_from_the_time_it_was_saved():
    plan = [version(T0 + 10 * S, {"max_trades": {"max": 3}})]
    assert codes(replay(four_trades(), trades(2), plan))[0] == ("daily_limit", 3)
    on = {"lock": {"enabled": True}}
    assert codes(replay(four_trades(), trades(2, on), plan))[0] == ("daily_limit", 2)
    # the lock turned on again: the looser value of the plan ends
    back = replay(four_trades(), trades(2), plan, versions=[(T0 + 20 * S, trades(2, on))])
    assert codes(back)[0] == ("daily_limit", 2)


# --------------------------------------------------------------------------- live and on record


def saved_while_recording(tmp_path, settings, save_at, new):
    """Record the four trades live; at `save_at` the rules change, as the website saves them."""
    log = tmp_path / f"events_{DAY}.jsonl"
    written: list[dict] = []

    def write(rec):
        written.append(rec)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")

    clock = Clock(T0 - S)
    said: list[str] = []
    effective, first = lock_for_day(settings, log)
    live = LiveAlerts(effective, tmp_path, status=said.append, clock=clock, lock_record=first)
    live.catch_up(log, DAY)
    write({"recv_ms": clock.t, "src": "meta", "frame": {"type": "alert_settings", **first}})
    done = [r for r in four_trades() if r["recv_ms"] <= save_at]
    for rec in done:
        write(rec)
    run_live(live, clock, done)
    clock.t = save_at
    effective, change = lock_for_day(new, log)
    write({"recv_ms": save_at, "src": "meta", "frame": {"type": "alert_settings", **change}})
    live.reload(effective, change, log)
    rest = [r for r in four_trades() if r["recv_ms"] > save_at]
    for rec in rest:
        write(rec)
    run_live(live, clock, rest)
    assert not live.failed, said
    return live, log, said


def rows_of(tmp_path, kind):
    text = (tmp_path / f"alerts_{DAY}.jsonl").read_text(encoding="utf-8")
    return [r for r in map(json.loads, text.splitlines()) if r["type"] == kind]


def test_rules_loosened_while_recording_keep_the_violations_before(tmp_path):
    rule = {"fast_reentry": {"enabled": False}}
    strict = parse({**OFF, "rules": {"max_trades": {"template": "daily_limit", "max": 1}}})
    loose = parse({**OFF, "rules": {"max_trades": {"template": "daily_limit", "max": 9}, **rule}})
    live, log, _ = saved_while_recording(tmp_path, strict, T0 + 70 * S, loose)
    live.close()
    found = [(r["code"], r["trade_no"]) for r in file_alerts(tmp_path) if r["rule"] == "max_trades"]
    assert ("entry_over_limit", 2) in found and ("entry_over_limit", 4) in found
    config = rows_of(tmp_path, "config")[0]
    assert config["rules"]["max_trades"]["params"]["max"] == 1  # the day's first settings
    (row,) = rows_of(tmp_path, "settings")
    assert row["recv_ms"] == T0 + 70 * S
    assert [loosened_text(c) for c in row["loosened"]] == ["Fast re-entry after a loss: on → off"]


def test_live_and_replay_write_the_same_day(tmp_path):
    live, log, _ = saved_while_recording(tmp_path, trades(2), T0 + 10 * S, trades(3))
    live.close()
    lives = [(r["code"], r["trade_no"], r["params_id"]) for r in file_alerts(tmp_path)]
    path = tmp_path / f"alerts_{DAY}.jsonl"
    view = read_alert_file(path)
    path.unlink()
    assert main(["alerts", "--replay", "--file", str(log), "--out", str(tmp_path)]) == 0
    again = [(r["code"], r["trade_no"], r["params_id"]) for r in file_alerts(tmp_path)]
    assert sorted(again) == sorted(lives)
    assert read_alert_file(path)["loosened"] == view["loosened"]
    assert view["trade_limit"] == 3 and view["locked"] is False


def test_a_restart_with_looser_rules_counts_from_the_restart(tmp_path):
    log = tmp_path / f"events_{DAY}.jsonl"
    records = four_trades()
    lines = [record(T0 - S, trades(2), first=True), *records[:6]]
    log.write_text("".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")
    effective, change = lock_for_day(trades(9), log)
    clock = Clock(T0 + 150 * S)
    live = LiveAlerts(effective, tmp_path, status=print, clock=clock, lock_record=change)
    live.catch_up(log, DAY)
    run_live(live, clock, records[6:])
    live.close()
    got = [(r["code"], r["trade_no"]) for r in file_alerts(tmp_path) if r["rule"] == "max_trades"]
    assert got == [("daily_limit", 2), ("entry_over_limit", 3), ("entry_over_limit", 4)]


def test_the_day_shows_what_was_loosened_and_does_not_count_it(tmp_path):
    rows: list = []
    records = four_trades()
    versions = [(T0 + 10 * S, trades(9))]
    plan = [version(T0 + 20 * S, {"max_trades": {"max": 12}})]
    replay(records, trades(5), plan, versions=versions, rows=rows)
    path = tmp_path / f"alerts_{DAY}.jsonl"
    write_alerts(path, trades(5), rows)
    alerts = read_alert_file(path)
    view = day_view(iter(records), DAY, alerts=alerts)
    shown = view["settings"]["loosened"]
    assert [(c["time_ms"] - T0, c["by"], c["text"]) for c in shown] == [
        (10 * S, "settings", "Max trades per day: 5 → 9"),
        (20 * S, "plan", "Max trades per day: 9 → 12"),
    ]
    day = facts(view, [])
    plain = tmp_path / "plain.jsonl"
    write_alerts(plain, trades(5), replay(records, trades(5)))
    without = facts(day_view(iter(records), DAY, alerts=read_alert_file(plain)), [])
    assert day["loosened"] == shown and day["broken"] == without["broken"]
    assert view["rules"]["trade_limit"] == 12


def test_the_page_of_the_plan_saves_a_looser_value_for_the_live_rules(tmp_path):
    clock = Clock(T0 - S)
    said: list[str] = []
    live = LiveAlerts(trades(2), tmp_path, status=said.append, clock=clock)
    live.catch_up(tmp_path / f"events_{DAY}.jsonl", DAY)
    records = four_trades()
    run_live(live, clock, records[:2])
    save(tmp_path, {"rules": {"max_trades": {"max": 4}}, "state": {}}, T0 + 10 * S)
    run_live(live, clock, records[2:])
    live.close()
    assert "limits loosened today: Max trades per day: 2 → 4" in said
    got = [(r["code"], r["trade_no"]) for r in file_alerts(tmp_path) if r["rule"] == "max_trades"]
    assert got == [("daily_limit", 4)]


def test_lock_records_are_read_without_the_rest_of_the_log(tmp_path):
    log = tmp_path / f"events_{DAY}.jsonl"
    lines = [record(T0, trades(2), first=True), *four_trades()]
    log.write_text("".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")
    assert list(lock_records(log)) == lines[:1]
    assert day_versions(read_log(log))[0][1].rules[-1].settings["max"] == 2


def test_the_summary_says_a_looser_rule_applied_at_once():
    _, looser = apply_lock(trades(2), trades(5))
    notes = session_notes([record(T0, trades(5), looser)])
    assert notes == ["settings: 1 change during the day, 1 looser at once"]


def test_the_report_names_the_loosening_in_the_day(tmp_path):
    rows: list = []
    plan = [version(T0 + 20 * S, {"max_trades": {"max": 12}})]
    replay(four_trades(), trades(5), plan, rows=rows)
    path = tmp_path / f"alerts_{DAY}.jsonl"
    write_alerts(path, trades(5), rows)
    view = day_view(iter(four_trades()), DAY, alerts=read_alert_file(path))
    events = chronology(view, view["alerts"], [])["events"]
    (found,) = [e for e in events if e["kind"] == "loosened"]
    assert found["level"] == "flat" and found["text"] == "Max trades per day: 5 → 12, day plan"

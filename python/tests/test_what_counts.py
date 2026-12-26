"""What counts as a rule break (D169): copies of one entry only, no signal of the day's state, no
quiet pause, and the settings lock over a record that this version cannot read."""

from __future__ import annotations

import json
import random
from datetime import date

import pytest
from fakes import earlier_trade
from test_alerts import S
from test_day_plan import BREAK, break_day, only, run
from test_rebuild import T0

from blackbox.alerts import parse
from blackbox.alerts.editor import silent_sounds
from blackbox.alerts.lock import day_versions, lock_for_day
from blackbox.breaks import BreakCount, alert_label, breaks, can_break, holds_pause, is_break
from blackbox.days import trading_day_start_ms
from blackbox.rawlog import RawLog
from blackbox.rebuild import read_log
from blackbox.session import alert_rows, pauses


def told(account=1, at=0.0, symbol="BTC", side="long", no=1, code="no_stop", level="violation"):
    return {
        "time_ms": T0 + at * S, "account": account, "code": code, "severity": level,
        "trade_no": no, "symbol": symbol, "side": side, "message": code, "data": {},
    }  # fmt: skip


# --------------------------------------------------------------------------- copies of one entry


@pytest.mark.parametrize(
    ("other", "count"),
    [
        (told(2, 2), 1),  # a copy: the same market and side on another account
        (told(2, 5), 1),
        (told(2, 5.1), 2),
        (told(2, 2, symbol="ETH"), 2),
        (told(2, 2, side="short"), 2),
        (told(2, 2, side=None), 1),  # recorded before the side was written
        (told(2, 2, code="size_increase"), 2),
        (told(1, 2, no=2), 2),  # two trades on one account
        (told(1, 2), 1),  # the same rule in the same trade again
    ],
)
def test_only_copies_of_one_entry_are_one_break(other, count):
    feed = [told(), other]
    assert len(breaks(feed)) == count
    if other["account"] == 2:  # the list of alerts joins the same ones
        assert len(alert_rows(feed)) == count


def test_ten_copies_are_one_break_beside_another_market_in_between():
    feed = [told(n, n / 10) for n in range(1, 11)] + [told(3, 0.35, symbol="ETH", no=2)]
    found = breaks(sorted(feed, key=lambda a: a["time_ms"]))
    assert sorted(len(b["touched"]) for b in found) == [1, 10]


def test_the_count_while_alerts_come_is_that_of_the_whole_day():
    rnd = random.Random(7)
    for _ in range(300):
        count, feed, at = BreakCount(), [], 0.0
        for _ in range(12):
            at += rnd.choice([0, 0.5, 2, 6])
            late = rnd.choice([0, 0, 0, 7])  # learned after what came later
            a = told(
                rnd.randint(1, 3), at - late, rnd.choice("XY"), rnd.choice(["long", "short"]),
                rnd.choice([None, 1, 2]), rnd.choice(["no_stop", "size_increase", "risk_zone"]),
                rnd.choice(["violation", "pause", "info"]),
            )  # fmt: skip
            feed.append(a)
            count.add(a)
            assert count.count == len(breaks(feed))


def test_a_long_day_past_its_limit_does_not_go_through_every_break_again(monkeypatch):
    from blackbox import breaks as module

    again = []
    monkeypatch.setattr(module, "_in_order", lambda rows: again.append(rows))
    count = BreakCount()
    for n in range(2000):
        count.add(told(at=n * 9, no=n))
    assert count.count == 2000 and again == []


# --------------------------------------------------------------------------- signals, not breaks


@pytest.mark.parametrize("level", ["info", "pause", "violation"])
def test_a_good_days_mark_is_no_rule_break(level):
    a = told(code="risk_zone", level=level)
    assert not is_break(a) and "Rule break" not in alert_label(a)
    rules = {"risk_zone": {"enabled": True, "threshold": 1, "severity": level}}
    on = [(s.template, s.settings) for s in parse({"rules": rules}).rules if s.name == "risk_zone"]
    assert not can_break(on)


def test_a_red_reminder_of_the_plan_is_read_as_amber():
    for loud in ("violation", "limit", "pause"):
        got = parse({"rules": {"no_plan": {"severity": loud}}})
        assert next(s for s in got.rules if s.name == "no_plan").settings["severity"] == "pause"
    quiet = parse({"rules": {"no_plan": {"severity": "info"}}})
    assert next(s for s in quiet.rules if s.name == "no_plan").settings["severity"] == "info"


# --------------------------------------------------------------------------- a quiet pause


def test_a_quiet_break_and_an_entry_in_it_are_notes():
    quiet = {"scheduled_break": {**BREAK["scheduled_break"], "severity": "info"}}
    brk, entry = only(run(break_day(), quiet), "scheduled_break")
    assert (brk.code, brk.severity) == ("scheduled_break", "info")
    assert (entry.code, entry.severity) == ("entry_in_break", "info")
    on = [(s.template, s.settings) for s in parse({"rules": quiet}).rules
          if s.name == "scheduled_break"]  # fmt: skip
    assert not can_break(on)
    alone = {s.name: {"enabled": False} for s in parse({}).rules if s.name != "day_closed"}
    assert "pause" in silent_sounds(parse({"rules": alone | quiet}), None)["off"]


@pytest.mark.parametrize("code", ["loss_streak", "scheduled_break"])
def test_only_a_pause_that_is_no_note_takes_the_screen(code):
    data = {"countdown_sec": 120, "streak": 2, "after_min": 1}
    quiet, loud = (told(code=code, level=x) | {"data": data} for x in ("info", "pause"))
    assert not holds_pause(quiet) and pauses([quiet], [], 0) == []
    assert holds_pause(loud) and len(pauses([loud], [], 0)) == 1


# --------------------------------------------------------------------------- the settings lock


DAY = date(2026, 12, 9)
MINE = {"template": "daily_limit", "count": "trades"}


def by_name(settings):
    return {s.name: s.settings for s in settings.rules}


def logged(tmp_path, *effective):
    """The day's log with these settings in force, one after another."""
    earlier_trade(tmp_path)
    at = iter(range(1, 100))
    log = RawLog(tmp_path, clock=lambda: trading_day_start_ms(DAY) + next(at))
    for n, e in enumerate(effective):
        log.meta("alert_settings", effective=e, first=n == 0, changes=[])
    log.close()
    return tmp_path / f"events_{DAY}.jsonl"


def record(rules, **unknown):
    """Settings in force as a record; `unknown`: what an older version wrote for a rule."""
    out = json.loads(json.dumps(parse({"rules": rules}).config_record()))
    del out["type"]
    for name, params in unknown.items():
        out["rules"][name]["params"] = params
    return out


def test_a_rule_that_cannot_be_read_does_not_open_the_others(tmp_path):
    strict = {"mine": {**MINE, "max": 3}, "no_stop": {"alert_sec": 30}}
    path = logged(tmp_path, record(strict, fast_reentry={"renamed": 1}))
    loose = parse({"rules": {"mine": {**MINE, "max": 9}, "fast_reentry": {"window_sec": 77}}})
    effective, row = lock_for_day(loose, path)
    assert not row["first"]
    assert by_name(effective)["mine"]["max"] == 3
    assert by_name(effective)["no_stop"]["alert_sec"] == 30
    assert by_name(effective)["fast_reentry"]["window_sec"] == 77  # nothing to hold it by


def test_a_rule_that_cannot_be_read_is_held_by_its_last_readable_settings(tmp_path):
    morning = record({"mine": {**MINE, "max": 3}})
    later = record({"mine": {**MINE, "max": 2}, "no_stop": {"alert_sec": 30}}, mine={"max": "?"})
    path = logged(tmp_path, morning, later)
    effective, row = lock_for_day(parse({"rules": {"mine": {**MINE, "max": 9}}}), path)
    assert not row["first"]
    assert by_name(effective)["mine"]["max"] == 3
    assert by_name(effective)["no_stop"]["alert_sec"] == 30


def test_the_morning_keeps_its_rules_when_a_record_cannot_be_read(tmp_path):
    morning = record({"mine": {**MINE, "max": 3}})
    unread = record({"mine": {**MINE, "max": 3}}, fast_reentry={"renamed": 1})
    path = logged(tmp_path, morning, unread)
    loose = parse({"rules": {"mine": {**MINE, "max": 9}}, "lock": {"enabled": False}})
    _, row = lock_for_day(loose, path)
    recs = [*read_log(path), {"src": "meta", "recv_ms": trading_day_start_ms(DAY) + 50,
                              "frame": {"type": "alert_settings", **row}}]  # fmt: skip
    assert by_name(day_versions(recs)[0][1])["mine"]["max"] == 3


def test_a_rule_read_nowhere_is_judged_by_its_next_settings(tmp_path):
    path = logged(tmp_path, record({}, fast_reentry={"renamed": 1}))
    now = record({"fast_reentry": {"window_sec": 77}})
    recs = [*read_log(path), {"src": "meta", "recv_ms": trading_day_start_ms(DAY) + 50,
            "frame": {"type": "alert_settings", "effective": now, "changes": []}}]  # fmt: skip
    versions = day_versions(recs)
    assert by_name(versions[0][1])["fast_reentry"]["window_sec"] == 77

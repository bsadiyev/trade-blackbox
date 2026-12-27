"""Stage 10c part B (D56, D57): the day after a day of violations."""

from __future__ import annotations

import json
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import pytest
from test_alerts import S, long_trade
from test_app import _setup, served  # noqa: F401 (pytest fixture)
from test_live_alerts import Clock, arrived, run_live
from test_rebuild import T0, heartbeat

from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.editor import lock_preview
from blackbox.alerts.live import LiveAlerts, read_alert_file
from blackbox.alerts.lock import lock_for_day
from blackbox.config import ConfigError, load_telegram_config
from blackbox.dashboard import LiveView
from blackbox.days import trading_day
from blackbox.marked import mark, reason
from blackbox.telegram import Telegram, marked_text

DAY = trading_day(T0).isoformat()
BEFORE = (trading_day(T0) - timedelta(days=1)).isoformat()
DAY_MS = 24 * 3600 * S


def rules(action="alert", n=3, enabled=True, **telegram):
    table = {"enabled": enabled, "violations": n, "action": action}
    return parse({"rules": {"after_violations": table}, "telegram": telegram})


def yesterday(folder: Path, codes, settings=None, day=BEFORE, account=1) -> None:
    """An alert file with one violation per code, a minute apart."""
    write_alerts(folder / f"alerts_{day}.jsonl", settings or rules(), [])
    with open(folder / f"alerts_{day}.jsonl", "a", encoding="utf-8") as fh:
        for i, code in enumerate(codes):
            row = {
                "type": "alert",
                "time_utc": f"{day}T15:{i:02d}:00.000Z",
                "account": account,
                "rule": "no_stop",
                "code": code,
                "severity": "violation",
                "message": code,
            }
            fh.write(json.dumps(row) + "\n")


def live_for(folder, settings, clock):
    statuses = []
    return LiveAlerts(settings, folder, status=statuses.append, clock=clock), statuses


def marked_alerts(folder, records, settings):
    found = replay([arrived(r, 0) for r in records], settings, marks=partial(mark, folder))
    return [a for a in found if a.rule == "after_violations"]


# --------------------------------------------------------------------------- what marks a day


def test_the_count_or_an_entry_after_a_limit_marks_the_next_day(tmp_path):
    assert mark(tmp_path, DAY, 3) is None  # no file: nothing is known about the day before
    yesterday(tmp_path, ["no_stop", "size_increase"])
    assert mark(tmp_path, DAY, 3) is None
    assert mark(tmp_path, DAY, 2)["violations"] == 2
    yesterday(tmp_path, ["no_stop", "size_increase", "add_after_close"])
    m = mark(tmp_path, DAY, 3)
    assert (m["day"], m["violations"], m["after_limit"]) == (BEFORE, 3, False)
    assert reason(m) == "your rules were broken 3 times"
    yesterday(tmp_path, ["entry_over_limit"])
    assert reason(mark(tmp_path, DAY, 3)) == "an entry after the daily limit"


def test_a_rule_not_shown_on_the_screen_counts_too(tmp_path):
    quiet = parse({"rules": {"no_stop": {"channels": ["telegram"]}}})
    yesterday(tmp_path, ["no_stop"] * 3, quiet)
    assert read_alert_file(tmp_path / f"alerts_{BEFORE}.jsonl")["feed"] == []
    assert mark(tmp_path, DAY, 3)["violations"] == 3


def test_a_kept_limit_marks_nothing(tmp_path):
    settings = parse(
        {"rules": {"one": {"template": "daily_limit", "count": "trades", "max": 1}}}
    )  # the limit is reached by the first trade and kept
    records = [*long_trade(0, "a", 5 * S), heartbeat(20 * S)]
    alerts = replay(records, settings)
    assert [a.code for a in alerts if a.severity == "limit"] == ["daily_limit"]
    write_alerts(tmp_path / f"alerts_{DAY}.jsonl", settings, alerts)
    after = (trading_day(T0) + timedelta(days=1)).isoformat()
    assert mark(tmp_path, after, 1) is None


def test_the_day_before_is_the_calendar_day(tmp_path):
    yesterday(tmp_path, ["no_stop"] * 3, day="2026-12-13")  # a Sunday
    assert mark(tmp_path, "2026-12-14", 3)["weekday"] == "Sun"
    assert mark(tmp_path, "2026-12-15", 3) is None


# --------------------------------------------------------------------------- the rule


def test_every_entry_on_a_marked_day_is_a_violation(tmp_path):
    yesterday(tmp_path, ["no_stop"] * 3)
    records = [*long_trade(0, "a", 5 * S), *long_trade(90 * S, "b", 5 * S), heartbeat(200 * S)]
    for action in ("alert", "message"):
        found = marked_alerts(tmp_path, records, rules(action))
        assert [(a.code, a.severity, a.trade_no) for a in found] == [
            ("entry_on_marked_day", "violation", 1),
            ("entry_on_marked_day", "violation", 2),
        ]
        assert found[0].data == {"violations_before": 3, "after_limit": False}
    assert marked_alerts(tmp_path, records, rules("reminder")) == []
    assert marked_alerts(tmp_path, records, rules(enabled=False)) == []
    assert marked_alerts(tmp_path, records, rules(n=4)) == []
    default = next(s for s in parse({}).rules if s.name == "after_violations")
    assert default.settings["enabled"] is False


# --------------------------------------------------------------------------- the lock


def test_loosening_waits_until_the_marked_day_is_over(tmp_path):
    log = tmp_path / f"events_{DAY}.jsonl"  # nothing recorded today yet
    yesterday(tmp_path, ["no_stop"] * 3, rules("message", second_recipient=True))
    off = rules(enabled=False, second_recipient=False)
    held, record = lock_for_day(off, log)
    rule = next(s.settings for s in held.rules if s.name == "after_violations")
    assert rule["enabled"] and rule["action"] == "message" and held.telegram["second_recipient"]
    assert {c["applied"] for c in record["changes"]} == {False} and record["first"] is False
    assert len(lock_preview(off, log)["changes"]) == 3  # the rule off, its action, the recipient
    # a mix of stricter and looser waits as a whole; the stricter alone applies
    mixed, _ = lock_for_day(rules("alert", n=1, second_recipient=True), log)
    assert next(s for s in mixed.rules if s.name == "after_violations").settings["violations"] == 3
    strict, _ = lock_for_day(rules("message", n=1, second_recipient=True), log)
    assert next(s for s in strict.rules if s.name == "after_violations").settings["violations"] == 1
    # the day after the marked one nothing is held
    next_log = tmp_path / f"events_{(trading_day(T0) + timedelta(days=1)).isoformat()}.jsonl"
    assert lock_for_day(off, next_log)[1]["first"] is True


def test_nothing_is_held_when_the_day_is_not_marked(tmp_path):
    log = tmp_path / f"events_{DAY}.jsonl"
    yesterday(tmp_path, ["no_stop"], rules("alert"))
    off, record = lock_for_day(rules(enabled=False), log)
    assert record == {**record, "first": True, "changes": []}
    assert not next(s for s in off.rules if s.name == "after_violations").settings["enabled"]


# --------------------------------------------------------------------------- live, the message


class Box:
    def __init__(self):
        self.sent = []

    def put(self, chat_id, text):
        self.sent.append((chat_id, text))
        return True


def telegram(box, second="22", name="Alex"):
    return Telegram(box, "", second, summary=False, second_on=True, name=name)


def test_one_message_at_the_first_entry_also_across_a_restart(tmp_path):
    yesterday(tmp_path, ["no_stop"] * 3)
    records = [arrived(r, 0) for r in [*long_trade(0, "a", 5 * S), *long_trade(90 * S, "b", 5 * S)]]
    clock, box = Clock(T0 - 1), Box()
    live, statuses = live_for(tmp_path, rules("message"), clock=clock)
    live.telegram = telegram(box)
    live.catch_up(tmp_path / "none.jsonl", DAY)
    live.notify_from = 0
    run_live(live, clock, records)
    live.close()
    assert not live.failed and len(box.sent) == 1 and box.sent[0][0] == "22"
    assert sum("today is marked" in s for s in statuses) == 1
    found = read_alert_file(tmp_path / f"alerts_{DAY}.jsonl")
    assert found["marked"]["message"] is True and found["marked"]["violations"] == 3

    log = tmp_path / f"events_{DAY}.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    again, _ = live_for(tmp_path, rules("message"), clock=Clock(T0 + 400 * S))
    again.telegram = telegram(box)
    again.catch_up(log, DAY)
    later = [arrived(r, 0) for r in long_trade(500 * S, "c", 5 * S, seq=20)]
    run_live(again, again.clock, later)
    again.close()
    assert not again.failed and len(box.sent) == 1


def test_a_run_over_midnight_marks_the_new_day(tmp_path):
    clock = Clock(T0 - 1)
    live, statuses = live_for(tmp_path, rules("alert", n=1), clock=clock)
    live.catch_up(tmp_path / "none.jsonl", DAY)
    live.notify_from = 0
    yesterday_rows = [*long_trade(0, "a", 5 * S), heartbeat(6 * S)]
    run_live(live, clock, [arrived(r, 0) for r in yesterday_rows])
    path = tmp_path / f"alerts_{DAY}.jsonl"
    live._files[DAY].write(json.dumps({
        "type": "alert", "time_utc": f"{DAY}T18:00:00.000Z", "account": 1, "rule": "no_stop",
        "code": "no_stop", "severity": "violation", "message": "No stop"}) + "\n")  # fmt: skip
    live._files[DAY].flush()
    before = path.read_text("utf-8")
    run_live(live, clock, [arrived(r, 0) for r in long_trade(DAY_MS, "b", 5 * S, seq=9)])
    live.close()
    after = (trading_day(T0) + timedelta(days=1)).isoformat()
    codes = [a["code"] for a in read_alert_file(tmp_path / f"alerts_{after}.jsonl")["feed"]]
    assert not live.failed and "entry_on_marked_day" in codes
    assert path.read_text("utf-8").startswith(before)  # the finished day is not written anew
    assert sum("today is marked" in s for s in statuses) == 1


def test_the_message_has_a_name_or_the_trader_and_nothing_private():
    text = marked_text("Alex", T0)
    assert text.startswith("This is a message Alex set up") and "You could message Alex." in text
    text = marked_text("", T0)
    assert "broke the rules the trader had set. The trader asked" in text
    assert "account" not in text and "$" not in text


def test_the_name_setting():
    env = {"TG_BOT_TOKEN": "123456:" + "a" * 35, "TG_YOUR_NAME": "  Alex \n B "}
    cfg = load_telegram_config(env)
    assert cfg.name == "Alex B" and "Alex" not in repr(cfg)
    with pytest.raises(ConfigError):
        load_telegram_config({**env, "TG_YOUR_NAME": "x" * 41})


# --------------------------------------------------------------------------- the screens


def day_files(folder: Path, records, settings) -> None:
    start = {"recv_ms": T0, "src": "meta", "frame": {"type": "start", "markets": []}}
    records = [start, *(arrived(r, 0) for r in records)]
    text = "".join(json.dumps(r) + "\n" for r in records)
    (folder / f"events_{DAY}.jsonl").write_text(text, encoding="utf-8")
    live, _ = live_for(folder, settings, clock=Clock(T0 + 400 * S))
    live.catch_up(folder / f"events_{DAY}.jsonl", DAY)
    live.close()
    assert not live.failed


def test_session_screen_on_a_marked_day(tmp_path):
    yesterday(tmp_path, ["no_stop"] * 4)
    day_files(tmp_path, [heartbeat(0)], rules("alert"))
    calm = LiveView(tmp_path, clock=lambda: T0 + S).current()["session"]["signal"]
    assert calm["level"] == "ok"
    assert any("an entry on any account is reported" in line for line in calm["sub"])
    day_files(tmp_path, [*long_trade(0, "a", 5 * S), heartbeat(20 * S)], rules("alert"))
    s = LiveView(tmp_path, clock=lambda: T0 + 20 * S).current()["session"]
    assert s["signal"]["label"] == "Rule break · entry on a marked day"
    assert "yesterday your rules were broken 4 times" in s["signal"]["sub"][0]
    assert "second recipient" not in s["signal"]["sub"][1]
    assert s["accounts"][0]["state"] == "Marked day"
    with (tmp_path / f"events_{DAY}.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(arrived(heartbeat(190 * S), 0)) + "\n")  # still recording (D170)
    s = LiveView(tmp_path, clock=lambda: T0 + 200 * S).current()["session"]
    assert s["signal"]["level"] == "ok"  # the trade is closed and the minute is over


def test_plan_screen_of_a_marked_day(served):  # noqa: F811
    app, client, _, home = served
    _setup(app, client, home)
    data = app.store.settings().data_path()
    assert app.plan_state()["marked"] is None
    prior = (date.fromisoformat(app.plan_state()["day"]) - timedelta(days=1)).isoformat()
    yesterday(data, ["no_stop"] * 3, rules(enabled=False), day=prior)
    assert app.plan_state()["marked"] is None  # off by default
    app.store.alerts_path.write_text(
        '[rules.after_violations]\nenabled = true\naction = "alert"\n', encoding="utf-8"
    )
    m = app.plan_state()["marked"]
    assert m["reason"] == "your rules were broken 3 times"
    assert m["consequence"] == "an entry today on any account is reported"

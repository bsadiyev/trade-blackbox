"""One trading session across New York midnight (D93): it keeps its start and its deadline, and a
new session starts with the first entry 4 hours after the last trade closed."""

from __future__ import annotations

import json

import pytest
from test_midnight import DAY1, DAY2, NIGHT, S, minutes_of, write
from test_rebuild import T0, fill, heartbeat

from blackbox.alerts import parse, replay
from blackbox.alerts.live import LiveAlerts
from blackbox.dashboard import LiveView
from blackbox.logfiles import compress_log, log_file
from blackbox.rebuild import read_log
from blackbox.sessions import sessions_before
from blackbox.telegram import alert_text

M = 60 * S
QUIET = {"no_stop": {"enabled": False}}  # the trades below carry no stop: not the point here


def trades(*spans: tuple[float, float], account: str = "acc_1", seq: int = 0) -> list[dict]:
    """Winning longs, as (entry, exit) in minutes from midnight."""
    out = []
    for i, (a, b) in enumerate(spans):
        n = seq + 2 * i
        pair = [
            fill(n + 1, NIGHT + a * M, f"{account}e{i}", "buy", 1.0, 100.0, "long", 1.0),
            fill(n + 2, NIGHT + b * M, f"{account}x{i}", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0),
        ]
        out += pair
    return out


def beats(until: float) -> list[dict]:
    return [heartbeat(NIGHT + m * M) for m in range(-40, int(until) + 1, 5)]


def timeline(*records: list[dict]) -> list[dict]:
    def at(rec: dict) -> float:
        f = rec["frame"]
        return f["events"][0]["time"] if "events" in f else f["time"]

    return sorted((r for part in records for r in part), key=at)


# started 23:30, deadline 01:30, last trade closed 01:20
CARRIED = [(-30, -20), (20, 80)]
CODES = ("session_deadline", "entry_after_deadline")


def alerts_of(records: list[dict], **rules) -> list:
    return replay(records, parse({"rules": QUIET | rules}))


def test_the_deadline_of_a_session_past_midnight_stays_where_it_was():
    found = alerts_of(timeline(trades(*CARRIED), beats(120)))
    assert minutes_of(found, *CODES) == [("session_deadline", 90.0)]
    (a,) = [a for a in found if a.code == "session_deadline"]
    assert a.message == "120 min since the session start at 23:30: session deadline"
    assert "New session from 05:20 NY if you open no more trades." in alert_text(a)


def test_an_entry_before_the_rest_is_a_violation_and_the_rest_starts_again():
    spans = [*CARRIED, (200, 210), (449, 449.5)]
    found = alerts_of(timeline(trades(*spans), beats(460)))
    assert minutes_of(found, *CODES) == [
        ("session_deadline", 90.0),
        ("entry_after_deadline", 200.0),  # 2:00 since the last trade
        ("entry_after_deadline", 449.0),  # 3:59 since the one before it
    ]
    late = [a for a in found if a.code == "entry_after_deadline"]
    assert [a.data["since_exit_sec"] for a in late] == [7200.0, 239 * 60.0]
    assert "Only 2:00 since your last trade closed; a new session needs 4:00." in alert_text(
        late[0]
    )


def test_after_the_rest_a_new_session_has_its_own_deadline():
    spans = [*CARRIED, (320, 330), (445, 446)]
    found = alerts_of(timeline(trades(*spans), beats(450)))
    assert minutes_of(found, *CODES) == [
        ("session_deadline", 90.0),
        ("session_deadline", 440.0),
        ("entry_after_deadline", 445.0),
    ]
    assert "carried" not in found[-1].data  # today's own session: no second one before midnight


def test_no_trade_after_midnight_tells_no_deadline_but_the_rest_still_counts():
    first = alerts_of(timeline(trades((-30, -20), (100, 101)), beats(110)))
    assert minutes_of(first, *CODES) == [("entry_after_deadline", 100.0)]
    rested = alerts_of(timeline(trades((-30, -20), (220, 221)), beats(230)))
    assert minutes_of(rested, *CODES) == []


def test_an_evening_deadline_says_in_advance_when_the_next_session_can_start(tmp_path):
    """21:00 to 23:00, last trade closed 22:50: an entry at 00:10 is early, and was announced."""
    evening = (-180, -70)
    found = alerts_of(timeline(trades(evening, (10, 11)), beats(20)))
    assert minutes_of(found, *CODES) == [
        ("session_deadline", -60.0),
        ("entry_after_deadline", 10.0),
    ]
    told = next(alert_text(a) for a in found if a.code == "session_deadline")
    assert "The next session can start from 02:50 NY if you open no more trades." in told
    sig = screen(tmp_path, 5, [evening])["signal"]  # before that entry
    assert "ended at 23:00 NY. A new one can start from 02:50 NY" in sig["sub"][1]
    held = alerts_of(timeline(trades((-180, 30)), beats(40)))
    told = next(alert_text(a) for a in held if a.code == "session_deadline")
    assert "4 hours after your position is closed at the earliest." in told


def test_an_open_position_holds_the_rest():
    held = timeline(trades((-30, 400), (410, 411)), beats(420))
    assert minutes_of(alerts_of(held), *CODES) == [("entry_after_deadline", 410.0)]


def test_a_rest_within_one_day_opens_no_second_session():
    spans = [(30, 40), (600, 601)]
    found = alerts_of(timeline(trades(*spans), beats(610)))
    assert minutes_of(found, *CODES) == [
        ("session_deadline", 150.0), ("entry_after_deadline", 600.0),
    ]  # fmt: skip


def test_a_fixed_start_time_does_not_carry():
    rule = {"mode": "time", "start": "23:30", "timezone": "America/New_York"}
    found = alerts_of(timeline(trades(*CARRIED), beats(120)), session_deadline=rule)
    assert minutes_of(found, *CODES) == []


def test_the_scheduled_break_counts_from_the_same_start_once():
    on = {"enabled": True, "after_min": 60, "minutes": 10}
    found = alerts_of(timeline(trades((-30, -20), (10, 80)), beats(90)), scheduled_break=on)
    assert minutes_of(found, "scheduled_break") == [("scheduled_break", 30.0)]
    on["after_min"] = 20  # at 23:50: not told again in the new day
    found = alerts_of(timeline(trades((-30, -5), (10, 80)), beats(90)), scheduled_break=on)
    assert minutes_of(found, "scheduled_break") == [("scheduled_break", -10.0)]


def test_another_account_after_the_session_deadline():
    def other(m: float) -> list[dict]:
        out = trades((m, m + 1), account="acc_2")
        for r in out:
            r["frame"]["account_id"] = r["frame"]["fill"]["account_id"] = "acc_2"
        return out

    def found(m: float) -> list:
        return minutes_of(alerts_of(timeline(trades(*CARRIED), other(m), beats(340))),
                          "cross_account")  # fmt: skip

    assert found(100) == [("cross_account", 100.0)]
    assert found(330) == []  # account 1 has rested: its night does not hold the day


FULL = [*CARRIED, (200, 210), (460, 470), (590, 591)]


def live_rows(folder, name: str, days, until: float | None = None) -> list[dict]:
    live = LiveAlerts(parse({"rules": QUIET}), folder / name, status=print, clock=lambda: T0)
    for day in days:
        for rec in read_log(log_file(folder, day)):
            live.on_record(rec)
    live.close()
    assert not live.failed
    path = folder / name / f"alerts_{DAY2}.jsonl"
    return [json.loads(x) for x in path.read_text("utf-8").splitlines()]


@pytest.mark.parametrize("packed", [False, True])
def test_a_restart_and_a_replay_find_the_same_alerts(tmp_path, packed):
    write(tmp_path, *timeline(trades(*FULL), beats(600)))
    if packed:
        compress_log(log_file(tmp_path, DAY1))
    through = [r for r in live_rows(tmp_path, "live", (DAY1, DAY2)) if r["type"] == "alert"]
    assert [r["code"] for r in through if r["code"] in CODES] == [
        "session_deadline", "entry_after_deadline", "session_deadline", "entry_after_deadline",
    ]  # fmt: skip
    sessions = sessions_before(tmp_path, DAY2.isoformat())
    alone = replay(read_log(log_file(tmp_path, DAY2)), parse({"rules": QUIET}), sessions=sessions)
    assert [a.as_dict() for a in alone] == through
    at = T0 + NIGHT + 600 * M
    again = LiveAlerts(parse({"rules": QUIET}), tmp_path, status=print, clock=lambda: at)
    again.catch_up(log_file(tmp_path, DAY2), DAY2.isoformat())
    again.close()
    rows = [json.loads(x) for x in (tmp_path / f"alerts_{DAY2}.jsonl").read_text().splitlines()]
    assert [r for r in rows if r["type"] == "alert"] == through
    assert [r["account"] for r in rows if r["type"] == "session"] == [None, 1]


def test_a_session_is_followed_over_one_midnight_only(tmp_path):
    assert sessions_before(tmp_path, DAY2.isoformat()) == {}
    assert sessions_before(tmp_path, "scenario") == {}
    write(tmp_path, *timeline(trades(*CARRIED), beats(90)))
    (s,) = sessions_before(tmp_path, DAY2.isoformat()).values()
    assert s.start == T0 + NIGHT - 30 * M and s.free_at == T0 + NIGHT + 220 * M
    assert s.goes_on(T0 + NIGHT + 100 * M) and not s.goes_on(T0 + NIGHT + 220 * M)
    s.open.add("held")
    assert s.goes_on(T0 + NIGHT + 1000 * M)
    assert not s.goes_on(T0 + NIGHT + 1500 * M)  # a position held for days is no session


# --------------------------------------------------------------------------- the session screen


def screen(folder, minute: float, spans) -> dict:
    """The session screen at `minute` after midnight, from a recorder started at that moment."""
    records = timeline(trades(*spans), beats(minute))
    now = T0 + NIGHT + minute * M

    def at(rec: dict) -> float:
        f = rec["frame"]
        return f["events"][0]["time"] if "events" in f else f["time"]

    write(folder, *(r for r in records if at(r) <= now))
    live = LiveAlerts(parse({"rules": QUIET}), folder, status=print, clock=lambda: now)
    live.catch_up(log_file(folder, DAY2), DAY2.isoformat())
    live.close()
    return LiveView(folder, clock=lambda: now).current()["session"]


def test_screen_session_over_with_the_time_of_the_next_one(tmp_path):
    s = screen(tmp_path, 120, CARRIED)
    sig = s["signal"]
    assert (sig["level"], sig["phrase"]) == ("limit", "Session over.")
    assert sig["resume_ms"] == T0 + NIGHT + 320 * M
    assert sig["sub"][0] == ("120 min since the session start at 23:30. Deadline reached at 01:30.")
    assert sig["sub"][1].startswith("4 hours after your last trade closed at 01:20.")
    assert s["accounts"][0]["state"] == "Session over"


def test_screen_ready_then_a_new_session(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    sig = screen(tmp_path / "a", 325, CARRIED)["signal"]
    assert (sig["level"], sig["phrase"]) == ("ok", "Ready for a new session")
    sig = screen(tmp_path / "b", 345, [*CARRIED, (330, 340)])["signal"]
    assert (sig["level"], sig["phrase"]) == ("ok", "In order")


def test_screen_says_why_an_early_entry_is_a_violation(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    spans = [*CARRIED, (200, 210)]
    sig = screen(tmp_path / "a", 200, spans)["signal"]
    assert sig["level"] == "violation"
    assert sig["sub"][1] == "Only 2:00 since your last trade closed; a new session needs 4:00."
    sig = screen(tmp_path / "b", 205, spans)["signal"]  # still open, past the minute of the alert
    assert sig["phrase"] == "Session over." and sig["resume_ms"] is None
    assert "start when your position is closed" in sig["sub"][1]


def test_screen_before_the_first_trade_of_the_new_day(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir(), (tmp_path / "c").mkdir()
    sig = screen(tmp_path / "a", 60, [(-30, -20)])["signal"]
    assert {"label": "Session since 23:30", "value": "until 01:30 NY"} in sig["facts"]
    sig = screen(tmp_path / "b", 120, [(-30, -20)])["signal"]
    assert sig["phrase"] == "In order" and "can start from 03:40 NY" in sig["sub"][1]
    sig = screen(tmp_path / "c", 750, [(-30, -20)])["signal"]  # TB-06: the day begins clean
    assert sig["phrase"] == "In order" and len(sig["sub"]) == 1


def test_screen_after_the_days_own_deadline(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    sig = screen(tmp_path / "a", 755, [(600, 610)])["signal"]
    assert sig["phrase"] == "Day over."
    assert sig["sub"][-1] == "The next session can start after midnight NY."
    sig = screen(tmp_path / "b", 1430, [(1270, 1280)])["signal"]
    assert "from 01:20 NY, 4 hours after" in sig["sub"][-1]


def test_log_of_the_first_day_is_not_rewritten(tmp_path):
    """A break of the evening before, due on the old day, writes nothing into its alert file."""
    write(tmp_path, *timeline(trades((-30, -20), (5, 6)), beats(10)))
    rules = QUIET | {"scheduled_break": {"enabled": True, "after_min": 20}}
    sessions = sessions_before(tmp_path, DAY2.isoformat())
    found = replay(read_log(log_file(tmp_path, DAY2)), parse({"rules": rules}), sessions=sessions)
    assert all(a.as_dict()["trading_day"] == DAY2.isoformat() for a in found)

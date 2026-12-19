"""Stage 10c part A (D56): the day closed by the trader, entries after it, and the check-out."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from test_alerts import S, long_trade
from test_app import _cookie, _post, _setup, served  # noqa: F401 (pytest fixture)
from test_live_alerts import Clock, arrived, make, run_live
from test_rebuild import T0, fill, heartbeat

from blackbox.alerts import parse, replay, write_alerts
from blackbox.checkout import (
    check,
    checkout_path,
    facts,
    last_note,
    read_checkout,
    save,
    violations,
)
from blackbox.dashboard import LiveView
from blackbox.days import trading_day
from blackbox.presses import (
    close_time,
    day_close,
    press_path,
    read_presses,
    record_press,
    start_presses,
)

DAY = trading_day(T0).isoformat()
CLOSE = T0 + 60 * S


def closed(records, at=CLOSE):
    alerts = replay([arrived(r, 0) for r in records], parse({}), closes={DAY: at})
    return [a for a in alerts if a.rule == "day_closed"]


def write_day(folder: Path, records, close_ms=CLOSE) -> None:
    """The files `record` and the session screen leave: the log, the alerts and the presses."""
    records = [arrived(r, 0) for r in records]
    text = "".join(json.dumps(r) + "\n" for r in records)
    (folder / f"events_{DAY}.jsonl").write_text(text, encoding="utf-8")
    closes = {}
    if close_ms is not None:
        record_press(folder, "close", close_ms, float(close_ms))
        closes = {DAY: close_ms}
    settings = parse({})
    path = folder / f"alerts_{DAY}.jsonl"
    write_alerts(path, settings, replay(records, settings, closes=closes))


def screen(folder: Path, at: int) -> dict:
    return LiveView(folder, clock=lambda: at).current()


# --------------------------------------------------------------------------- the rule


def test_an_entry_after_the_close_is_a_violation_one_before_is_not():
    records = [
        *long_trade(0, "a", 5 * S),
        *long_trade(90 * S, "b", 5 * S),
        heartbeat(200 * S),
    ]
    (a,) = closed(records)
    assert (a.code, a.trade_no, a.severity) == ("entry_after_close", 2, "violation")
    assert a.data["after_sec"] == pytest.approx(30)
    assert [a for a in replay(records, parse({})) if a.rule == "day_closed"] == []


def test_a_position_open_at_the_close_may_be_managed_but_not_added_to():
    records = [
        fill(1, 0, "e", "buy", 1.0, 100.0, "long", 1.0),
        fill(2, 70 * S, "e", "buy", 1.0, 100.0, "long", 2.0),  # the rest of the entry order
        fill(3, 80 * S, "r", "sell", 1.0, 100.0, "long", 1.0),  # a partial exit
        heartbeat(85 * S),
    ]
    assert closed(records) == []
    records = [
        *records,
        fill(4, 90 * S, "add", "buy", 1.0, 100.0, "long", 2.0),
        fill(5, 92 * S, "add", "buy", 1.0, 100.0, "long", 3.0),  # one order, one alert
        fill(6, 99 * S, "x", "sell", 3.0, 100.0, "flat", 0.0),
        heartbeat(120 * S),
    ]
    (a,) = closed(records)
    assert a.code == "add_after_close" and a.time == T0 + 90 * S


def test_live_alerts_pick_up_the_close_during_the_session(tmp_path):
    clock = Clock(T0 - 1)
    live, statuses = make(tmp_path, clock=clock)
    live.catch_up(tmp_path / "none.jsonl", DAY)
    live.notify_from = 0
    run_live(live, clock, [arrived(r, 0) for r in long_trade(0, "a", 5 * S)])
    record_press(tmp_path, "close", clock.t, float(clock.t))
    run_live(live, clock, [arrived(r, 0) for r in long_trade(90 * S, "b", 5 * S, seq=2)])
    live.close()
    text = (tmp_path / f"alerts_{DAY}.jsonl").read_text("utf-8")
    codes = [json.loads(x).get("code") for x in text.splitlines()]
    assert "entry_after_close" in codes and not live.failed
    assert sum(s.startswith("day closed by you") for s in statuses) == 1


# --------------------------------------------------------------------------- the press


def test_the_first_close_stays_and_a_past_day_cannot_be_closed(tmp_path):
    clock = Clock(CLOSE)
    live = LiveView(tmp_path, clock=clock)
    live.press("urge")
    live.press("close")
    clock.t += 30 * S
    live.press("close")  # no undo, no second close
    presses = read_presses(press_path(tmp_path, DAY))
    assert [p["kind"] for p in presses] == ["urge", "close"]
    assert day_close(presses)["recv_ms"] == CLOSE and close_time(presses) == CLOSE
    assert close_time(None) is None and close_time([]) is None
    past = LiveView(tmp_path, date(2026, 1, 5), clock=clock)
    assert past.current()["can_close"] is False and live.current()["can_close"] is True
    with pytest.raises(ValueError):
        past.press("close")


# --------------------------------------------------------------------------- the session screen


def test_screen_of_a_closed_day(tmp_path):
    write_day(tmp_path, [*long_trade(0, "a", 5 * S), heartbeat(70 * S)])
    s = screen(tmp_path, T0 + 70 * S)["session"]
    sig = s["signal"]
    assert s["closed_ms"] == CLOSE
    assert (sig["level"], sig["label"]) == ("ok", "Process mode · day closed")
    assert sig["phrase"] == "Day closed" and sig["at_ms"] == CLOSE
    assert [f["value"] for f in sig["facts"]] == ["1 of 1", "0"]
    assert sig["sub"] == [
        "Closed by you. New entries stop here; recording goes on.",
        "A new entry today on any account is reported as a violation.",
    ]
    assert s["alerts"][0]["text"] == "Day closed by you"
    assert s["alerts"][0]["time_ms"] == CLOSE


def test_screen_of_a_closed_day_with_a_position_open(tmp_path):
    write_day(
        tmp_path,
        [fill(1, 0, "e", "buy", 1.0, 100.0, "long", 1.0), heartbeat(61 * S)],
        close_ms=T0 + 10 * S,  # before the no-stop alert, which would come first
    )
    s = screen(tmp_path, T0 + 20 * S)["session"]
    view = screen(tmp_path, T0 + 20 * S)
    view["alerts"] = []
    from blackbox.session import signal

    sig = signal(view, [], set(), float(T0 + 20 * S), s["closed_ms"])
    assert sig["phrase"] == "Day closed · 1 position open" and sig["at_ms"] is None
    assert "The position on account 1 can be managed and closed." in sig["sub"][0]
    assert sig["sub"][1].startswith("Adding to it is an entry")
    assert sig["facts"][0]["label"] == "Open risk at stop"
    assert s["alerts"][-1]["accounts"].endswith("1 position open")


def test_screen_holds_an_entry_after_the_close_while_its_position_is_open(tmp_path):
    records = [
        *long_trade(0, "a", 5 * S),
        fill(3, 90 * S, "b", "buy", 1.0, 100.0, "long", 1.0),
        heartbeat(100 * S),
    ]
    write_day(tmp_path, records)
    s = screen(tmp_path, T0 + 100 * S)["session"]
    sig = s["signal"]
    assert sig["level"] == "violation" and sig["phrase"] == "Entry after you closed the day."
    assert "Account 1 at " in sig["sub"][0] and "you closed the day at " in sig["sub"][0]
    assert s["accounts"][0]["state"] == "Entry after close"
    done = [*records, fill(4, 110 * S, "bx", "sell", 1.0, 100.0, "flat", 0.0), heartbeat(400 * S)]
    (tmp_path / f"presses_{DAY}.jsonl").unlink()
    write_day(tmp_path, done)
    assert (
        screen(tmp_path, T0 + 400 * S)["session"]["signal"]["phrase"] == "Day closed · 1 rule break"
    )


def test_a_closed_day_has_no_pause_to_wait_for(tmp_path):
    loss = long_trade(0, "a", 5 * S, exit_price=99.0)
    two = [*loss, *long_trade(20 * S, "b", 5 * S, exit_price=99.0, seq=2), heartbeat(300 * S)]
    write_day(tmp_path, two, close_ms=None)
    start_presses(press_path(tmp_path, DAY))
    assert screen(tmp_path, T0 + 300 * S)["session"]["signal"]["level"] == "pause"
    record_press(tmp_path, "close", T0 + 290 * S, float(T0 + 290 * S))
    sig = screen(tmp_path, T0 + 300 * S)["session"]["signal"]
    assert sig["phrase"] == "Day closed · 1 rule break" and "pause" not in sig


# --------------------------------------------------------------------------- the facts


def test_facts_of_the_day_from_the_recording(tmp_path):
    loss = long_trade(0, "a", 5 * S, exit_price=99.0)
    records = [
        *loss,
        *long_trade(70 * S, "b", 5 * S, exit_price=99.0, seq=2),  # two losses: a 120 s pause
        *long_trade(150 * S, "c", 5 * S, seq=4),  # inside its countdown
        *long_trade(300 * S, "d", 5 * S, seq=6),  # after it, before "I'm back"
        *long_trade(500 * S, "e", 5 * S, seq=8),  # after the close
        heartbeat(600 * S),
    ]
    record_press(tmp_path, "urge", T0 + 140 * S, float(T0 + 140 * S))
    write_day(tmp_path, records, close_ms=T0 + 400 * S)
    view = screen(tmp_path, T0 + 600 * S)
    f = facts(view, read_presses(press_path(tmp_path, DAY)))
    assert f["trades"] == 5 and f["trades_on"] == ""
    assert f["pause_entries"] == [T0 + 150 * S, T0 + 300 * S, T0 + 500 * S]
    assert f["break_entries"] == [] and f["urges"] == [T0 + 140 * S]
    assert f["no_stop_sec"] == pytest.approx(25)
    assert f["closed_ms"] == T0 + 400 * S and f["limit_ms"] is None
    # a burst of entries is a rule broken too (D91), not only a violation
    assert f["broken"]["rules"] == 3 and f["broken"]["times"] == 3
    assert f["broken"]["text"] == [
        "entry during a pause: 1",
        "burst of entries: 1",
        "entry after closing the day: 1",
    ]
    # kept (D91): the pause was never released and the urge's 10 min have not passed: not listed;
    # nor is the stop (D98): every trade closed within the minute, without one
    assert [(k["label"], k["value"]) for k in f["kept"]] == [
        ("Trades by your rules", "2 of 5"),
    ]
    assert f["result"].startswith("Day result: ")


def test_copies_of_one_violation_count_once():
    def row(account, t, rule="day_closed", severity="violation"):
        return {"rule": rule, "code": rule, "account": account, "time_ms": t, "severity": severity}

    got = violations(
        [row(1, 0), row(2, 400), row(1, 900), row(1, 0, "other"), row(1, 50, severity="pause")]
    )
    # accounts 1 and 2 copied one entry; the second entry on account 1 is another violation;
    # a pause-level alert is a rule broken too (D91)
    assert [(v["rule"], v["time_ms"], v["accounts"]) for v in got] == [
        ("day_closed", 0, [1, 2]),
        ("day_closed", 900, [1]),
        ("other", 0, [1]),
        ("day_closed", 50, [1]),
    ]
    # the after_violations count stays as D57 set it: violations only
    marked = violations(got_rows := [row(1, 0), row(1, 50, severity="pause")], marked=True)
    assert len(marked) == 1 and len(got_rows) == 2
    assert violations(None) == []


# --------------------------------------------------------------------------- the answers


def test_answers_are_optional_and_checked():
    assert check({}) == ({"irritation": None, "note": None}, [])
    assert check({"irritation": 0, "note": "  two\nlines  "})[0] == {
        "irritation": 0,
        "note": "two lines",
    }
    for bad in ({"irritation": 11}, {"irritation": True}, {"irritation": 2.5}, {"note": 5}):
        assert check(bad)[1], bad
    assert check({"note": "x" * 201})[1]


def test_check_out_file_and_the_line_for_the_next_plan(tmp_path):
    day = date(2026, 12, 12)
    before = (day - timedelta(days=2)).isoformat()
    save(tmp_path, before, {"irritation": 3, "note": "old"}, 1)
    save(tmp_path, before, {"irritation": 4, "note": "Встать после двух"}, 2)
    path = checkout_path(tmp_path, before)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write('{"type": "checkout", "recv_ms": 3, "irritation": 99}\n{"half')
    assert read_checkout(path) == {"recv_ms": 2, "irritation": 4, "note": "Встать после двух"}
    assert last_note(tmp_path, day) == {
        "day": before,
        "weekday": "Thu",
        "note": "Встать после двух",
    }
    yesterday = (day - timedelta(days=1)).isoformat()
    save(tmp_path, yesterday, {"irritation": None, "note": None}, 4)
    assert last_note(tmp_path, day) is None  # the latest check-out has no line
    assert last_note(tmp_path, date(2027, 2, 1)) is None


# --------------------------------------------------------------------------- the app


def test_app_close_the_day_and_check_out(served):  # noqa: F811 (pytest fixture)
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    data = app.store.settings().data_path()
    h = _cookie(app)
    page = client.get("/checkout/", headers=h)
    assert page.status_code == 200 and "Check-out" in page.text
    assert "__BLACKBOX_ASSETS__" not in page.text and 'class="wa-light tb-theme"' in page.text
    assert client.get("/checkout/").status_code == 403  # no cookie
    assert client.get("/api/checkout", headers=h).status_code == 404  # nothing recorded today

    write_day(data, [*long_trade(0, "a", 5 * S), heartbeat(70 * S)])
    for bad in ("2026-13-99", "../x", "2999-01-01", "1999-01-01"):
        assert client.get("/api/checkout", params={"day": bad}, headers=h).status_code == 404
    got = client.get("/api/checkout", params={"day": DAY}, headers=h).json()
    assert got["day"] == DAY and got["facts"]["trades"] == 1 and got["saved"] is None
    assert got["facts"]["closed_ms"] == CLOSE

    body = {"day": DAY, "irritation": 2, "note": "One line"}
    assert _post(app, client, "/api/checkout/save", body).json()["ok"] is True
    got = client.get("/api/checkout", params={"day": DAY}, headers=h).json()
    assert got["saved"]["irritation"] == 2 and got["saved"]["note"] == "One line"
    assert _post(app, client, "/api/checkout/save", {**body, "irritation": 12}).status_code == 400
    assert _post(app, client, "/api/checkout/save", {"day": "2999-01-01"}).status_code == 404

    assert _post(app, client, "/dashboard/api/press", {"kind": "close"}).status_code == 200
    view = client.get("/dashboard/api/view", headers=h).json()
    assert view["session"]["closed_ms"] is not None and view["plan_page"] is True


def test_app_plan_shows_the_line_of_the_last_check_out(served):  # noqa: F811 (pytest fixture)
    app, client, _, tmp_path = served
    _setup(app, client, tmp_path)
    assert client.get("/api/plan", headers=_cookie(app)).json()["last_note"] is None
    yesterday = (app._rules_day()[0] - timedelta(days=1)).isoformat()
    save(app.store.settings().data_path(), yesterday, {"irritation": 1, "note": "Two trades"}, 1)
    got = client.get("/api/plan", headers=_cookie(app)).json()["last_note"]
    assert got["day"] == yesterday and got["note"] == "Two trades"

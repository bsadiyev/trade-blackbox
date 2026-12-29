"""Acceptance: the limit on rule breaks closes the trading day, as "End the day" does."""

from __future__ import annotations

import json

import pytest
from test_alerts import S, run
from test_alerts_beyond_loss import on_account
from test_live_alerts import Clock, arrived, make, run_live
from test_rebuild import T0, fill, heartbeat, stop_order
from test_rule_break_limit import DAY, MIN, TWO, limit, trade

from blackbox.dashboard import LiveView
from blackbox.presses import press_path, read_presses, record_press
from blackbox.session import close_row, fmt_time, signal

REACHED = T0 + 5 * MIN + 10 * S  # the second break of TWO
OPEN = [  # a position still open when the limit is reached by its first add
    *trade(0, "a", adds=1),
    fill(1, 5 * MIN, "eo", "buy", 1.0, 100.0, "long", 1.0),
    fill(2, 5 * MIN + 10 * S, "ao0", "buy", 1.0, 100.0, "long", 2.0),
]


def add(t: int, order: str, size: float, seq: int = 3) -> dict:
    return fill(seq, t, order, "buy", 1.0, 100.0, "long", size)


def after_close(records: list[dict], most: int = 2, **rules) -> list:
    alerts = run([*records, heartbeat(60 * MIN)], limit(most) | rules)
    return [a for a in alerts if a.code in ("entry_after_close", "add_after_close")]


def test_an_add_after_the_limit_is_a_violation_once_per_order():
    records = [*OPEN, add(6 * MIN, "late", 3.0), add(6 * MIN + S, "late", 4.0, seq=4)]
    (a,) = after_close(records)
    assert (a.code, a.severity, a.time) == ("add_after_close", "violation", T0 + 6 * MIN)
    assert a.message == "Added to a position after the day ended"
    assert after_close(records, most=3) == []


def test_the_action_that_reached_the_limit_is_not_reported_again():
    rest = add(5 * MIN + 11 * S, "ao0", 3.0)  # more fills of the same order
    late = add(6 * MIN, "ao0", 4.0, seq=4)
    copy = [
        fill(1, 5 * MIN + S, "eo", "buy", 1.0, 100.0, "long", 1.0),
        fill(2, 5 * MIN + 11 * S, "ao0", "buy", 1.0, 100.0, "long", 2.0),
    ]
    records = sorted([*OPEN, rest, late, *on_account(copy, "acc_2")], key=lambda r: r["recv_ms"])
    assert after_close(records) == []


def test_an_entry_after_the_limit_is_one_violation():
    records = [*TWO, *trade(10 * MIN, "c")]
    alerts = run([*records, heartbeat(60 * MIN)], limit(2))
    assert [a.code for a in alerts if a.trade_no == 3] == ["entry_over_limit"]


# --------------------------------------------------------------------------- live


def live_day(folder, records, most=2):
    clock = Clock(T0 - 1)
    live, statuses = make(folder, limit(most), clock=clock)
    live.catch_up(folder / "none.jsonl", DAY)
    live.notify_from = 0
    run_live(live, clock, [arrived(r, 0) for r in records])
    live.close()
    assert not live.failed
    return statuses


def closes(folder) -> list[dict]:
    return [p for p in read_presses(press_path(folder, DAY)) or [] if p["kind"] == "close"]


def test_the_recorder_closes_the_day_once(tmp_path):
    statuses = live_day(tmp_path, [*TWO, *trade(10 * MIN, "c", adds=1)])
    (c,) = closes(tmp_path)
    assert (c["server_ms"], c["by"]) == (REACHED, "limit")
    assert sum("day ended by your limit on rule breaks" in s for s in statuses) == 1
    live_day(tmp_path, TWO)  # a restart reads the day again
    assert len(closes(tmp_path)) == 1


def test_below_the_limit_the_day_stays_open(tmp_path):
    live_day(tmp_path, TWO, most=3)
    assert closes(tmp_path) == []


def test_the_traders_own_close_stays_the_first(tmp_path):
    record_press(tmp_path, "close", T0 + 2 * MIN, float(T0 + 2 * MIN))
    live_day(tmp_path, TWO)
    (c,) = closes(tmp_path)
    assert c["server_ms"] == T0 + 2 * MIN and c.get("by") is None


# --------------------------------------------------------------------------- the screens


def screen(folder, records, at):
    records = [arrived(r, 0) for r in [*records, heartbeat(at)]]
    text = "".join(json.dumps(r) + "\n" for r in records)
    (folder / f"events_{DAY}.jsonl").write_text(text, encoding="utf-8")
    live_day(folder, [*records, heartbeat(at)])
    return LiveView(folder, clock=lambda: T0 + at).current()


@pytest.fixture
def view(tmp_path):
    return screen(tmp_path, TWO, 30 * MIN)


def test_the_screen_says_the_limit_closed_the_day(view):
    s = view["session"]
    assert (s["closed_ms"], s["closed_by"]) == (REACHED, "limit")
    assert s["signal"]["phrase"] == "Day over."
    said = f"Daily limit reached at {fmt_time(REACHED)}: 2 rule breaks. This ended the day."
    assert s["signal"]["sub"][0] == said  # with its time (D126)
    rows = [a["text"] for a in s["alerts"]]
    assert "Ended by your limit on rule breaks" in rows and "You ended the day" not in rows
    assert "you ended" not in json.dumps(s).lower() and "nded by you " not in json.dumps(s)


def test_an_earlier_limit_does_not_hide_the_one_that_ended_the_day(view):
    """The session deadline came first, the limit on rule breaks closed the day after it (D208)."""
    early = {"account": 1, "trade_no": 1, "symbol": None, "code": "session_deadline"}
    early |= {"severity": "limit", "time_ms": T0 + 3 * MIN, "data": {}}
    early |= {"message": "3 min since the first fill: session deadline"}
    rules = view["rules"] | {"session_minutes": 3.0}
    late = view | {"alerts": [early, *view["alerts"]], "rules": rules, "positions": []}
    sig = signal(late, [], set(), T0 + 30 * MIN, REACHED, "limit")
    assert sig["phrase"] == "Day over." and "session deadline" in sig["sub"][0]
    assert sig["sub"][-1] == f"Your limit of 2 rule breaks ended the day at {fmt_time(REACHED)}."
    assert not any("next session" in x or "This ended" in x for x in sig["sub"])
    # closed by nobody yet: the next session is what the trader needs to know
    sig = signal(late, [], set(), T0 + 4 * MIN)
    assert "next session" in sig["sub"][-1]


def test_the_close_by_the_limit_is_marked_as_a_limit(view):
    rows = {a["text"]: a["level"] for a in view["session"]["alerts"]}
    assert rows["Ended by your limit on rule breaks"] == "limit"
    assert close_row(0.0, [1, 2], 0) == {
        "time_ms": 0.0, "text": "You ended the day", "accounts": "Covers both accounts",
        "level": "info",
    }  # fmt: skip


def test_the_checkout_and_the_report_say_it_too(view):
    from blackbox.checkout import facts
    from blackbox.chronology import chronology

    f = facts(view, [])
    assert (f["closed_ms"], f["closed_by"]) == (REACHED, "limit")
    assert [k["label"] for k in f["kept"] if k["key"] in ("limit", "closed")] == ["Day ended"]
    c = chronology(view, view["alerts"], [])
    told = json.dumps(c)
    assert "You ended the day" not in told
    # the limit and the close it caused are one moment of the day, one event
    limits = [e for e in c["events"] if e["kind"] in ("limit", "close")]
    assert [e["kind"] for e in limits] == ["limit"]
    assert limits[0]["title"].startswith("Daily limit reached, day ended")


def test_a_position_open_at_the_limit(tmp_path):
    stop = stop_order(0, 5 * MIN + 20 * S, "so", "sell", 9.0, 99.0)
    sig = screen(tmp_path, [*OPEN, stop], 8 * MIN)["session"]["signal"]
    assert sig["phrase"] == "Day over."
    assert sig["sub"][2] == (
        "The open position can be managed and closed. Adding is reported as a rule break."
    )


def test_an_add_after_the_limit_holds_the_screen_and_the_limit_is_not_kept(tmp_path):
    from blackbox.checkout import facts

    stop = stop_order(0, 5 * MIN + 20 * S, "so", "sell", 9.0, 99.0)
    v = screen(tmp_path, [*OPEN, stop, add(6 * MIN, "late", 3.0)], 8 * MIN)
    sig = v["session"]["signal"]
    assert (sig["level"], sig["label"]) == ("violation", "Rule break · add after the limit")
    assert v["session"]["accounts"][0]["state"] == "Added after the limit"
    assert "your limit on rule breaks ended the day at " in sig["sub"][0]
    assert not {"Limit kept", "Day ended"} & {k["label"] for k in facts(v, [])["kept"]}

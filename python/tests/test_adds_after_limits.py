"""After a limit of the day every entry and every add is reported (D133): the daily limits, the
session deadline and the state counter. Adding to the last trade a limit on trades allows is not."""

from __future__ import annotations

import pytest
from test_after_session import DAY, screen, write_day
from test_alerts import S, loss, run, win
from test_live_alerts import arrived
from test_rebuild import T0, fill, heartbeat

from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.live import feed, read_alert_rows
from blackbox.breaks import ADD_CODES, BROKEN_TEXT
from blackbox.checkout import facts
from blackbox.chronology import day_end
from blackbox.session import LATE_CODES

QUIET = {"state_counter": {"enabled": False}, "session_deadline": {"enabled": False}}


def limit(count: str, most: float) -> dict:
    return {"mine": {"template": "daily_limit", "count": count, "max": most}, **QUIET}


def opened(t: int, name: str) -> dict:
    return fill(1, t, name, "buy", 1.0, 100.0, "long", 1.0)


def added(t: int, name: str, size: float) -> dict:
    return fill(int(size), t, name, "buy", 1.0, 100.0, "long", size)


def closed(t: int, size: float) -> dict:
    return fill(9, t, "x", "sell", size, 100.0, "flat", 0.0)


def elsewhere(records: list[dict]) -> list[dict]:
    """The same fills in another market."""
    out = []
    for r in records:
        other = r["frame"]["fill"] | {"market_id": "p|Y", "coin": "Y", "symbol": "Y"}
        out.append(r | {"frame": r["frame"] | {"fill": other}})
    return out


def found(records, rules, rule="mine") -> list[tuple[str, int, float]]:
    alerts = run([*records, heartbeat(3600 * S)], rules)
    return [(a.code, a.trade_no, (a.time - T0) / S) for a in alerts if a.rule == rule]


# --------------------------------------------------------------------------- daily limits


@pytest.mark.parametrize("count, most", [("losses", 1), ("loss_usd", 1.0)])
def test_an_add_after_a_limit_on_losses_is_reported_once_per_order(count, most):
    records = [
        *loss(0, "a"),
        opened(100 * S, "b"),
        added(110 * S, "c", 2.0),
        added(111 * S, "c", 3.0),  # more of the same order
        added(120 * S, "d", 4.0),
        closed(200 * S, 4.0),
    ]
    reached, *late = found(records, limit(count, most))
    assert reached[:2] == ("daily_limit", 1)
    assert late == [
        ("entry_over_limit", 2, 100.0), ("add_over_limit", 2, 110.0), ("add_over_limit", 2, 120.0),
    ]  # fmt: skip
    (a, _) = [a for a in run(records, limit(count, most)) if a.code == "add_over_limit"]
    text = "1 losses" if count == "losses" else "1 USD loss"
    assert a.severity == "violation"
    assert a.message == f"Added to a position over the daily limit of {text}"


def test_the_last_trade_a_limit_on_trades_allows_may_be_added_to():
    records = [
        *win(0, "a"),
        opened(100 * S, "b"),
        added(110 * S, "c", 2.0),  # the second trade of two: managing it is no violation
        closed(200 * S, 2.0),
        opened(300 * S, "d"),
        added(310 * S, "e", 2.0),
    ]
    assert found(records, limit("trades", 2)) == [
        ("daily_limit", 2, 100.0), ("entry_over_limit", 3, 300.0), ("add_over_limit", 3, 310.0),
    ]  # fmt: skip


def test_an_order_that_began_before_the_limit_is_no_new_add():
    """A loss in another market reaches the limit while an adding order is half filled."""
    records = [
        opened(0, "a"),
        added(40 * S, "b", 2.0),
        *elsewhere(loss(50 * S, "z")),
        added(60 * S, "b", 3.0),
        added(70 * S, "c", 4.0),
    ]
    rules = limit("losses", 1)
    late = [x for x in found(records, rules) if x[0] == "add_over_limit"]
    assert late == [("add_over_limit", 1, 70.0)]


def test_a_limit_on_rule_breaks_leaves_the_adds_to_the_closed_day():
    records = [opened(0, "a"), added(10 * S, "b", 2.0), added(20 * S, "c", 3.0)]
    alerts = run([*records, heartbeat(60 * S)], limit("breaks", 1))
    assert "daily_limit" in {a.code for a in alerts}
    assert [a.code for a in alerts if a.code in ADD_CODES] == ["add_after_close"]


# --------------------------------------------------------------------------- the session deadline


def test_an_add_after_the_session_deadline_is_reported():
    records = [opened(0, "a"), added(9 * 60 * S, "b", 2.0), added(12 * 60 * S, "c", 3.0)]
    rules = {"session_deadline": {"minutes": 10}}
    got = found(records, rules, "session_deadline")
    assert got == [("session_deadline", None, 600.0), ("add_after_deadline", 1, 720.0)]
    (a,) = [a for a in run(records, rules) if a.code == "add_after_deadline"]
    assert a.message == "Added to a position 2 min after the session deadline"
    assert (a.severity, a.data["after_min"]) == ("violation", 2)


# --------------------------------------------------------------------------- the state counter

COUNTER = {
    "session_deadline": {"enabled": False},
    "state_counter": {"threshold": 1, "counts": ["size_increase"]},
}


def counted(**settings):
    records = [
        opened(0, "a"),
        added(10 * S, "b", 2.0),  # counted: it reaches the counter and is not told twice
        added(10 * S + 5, "b", 3.0),
        added(30 * S, "c", 4.0),
        closed(60 * S, 4.0),
        opened(90 * S, "d"),
    ]
    rules = COUNTER | {"state_counter": COUNTER["state_counter"] | settings}
    return found(records, rules, "state_counter")


def test_entries_and_adds_after_the_state_counter_are_reported():
    assert counted() == [
        ("state_limit", None, 10.0),
        ("add_after_state_limit", 1, 30.0),
        ("entry_after_state_limit", 2, 90.0),
    ]


def test_a_state_counter_made_quieter_than_a_limit_ends_nothing():
    assert counted(severity="info") == [("state_limit", None, 10.0)]


# --------------------------------------------------------------------------- the screens


def the_day(folder, records, rules, at):
    records = [arrived(r, 0) for r in [*records, heartbeat(at)]]
    write_day(folder, records, close_ms=None)
    settings = parse({"rules": rules})
    write_alerts(folder / f"alerts_{DAY}.jsonl", settings, replay(records, settings))
    return screen(folder, T0 + at)


def test_the_session_screen_names_the_add_and_the_limit_is_not_kept(tmp_path):
    late = [*loss(0, "a"), opened(100 * S, "b"), added(110 * S, "c", 2.0)]
    rules = limit("losses", 1)
    sig = the_day(tmp_path, late, rules, 111 * S)["session"]["signal"]
    assert sig["label"] == "Rule break · add after the limit" and sig["added"] == [1]
    assert sig["phrase"] == "Added to a position over the daily limit of 1 losses."
    # no entry after the limit: an add alone breaks it
    held = [opened(0, "a"), *elsewhere(loss(10 * S, "z"))]
    kept, broken = tmp_path / "kept", tmp_path / "broken"
    for folder, more, value in ((kept, [], "kept"), (broken, [added(60 * S, "b", 2.0)], "after")):
        folder.mkdir()
        view = the_day(folder, [*held, *more], rules, 200 * S)
        assert ("limit" in {k["key"] for k in facts(view, [])["kept"]}) is (value == "kept")
        rows = read_alert_rows(folder / f"alerts_{DAY}.jsonl")
        alerts = feed(rows, everything=True)
        assert day_end(DAY, view["trades"], alerts, True)["category"] == value


def test_day_over_says_what_is_reported_from_now_on(tmp_path):
    texts = {}
    for name, rules in {
        "losses": limit("losses", 1),
        "trades": limit("trades", 1),
        "counter": COUNTER | {"state_counter": {"threshold": 1, "counts": ["no_stop"]}},
    }.items():
        (folder := tmp_path / name).mkdir()
        records = loss(0, "a")
        if name == "counter":
            records = [records[0], fill(2, 200 * S, "ax", "sell", 1.0, 99.0, "flat", 0.0, pnl=-1.0)]
        sig = the_day(folder, records, rules, 400 * S)["session"]["signal"]
        assert sig["phrase"] == "Day over.", name
        texts[name] = sig["sub"][1]
    assert texts["trades"] == "A new entry today is reported as a rule break."
    assert texts["losses"] == texts["counter"]
    assert texts["losses"].endswith("and so is adding to a position.")


def test_every_late_code_has_words():
    assert {*ADD_CODES, *LATE_CODES} <= BROKEN_TEXT.keys()

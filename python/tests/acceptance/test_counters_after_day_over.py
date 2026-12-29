"""Acceptance (TB-43, TB-44, TB-45): the pause, the risk and the stop in the counters of a day that
went on after its limit. Rules and screens are the real ones, on two accounts."""

from __future__ import annotations

import json

import pytest
from test_alerts import S, long_trade
from test_alerts_beyond_loss import on_account
from test_live_alerts import Clock, arrived, make, run_live
from test_rebuild import T0, fill, heartbeat, stop_order
from test_rule_break_limit import DAY, MIN, limit

from blackbox.checkout import facts
from blackbox.chronology import chronology
from blackbox.dashboard import LiveView
from blackbox.presses import press_path, read_presses, record_press

BEFORE_BACK = "Entry during the pause, before I'm back"
LOSSES = [  # two losses in a row: a pause of 120 s from 75 s on
    *long_trade(0, "a", 5 * S, exit_price=99.0),
    *long_trade(70 * S, "b", 5 * S, exit_price=99.0, seq=2),
]
PAUSE_END = T0 + 195 * S
IN_PAUSE = long_trade(150 * S, "c", 5 * S, seq=4)
LATER = on_account(long_trade(300 * S, "d", 5 * S), "acc_2")


def day(folder, records, at, rules):
    """The day as the recorder writes it, with the live alerts, and its view at `at`."""
    records = [arrived(r, 0) for r in [*records, heartbeat(at)]]
    text = "".join(json.dumps(r) + "\n" for r in records)
    (folder / f"events_{DAY}.jsonl").write_text(text, encoding="utf-8")
    clock = Clock(T0 - 1)
    live, _ = make(folder, rules, clock=clock)
    live.catch_up(folder / "none.jsonl", DAY)
    live.notify_from = 0
    run_live(live, clock, records)
    live.close()
    assert not live.failed
    return LiveView(folder, clock=lambda: T0 + at).current()


def presses(folder):
    return read_presses(press_path(folder, DAY))


def tagged(view) -> list[float]:
    """The entries with the tag, oldest first."""
    rows = view["session"]["trades"]
    hit = [r["entry_ms"] for r in rows if any(BEFORE_BACK in t["text"] for t in r["tags"])]
    return sorted(hit)


def kept(view) -> dict[str, str]:
    return {k["label"]: k["value"] for k in view["session"]["today"]["kept"]}


# --------------------------------------------------------------------------- TB-43


def test_a_day_closed_inside_a_pause_ends_it_with_the_countdown(tmp_path):
    v = day(tmp_path, [*LOSSES, *IN_PAUSE, *LATER], 400 * S, limit(1))
    assert v["session"]["closed_ms"] == T0 + 150 * S  # by the entry inside the countdown
    assert "pause" not in v["session"]["signal"]  # the screen never offered "I'm back"
    assert tagged(v) == []
    f = facts(v, presses(tmp_path))
    assert f["pause_entries"] == [T0 + 150 * S]  # the one inside the countdown, as before
    assert kept(v)["Pause kept"] == "0 of 1"
    c = chronology(v, v["alerts"], presses(tmp_path))
    assert [(p["start_ms"], p["end_ms"]) for p in c["pauses"]] == [(T0 + 75 * S, PAUSE_END)]


def test_a_daily_limit_that_leaves_the_day_open_ends_the_pause_too(tmp_path):
    rules = {"max_losses": {"template": "daily_limit", "count": "losses", "max": 2}}
    v = day(tmp_path, [*LOSSES, *LATER], 400 * S, rules)
    assert v["session"]["closed_ms"] is None and v["session"]["signal"].get("pause") is None
    assert any(a["code"] == "daily_limit" for a in v["alerts"])
    assert tagged(v) == []
    assert kept(v)["Pause kept"] == "1 of 1"  # nothing was opened during the countdown


def test_an_entry_before_the_day_was_over_keeps_its_tag(tmp_path):
    late = long_trade(500 * S, "e", 5 * S, seq=6)
    record_press(tmp_path, "close", T0 + 400 * S, float(T0 + 400 * S))
    v = day(tmp_path, [*LOSSES, *LATER, *late], 600 * S, {})
    assert tagged(v) == [T0 + 300 * S]  # the button was there until the close at 400 s
    assert kept(v)["Pause kept"] == "0 of 1"


def test_i_am_back_pressed_before_the_day_was_over_still_counts(tmp_path):
    record_press(tmp_path, "back", T0 + 210 * S, float(T0 + 210 * S))
    record_press(tmp_path, "close", T0 + 400 * S, float(T0 + 400 * S))
    v = day(tmp_path, [*LOSSES, *LATER], 600 * S, {})
    assert tagged(v) == [] and kept(v)["Pause kept"] == "1 of 1"
    c = chronology(v, v["alerts"], presses(tmp_path))
    assert c["pauses"][0]["end_ms"] == T0 + 210 * S


# --------------------------------------------------------------------------- TB-44, TB-45

STOP = "Stop within 1 min, also if removed"
RISK = {"size_vs_base": {"base_usd": 50.0}}  # within $75


def stopped(cancel: int | None = None) -> list[dict]:
    """A long of 5 min with a stop at the entry, canceled at `cancel`."""
    out = [
        stop_order(0, -1, "s", "sell", 1.0, 99.0),
        fill(1, 0, "e", "buy", 1.0, 100.0, "long", 1.0),
    ]
    if cancel is not None:
        out.append(stop_order(0, cancel, "s", "sell", 1.0, 99.0, "canceled", "canceled"))
    return [*out, fill(2, 5 * MIN, "x", "sell", 1.0, 101.0, "flat", 0.0, pnl=1.0)]


@pytest.mark.parametrize(
    ("cancel", "value"),
    [
        (None, "1 of 1"),
        (2 * MIN, "0 of 1"),  # the stop came in time and went missing for longer than a minute
        (4 * MIN + 30 * S, "1 of 1"),  # missing for 30 s: a quiet note, not a miss
    ],
)
def test_a_trade_left_without_its_stop_is_within_neither(tmp_path, cancel, value):
    k = kept(day(tmp_path, stopped(cancel), 10 * MIN, RISK))
    assert (k[STOP], k["Risk within $75"]) == (value, value)


def test_a_trade_that_never_had_a_stop_is_not_within_the_risk(tmp_path):
    k = kept(day(tmp_path, long_trade(0, "a", 5 * MIN), 10 * MIN, RISK))
    assert (k[STOP], k["Risk within $75"]) == ("0 of 1", "0 of 1")


def test_the_label_promises_only_what_a_rule_watches(tmp_path):
    rules = {
        "stop_within": {"seconds": 30, "enabled": True},
        "no_stop": {"enabled": False},
    }
    assert kept(day(tmp_path, stopped(2 * MIN), 10 * MIN, rules))["Stop within 30 s"] == "1 of 1"

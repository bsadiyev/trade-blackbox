"""A rule judges while it is on (D156): a pause that has begun runs to its end, a day that is over
stays over, and a rule turned on or made stricter during the day counts from when it was saved."""

from __future__ import annotations

import json
import random

import pytest
from random_days import Firm, whole_day
from test_alerts import S, long_trade, loss, win, with_stop
from test_alerts_beyond_loss import on_account, stopped
from test_day_plan import timed, version
from test_live_alerts import Clock, file_alerts, run_live
from test_lock_option import OFF, record
from test_missed_events import broken
from test_rebuild import T0, fill, heartbeat, stop_order

from blackbox.alerts import parse, replay, write_alerts
from blackbox.alerts.live import LiveAlerts, read_alert_file, rules_view
from blackbox.alerts.lock import apply_lock, day_versions, lock_for_day, settings_for_new_day
from blackbox.days import trading_day
from blackbox.kept import kept
from blackbox.sessions import Session
from blackbox.view import day_view

DAY = trading_day(T0).isoformat()
MIN = 60 * S
QUIET = {"fast_reentry": {"enabled": False}, "loss_streak": {"enabled": False},
         "no_stop": {"enabled": False}, "tilt_burst": {"enabled": False}}  # fmt: skip


def rules(**own):
    """Settings without the lock: only what a test is about, besides the defaults of the rest."""
    return parse({**OFF, "rules": {**QUIET, **own}})


def limit(count, n):
    return {"template": "daily_limit", "count": count, "max": n}


def day(*parts, end=20 * MIN):
    """The records at their server time, with a heartbeat every 15 s."""
    beats = [heartbeat(t) for t in range(7 * S, end, 15 * S)]
    return sorted(timed([r for p in parts for r in p] + beats), key=lambda r: r["recv_ms"])


def judged(records, first, *saves, **more):
    """What is reported with the rules `first` and, from `at` on, those of each save."""
    versions = [(T0 + at, settings) for at, settings in saves]
    return replay(records, first, versions=versions, **more)


def told(alerts, *codes):
    return [(a.code, (a.time - T0) / S, a.trade_no) for a in alerts if a.code in codes]


# --------------------------------------------------------------------------- a pause that has begun

STREAK = {"losses": 2, "countdown_sec": 120}
# the second loss in a row closes at 0:55, the pause runs until 2:55
TWO_LOSSES = [*loss(0, "a"), *loss(50 * S, "b")]
INSIDE = ("entry_in_countdown", 100, 3)


@pytest.mark.parametrize("then", [
    {"enabled": False}, {**STREAK, "countdown_sec": 10}, {**STREAK, "countdown_sec": 900},
    {**STREAK, "severity": "info"}, {**STREAK, "losses": 5},
])  # fmt: skip
def test_a_pause_that_has_begun_keeps_its_own_numbers(then):
    records = day(TWO_LOSSES, win(100 * S, "c"), win(180 * S, "d"))
    alerts = judged(records, rules(loss_streak=STREAK), (60 * S, rules(loss_streak=then)))
    assert told(alerts, "entry_in_countdown") == [INSIDE]
    (a,) = [a for a in alerts if a.code == "entry_in_countdown"]
    begun = next(a for a in alerts if a.code == "loss_streak")
    assert a.severity == "violation" and a.data["left_sec"] == 75
    assert a.params_id == begun.params_id  # the settings the pause began with


def test_turned_off_and_on_again_the_pause_goes_on():
    on, off = rules(loss_streak=STREAK), rules()
    records = day(TWO_LOSSES, win(100 * S, "c"), win(180 * S, "d"))
    alerts = judged(records, on, (60 * S, off), (70 * S, on))
    assert told(alerts, "entry_in_countdown") == [INSIDE]


def test_turned_off_the_next_pause_does_not_begin():
    records = day(TWO_LOSSES, loss(200 * S, "c"), win(230 * S, "d"))
    alerts = judged(records, rules(loss_streak=STREAK), (60 * S, rules()))
    assert told(alerts, "loss_streak", "entry_in_countdown") == [("loss_streak", 55, 2)]


def test_a_shorter_pause_begun_inside_a_longer_one_does_not_end_it():
    records = day(TWO_LOSSES, loss(100 * S, "c"), win(170 * S, "d"), win(180 * S, "e"))
    shorter = rules(loss_streak={**STREAK, "countdown_sec": 10})
    alerts = judged(records, rules(loss_streak=STREAK), (60 * S, shorter))
    assert told(alerts, "entry_in_countdown") == [INSIDE, ("entry_in_countdown", 170, 4)]


@pytest.mark.parametrize("then", [{}, {"base_usd": 1.0, "pause_sec": 0}, {"base_usd": 9.0}])
def test_the_pause_after_a_large_risk_goes_on_as_well(then):
    big = stopped(long_trade(0, "a", 30 * S, size=3.0), 0, "a", size=3.0)
    risk = rules(size_vs_base={"base_usd": 1.0})
    records = day(big, win(100 * S, "b"), win(160 * S, "c"))
    alerts = judged(records, risk, (40 * S, rules(size_vs_base=then)))
    assert told(alerts, "entry_in_countdown") == [("entry_in_countdown", 100, 2)]


def test_a_pause_after_a_large_risk_needs_the_rule_on_when_the_trade_closes():
    big = stopped(long_trade(0, "a", 30 * S, size=3.0), 0, "a", size=3.0)
    records, risk = day(big, win(100 * S, "b")), rules(size_vs_base={"base_usd": 1.0})
    for off in ({"enabled": False}, {"base_usd": 0}, {"base_usd": 1.0, "pause_sec": 0}):
        alerts = judged(records, risk, (20 * S, rules(size_vs_base=off)))
        assert told(alerts, "risk_pause", "entry_in_countdown") == []
        back = judged(records, risk, (10 * S, rules(size_vs_base=off)), (20 * S, risk))
        assert told(back, "risk_pause") == [("risk_pause", 30, 1)]


# 5 minutes after the first fill, for 5 minutes
BREAK = {"enabled": True, "after_min": 5, "minutes": 5}
IN_BREAK = day(win(0, "a"), win(6 * MIN, "b"), win(9 * MIN, "c"), win(11 * MIN, "d"))


@pytest.mark.parametrize("then", [
    {}, {**BREAK, "minutes": 2}, {**BREAK, "after_min": 1}, {**BREAK, "after_min": 720},
])  # fmt: skip
def test_a_scheduled_break_that_has_begun_goes_on(then):
    on = rules(scheduled_break=BREAK)
    whole = [("scheduled_break", 300, None), ("entry_in_break", 360, 2), ("entry_in_break", 540, 3)]
    codes = ("scheduled_break", "entry_in_break")
    changed = (7 * MIN, rules(scheduled_break=then))
    assert told(judged(IN_BREAK, on, changed), *codes) == whole
    assert told(judged(IN_BREAK, on, changed, (8 * MIN, on)), *codes) == whole  # and back
    before = judged(IN_BREAK, on, (2 * MIN, rules()))
    assert told(before, *codes) == []


def test_a_break_turned_on_in_its_middle_holds_what_is_left_of_it():
    late = judged(IN_BREAK, rules(), (7 * MIN + 30 * S, rules(scheduled_break=BREAK)))
    assert told(late, "scheduled_break", "entry_in_break") == [
        ("scheduled_break", 450, None), ("entry_in_break", 540, 3)
    ]  # fmt: skip
    (began,) = [a for a in late if a.code == "scheduled_break"]
    assert began.data["countdown_sec"] == 150 and began.message.endswith("countdown 2:30")
    over = judged(IN_BREAK, rules(), (10 * MIN + 30 * S, rules(scheduled_break=BREAK)))
    assert told(over, "scheduled_break", "entry_in_break") == []


# --------------------------------------------------------------------------- a session that ran out

TEN = {"minutes": 10}
RAN_OUT = day(win(0, "a"), win(9 * MIN, "b"), win(12 * MIN, "c"), win(15 * MIN, "d"))


LATER = {**TEN, "mode": "time", "start": "23:00", "timezone": "UTC"}  # T0 is 22:20 UTC


@pytest.mark.parametrize("then", [{"enabled": False}, {"minutes": 600}, LATER])
def test_a_session_that_ran_out_stays_over(then):
    on, looser = rules(session_deadline=TEN), rules(session_deadline=then)
    whole = [("session_deadline", 600, None), ("entry_after_deadline", 720, 3),
             ("entry_after_deadline", 900, 4)]  # fmt: skip
    codes = ("session_deadline", "entry_after_deadline")
    for at in (10 * MIN + 1, 11 * MIN, 14 * MIN):
        rows: list = []
        assert told(judged(RAN_OUT, on, (at, looser), rows=rows), *codes) == whole
        (row,) = [r for r in rows if isinstance(r, dict)]
        assert row["loosened"] == []  # nothing became looser today
        assert row["rules"]["session_deadline"]["params"]["minutes"] == 10
    assert told(judged(RAN_OUT, on, (8 * MIN, looser)), *codes) == []


def test_yesterdays_session_over_by_its_rest_holds_nothing():
    """A session that ran past midnight ends with 4 hours of rest (D93), and its deadline too."""
    hour, off = 60 * MIN, rules(session_deadline={"enabled": False})
    on = rules(session_deadline={"minutes": 18 * 60 + 30})
    for save, found in ((hour, 2), (5 * hour, 0)):
        before = Session(T0 - 18 * hour, last_exit=T0 - hour)  # its deadline: half past T0
        assert before.day < DAY
        records = day(win(0, "a"), win(save + MIN, "b"), end=save + 10 * MIN)
        alerts = judged(records, off, (save, on), sessions={"acc_1": before})
        assert len(told(alerts, "session_deadline", "entry_after_deadline")) == found


# --------------------------------------------------------------------------- on from its moment


def test_a_rule_turned_on_judges_nothing_from_before():
    hours = {"template": "trading_hours", "start": "00:00", "end": "00:01", "timezone": "UTC"}
    records = day(loss(0, "a"), win(20 * S, "b"), loss(100 * S, "c"), win(120 * S, "d"))
    on = rules(fast_reentry={"enabled": True}, hours=hours)
    alerts = judged(records, rules(), (60 * S, on))
    assert told(alerts, "fast_reentry") == [("fast_reentry", 120, 4)]
    assert [no for _, _, no in told(alerts, "outside_hours")] == [3, 4]


@pytest.mark.parametrize("count, n", [
    ("trades", 3), ("trades", 2), ("losses", 2), ("loss_usd", 2.0), ("breaks", 2),
])  # fmt: skip
@pytest.mark.parametrize("before", [None, 1000])
def test_a_limit_already_passed_ends_the_day_when_it_is_saved(count, n, before):
    """Every trade is a loss of 1.2 USD and two are made in a pause: three trades, two breaks."""
    streak = {"loss_streak": {"losses": 2, "countdown_sec": 900}}
    records = day(TWO_LOSSES, loss(100 * S, "c"), loss(150 * S, "d"), loss(400 * S, "e"))
    first = rules(**streak, **({} if before is None else {"most": limit(count, before)}))
    alerts = judged(records, first, (200 * S, rules(**streak, most=limit(count, n))))
    mine = [a for a in alerts if a.rule == "most"]
    assert told(mine, "daily_limit", "entry_over_limit") == [
        ("daily_limit", 200, None), ("entry_over_limit", 400, 5)
    ]  # fmt: skip


def test_the_last_trade_a_lowered_limit_allows_may_still_be_added_to():
    entry = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)
    adds = [fill(2 + i, (40 + 60 * i) * S, f"x{i}", "buy", 1.0, 100.0, "long", 2.0 + i)
            for i in range(2)]  # fmt: skip
    open_ = day([entry, *adds])
    save = (60 * S, rules(most=limit("trades", 1)))
    assert told(judged(open_, rules(), save), "daily_limit", "add_over_limit") == [
        ("daily_limit", 60, None)
    ]
    second = day(win(0, "z"), [heartbeat(9 * S)], timed_shift([entry, *adds], 20 * S))
    save = (70 * S, save[1])
    assert told(judged(second, rules(), save), "daily_limit", "add_over_limit") == [
        ("daily_limit", 70, None), ("add_over_limit", 120, 2)
    ]  # fmt: skip


def timed_shift(records, by):
    """The same records `by` ms later."""
    out = json.loads(json.dumps(records))
    for r in out:
        r["frame"]["time"] += by
        if "fill" in r["frame"]:
            r["frame"]["fill"]["time"] += by
    return out


@pytest.mark.parametrize("before", [
    {"enabled": False}, {"threshold": 9}, {"threshold": 2, "severity": "info"},
])  # fmt: skip
def test_the_warnings_of_the_day_count_whole(before):
    streak = {"loss_streak": {"losses": 2, "countdown_sec": 900}}
    records = day(TWO_LOSSES, loss(100 * S, "c"), loss(150 * S, "d"), loss(400 * S, "e"))
    first = rules(**streak, state_counter=before)
    alerts = judged(records, first, (200 * S, rules(**streak, state_counter={"threshold": 2})))
    ended = [a for a in alerts if a.code == "state_limit" and a.severity == "limit"]
    assert [(a.time - T0, a.data["count"]) for a in ended] == [(200 * S, 2)]
    assert told(alerts, "entry_after_state_limit") == [("entry_after_state_limit", 400, 5)]


@pytest.mark.parametrize("before", [{"enabled": False}, {"minutes": 60}])
def test_a_session_length_already_passed_ends_the_session_when_it_is_saved(before):
    first, then = rules(session_deadline=before), rules(session_deadline=TEN)
    alerts = judged(RAN_OUT, first, (13 * MIN, then))
    assert told(alerts, "session_deadline", "entry_after_deadline") == [
        ("session_deadline", 780, None), ("entry_after_deadline", 900, 4)
    ]  # fmt: skip


def test_a_stricter_limit_ends_the_day_only_where_it_is_passed():
    """One account has reached the limit before, the other has two trades of the new two."""
    one = [r for i, k in enumerate("abc") for r in win(i * 20 * S, k)]
    two = on_account([r for i, k in enumerate("def") for r in win((10 + i * 20) * S, k)], "acc_2")
    late = [r for r in two if r["frame"]["time"] >= T0 + 50 * S]
    records = day(one, [r for r in two if r not in late], timed_shift(late, 100 * S))
    first, then = rules(most=limit("trades", 3)), rules(most=limit("trades", 2))
    alerts = judged(records, first, (90 * S, then))
    assert [(a.account, *t) for a, t in zip(
        [a for a in alerts if a.rule == "most"],
        told([a for a in alerts if a.rule == "most"], "daily_limit", "entry_over_limit"),
        strict=True,
    )] == [
        (1, "daily_limit", 40, 5), (2, "daily_limit", 90, None), (2, "entry_over_limit", 150, 6),
    ]  # fmt: skip


def test_a_day_plan_counts_from_its_moment_too():
    settings = parse({"rules": {**QUIET, "most": limit("trades", 5)}})
    records = day(win(0, "a"), win(30 * S, "b"), win(60 * S, "c"), win(120 * S, "d"))
    plan = [version(T0 + 90 * S, {"most": {"max": 2}})]
    assert told(replay(records, settings, plan), "daily_limit", "entry_over_limit") == [
        ("daily_limit", 90, None), ("entry_over_limit", 120, 4)
    ]  # fmt: skip


def test_time_without_a_stop_counts_from_the_moment_the_rule_is_on():
    naked = day([fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)], end=300 * S)
    minute = {"quiet_sec": 5, "alert_sec": 60}
    on = rules(no_stop=minute)
    assert told(judged(naked, rules(), (100 * S, on)), "no_stop") == [("no_stop", 160, 1)]
    # stricter: the older number runs on, the new one counts from the save, the earlier of the two
    for at, due in ((40, 60), (20, 30)):
        stricter = rules(no_stop={**minute, "alert_sec": 10})
        (a,) = [a for a in judged(naked, on, (at * S, stricter)) if a.code == "no_stop"]
        assert (a.time - T0) / S == min(due, at + 10) and a.data["no_stop_sec"] == min(due, at + 10)
    looser = rules(no_stop={**minute, "alert_sec": 90})
    assert told(judged(naked, on, (40 * S, looser)), "no_stop") == [("no_stop", 90, 1)]
    assert told(judged(naked, on, (40 * S, rules())), "no_stop") == []
    assert told(judged(naked, on, (61 * S, rules())), "no_stop") == [("no_stop", 60, 1)]


def test_a_stop_within_seconds_is_asked_of_entries_after_the_save():
    def within(sec):
        return rules(stop={"template": "stop_within", "seconds": sec})

    naked = [fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0),
             fill(2, 50 * S, "x", "sell", 1.0, 100.0, "flat", 0.0),
             fill(3, 60 * S, "b", "buy", 1.0, 100.0, "long", 1.0)]  # fmt: skip
    assert told(judged(day(naked), rules(), (20 * S, within(15))), "stop_late") == [
        ("stop_late", 75, 2)
    ]
    # a stricter number gives the open trade its time from the save, never more than it had
    assert told(judged(day(naked), within(40), (20 * S, within(10))), "stop_late") == [
        ("stop_late", 30, 1), ("stop_late", 70, 2)
    ]  # fmt: skip
    assert told(judged(day(naked), within(25), (20 * S, within(10))), "stop_late")[0][1] == 25


def test_a_stop_moved_before_the_save_is_not_reported():
    moves = [fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0), with_stop(1 * S, "a", 99.0)]
    for i, price in enumerate((98.9, 98.95, 98.5)):  # 10%, 5% and 50% past the first distance
        moves.append(stop_order(9, (20 + 20 * i) * S, "as", "sell", 1.0, price, event="edited"))
    records = day(moves)
    loose, on = rules(stop_widened={"tolerance_pct": 20}), rules()
    off = rules(stop_widened={"enabled": False})
    for first in (loose, off):
        assert told(judged(records, first, (30 * S, on)), "stop_widened") == [
            ("stop_widened", 60, 1)
        ]
    assert told(judged(records, off, (70 * S, on)), "stop_widened") == []


def test_an_order_begun_before_the_save_adds_nothing_new():
    adds = [fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)]
    for i, (order, t) in enumerate((("x", 30), ("x", 50), ("y", 60))):
        one = fill(2 + i, t * S, f"{order}{i}", "buy", 1.0, 99.0, "long", 2.0 + i)
        one["frame"]["fill"]["order_id"] = order
        adds.append(one)
    own = {"loser": {"template": "no_add_to_loser"}}
    off = rules(size_increase={"enabled": False})
    alerts = judged(day(adds), off, (40 * S, rules(**own)))
    assert told(alerts, "size_increase", "add_to_loser") == [
        ("size_increase", 60, 1), ("add_to_loser", 60, 1)
    ]  # fmt: skip


def test_a_result_already_there_is_told_with_the_save():
    good = {"risk_zone": {"enabled": True, "threshold": 1}}
    back = {"peak_giveback": {"unit": "usd", "min_peak": 1, "giveback_pct": 50}}
    quiet = rules(peak_giveback={"enabled": False})
    up = day(long_trade(0, "a", 5 * S, exit_price=103.0), win(60 * S, "b"))
    assert told(judged(up, quiet, (30 * S, rules(**good))), "risk_zone") == [
        ("risk_zone", 30, None)
    ]
    down = day(long_trade(0, "a", 5 * S, exit_price=103.0), long_trade(20 * S, "b", 5 * S,
               exit_price=97.5), win(60 * S, "c"))  # fmt: skip
    assert told(judged(down, quiet, (30 * S, rules(**back))), "peak_giveback") == [
        ("peak_giveback", 30, None)
    ]


# --------------------------------------------------------------------------- the seconds before


@pytest.mark.parametrize("after_ms", [1, 100, 600, 1000, 4000, 9000])
def test_a_limit_reached_just_before_the_save_holds(after_ms):
    """The third entry reaches the limit; no other account record comes before the save."""
    trades_ = [r for i, k in enumerate("abcd") for r in win(i * 60 * S, k)]
    on = rules(most=limit("trades", 3))
    whole = [("daily_limit", 120, 3), ("entry_over_limit", 180, 4)]
    records = [r for r in day(trades_) if not T0 + 120 * S < r["recv_ms"] < T0 + 135 * S]
    for then in (rules(), rules(most=limit("trades", 9))):
        alerts = judged(records, on, (120 * S + after_ms, then))
        assert told(alerts, "daily_limit", "entry_over_limit") == whole


def test_the_rest_of_an_action_still_on_its_way_is_judged_by_the_rules_before():
    """The save falls between two frames of one moment: they are one action."""
    exit_ = long_trade(0, "a", 30 * S, exit_price=90.0)[1]
    entry, stop = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0), with_stop(0, "a", 99.0)
    records = day([entry, stop, exit_])
    late = next(r for r in records if r["frame"].get("type") == "order")
    late["recv_ms"] += 200
    records.sort(key=lambda r: r["recv_ms"])
    risk = rules(size_vs_base={"base_usd": 0.5})
    alerts = judged(records, risk, (100, rules()))
    assert told(alerts, "size_vs_base") == [("size_vs_base", 0, 1)]


# --------------------------------------------------------------------------- learned late


def test_what_a_break_in_the_recording_hid_is_judged_by_the_rules_of_its_time():
    """The recorder is off from 0:50 to 3:20. Meanwhile the third entry reaches the limit, and the
    limit is turned off after it, before anybody told the program."""
    trades_ = [r for i, k in enumerate("abcd") for r in win(i * 60 * S, k)]
    hello = [{"recv_ms": T0 - S, "src": "account", "frame": f} for f in (
        {"type": "hello", "server_time": T0 - S},
        {"type": "snapshot", "account_id": "acc_1", "orders": [], "positions": []},
        {"type": "snapshot_end", "time": T0 - S},
    )]  # fmt: skip
    records = broken(hello + day(trades_), T0 + 50 * S, T0 + 200 * S)
    on = rules(most=limit("trades", 3))
    codes = ("daily_limit", "entry_over_limit")
    assert [c[::2] for c in told(judged(records, on), *codes)] == [
        ("daily_limit", 3), ("entry_over_limit", 4)
    ]  # fmt: skip
    later = judged(records, on, (150 * S, rules()))
    assert [c[::2] for c in told(later, *codes)] == [("daily_limit", 3), ("entry_over_limit", 4)]
    assert told(judged(records, on, (100 * S, rules())), *codes) == []


@pytest.mark.parametrize("seeds", [range(0, 20), range(20, 40)], ids=str)
def test_a_break_in_the_recording_changes_nothing_of_what_the_rules_say(seeds):
    """Saves and entries before, in and after the break: once the stream has told what was missed,
    every limit, pause and entry is as if nothing had been missed."""
    codes = ("daily_limit", "entry_over_limit", "session_deadline", "entry_after_deadline",
             "loss_streak", "entry_in_countdown")  # fmt: skip
    for seed in seeds:
        firm, first, saves = walk(seed)
        versions = [(at, as_settings(s)) for at, s in saves]
        whole, rnd = whole_day(firm, prices=False), random.Random(seed)
        start = rnd.randrange(20, firm.end // S - 60)
        cut = broken(whole, T0 + start * S, T0 + (start + rnd.choice((20, 60, 180))) * S)
        got, want = (sorted(told(judged(r, as_settings(first), *versions), *codes), key=str)
                     for r in (cut, whole))  # fmt: skip
        assert got == want, seed


# --------------------------------------------------------------------------- live, and on record


def live_day(tmp_path, records, first, *saves):
    """Record live; at each save the rules change, as the website saves them."""
    log, said = tmp_path / f"events_{DAY}.jsonl", []

    def write(rec):
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")

    clock = Clock(T0 - S)
    effective, change = lock_for_day(first, log)
    live = LiveAlerts(effective, tmp_path, status=said.append, clock=clock, lock_record=change)
    live.catch_up(log, DAY)
    write({"recv_ms": clock.t, "src": "meta", "frame": {"type": "alert_settings", **change}})
    for at, settings in [*saves, (None, None)]:
        until = float("inf") if at is None else T0 + at
        now = [r for r in records if clock.t <= r["recv_ms"] < until]
        for rec in now:
            write(rec)
        run_live(live, clock, now)
        if at is not None:
            clock.t = T0 + at
            effective, change = lock_for_day(settings, log)
            frame = {"type": "alert_settings", **change}
            write({"recv_ms": clock.t, "src": "meta", "frame": frame})
            live.reload(effective, change, log)
    live.close()
    assert not live.failed, said
    return said


def test_live_a_limit_already_passed_is_told_at_the_save_and_once(tmp_path):
    trades_ = [r for i, k in enumerate("abcd") for r in win(i * 60 * S, k)]
    first, then = rules(most=limit("trades", 9)), rules(most=limit("trades", 2))
    again = parse({**OFF, "rules": {**QUIET, "most": limit("trades", 2), "warmup": {"minutes": 9}}})
    said = live_day(tmp_path, day(trades_), first, (150 * S, then), (152 * S, again))
    lines = [s for s in said if "Daily limit reached" in s]
    assert lines == ["ALERT LIMIT daily_limit: Daily limit reached: 2 trades (account 1)"]
    live = [(r["code"], r["trade_no"], r["params_id"]) for r in file_alerts(tmp_path)]
    assert [x[:2] for x in live] == [("daily_limit", None), ("entry_over_limit", 4)]
    versions = [(150 * S, then), (152 * S, again)]
    alerts = judged(day(trades_), first, *versions)
    assert [(a.code, a.trade_no, a.params_id) for a in alerts] == live


def test_live_a_limit_turned_off_a_second_after_it_was_reached_holds(tmp_path):
    trades_ = [r for i, k in enumerate("abcd") for r in win(i * 60 * S, k)]
    live_day(tmp_path, day(trades_), rules(most=limit("trades", 3)), (121 * S, rules()))
    assert [(r["code"], r["trade_no"]) for r in file_alerts(tmp_path)] == [
        ("daily_limit", 3), ("entry_over_limit", 4)
    ]  # fmt: skip


def test_every_change_during_the_day_begins_a_version(tmp_path):
    five, three = rules(most=limit("trades", 5)), rules(most=limit("trades", 3))
    silent = rules(most={**limit("trades", 3), "channels": ["console", "dashboard", "telegram"]})
    log = [record(T0, five, first=True), record(T0 + S, three, apply_lock(five, three)[1])]
    log.append(record(T0 + 2 * S, silent, apply_lock(three, silent)[1]))  # only its sound
    log.append(record(T0 + 3 * S, silent))  # a restart
    assert [t - T0 for t, _ in day_versions(log)] == [0, S]
    assert day_versions(log)[1][1].rules == silent.rules
    # before the first trade ever nothing was judged (D140), and midnight brings a new day
    assert len(day_versions([log[0], {**log[1], "frame": {**log[1]["frame"], "first": True}}])) == 1
    _, new_day = settings_for_new_day(three, tmp_path / f"events_{DAY}.jsonl")
    changes = {"changes": log[1]["frame"]["changes"], "first": False}
    begins = {**log[1], "frame": {"type": "alert_settings", **new_day, **changes}}
    assert [s.rules for _, s in day_versions([log[0], begins])] == [three.rules]


def test_trades_before_the_rule_was_on_are_not_counted_as_kept(tmp_path):
    def shown(first, *saves):
        rows: list = []
        judged(records, first, *saves, rows=rows)
        path = tmp_path / f"alerts_{DAY}.jsonl"
        write_alerts(path, first, rows)
        view = day_view(iter(records), DAY, alerts=read_alert_file(path))
        facts = kept(view, view["alerts"], [], 0, T0 + 20 * MIN)
        return {f["label"]: f["value"] for f in facts if f["key"] in ("stop", "size")}

    trades_ = [stopped(long_trade(i * 60 * S, k, 5 * S), i * 60 * S, k)
               for i, k in enumerate("abcd")]  # fmt: skip
    records = day(*trades_)
    on = rules(stop={"template": "stop_within", "seconds": 30}, size_vs_base={"base_usd": 9.0})
    assert shown(on) == {"Stop within 30 s": "4 of 4", "Risk within $13.50": "4 of 4"}
    assert shown(rules(), (90 * S, on)) == {
        "Stop within 30 s": "2 of 2", "Risk within $13.50": "2 of 2"
    }  # fmt: skip


def test_the_moment_a_rule_became_stricter_is_known_to_the_screens():
    def row(kind, at, sec, base=0.0):
        stop = {"template": "stop_within", "seconds": sec}
        own = {"size_vs_base": {"base_usd": base}, **({"stop": stop} if sec else {})}
        return {**rules(**own).config_record(), "type": kind, "recv_ms": at}

    def since(*rows):
        return rules_view(rows)["judged_since"]

    assert since(row("config", 1, 30, 5.0)) == {}
    assert since(row("config", 1, 30), row("settings", 2, 60)) == {}
    assert since(row("config", 1, 30), row("settings", 2, 20)) == {"stop_within_sec": 2}
    assert since(row("config", 1, 0), row("settings", 2, 20), row("settings", 3, 60, 5.0)) == {
        "stop_within_sec": 2, "risk_limit_usd": 3
    }  # fmt: skip
    assert since(row("config", 1, 30), row("settings", 2, 0), row("settings", 3, 30)) == {
        "stop_within_sec": 3
    }
    plan = {"type": "plan", "recv_ms": 4, "rules": {"stop": {"seconds": 10}}}
    assert since(row("config", 1, 30), plan) == {"stop_within_sec": 4}


# --------------------------------------------------------------------------- a random walk


def walk(seed):
    """A made-up day and random saves of three rules: a limit on trades, the length of the session
    and the pause after losses. Some saves come in the middle of an action or right after it."""
    rnd = random.Random(seed)
    firm = Firm(seed, 60)
    moments = [t.opened for t in firm.trades]
    saves = []
    for _ in range(rnd.randint(2, 12)):
        near = rnd.choice(moments) + rnd.choice((1, 100, 700, 2000, 4500))
        saves.append(rnd.choice((near, rnd.randrange(0, firm.end))))

    def settings():
        return {
            "most": rnd.choice((None, 3, 5, 8, 12, 20)),
            "minutes": rnd.choice((None, 10, 12, 15, 25)),
            "pause": rnd.choice((None, 20, 60, 200, 600)),
        }

    return firm, settings(), [(at, settings()) for at in sorted(set(saves))]


def as_settings(s):
    own = {} if s["most"] is None else {"most": limit("trades", s["most"])}
    own["session_deadline"] = {"minutes": s["minutes"] or 60, "enabled": bool(s["minutes"])}
    own["loss_streak"] = {"countdown_sec": s["pause"] or 60, "enabled": bool(s["pause"])}
    return rules(**own)


def expected(firm, first, saves):
    """The entries over the limit and after the deadline, by a plain walk through the day that
    shares no code with the program."""
    events = [(t.opened, 1, None) for t in firm.trades] + [(at, 0, s) for at, s in saves]
    most, minutes = first["most"], first["minutes"]
    full = over = False  # the day is over by the limit, by the session
    start, count, late, after = None, 0, [], []
    for t, _, new in sorted(events, key=lambda e: e[:2]):
        over = over or (start is not None and minutes is not None and t >= start + minutes * MIN)
        if new is not None:
            most = most if full else new["most"]
            minutes = minutes if over else new["minutes"]
            over = over or bool(start is not None and minutes and t >= start + minutes * MIN)
        else:
            start, count = t if start is None else start, count + 1
            if full:
                late.append(count)
            if over:
                after.append(count)
        full = full or bool(count and most is not None and count >= most)
    return late, after


@pytest.mark.parametrize("seeds", [range(n, n + 50) for n in range(0, 200, 50)], ids=str)
def test_a_random_walk_never_opens_an_ended_day_nor_breaks_off_a_pause(seeds):
    ended = paused = 0
    for seed in seeds:
        firm, first, saves = walk(seed)
        versions = [(at, as_settings(s)) for at, s in saves]
        alerts = judged(whole_day(firm, prices=False), as_settings(first), *versions)
        late, after = expected(firm, first, saves)
        assert [no for _, _, no in told(alerts, "entry_over_limit")] == late, seed
        assert [no for _, _, no in told(alerts, "entry_after_deadline")] == after, seed
        assert len(told(alerts, "daily_limit")) <= 1 and len(told(alerts, "session_deadline")) <= 1
        begun = [(a.time, a.time + a.data["countdown_sec"] * S) for a in alerts
                 if a.code == "loss_streak"]  # fmt: skip
        inside = [n for n, t in enumerate(firm.trades, 1)
                  if any(start <= T0 + t.opened < end for start, end in begun)]  # fmt: skip
        assert [no for _, _, no in told(alerts, "entry_in_countdown")] == inside, seed
        ended, paused = ended + len(late) + len(after), paused + len(inside)
    assert ended > 100 and paused > 20  # the walk does reach both

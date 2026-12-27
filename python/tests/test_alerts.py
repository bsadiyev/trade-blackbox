"""Alert engine (stage 6, D33): outcome bands, every rule, settings, replay of both sandbox
fixtures.

Synthetic logs reuse the frame helpers of test_rebuild. Fixture expectations are worked out by hand
from the trades of the 2026-12-02 and 2026-12-05 scenarios (times, results, fees, initial risk).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_rebuild import T0, fill, heartbeat, stop_order

from blackbox.__main__ import main
from blackbox.alerts import SettingsError, load, parse, replay
from blackbox.alerts.engine import OUTCOME_PARAMS, classify
from blackbox.rebuild import read_log, rebuild

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLE = Path(__file__).parents[2] / "alerts.example.toml"
DEFAULT_OUTCOME = {p.name: p.default for p in OUTCOME_PARAMS}


def run(records, rules=None, outcome=None):
    data = {"rules": rules or {}}
    if outcome:
        data["outcome"] = outcome
    return replay(records, parse(data))


def codes(alerts):
    return [a.code for a in alerts]


S = 1000  # ms


def long_trade(start, oid, exit_after, entry=100.0, exit_price=100.0, size=1.0, fee=0.1, seq=0):
    """Entry and exit of a long by market orders; pnl from the prices."""
    pnl = (exit_price - entry) * size
    return [
        fill(seq + 1, start, f"{oid}e", "buy", size, entry, "long", size, fee=fee),
        fill(seq + 2, start + exit_after, f"{oid}x", "sell", size, exit_price, "flat", 0.0,
             pnl=pnl, fee=fee),
    ]  # fmt: skip


def with_stop(start, oid, trigger=99.0, size=1.0):
    return stop_order(0, start, f"{oid}s", "sell", size, trigger)


# --------------------------------------------------------------------------- outcome


def outcome_of(records, **settings):
    (trade,) = rebuild(records).trades
    return classify(trade, {**DEFAULT_OUTCOME, **settings})


def test_outcome_in_r_with_a_stop_at_entry():
    # risk = 1 x (100 - 99) = 1 USD; net = gross - 0.2 fees
    base = [with_stop(0, "a")]
    assert outcome_of([*base[:0], *long_trade(0, "a", 5 * S, exit_price=100.25)]).basis == "fees"
    rec_entry, rec_exit = long_trade(0, "a", 5 * S, exit_price=100.25)
    o = outcome_of([rec_entry, with_stop(0, "a"), rec_exit])
    assert o.basis == "r" and o.r == pytest.approx(0.05) and o.kind == "scratch"
    rec_entry, rec_exit = long_trade(0, "a", 5 * S, exit_price=99.7)
    o = outcome_of([rec_entry, with_stop(0, "a"), rec_exit])
    assert o.r == pytest.approx(-0.5) and o.kind == "loss"


def test_outcome_without_a_stop_uses_the_trade_fees():
    # fees 0.1 + 0.1: gross within 0.2 is a scratch, whatever the size
    assert outcome_of(long_trade(0, "a", S, exit_price=100.15)).kind == "scratch"
    assert outcome_of(long_trade(0, "a", S, exit_price=99.75)).kind == "loss"
    big = long_trade(0, "a", S, exit_price=99.75, size=10, fee=1.0)  # gross -2.5, fees 2
    assert outcome_of(big).kind == "loss"
    assert outcome_of(big, fee_multiple=2.0).kind == "scratch"


def test_outcome_in_usd_mode_uses_the_net_result():
    trade = long_trade(0, "a", S, exit_price=99.0)  # net -1.2
    assert outcome_of(trade, scratch_mode="usd", usd_band=1.5).kind == "scratch"
    assert outcome_of(trade, scratch_mode="usd", usd_band=1.0).kind == "loss"


# --------------------------------------------------------------------------- patterns


def loss(start, oid):
    return long_trade(start, oid, 5 * S, exit_price=99.0)


def win(start, oid):
    return long_trade(start, oid, 5 * S, exit_price=101.0)


def test_fast_reentry_after_a_loss():
    alerts = run([*loss(0, "a"), *long_trade(25 * S, "b", S)])  # entry 20 s after the exit
    (a,) = [a for a in alerts if a.code == "fast_reentry"]
    assert a.time == T0 + 25 * S and a.trade_no == 2 and a.data["after_sec"] == 20
    assert a.account == 1 and a.severity == "pause"


def test_fast_reentry_not_reported_when_too_fast_too_late_or_after_a_win():
    assert "fast_reentry" not in codes(run([*loss(0, "a"), *long_trade(7 * S, "b", S)]))
    assert "fast_reentry" not in codes(run([*loss(0, "a"), *long_trade(70 * S, "b", S)]))
    assert "fast_reentry" not in codes(run([*win(0, "a"), *long_trade(25 * S, "b", S)]))


def test_loss_streak_countdown_and_entry_inside_it():
    recs = [*loss(0, "a"), *loss(30 * S, "b"), *long_trade(100 * S, "c", S)]
    alerts = run(recs, {"fast_reentry": {"enabled": False}})
    assert codes(alerts) == ["loss_streak", "entry_in_countdown"]
    streak, inside = alerts
    assert streak.time == T0 + 35 * S and streak.data["streak"] == 2
    assert inside.data["left_sec"] == 55  # countdown ends at 155 s


def test_scratch_keeps_the_streak_and_a_win_ends_it():
    scratch = long_trade(20 * S, "s", 5 * S, exit_price=100.1)
    alerts = run(
        [*loss(0, "a"), *scratch, *loss(40 * S, "b")], {"fast_reentry": {"enabled": False}}
    )
    assert codes(alerts) == ["loss_streak"]
    alerts = run([*loss(0, "a"), *win(20 * S, "w"), *loss(40 * S, "b")])
    assert "loss_streak" not in codes(alerts)


def test_no_stop_fires_at_alert_sec_in_server_time():
    entry = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)
    alerts = run([entry, heartbeat(15 * S), heartbeat(75 * S)])
    (a,) = alerts
    assert a.code == "no_stop" and a.time == T0 + 60 * S and a.trade_no == 1


def test_no_stop_short_stretch_is_info_and_a_quick_stop_is_silent():
    entry = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)
    (a,) = run([entry, with_stop(20 * S, "a"), heartbeat(90 * S)])
    assert a.code == "no_stop_short" and a.severity == "info" and a.data["no_stop_sec"] == 20
    assert run([entry, with_stop(3 * S, "a"), heartbeat(90 * S)]) == []
    assert run([entry, with_stop(0, "a"), heartbeat(90 * S)]) == []


def test_no_stop_counts_a_stop_removed_later():
    entry = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)
    removed = stop_order(2, 30 * S, "as", "sell", 1.0, 99.0, event="canceled", status="canceled")
    alerts = run([entry, with_stop(0, "a"), removed, heartbeat(100 * S)])
    assert codes(alerts) == ["no_stop"] and alerts[0].time == T0 + 90 * S


def test_size_increase_after_the_entry_window():
    entry = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)
    inside = fill(2, 3 * S, "b", "buy", 1.0, 100.0, "long", 2.0)
    late = fill(3, 10 * S, "c", "buy", 1.0, 100.0, "long", 3.0)
    alerts = run([entry, with_stop(0, "a", size=5), inside, late])
    (a,) = alerts
    assert a.code == "size_increase" and a.data == {
        "size_before": 2.0, "size_after": 3.0, "after_sec": 10.0,
    }  # fmt: skip

    """The partial fills of one add order are one add: one alert, at its first fill.
    Another order is another add."""
    entry = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)
    parts = []
    for i in range(4):  # one limit order filled in four parts
        part = fill(2 + i, (40 + 30 * i) * S, f"b{i}", "buy", 0.5, 100.0, "long", 1.5 + 0.5 * i)
        part["frame"]["fill"]["order_id"] = "b"
        parts.append(part)
    other = fill(6, 300 * S, "c", "buy", 1.0, 100.0, "long", 4.0)
    alerts = run([entry, with_stop(0, "a", size=9), *parts, other])
    assert codes(alerts) == ["size_increase", "size_increase"]
    assert alerts[0].data["size_before"] == 1.0 and alerts[0].data["after_sec"] == 40.0
    assert alerts[1].data == {"size_before": 3.0, "size_after": 4.0, "after_sec": 300.0}


def test_state_counter_reports_once_at_the_threshold():
    recs = [*loss(0, "a")]
    for i in range(3):  # three fast re-entries after losses
        recs += loss((20 + 20 * i) * S, f"r{i}")
    off = {"enabled": False}
    alerts = run(recs, {"state_counter": {"threshold": 2}, "loss_streak": off, "tilt_burst": off})
    assert codes(alerts) == [
        "fast_reentry", "fast_reentry", "state_limit", "fast_reentry", "entry_after_state_limit",
    ]  # fmt: skip
    assert alerts[2].severity == "limit" and alerts[2].data["count"] == 2


def test_session_deadline_from_the_first_fill():
    recs = [*long_trade(0, "a", S), heartbeat(9 * 60 * S), heartbeat(11 * 60 * S)]
    recs += long_trade(12 * 60 * S, "b", S)
    alerts = run(recs, {"session_deadline": {"minutes": 10}})
    assert codes(alerts) == ["session_deadline", "entry_after_deadline"]
    assert alerts[0].time == T0 + 10 * 60 * S and alerts[0].severity == "limit"
    assert alerts[1].severity == "violation"


# --------------------------------------------------------------------------- own-rule templates


def test_daily_limit_on_trades():
    recs = [*win(0, "a"), *win(60 * S, "b"), *win(120 * S, "c")]
    rules = {"two_trades": {"template": "daily_limit", "count": "trades", "max": 2}}
    alerts = run(recs, rules)
    assert codes(alerts) == ["daily_limit", "entry_over_limit"]
    assert alerts[0].trade_no == 2 and alerts[1].trade_no == 3 and alerts[0].rule == "two_trades"


def test_daily_limit_on_loss_in_r():
    def r_loss(start, oid):  # stop 99 -> risk 1; exit 99 -> net -1.2 = -1.2 R
        e, x = loss(start, oid)
        return [e, with_stop(start, oid), x]

    recs = [*r_loss(0, "a"), *r_loss(100 * S, "b"), *win(300 * S, "c")]
    rules = {"r2": {"template": "daily_limit", "count": "loss_r", "max": 2}}
    alerts = [a for a in run(recs, rules) if a.rule == "r2"]
    assert codes(alerts) == ["daily_limit", "entry_over_limit"]
    assert alerts[0].data["value"] == pytest.approx(2.4)


@pytest.mark.parametrize("count", ["loss_usd", "loss_r"])
def test_daily_limit_reached_exactly(count):
    """Three losses of 1.2 add up to 3.5999999999999996: a limit of 3.6 is reached."""
    recs = []
    for n, oid in enumerate("abc"):
        e, x = loss(n * 100 * S, oid)  # stop 99 -> 1 R is 1 USD, net -1.2
        recs += [e, with_stop(n * 100 * S, oid), x]
    recs += win(400 * S, "d")
    for limit, first in ((3.6, 3), (3.61, None), (2.3, 2)):
        rules = {"limit": {"template": "daily_limit", "count": count, "max": limit}}
        alerts = [a for a in run(recs, rules) if a.rule == "limit"]
        assert [a.trade_no for a in alerts if a.code == "daily_limit"] == ([first] if first else [])
        over = [a.trade_no for a in alerts if a.code == "entry_over_limit"]
        assert over == (list(range(first + 1, 5)) if first else [])


def test_stop_within_seconds():
    rules = {"stop10": {"template": "stop_within", "seconds": 10}}
    entry = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)
    alerts = [a for a in run([entry, with_stop(12 * S, "a")], rules) if a.rule == "stop10"]
    assert codes(alerts) == ["stop_late"] and alerts[0].time == T0 + 10 * S
    assert [a for a in run([entry, with_stop(8 * S, "a")], rules) if a.rule == "stop10"] == []


def test_no_add_to_loser():
    rules = {"no_avg": {"template": "no_add_to_loser"}}
    entry = fill(1, 0, "a", "buy", 1.0, 100.0, "long", 1.0)
    worse = fill(2, 2 * S, "b", "buy", 1.0, 99.0, "long", 2.0)
    better = fill(2, 2 * S, "b", "buy", 1.0, 101.0, "long", 2.0)
    alerts = [a for a in run([entry, worse], rules) if a.rule == "no_avg"]
    assert codes(alerts) == ["add_to_loser"] and alerts[0].data["avg_before"] == 100.0
    assert [a for a in run([entry, better], rules) if a.rule == "no_avg"] == []


def test_trading_hours():
    # T0 = 2026-12-02 22:20:00 UTC
    rules = {
        "h": {"template": "trading_hours", "start": "09:00", "end": "20:00", "timezone": "UTC"}
    }
    alerts = [a for a in run(win(0, "a"), rules) if a.rule == "h"]
    assert codes(alerts) == ["outside_hours"] and alerts[0].data["local_time"] == "22:20"
    rules["h"]["end"] = "23:00"
    assert [a for a in run(win(0, "a"), rules) if a.rule == "h"] == []
    rules["h"].update(start="23:00", end="22:00")  # spans midnight: 22:20 is outside
    assert [a.code for a in run(win(0, "a"), rules) if a.rule == "h"] == ["outside_hours"]


# --------------------------------------------------------------------------- stop_widened


def widened(*records, **params):
    alerts = run([*records, heartbeat(900 * S)], {"stop_widened": params} if params else None)
    return [a for a in alerts if a.rule == "stop_widened"]


def test_a_stop_moved_away_names_the_distance():
    entry = fill(1, 0, "e", "sell", 1.0, 100.0, "short", 1.0)  # a short: away is up
    first = stop_order(0, 2 * S, "s", "buy", 1.0, 101.0)
    far = stop_order(0, 60 * S, "s", "buy", 1.0, 103.0, "updated")
    (a,) = widened(entry, first, far)
    assert a.message == "Stop moved away 1 min after entry: 3.00x the first distance"
    assert (a.data["first_stop"], a.data["stop"], a.data["times"]) == (101.0, 103.0, 3.0)
    assert widened(entry, first, far, tolerance_pct=100) != []
    near = stop_order(0, 60 * S, "s", "buy", 1.0, 101.04, "updated")
    assert widened(entry, first, near) == []  # within 5% of the distance
    assert widened(entry, first, far, window_sec=60) == []


def test_a_stop_cancelled_and_placed_further_away_is_moved_away():
    entry = fill(1, 0, "e", "buy", 1.0, 100.0, "long", 1.0)
    gone = stop_order(0, 30 * S, "as", "sell", 1.0, 99.0, "canceled", "canceled")
    (a,) = widened(with_stop(-1, "a"), entry, gone, with_stop(40 * S, "b", 98.0))
    assert a.time == T0 + 40 * S


def test_the_first_stop_may_come_late_and_one_of_two_stops_may_fill():
    entry = fill(1, 0, "e", "buy", 2.0, 100.0, "long", 2.0)
    late = [entry, with_stop(40 * S, "a", 98.0, size=2.0)]
    assert widened(*late) == []  # it is the first one
    (a,) = widened(*late, with_stop(50 * S, "b", 97.0, size=2.0))
    assert a.data["first_stop"] == 98.0
    two = [with_stop(-2, "a", 99.0), with_stop(-1, "b", 98.0), entry]
    out = fill(2, 20 * S, "as", "sell", 1.0, 99.0, "long", 1.0)
    filled = stop_order(0, 20 * S, "as", "sell", 1.0, 99.0, "filled", "filled")
    assert widened(*two, out, filled) == []  # the farther one was there from the start


# --------------------------------------------------------------------------- settings


def test_defaults_run_every_behavior_pattern_and_no_own_rule():
    s = parse({})
    assert [r.name for r in s.rules] == [
        "fast_reentry", "loss_streak", "no_stop", "stop_widened", "size_increase",
        "state_counter", "session_deadline", "size_vs_base", "peak_giveback", "tilt_burst",
        "same_side_chain", "warmup", "cross_account", "risk_zone", "scheduled_break",
        "no_plan", "firm_limit", "resting_order", "day_closed", "after_violations",
    ]  # fmt: skip
    assert s.outcome == DEFAULT_OUTCOME


def test_example_file_parses_with_the_default_values():
    s = load(EXAMPLE)
    defaults = {r.name: r for r in parse({}).rules}
    for r in s.rules:
        if r.name in defaults:
            assert r.settings == defaults[r.name].settings, r.name
        else:
            assert r.settings["enabled"] is False  # own rules ship switched off
    assert s.outcome == DEFAULT_OUTCOME


def test_settings_errors_are_all_reported():
    with pytest.raises(SettingsError) as exc:
        parse(
            {
                "outcome": {"r_band": "x"},
                "rules": {
                    "fast_reentry": {"window_sec": 9999, "colour": 1},
                    "mine": {"template": "nope"},
                    "copy": {"template": "no_stop"},
                    "h": {"template": "trading_hours", "start": "9:30", "timezone": "Mars/Base"},
                },
                "extra": {},
            }
        )
    text = str(exc.value)
    for part in (
        "outcome.r_band: expected a number 0–5",
        "rules.fast_reentry.window_sec: expected a whole number 1–600, got 9999",
        "rules.fast_reentry.colour: unknown setting",
        "rules.mine: unknown template 'nope'",
        "rules.copy: no_stop is a behavior pattern",
        'rules.h.start: expected a time "HH:MM"',
        "rules.h.timezone",
        "extra: unknown section",
    ):
        assert part in text


def test_params_id_changes_with_the_settings():
    a = {r.name: r.params_id for r in parse({}).rules}
    b = {r.name: r.params_id for r in parse({"rules": {"no_stop": {"alert_sec": 90}}}).rules}
    assert a["no_stop"] != b["no_stop"] and a["fast_reentry"] == b["fast_reentry"]


def test_disabled_rule_does_not_run():
    assert run(loss(0, "a") + loss(80 * S, "b"), {"loss_streak": {"enabled": False}}) == []


# --------------------------------------------------------------------------- fixtures


def test_fixture_scenario_1_alerts():
    # Outcomes: 1 scratch (+0.09 R), 2 loss (no stop, gross -35.8 > fees 15.0), 3 win, 4 win,
    # 5 loss (-0.48 R), 6 scratch (+0.05 R), 7 loss (no stop, -1.11 > 0.69), 8 scratch, 9 scratch.
    alerts = replay(read_log(FIXTURES / "scenario_2026-12-02.jsonl.gz"), parse({}))
    assert [(a.trade_no, a.code) for a in alerts] == [
        (2, "no_stop_short"),  # stop placed ~32.6 s after the entry
        (3, "fast_reentry"),  # 40.9 s after trade 2's loss
        (3, "size_increase"),  # add 42 s after the entry
        (4, "tilt_burst"),  # the fourth entry 6.8 min after the first
        (4, "no_stop_short"),  # no stop for the whole 44 s trade
        (6, "fast_reentry"),  # 30.7 s after trade 5's loss
        (7, "loss_streak"),  # 5 loss, 6 scratch, 7 loss: 2 in a row
        (7, "no_stop_short"),
        (8, "entry_in_countdown"),  # 2.6 s after the loss: too fast for fast_reentry
        (8, "no_stop_short"),
        (9, "entry_in_countdown"),  # 64.7 s after the loss, inside the 120 s countdown
    ]
    assert alerts[1].data["after_sec"] == pytest.approx(40.888)
    assert alerts[10].data["left_sec"] == pytest.approx(55.296)


def test_fixture_scenario_2_alerts():
    # 1 loss; 2 opens by reversal in the same order (no fast_reentry), has no stop, ends in a gap
    # (outcome unknown); 3 has no stop for its first minute.
    alerts = replay(read_log(FIXTURES / "scenario_2026-12-05.jsonl.gz"), parse({}))
    assert [(a.trade_no, a.code) for a in alerts] == [
        (1, "no_stop_short"),
        (2, "no_stop"),
        (3, "no_stop"),
    ]
    assert alerts[1].time == 1796506622064 + 60 * S


# --------------------------------------------------------------------------- command line


def test_cli_alerts_replay_writes_jsonl_without_ids(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)  # no alerts.toml here: defaults
    src = FIXTURES / "scenario_2026-12-02.jsonl.gz"
    assert main(["alerts", "--replay", "--file", str(src), "--out", str(tmp_path)]) == 0
    out = (tmp_path / "alerts_scenario_2026-12-02.jsonl").read_text(encoding="utf-8")
    lines = [json.loads(x) for x in out.splitlines()]
    assert lines[0]["type"] == "config" and lines[0]["source"] == "defaults"
    assert [x["code"] for x in lines[1:]][:2] == ["no_stop_short", "fast_reentry"]
    assert "acc_" not in out and "ord_" not in out
    assert "alerts: 11" in capsys.readouterr().out


def test_cli_alerts_bad_settings(tmp_path, capsys):
    bad = tmp_path / "alerts.toml"
    bad.write_text("[rules.no_stop]\nalert_sec = 0\n", encoding="utf-8")
    src = FIXTURES / "scenario_2026-12-02.jsonl.gz"
    assert main(["alerts", "--replay", "--file", str(src), "--config", str(bad)]) == 2
    assert "rules.no_stop.alert_sec" in capsys.readouterr().err


def test_cli_alerts_list_rules(capsys):
    assert main(["alerts", "--list-rules"]) == 0
    out = capsys.readouterr().out
    assert "daily_limit (own rule template)" in out and "fast_reentry (pattern)" in out

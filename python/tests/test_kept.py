"""What was kept today (D91): the rules followed, counted from the trades, alerts and presses."""

from __future__ import annotations

from blackbox.kept import kept, urges_calm

T = 1_796_000_000_000
S = 1000
MIN = 60 * S


def trade(account, no, entry, stop=True, open_=False, carried=False):
    return {
        "account": account, "trade_no": no, "symbol": "XYZ100", "side": "long", "entry_ms": entry,
        "open": open_, "carried": carried, "initial_risk_usd": 100.0 if stop else None,
        "risk_usd_max": 100.0 if stop else None,
    }  # fmt: skip


def alert(t, code, severity="violation", no=None, account=1, **data):
    return {"time_ms": t, "account": account, "trade_no": no, "code": code, "severity": severity,
            "data": data}  # fmt: skip


def view(trades, **rules):
    return {"trades": trades, "rules": rules}


def got(*args, **kw):
    return {k["key"]: (k["label"], k["value"], k["since_ms"]) for k in kept(*args, **kw)}


def test_nothing_is_known_without_alerts():
    assert kept(view([trade(1, 1, T)]), None, [], 0.0, T) == []


def test_a_fact_kept_only_in_part_is_marked():
    day = view([trade(1, 1, T), trade(1, 2, T + MIN)], stop_within_sec=30, risk_limit_usd=150)
    feed = [alert(T + MIN + 40 * S, "stop_late", no=2)]
    assert {k["key"]: k["missed"] for k in kept(day, feed, None, 0.0, T + 5 * MIN)} == {
        "rules": True, "stop": True, "size": False,
    }  # fmt: skip


def test_only_facts_whose_occasion_arose():
    k = got(view([trade(1, 1, T), trade(1, 2, T + MIN, stop=False)]), [], None, 0.0, T + 5 * MIN)
    # no rule about a stop: nothing about stops was kept or missed (D161)
    assert k == {"rules": ("Trades within your rules", "2 of 2", None)}


def test_copies_are_one_trade_and_a_carried_trade_is_not_today():
    trades = [trade(1, 1, T), trade(2, 1, T + 300), trade(1, 9, T - 9 * MIN, carried=True)]
    feed = [alert(T + 2 * S, "size_increase", no=1)]
    k = got(view(trades, stop_within_sec=30), feed, None, 0.0, T + MIN)
    assert k["rules"][1] == "0 of 1" and k["stop"][1] == "1 of 1"


def test_a_pause_kept_until_i_am_back_and_one_broken():
    trades = [trade(1, 1, T), trade(1, 2, T + 20 * MIN), trade(1, 3, T + 31 * MIN)]
    feed = [
        alert(T + 2 * MIN, "loss_streak", "pause", countdown_sec=300),  # kept: back at 10 min
        alert(T + 25 * MIN, "loss_streak", "pause", countdown_sec=300),  # broken: entry at 31
        alert(T + 31 * MIN, "entry_in_countdown", "pause", no=3),
    ]
    presses = [{"kind": "back", "ms": T + 10 * MIN}, {"kind": "back", "ms": T + 33 * MIN}]
    presses = [{"kind": p["kind"], "recv_ms": p["ms"], "server_ms": p["ms"]} for p in presses]
    k = got(view(trades), feed, presses, 0.0, T + 40 * MIN)
    assert k["pause"] == ("Pause kept", "1 of 2", None)
    assert k["rules"][1] == "2 of 3"  # the streak's pause itself is no break, the entry in it is


def test_an_entry_breaks_a_pause_at_once_without_i_am_back():
    start = T + 2 * MIN
    feed = [alert(start, "loss_streak", "pause", countdown_sec=300)]
    calm, early = [trade(1, 1, T)], [trade(1, 1, T), trade(1, 2, start + MIN)]
    late = [trade(1, 1, T), trade(1, 2, start + 20 * MIN)]  # the countdown is over, no press

    def pause(trades, presses, now):
        return got(view(trades), feed, presses, 0.0, now).get("pause", (None, None))[1]

    assert pause(early, [], start + 2 * MIN) == "0 of 1"  # the countdown still runs
    assert pause(early, None, start + 2 * MIN) == "0 of 1"  # also without a presses file
    assert pause(late, [], start + 30 * MIN) == "0 of 1"
    assert pause(calm, [], start + 2 * MIN) is None  # running and not broken: not counted
    assert pause(calm, [], start + 30 * MIN) is None  # it still waits for the press
    back = start + 10 * MIN
    press = [{"kind": "back", "recv_ms": back, "server_ms": back}]
    assert pause(late, press, start + 30 * MIN) == "1 of 1"  # the entry came after the press
    assert pause(early, press, start + 30 * MIN) == "0 of 1"  # a later press does not mend it


def test_a_pause_of_copies_is_one_pause():
    """D150: the loss was copied to three accounts, so each of them started the same pause."""
    copies = [trade(n, 1, T + n * 300) for n in (1, 2, 3)]
    feed = [
        alert(T + 2 * MIN + n * 900, "loss_streak", "pause", account=n, countdown_sec=300)
        for n in (1, 2, 3)
    ]
    back = [{"kind": "back", "recv_ms": T + 9 * MIN, "server_ms": T + 9 * MIN}]

    def pause(trades, *more):
        return got(view(trades), [*feed, *more], back, 0.0, T + 30 * MIN)["pause"][1]

    assert pause(copies) == "1 of 1"
    assert pause([*copies, trade(3, 2, T + 4 * MIN)]) == "0 of 1"  # an entry on any account
    # a second one on the same account is another pause, however soon
    again = alert(T + 2 * MIN + 4000, "loss_streak", "pause", countdown_sec=300)
    assert pause(copies, again) == "2 of 2"


def test_each_pause_broken_in_a_row_counts():
    trades = [trade(1, n, T + 10 * n * MIN) for n in range(4)]
    feed = [
        alert(T + (10 * n + 2) * MIN, "loss_streak", "pause", countdown_sec=300) for n in range(4)
    ]
    k = got(view(trades), feed, [], 0.0, T + 60 * MIN)
    assert k["pause"] == ("Pause kept", "0 of 3", None)  # the fourth still waits


def test_an_urge_passes_after_ten_minutes_without_an_entry():
    trades = [trade(1, 1, T + 5 * MIN)]
    at = [T + m * MIN for m in (1, 7, 30)]
    presses = [{"kind": "urge", "recv_ms": t, "server_ms": t} for t in at]
    # at 1 an entry followed (at 5); at 7 none within 10 min; at 30 the window is still open
    assert urges_calm(view(trades), presses, 0.0, T + 35 * MIN) == (1, 2)
    # a count, not a rule that was kept (D161)
    assert set(got(view(trades), [], presses, 0.0, T + 35 * MIN)) == {"rules"}


def test_stop_within_risk_within_the_limit_and_the_day_ended():
    trades = [trade(1, 1, T), trade(1, 2, T + 10 * MIN), trade(1, 3, T + 60 * MIN, open_=True)]
    feed = [
        alert(T + 40 * S, "stop_late", no=1),
        alert(T + 10 * MIN, "size_vs_base", "pause", no=2),
        alert(T + 20 * MIN, "daily_limit", "limit"),
    ]
    v = view(trades, stop_within_sec=30, risk_limit_usd=150)
    k = got(v, feed, None, 0.0, T + 60 * MIN + 10 * S, closed_ms=T + 15 * MIN)
    assert k["stop"] == ("Stop within 30 s", "1 of 2", None)  # trade 3 is inside its 30 s
    assert k["size"] == ("Risk within $150", "2 of 3", None)
    assert "limit" not in k and "closed" not in k  # an entry came after both
    k = got(view(trades[:2], risk_limit_usd=150), feed, None, 0.0, T + 60 * MIN, T + 15 * MIN)
    assert k["limit"] == ("Limit kept", None, T + 20 * MIN)
    assert k["closed"] == ("Day ended", None, T + 15 * MIN)


def test_the_stop_s_time_is_the_trader_s_and_short_naked_trades_do_not_count():
    naked = trade(1, 1, T, stop=False)
    late = trade(1, 2, T + 10 * MIN)  # its stop came after 57 s: an info alert, not a miss
    fresh = trade(1, 3, T + 20 * MIN, open_=True)
    feed = [alert(T + 11 * MIN, "no_stop_short", "info", no=2)]
    v = view([naked, late, fresh], no_stop_alert_sec=60)
    assert got(v, feed, None, 0.0, T + 20 * MIN + 30 * S)["stop"][:2] == (
        "Stop within 1 min, also if removed",
        "1 of 1",
    )
    assert got(v, feed, None, 0.0, T + 22 * MIN)["stop"][1] == "2 of 2"
    feed.append(alert(T + 21 * MIN, "no_stop", no=3))
    assert got(v, feed, None, 0.0, T + 22 * MIN)["stop"][1] == "1 of 2"
    v["rules"]["stop_within_sec"] = 30  # the stricter rule of the trader gives the time
    assert got(v, feed, None, 0.0, T + 22 * MIN)["stop"][0] == "Stop within 30 s, back within 1 min"

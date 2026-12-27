"""A position held over New York midnight (D168): judged on by the rules of its day, counted in the
new day only with what it made after midnight, and the same live, after a restart and in a replay.
"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from test_midnight import DAY1, DAY2, NIGHT, S
from test_rebuild import T0, fill, heartbeat, hello_rec, stop_order, tick

from blackbox.alerts import parse, replay
from blackbox.alerts.held import held_before
from blackbox.alerts.live import LiveAlerts
from blackbox.alerts.lock import day_versions, lock_for_day, lock_records, settings_for_new_day
from blackbox.checkout import facts
from blackbox.logfiles import log_file
from blackbox.presses import record_press
from blackbox.rawlog import RawLog
from blackbox.rebuild import builder_for, read_log, rebuild_log
from blackbox.sessions import sessions_before
from blackbox.view import day_view

M = 60 * S
OFF = {n: {"enabled": False} for n in (
    "fast_reentry", "loss_streak", "no_stop", "stop_widened", "size_increase", "state_counter",
    "session_deadline", "size_vs_base", "peak_giveback", "tilt_burst", "same_side_chain",
    "cross_account", "no_plan",
)}  # fmt: skip


def rules(**on):
    return parse({"rules": {**OFF, **on}})


def limit(count: str, most: float) -> dict:
    return {"template": "daily_limit", "count": count, "max": most}


def on_account(records: list[dict], account: str) -> list[dict]:
    for r in records:
        f = r["frame"]
        for part in (f, f.get("fill"), f.get("order")):
            if isinstance(part, dict) and "account_id" in part:
                part["account_id"] = account
        for name in ("fill", "order"):
            if name in f:
                f[name]["id"] += account
    return records


def of_market(rec: dict, market: str) -> dict:
    rec["frame"]["fill"] |= {"market_id": f"p|{market}", "symbol": market, "coin": market}
    return rec


def held(at_midnight: float | None = 103.0, size: float = 1.0) -> list[dict]:
    """A long from 100 with a stop, five minutes before midnight, and the price as it ends."""
    out = [
        fill(1, NIGHT - 5 * M, "b1", "buy", size, 100.0, "long", size, fee=0.0),
        stop_order(2, NIGHT - 5 * M, "s1", "sell", size, 90.0),
    ]
    if at_midnight is not None:
        out.append(tick(NIGHT - 2 * S, at_midnight))
    return [*out, heartbeat(NIGHT - 1 * S), heartbeat(NIGHT + 1 * S)]


def out(t: float, price: float, size: float = 1.0, name: str = "b2") -> dict:
    return fill(5, t, name, "sell", size, price, "flat", 0.0, pnl=(price - 100) * size, fee=0.0)


def add(t: float, price: float = 104.0, name: str = "b3") -> dict:
    return fill(4, t, name, "buy", 1.0, price, "long", 2.0, fee=0.0)


def new(t: float, name: str = "c") -> list[dict]:
    """A trade of the new day on another market."""
    return [
        of_market(fill(7, t, f"{name}1", "buy", 1.0, 50.0, "long", 1.0, fee=0.0), "Y"),
        of_market(fill(8, t + 30 * S, f"{name}2", "sell", 1.0, 50.0, "flat", 0.0, fee=0.0), "Y"),
    ]


def alerts_in(folder) -> list[dict]:
    path = folder / f"alerts_{DAY2}.jsonl"
    lines = path.read_text("utf-8").splitlines() if path.is_file() else []
    return [r for r in map(json.loads, lines) if r["type"] == "alert"]


def night(folder, records, first, then=None, closes=()) -> list[dict]:
    """The alerts of the new day from a recorder that ran through midnight. A restart after it and
    a replay of the day must find the same."""
    folder.mkdir(exist_ok=True)
    now = [T0]
    then = then or first

    def make(settings, day):
        effective, change = lock_for_day(settings, folder / f"events_{day}.jsonl")
        return LiveAlerts(
            effective, folder, status=lambda _: None, clock=lambda: now[0], lock_record=change
        )

    log = RawLog(folder, clock=lambda: now[0])
    live = make(first, DAY1)
    log.listener = live.on_record

    def put(record: dict) -> None:
        log.meta("alert_settings", **record)
        log.keep("alert_settings", effective=record["effective"], first=False, changes=[])

    live.day_settings = lambda day: settings_for_new_day(then, folder / f"events_{day}.jsonl")
    live.on_settings = put
    log.meta("start")
    put(live.lock_record)
    for at in closes:
        record_press(folder, "close", int(T0 + at), float(T0 + at))
    ordered = sorted(records, key=when)
    for rec in ordered:
        now[0] = when(rec)
        live.tick()
        log.write_obj(rec["src"], rec["frame"])
    now[0] += 2 * S
    live.tick()
    live.close()
    log.close()
    assert not live.failed
    told = alerts_in(folder)
    old = folder / f"alerts_{DAY1}.jsonl"
    yesterday = old.read_bytes() if old.is_file() else None

    path = log_file(folder, DAY2)
    again = make(then, DAY2)
    again.catch_up(path, DAY2.isoformat())
    again.close()
    assert not again.failed and alerts_in(folder) == told
    assert (old.read_bytes() if old.is_file() else None) == yesterday  # it is over

    versions = day_versions(lock_records(path))
    pressed = {DAY2.isoformat(): T0 + at for at in closes if at >= NIGHT}
    alone = replay(
        read_log(path, market=False), versions[0][1], closes=pressed, versions=versions[1:],
        sessions=sessions_before(folder, DAY2.isoformat()), before=held_before(path, then),
    )  # fmt: skip
    assert [a.as_dict() for a in alone] == told
    return told


def when(rec: dict) -> int:
    f = rec["frame"]
    return int(f["events"][0]["time"] if "events" in f else f["time"])


def codes(rows) -> list[tuple]:
    return [(r["code"], r["trade_no"]) for r in rows]


# ------------------------------------------------------------------ what the log says of midnight


def test_the_new_file_says_what_was_open_and_at_which_price(tmp_path):
    late = tick(NIGHT + 5, 200.0)  # already of the new day
    night(tmp_path, [*held(), late, heartbeat(NIGHT + M)], rules())
    lines = [r["frame"] for r in read_log(log_file(tmp_path, DAY2))]
    (line,) = [f for f in lines if f.get("type") == "midnight"]
    price = {"price": 103.0, "time": T0 + NIGHT - 2 * S}
    assert line == {"type": "midnight", "prices": {"p|X": price}, "open": [["acc_1", "p|X"]]}


@pytest.mark.parametrize("off", [3 * S, -3 * S])
def test_the_clock_of_the_computer_is_a_little_off(tmp_path, off):
    """The server's time says which price came before midnight."""
    log = RawLog(tmp_path, clock=lambda: T0)
    for rec in [
        *held()[:2], tick(NIGHT - 5 * S, 101.0), tick(NIGHT - 1 * S, 103.0),
        tick(NIGHT + 1 * S, 200.0), heartbeat(NIGHT + 10 * S),
    ]:  # fmt: skip
        log.write_obj(rec["src"], rec["frame"], recv_ms=when(rec) + off)
    log.close()
    (trade,) = rebuild_log(log_file(tmp_path, DAY2)).trades
    # three seconds ahead, the file changed before the last price of the day came
    assert trade.day_base == (1.0 if off > 0 else 3.0)


def test_an_old_price_is_not_the_price_at_midnight(tmp_path):
    records = [*held(None), tick(NIGHT - 2 * M, 103.0), out(NIGHT + M, 101.0)]
    night(tmp_path, records, rules())
    (trade,) = rebuild_log(log_file(tmp_path, DAY2)).trades
    assert trade.over_midnight and trade.day_base is None and trade.after_midnight is None


# ------------------------------------------------------------------ the money of the new day


def test_only_the_part_after_midnight_counts_towards_the_money_limit(tmp_path):
    """+3 at midnight and +1 at the close: the new day lost 2, as the firm counts it."""
    records = [*held(), out(NIGHT + M, 101.0), *new(NIGHT + 2 * M), heartbeat(NIGHT + 5 * M)]
    told = night(tmp_path / "a", records, rules(max=limit("loss_usd", 2)))
    assert codes(told) == [("daily_limit", 1), ("entry_over_limit", 2)]
    assert night(tmp_path / "b", records, rules(max=limit("loss_usd", 2.5))) == []
    # in R: the risk at the entry was 10
    assert codes(night(tmp_path / "c", records, rules(max=limit("loss_r", 0.2))))[0][1] == 1
    assert night(tmp_path / "d", records, rules(max=limit("loss_r", 0.21))) == []


def test_a_loss_made_before_midnight_is_no_loss_of_the_new_day(tmp_path):
    """-20 at midnight, -25 at the close: 5 of it is today's."""
    records = [*held(80.0), out(NIGHT + M, 75.0), heartbeat(NIGHT + 5 * M)]
    assert codes(night(tmp_path / "a", records, rules(max=limit("loss_usd", 5)))) == [
        ("daily_limit", 1)
    ]
    assert night(tmp_path / "b", records, rules(max=limit("loss_usd", 6))) == []


def test_without_a_price_at_midnight_no_part_is_counted(tmp_path):
    records = [*held(None), out(NIGHT + M, 50.0), heartbeat(NIGHT + 5 * M)]
    assert night(tmp_path, records, rules(max=limit("loss_usd", 1))) == []


def test_part_closed_before_midnight(tmp_path):
    """Two bought, one sold at 110 before midnight; the other marked at 103 and sold at 101."""
    half = fill(3, NIGHT - 4 * M, "h", "sell", 1.0, 110.0, "long", 1.0, pnl=10.0, fee=0.5)
    records = [*held(size=2.0), half, out(NIGHT + M, 101.0), heartbeat(NIGHT + 5 * M)]
    night(tmp_path, records, rules())
    (trade,) = rebuild_log(log_file(tmp_path, DAY2)).trades
    assert trade.day_base == pytest.approx(12.5) and trade.after_midnight == pytest.approx(-2.0)


def test_it_is_no_trade_and_no_loss_of_the_new_day(tmp_path):
    records = [*held(), out(NIGHT + M, 60.0), *new(NIGHT + M + 10 * S), heartbeat(NIGHT + 5 * M)]
    on = rules(
        trades=limit("trades", 2), losses=limit("losses", 1), fast_reentry={},
        loss_streak={"losses": 2}, tilt_burst={},
    )  # fmt: skip
    assert night(tmp_path, records, on) == []


# ------------------------------------------------------------------ judged by the rules of its day


def test_its_stop_and_adds_go_by_yesterdays_rules(tmp_path):
    gone = {"event": "canceled", "status": "canceled"}
    canceled = stop_order(3, NIGHT + M, "s1", "sell", 1.0, 90.0, **gone)
    records = [*held(), canceled, heartbeat(NIGHT + 3 * M), add(NIGHT + 4 * M),
               heartbeat(NIGHT + 5 * M)]  # fmt: skip
    strict = rules(no_stop={}, size_increase={})
    told = night(tmp_path / "a", records, strict, rules())
    assert codes(told) == [("no_stop", 1), ("size_increase", 1)]
    assert night(tmp_path / "b", records, rules(), strict) == []


def test_no_stop_since_before_midnight_is_told_once(tmp_path):
    bare = [held()[0], tick(NIGHT - 2 * S, 100.0)]
    beats = [heartbeat(NIGHT + n * 15 * S) for n in range(-19, 20)]
    assert night(tmp_path / "a", [*bare, *beats], rules(no_stop={"alert_sec": 60})) == []
    told = night(tmp_path / "b", [*bare, *beats], rules(no_stop={"alert_sec": 420}))
    assert codes(told) == [("no_stop", 1)]


def test_an_add_after_yesterdays_limit_or_end_of_the_day(tmp_path):
    records = [*held(), add(NIGHT + M), heartbeat(NIGHT + 5 * M)]
    told = night(tmp_path / "a", records, rules(), closes=[NIGHT - 2 * M])
    assert codes(told) == [("add_after_close", 1)] and told[0]["severity"] == "violation"
    # a limit of one trade, this one: adding to it is allowed, as on the day before
    assert night(tmp_path / "b", records, rules(max=limit("trades", 1))) == []
    lost = [
        of_market(fill(9, NIGHT - 4 * M, "y1", "buy", 1.0, 50.0, "long", 1.0), "Y"),
        of_market(fill(10, NIGHT - 3 * M, "y2", "sell", 1.0, 40.0, "flat", 0.0, pnl=-10.0), "Y"),
    ]
    told = night(tmp_path / "c", [*records, *lost], rules(max=limit("loss_usd", 5)))
    assert codes(told) == [("add_over_limit", 1)]


def test_a_new_entry_goes_by_the_new_day(tmp_path):
    records = [*held(), *new(NIGHT + M), heartbeat(NIGHT + 5 * M)]
    told = night(tmp_path, records, rules(max=limit("trades", 1)), closes=[NIGHT - 2 * M])
    assert codes(told) == [("daily_limit", 2)]  # its first trade, though yesterday was ended


def test_the_day_ended_after_midnight_is_for_the_held_trade_too(tmp_path):
    records = [*held(), add(NIGHT + 2 * M), *new(NIGHT + 3 * M), heartbeat(NIGHT + 5 * M)]
    told = night(tmp_path, records, rules(), closes=[NIGHT + M])
    assert codes(told) == [("add_after_close", 1), ("entry_after_close", 2)]


def test_its_rule_breaks_count_on_the_day_they_happen(tmp_path):
    records = [*held(), add(NIGHT + M), *new(NIGHT + 2 * M), heartbeat(NIGHT + 5 * M)]
    told = night(tmp_path, records, rules(size_increase={}, most=limit("breaks", 1)))
    assert codes(told) == [("size_increase", 1), ("daily_limit", 1), ("entry_over_limit", 2)]


def test_an_add_after_the_session_deadline(tmp_path):
    records = [*held(), heartbeat(NIGHT + 20 * M), add(NIGHT + 30 * M), heartbeat(NIGHT + 31 * M)]
    told = night(tmp_path, records, rules(session_deadline={"minutes": 20}))
    assert codes(told) == [("add_after_deadline", 1)]


# ------------------------------------------------------------------ several accounts


def test_every_account_by_itself(tmp_path):
    """+3 at midnight on both: one gives back 2, the other goes on to +5; the third has no trade."""
    second = on_account([held()[0], held()[1], out(NIGHT + M, 105.0)], "acc_2")
    snapshot = {"type": "snapshot", "account_id": "acc_3", "positions": [], "orders": [],
                "time": T0 + NIGHT - 20 * M}  # fmt: skip
    records = [
        *held(), *second, {"src": "account", "frame": snapshot},
        out(NIGHT + M, 101.0), *new(NIGHT + 2 * M),
        *on_account(new(NIGHT + 2 * M + 40 * S), "acc_2"), heartbeat(NIGHT + 5 * M),
    ]  # fmt: skip
    told = night(tmp_path, records, rules(max=limit("loss_usd", 2)))
    assert [(r["account"], *c) for r, c in zip(told, codes(told), strict=True)] == [
        (1, "daily_limit", 1), (1, "entry_over_limit", 3),
    ]  # fmt: skip
    trades = rebuild_log(log_file(tmp_path, DAY2)).trades
    assert [(t.account_id, t.after_midnight) for t in trades if t.carried] == [
        ("acc_1", pytest.approx(-2.0)), ("acc_2", pytest.approx(2.0)),
    ]  # fmt: skip


# ------------------------------------------------------------------ more than one night


def test_held_over_two_midnights(tmp_path):
    """Each midnight sets the base again; the rules stay those of the day of the entry."""
    second = NIGHT + 24 * 60 * M
    records = [
        *held(), tick(second - 5 * S, 110.0), heartbeat(second - S), heartbeat(second + S),
        add(second + M, 111.0), out(second + 2 * M, 108.0, 2.0), heartbeat(second + 3 * M),
    ]  # fmt: skip
    folder = tmp_path
    log = RawLog(folder, clock=lambda: T0)
    for rec in records:
        log.write_obj(rec["src"], rec["frame"], recv_ms=when(rec))
    log.close()
    path = sorted(folder.glob("events_*"))[-1]
    (trade,) = rebuild_log(path).trades
    assert trade.day_base == 10.0
    before = held_before(path, rules(size_increase={}))
    told = replay(read_log(path, market=False), rules(), before=before)
    assert [a.code for a in told] == ["size_increase"]


def test_a_session_begun_two_days_ago_is_found_after_a_restart(tmp_path, monkeypatch):
    """Its trade was held through a midnight, and an entry soon after its end goes on with it."""
    late = [*new(NIGHT + 23 * 60 * M), heartbeat(NIGHT + 24 * 60 * M + M)]
    records = [*held(), out(NIGHT + 22 * 60 * M, 101.0), *late]
    log = RawLog(tmp_path, clock=lambda: T0)
    for rec in records:
        log.write_obj(rec["src"], rec["frame"], recv_ms=when(rec))
    log.close()
    third = (DAY2 + timedelta(days=1)).isoformat()
    assert log_file(tmp_path, DAY2 + timedelta(days=1)).is_file()
    assert sessions_before(tmp_path, third)["acc_1"].start == T0 + NIGHT - 5 * M


# ------------------------------------------------------------------ the screens


def seen(folder, now: int | None = None, **alerts) -> dict:
    """The view of the new day: live at `now`, or its report."""
    log = log_file(folder, DAY2)
    feed = alerts | {"feed": alerts_in(folder)} if alerts else None
    return day_view(read_log(log), DAY2.isoformat(), pc_now_ms=now, alerts=feed,
                    builder=builder_for(log))  # fmt: skip


RULES = {"trade_limit": 2, "stop_within_sec": None, "no_stop_alert_sec": 60}


def test_a_position_nothing_happened_to_is_on_the_screen(tmp_path):
    night(tmp_path, [*held(), heartbeat(NIGHT + 5 * M)], rules())
    view = seen(tmp_path, T0 + NIGHT + 5 * M, **RULES)
    (position,), (trade,) = view["positions"], view["trades"]
    assert trade["carried"] and trade["open"] and trade["since_midnight"] is None
    assert position["has_stop"] and not position["unwatched"]
    assert view["session"]["signal"]["phrase"] == "In order"


@pytest.mark.parametrize("stop", [True, False])
def test_recording_began_after_midnight(tmp_path, stop):
    """Nothing is known of the day before and no rule watches the position: without a stop the
    screen is not calm."""
    position = {
        "market_id": "p|X", "provider": "p", "symbol": "X", "side": "long", "size": 1.0,
        "entry_price": 100.0, "opened_at": T0 + NIGHT - 5 * M, "fees": 0.1, "realized_pnl": 0.0,
    }  # fmt: skip
    order = stop_order(2, NIGHT - 5 * M, "s1", "sell", 1.0, 90.0)["frame"]["order"]
    now = [T0 + NIGHT + M]
    log = RawLog(tmp_path, clock=lambda: now[0])
    log.meta("start")
    for frame in (
        hello_rec(NIGHT + M)["frame"],
        {"type": "snapshot", "account_id": "acc_1", "positions": [position],
         "orders": [order] * stop, "seq": 1},
        {"type": "snapshot_end", "seq": 2, "time": T0 + NIGHT + M, "accounts": 1},
    ):  # fmt: skip
        log.write_obj("account", frame)
    now[0] = T0 + NIGHT + 5 * M  # still recording, so the day may be called in order (D170)
    log.write_obj("account", heartbeat(NIGHT + 5 * M)["frame"])
    log.close()
    signal = seen(tmp_path, T0 + NIGHT + 5 * M, **RULES)["session"]["signal"]
    calm = ("ok", "In order")
    bare = ("pause", "No stop on the position you held over midnight.")
    assert (signal["level"], signal["phrase"]) == (calm if stop else bare)
    off = seen(tmp_path, T0 + NIGHT + 5 * M, **RULES | {"no_stop_alert_sec": None})
    assert off["session"]["signal"]["phrase"] == "In order"  # no rule on it is on (D161)


def test_every_screen_counts_the_same_trades_and_says_the_part_since_midnight(tmp_path):
    records = [*held(), out(NIGHT + M, 101.0), *new(NIGHT + 2 * M), heartbeat(NIGHT + 5 * M)]
    night(tmp_path, records, rules())
    view = seen(tmp_path, T0 + NIGHT + 5 * M, **RULES)
    shown = {f["label"]: f.get("value") for f in view["session"]["today"]["facts"]}
    assert shown["Trades today"] == "1 of 2" and shown["Trades within your rules"] == "1 of 1"
    assert facts(view, None)["trades"] == 1
    summary = view["accounts"][0]["summary"]
    assert (summary["closed"], summary["carried"], summary["net_usd"]) == (2, 1, 1.0)
    assert summary["since_midnight"] == {"usd": -2.0}
    line = view["session"]["trades"][1]
    assert [r["held"] for r in view["session"]["trades"]] == [False, True]
    assert (line["result"], line["result_r"]) == ("+$1.00", "+0.10 R · −$2.00 since midnight NY")
    assert view["session"]["signal"]["day"].endswith("−$2.00 since midnight NY")


def test_an_unknown_part_is_said(tmp_path):
    night(tmp_path, [*held(None), out(NIGHT + M, 101.0), heartbeat(NIGHT + 5 * M)], rules())
    day = seen(tmp_path, T0 + NIGHT + 5 * M, **RULES)["session"]["signal"]["day"]
    assert day.endswith("result since midnight NY not known")


def test_a_day_without_a_held_trade_says_nothing_of_midnight(tmp_path):
    night(tmp_path, [heartbeat(NIGHT - S), *new(NIGHT + M), heartbeat(NIGHT + 5 * M)], rules())
    view = seen(tmp_path, T0 + NIGHT + 5 * M, **RULES)
    assert view["accounts"][0]["summary"]["since_midnight"] is None
    assert "midnight" not in view["session"]["signal"]["day"]

"""Acceptance (TB-11, TB-02, TB-08): a stop moved away, the risk after adds, a late stop."""

from __future__ import annotations

from pathlib import Path

from test_after_session import write_day
from test_alerts import S, run
from test_rebuild import T0, fill, heartbeat, stop_order

from blackbox.alerts import parse, replay, write_alerts
from blackbox.dashboard import LiveView
from blackbox.days import trading_day

DAY = trading_day(T0).isoformat()
MIN = 60 * S


def enter(size: float = 1.0) -> dict:
    return fill(1, 0, "e", "buy", size, 100.0, "long", size)


def stop(t: int, price: float, size: float = 1.0) -> dict:
    return stop_order(0, t, "s", "sell", size, price, "created" if t <= 0 else "updated")


def add(t: int, seq: int, after: float) -> dict:
    return fill(seq, t, f"a{seq}", "buy", 1.0, 100.0, "long", after)


def leave(t: int, size: float = 1.0) -> dict:
    return fill(99, t, "x", "sell", size, 101.0, "flat", 0.0, pnl=size)


def alerts(records: list[dict], code: str, **rules) -> list:
    return [a for a in run([*records, heartbeat(10 * MIN)], rules) if a.code == code]


# --------------------------------------------------------------------------- TB-11


def test_a_stop_moved_away_after_the_entry_window_is_one_violation():
    moved = [stop(-1, 99.0), enter(), stop(6 * S, 96.3), stop(20 * S, 95.0), leave(MIN)]
    (a,) = alerts(moved, "stop_widened")
    assert (a.trade_no, a.severity, a.time) == (1, "violation", T0 + 6 * S)


def test_the_stop_may_be_settled_in_the_first_seconds():
    settled = [stop(-1, 99.0), enter(), stop(4 * S, 98.0), stop(30 * S, 98.5), leave(MIN)]
    assert alerts(settled, "stop_widened") == []
    back = [stop(-1, 99.0), enter(), stop(30 * S, 100.0), stop(40 * S, 99.0), leave(MIN)]
    assert alerts(back, "stop_widened") == []  # back from the entry price to the first stop


def test_an_add_alone_does_not_move_the_stop():
    added = [stop(-1, 99.0), enter(), add(10 * S, 2, 2.0), stop(11 * S, 99.0, 2.0)]
    assert alerts([*added, leave(MIN, 2.0)], "stop_widened") == []


# --------------------------------------------------------------------------- TB-02


def test_the_risk_is_checked_after_adds_once_per_trade():
    base = {"size_vs_base": {"base_usd": 1.0}}  # k = 1.5: above 1.50 USD
    records = [
        stop(-1, 99.0, 5.0), enter(), add(10 * S, 2, 2.0), add(20 * S, 3, 3.0), leave(MIN, 3.0),
    ]  # fmt: skip
    (a,) = alerts(records, "size_vs_base", **base)
    assert a.time == T0 + 10 * S and a.data["risk_usd"] == 2.0 and a.data["at_entry"] is False


def test_the_risk_is_checked_when_the_stop_moves_away():
    records = [stop(-1, 99.0), enter(), stop(30 * S, 98.0), leave(MIN)]
    (a,) = alerts(records, "size_vs_base", size_vs_base={"base_usd": 1.0})
    assert a.time == T0 + 30 * S


# --------------------------------------------------------------------------- TB-08


def kept(folder: Path, records: list[dict], at: int, **rules) -> dict[str, str]:
    write_day(folder, [*records, heartbeat(at)], close_ms=None)
    if rules:
        settings = parse({"rules": rules})
        path = folder / f"alerts_{DAY}.jsonl"
        write_alerts(path, settings, replay([*records, heartbeat(at)], settings))
    today = LiveView(folder, clock=lambda: T0 + at).current()["session"]["today"]
    return {k["label"]: k["value"] for k in today["kept"]}


def test_a_stop_before_the_trader_s_minute_is_kept(tmp_path):
    late = [enter(), stop_order(0, 57 * S, "s", "sell", 1.0, 99.0), leave(2 * MIN)]
    assert kept(tmp_path, late, 10 * MIN)["Stop within 1 min, also if removed"] == "1 of 1"


def test_a_stop_after_the_minute_is_missed(tmp_path):
    late = [enter(), stop_order(0, 70 * S, "s", "sell", 1.0, 99.0), leave(2 * MIN)]
    assert kept(tmp_path, late, 10 * MIN)["Stop within 1 min, also if removed"] == "0 of 1"


def test_a_short_trade_without_a_stop_is_not_counted(tmp_path):
    assert "Stop within 1 min, also if removed" not in kept(
        tmp_path, [enter(), leave(20 * S)], 10 * MIN
    )


def test_the_risk_fact_names_the_trader_s_number(tmp_path):
    records = [stop(-1, 99.0), enter(), leave(MIN)]
    facts = kept(tmp_path, records, 10 * MIN, size_vs_base={"base_usd": 50.0})
    assert facts["Risk within $75"] == "1 of 1"

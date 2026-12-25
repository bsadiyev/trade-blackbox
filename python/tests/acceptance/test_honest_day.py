"""Acceptance (TB-28): a day with rule breaks does not look like a clean one after "End the day"."""

from __future__ import annotations

from pathlib import Path

from test_after_session import screen, write_day
from test_alerts import S, long_trade, with_stop
from test_rebuild import T0, fill, heartbeat, stop_order

CLOSE = T0 + 120 * S


def covered(start: int, oid: str, exit_after: int, seq: int) -> list[dict]:
    """A winning trade, its stop placed before the entry and cancelled after the exit. A loss
    would bring breaks of its own: a fast re-entry, an entry during a pause."""
    gone = stop_order(
        0, start + exit_after + 1, f"{oid}s", "sell", 1.0, 99.0, "cancelled", "cancelled"
    )
    return [
        with_stop(start - 1, oid),
        *long_trade(start, oid, exit_after, exit_price=101.0, seq=seq),
        gone,
    ]


CLEAN = covered(0, "a", 20 * S, 0)
RAISED = [  # the size raised 10 s after the entry
    with_stop(40 * S, "b", size=2.0),
    fill(3, 41 * S, "be", "buy", 1.0, 100.0, "long", 1.0),
    fill(4, 51 * S, "ba", "buy", 1.0, 100.0, "long", 2.0),
    fill(5, 61 * S, "bx", "sell", 2.0, 101.0, "flat", 0.0, pnl=2.0),
    stop_order(0, 61 * S + 1, "bs", "sell", 2.0, 99.0, "cancelled", "cancelled"),
]


def closed_day(folder: Path, records: list[dict], at: int) -> dict:
    write_day(folder, [*records, heartbeat(at)], close_ms=CLOSE)
    return screen(folder, T0 + at)["session"]["signal"]


def facts(sig: dict) -> dict[str, str]:
    return {f["label"]: f.get("value") for f in sig["facts"]}


def test_a_clean_closed_day_is_calm_and_says_so(tmp_path):
    sig = closed_day(tmp_path, CLEAN, 300 * S)
    assert sig["level"] == "ok" and sig["phrase"] == "Day ended"
    assert facts(sig) == {"Trades within your rules": "1 of 1", "Rule breaks today": "0"}


def test_a_closed_day_with_a_rule_break_names_it_and_is_not_calm(tmp_path):
    sig = closed_day(tmp_path, [*CLEAN, *RAISED], 300 * S)
    assert sig["phrase"] == "Day ended · 1 rule break"
    assert sig["level"] != "ok"
    assert facts(sig) == {"Trades within your rules": "1 of 2", "Rule breaks today": "1"}


def test_an_entry_after_the_close_is_counted_once_its_trade_is_closed(tmp_path):
    late = covered(150 * S, "c", 20 * S, 5)
    sig = closed_day(tmp_path, [*CLEAN, *RAISED, *late], 400 * S)
    assert sig["phrase"] == "Day ended · 2 rule breaks"
    assert sig["level"] != "ok"
    assert facts(sig) == {"Trades within your rules": "1 of 3", "Rule breaks today": "2"}


def test_a_closed_day_without_trades_has_no_figures(tmp_path):
    sig = closed_day(tmp_path, [], 300 * S)
    assert (sig["level"], sig["phrase"], sig["facts"]) == ("ok", "Day ended", [])

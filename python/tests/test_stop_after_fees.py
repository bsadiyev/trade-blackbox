"""A stop at the entry or past it: what it brings after the fees of entry and exit (D204)."""

from __future__ import annotations

import json

import pytest
from test_after_session import DAY
from test_alerts import heartbeat
from test_live_alerts import arrived
from test_rebuild import T0, fill, stop_order

from blackbox.dashboard import LiveView

S = 1000
RATE = 0.000025
ENTRY, SIZE = 27883.6, 8.6012


def short(tmp_path, *more, stop=27882.52, size=SIZE):
    """A short with a stop 117 s after the entry, seen 400 s after it."""
    records = [
        fill(1, 0, "e", "sell", SIZE, ENTRY, "short", SIZE, fee=SIZE * ENTRY * RATE),
        stop_order(2, 117 * S, "s", "buy", size, stop),
        *more,
        heartbeat(400 * S),
    ]
    lines = "".join(json.dumps(arrived(r, 0)) + "\n" for r in records)
    (tmp_path / f"events_{DAY}.jsonl").write_text(lines, "utf-8")
    view = LiveView(tmp_path, clock=lambda: T0 + 400 * S).current()
    return view["positions"][0], view["session"]["positions"][0]


def test_a_stop_that_does_not_pay_the_fees_locks_nothing(tmp_path):
    p, row = short(tmp_path)
    assert -p["risk_usd"] == pytest.approx(9.29, abs=0.01)  # by the price alone a plus
    assert p["stop_net_usd"] == pytest.approx(-2.70, abs=0.01)
    assert (row["risk"], row["locked"]) == ("−$2.70 at stop after fees", False)


def test_a_stop_at_the_entry_costs_the_fees(tmp_path):
    _, row = short(tmp_path, stop=ENTRY)
    assert (row["risk"], row["locked"]) == ("−$11.99 at stop after fees", False)


def test_after_partial_exits_the_fees_are_of_what_is_left(tmp_path):
    left = 4.8382
    cut, price = SIZE - left, 27860.0
    exit_ = fill(3, 150 * S, "x", "buy", cut, price, "short", left,
                 pnl=(ENTRY - price) * cut, fee=cut * price * RATE)  # fmt: skip
    moved = stop_order(4, 160 * S, "s", "buy", left, 27878.02, event="edited")
    p, row = short(tmp_path, exit_, moved)
    assert p["stop_net_usd"] == pytest.approx(20.25, abs=0.01)  # as the firm's terminal shows it
    assert (row["risk"], row["locked"]) == ("+$20.25 locked at stop after fees", True)


def test_a_stop_on_the_loss_side_stays_a_risk_by_the_price(tmp_path):
    p, row = short(tmp_path, stop=27893.6)
    assert row["risk"] == "$86.01 at stop" and p["risk_usd"] == pytest.approx(86.01, abs=0.01)

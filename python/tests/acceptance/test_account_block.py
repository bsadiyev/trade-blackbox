"""Acceptance (TB-47): the block of an account with positions in two markets says the risk of both,
the same sum as "Open risk at stop". Rules and screens are the real ones."""

from __future__ import annotations

import json

from test_alerts import S
from test_alerts_beyond_loss import on_account
from test_counters_after_day_over import day
from test_rebuild import fill, stop_order


def held(oid: str, at: int, size: float, stop: float | None, market: str = "X") -> list[dict]:
    """A long from 100, with its stop right before the entry."""
    out = [fill(1, at, f"{oid}e", "buy", size, 100.0, "long", size)]
    if stop is not None:
        out.insert(0, stop_order(0, at - 1, f"{oid}s", "sell", size, stop))
    text = json.dumps(out).replace('"p|X"', f'"p|{market}"').replace('"X"', f'"{market}"')
    return json.loads(text)


def block(view, no: int) -> dict:
    return next(t for t in view["session"]["accounts"] if t["no"] == no)


def open_risk(view) -> str:
    facts = view["session"]["today"]["facts"]
    return next(f["value"] for f in facts if f["label"] == "Open risk at stop")


BOTH = [*held("a", 0, 2.0, 99.0), *held("b", 5 * S, 1.0, 97.0, "Y")]


def test_the_block_says_the_risk_of_both_positions(tmp_path):
    view = day(tmp_path, BOTH, 30 * S, {})
    assert open_risk(view) == "$5.00 · 2 positions"
    assert block(view, 1)["lines"] == ["2 positions", "$5.00 at stop"]


def test_the_risk_of_another_account_is_not_in_the_sum(tmp_path):
    view = day(tmp_path, [*BOTH, *on_account(held("c", 9 * S, 4.0, 99.0), "acc_2")], 30 * S, {})
    assert open_risk(view) == "$9.00 · 3 positions"
    assert block(view, 1)["lines"] == ["2 positions", "$5.00 at stop"]
    assert block(view, 2)["lines"] == ["X L 4", "$4.00 at stop"]


def test_one_of_two_positions_without_a_stop(tmp_path):
    records = [*held("a", 0, 2.0, 99.0), *held("b", 5 * S, 1.0, None, "Y")]
    for at, state in ((30, "Trading"), (90, "No stop")):  # `no_stop` reports after 60 s
        (tmp_path / str(at)).mkdir()
        view = day(tmp_path / str(at), records, at * S, {})
        assert open_risk(view) == "not bounded · 2 positions"
        found = block(view, 1)
        assert (found["state"], found["lines"]) == (state, ["2 positions", "1 without a stop"])

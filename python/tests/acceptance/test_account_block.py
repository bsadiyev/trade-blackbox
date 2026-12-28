"""Acceptance (TB-47, TB-48, TB-49): the block of an account with positions in two markets says the
risk of both, the same sum as "Open risk at stop", and the time without a stop that the large signal
says; so does the tag of an entry copied to several accounts. Rules and screens are real."""

from __future__ import annotations

import json

import pytest
from test_alerts import S
from test_alerts_beyond_loss import on_account
from test_counters_after_day_over import day
from test_rebuild import fill, stop_order


def held(
    oid: str, at: int, size: float, stop: float | None, market: str = "X", off: int | None = None
) -> list[dict]:
    """A long from 100, with its stop right before the entry. `off`: when the stop is taken off."""
    out = [fill(1, at, f"{oid}e", "buy", size, 100.0, "long", size)]
    if stop is not None:
        out.insert(0, stop_order(0, at - 1, f"{oid}s", "sell", size, stop))
    if off is not None:
        out.append(stop_order(2, off, f"{oid}s", "sell", size, stop, "canceled", "canceled"))
    text = json.dumps(out).replace('"p|X"', f'"p|{market}"').replace('"X"', f'"{market}"')
    return json.loads(text)


def block(view, no: int) -> dict:
    return next(t for t in view["session"]["accounts"] if t["no"] == no)


def open_risk(view) -> str:
    facts = view["session"]["today"]["facts"]
    found = next(f for f in facts if f["label"] == "Open risk at stop")
    return f"{found['value']} · {found['note']}"


BOTH = [*held("a", 0, 2.0, 99.0), *held("b", 5 * S, 1.0, 97.0, "Y")]


def test_the_block_says_the_risk_of_both_positions(tmp_path):
    view = day(tmp_path, BOTH, 30 * S, {})
    assert open_risk(view) == "$5.00 · 2 positions"
    assert block(view, 1)["lines"] == ["2 positions", "$5.00 at stop"]


def test_the_risk_of_another_account_is_not_in_the_sum(tmp_path):
    view = day(tmp_path, [*BOTH, *on_account(held("c", 9 * S, 4.0, 99.0), "acc_2")], 30 * S, {})
    assert open_risk(view) == "$9.00 · 3 positions"
    assert block(view, 1)["lines"] == ["2 positions", "$5.00 at stop"]
    assert block(view, 2)["lines"] == ["X · Long · 4", "$4.00 at stop"]


def test_one_of_two_positions_without_a_stop(tmp_path):
    records = [*held("a", 0, 2.0, 99.0), *held("b", 5 * S, 1.0, None, "Y")]
    for at, state in ((30, "Trading"), (90, "No stop")):  # `no_stop` reports after 60 s
        (tmp_path / str(at)).mkdir()
        view = day(tmp_path / str(at), records, at * S, {})
        assert open_risk(view) == "not bounded · 2 positions"
        found = block(view, 1)
        assert (found["state"], found["lines"]) == (state, ["2 positions", "1 without a stop"])


@pytest.mark.parametrize("late", ["first", "second"])
def test_two_positions_without_a_stop_show_the_longer_time(tmp_path, late):
    """The stop of one was taken off at 100 s, the other never had one."""
    off = held("a", 0, 2.0, 99.0, off=100 * S)
    never = held("b", 5 * S, 1.0, None, "Y")
    if late == "second":
        off, never = held("a", 5 * S, 2.0, 99.0, off=100 * S), held("b", 0, 1.0, None, "Y")
    view = day(tmp_path, [*off, *never], 200 * S, {})
    signal, found = view["session"]["signal"], block(view, 1)
    assert signal["phrase"] == "No stop. Set it now."
    assert found["since_sec"] == signal["timer_sec"] == (195.0 if late == "first" else 200.0)
    assert (found["state"], found["lines"]) == ("No stop", ["2 positions", ""])


def tag_times(rows) -> list[float]:
    return [t["since_sec"] for r in rows for t in r["tags"] if t["text"] == "No stop"]


@pytest.mark.parametrize("never", ["acc_1", "acc_2"])
def test_a_copied_entry_without_a_stop_shows_the_longest_time(tmp_path, never):
    """One entry on two accounts: `never` had no stop, on the other it was taken off at 100 s."""
    first = held("a", 0, 1.0, *((None,) if never == "acc_1" else (99.0, "X", 100 * S)))
    second = held("b", 1 * S, 1.0, *((None,) if never == "acc_2" else (99.0, "X", 100 * S)))
    view = day(tmp_path, [*first, *on_account(second, "acc_2")], 200 * S, {})
    s = view["session"]
    (row,) = s["positions"]
    assert row["accounts"] == [1, 2]
    longest = 200.0 if never == "acc_1" else 199.0
    assert tag_times(s["positions"]) == [s["signal"]["timer_sec"]] == [longest]
    # one account alone: its own time, as in its block
    for part in s["by_account"]["accounts"]:
        assert tag_times(part["positions"]) == [block(view, part["no"])["since_sec"]]


def test_a_copy_with_its_stop_does_not_count(tmp_path):
    records = [*held("a", 0, 1.0, 99.0), *on_account(held("b", 1 * S, 1.0, None), "acc_2")]
    view = day(tmp_path, records, 200 * S, {})
    assert tag_times(view["session"]["positions"]) == [199.0]

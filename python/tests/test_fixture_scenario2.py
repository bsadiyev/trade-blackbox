"""The sandbox scenario 2 fixture (2026-12-05): reversal in one order, two outages, a position held
across the hour, and account risk snapshots (D25). See fixtures/README.md and docs/api-notes.md.
"""

from __future__ import annotations

import bisect
import gzip
import json
import re
from pathlib import Path

import pytest

from blackbox.rebuild import read_log, rebuild, trade_row

FIXTURE = Path(__file__).parent / "fixtures" / "scenario_2026-12-05.jsonl.gz"


@pytest.fixture(scope="module")
def raw() -> str:
    with gzip.open(FIXTURE, "rt", encoding="utf-8") as fh:
        return fh.read()


@pytest.fixture(scope="module")
def lines(raw: str) -> list[dict]:
    return [json.loads(ln) for ln in raw.splitlines()]


def account(lines: list[dict]) -> list[dict]:
    return [ln["frame"] for ln in lines if ln["src"] == "account"]


def risk_reads(lines: list[dict]) -> list[dict]:
    return [
        ln["frame"]["body"]["data"]
        for ln in lines
        if ln["src"] == "rest"
        and re.fullmatch(r"/v1/accounts/acc_\d+", ln["frame"]["path"])
        and ln["frame"]["status"] == 200
    ]


def test_fixture_is_anonymized(raw):
    assert not re.search(r"\b[a-z0-9]{32}\b", raw)
    assert "FP-" not in raw and "API Sandbox" not in raw
    assert "fp_test_" not in raw and "fp_live_" not in raw and "Bearer" not in raw


def test_shape_and_clean_stops(lines):
    assert len(lines) == 16602
    assert all(set(ln) == {"recv_ms", "src", "frame"} for ln in lines)
    stops = [ln["frame"] for ln in lines if ln["src"] == "meta" and ln["frame"]["type"] == "stop"]
    assert stops == [{"type": "stop", "reason": "interrupted"}] * 2


def test_reversal_in_one_order_is_one_fill_and_a_reversal_close(lines):
    frames = account(lines)
    fill = next(f for f in frames if f.get("type") == "fill" and f["fill"]["side"] == "buy")
    assert (fill["fill"]["size"], fill["fill"]["position_side_after"]) == (1.037, "long")
    assert fill["fill"]["position_size_after"] == 0.5183
    batch = [f for f in frames if f.get("time") == fill["time"]]
    # The new position opens before the old one closes, in the same batch.
    assert [(f["type"], f.get("event")) for f in batch] == [
        ("fill", None),
        ("order", "filled"),
        ("position", "opened"),
        ("position", "closed"),
        ("account", "updated"),
    ]
    closed = batch[3]["position"]
    assert (closed["side"], closed["close_reason"]) == ("short", "reversal")
    assert closed["realized_pnl"] == fill["fill"]["realized_pnl"] == -5.39448


def test_outages_start_new_streams_with_the_window_exceeded(lines):
    frames = account(lines)
    hellos = [f for f in frames if f.get("type") == "hello"]
    assert [h["resumed"] for h in hellos] == [False] * 4
    ends = [f.get("replay") for f in frames if f.get("type") == "snapshot_end"]
    gap = {"complete": False, "incomplete_accounts": [], "window_exceeded": True}
    assert ends == [None, gap, gap, None]
    resumes = [ln for ln in lines if ln["src"] == "meta" and ln["frame"]["type"] == "resume"]
    assert len(resumes) > 0  # the client asked to resume; the server answered with a new stream


def test_fill_during_the_long_outage_reaches_only_rest(lines):
    stream_ids = {f["fill"]["id"] for f in account(lines) if f.get("type") == "fill"}
    assert len(stream_ids) == 4
    pages = [
        ln["frame"]["body"]["data"]
        for ln in lines
        if ln["src"] == "rest" and ln["frame"]["path"].startswith("/v1/fills?account_id=acc_1")
    ]
    missed = {item["id"] for item in pages[-1]} - stream_ids
    assert len(missed) >= 1


def test_risk_snapshot_values_composite_at_the_mark_tick(lines):
    # Open question 10: the price implied by risk.unrealized_pnl equals the last `mark` tick
    # before `observed_at` (sandbox). Only snapshots with ticks in the second before count.
    ticks = sorted(
        (e["time"], float(e["price"]))
        for ln in lines
        if ln["src"] == "market" and ln["frame"].get("op") == "events"
        for e in ln["frame"]["events"]
    )
    times = [t for t, _ in ticks]
    positions = [f for f in account(lines) if f.get("type") == "position"]
    checked = exact = 0
    for data in risk_reads(lines):
        risk = data["risk"]
        assert risk["marks_complete"] is True
        if not risk["gross_exposure"]:
            continue
        obs = risk["observed_at"]
        state = None
        for f in positions:
            if f["time"] > obs:
                break
            state = (
                f["position"]
                if f["event"] == "opened"
                else (None if state and state["id"] == f["position"]["id"] else state)
            )
        i = bisect.bisect_right(times, obs) - 1
        if state is None or obs - times[i] > 1000:
            continue
        sign = 1 if state["side"] == "long" else -1
        implied = state["entry_price"] + risk["unrealized_pnl"] / (sign * state["size"])
        assert implied == pytest.approx(risk["gross_exposure"] / state["size"], abs=1e-6)
        checked += 1
        exact += abs(implied - ticks[i][1]) < 1e-6
    assert checked == 34
    assert exact == 32  # the other two match a neighbouring tick within 40 ms


def test_no_swap_charged_across_the_hour(lines):
    frames = account(lines)
    last_open = [f for f in frames if f.get("type") == "position" and f["event"] == "opened"][-1]
    closed = next(
        f for f in frames
        if f.get("type") == "position" and f["event"] == "closed"
        and f["position"]["id"] == last_open["position"]["id"]
    )  # fmt: skip
    assert last_open["time"] < 1796508000000 < closed["time"]  # 2026-12-05 22:00 UTC
    fees = [
        f["fill"]["fee"]
        for f in frames
        if f.get("type") == "fill" and f["time"] in (last_open["time"], closed["time"])
    ]
    assert closed["position"]["fees"] == pytest.approx(sum(fees), abs=1e-9)
    assert closed["position"]["funding"] == 0.0
    balances = {
        d["balance"]
        for d in risk_reads(lines)
        if last_open["time"] < d["risk"]["observed_at"] < closed["time"]
    }
    assert len(balances) == 1


def test_rebuild_reversal_trade():
    rows = [trade_row(t) for t in rebuild(read_log(FIXTURE)).trades]
    first = rows[0]
    assert (first["side"], first["exit_reason"], first["close_reason"]) == (
        "short",
        "REVERSAL",
        "reversal",
    )
    assert first["result_usd_gross"] == first["firm_realized_pnl"] == "-5.39448"
    assert rows[1]["side"] == "long" and rows[1]["first_entry_price"] == "26803.5"


def test_trade_closed_during_the_outage_is_flagged_gap_with_the_rest_exit():
    # D26: the long left open by the reversal was closed on the phone during D2. The new snapshot
    # has no position, so the trade closes as `gap`; the REST fill from the restart gives the exit.
    result = rebuild(read_log(FIXTURE))
    rows = [trade_row(t) for t in result.trades]
    assert len(rows) == 3
    gap = rows[1]
    assert gap["incomplete"] == "gap,tick_gap"  # ticks also stopped during D1 and D2
    assert (gap["avg_exit"], gap["result_usd_gross"]) == ("26788.4", "-7.82633")
    assert gap["exit_time_utc"] == "2026-12-05T21:43:58.694Z"
    assert gap["exit_reason"] == "MANUAL_NO_STOP" and gap["close_reason"] == ""
    # Excursions stop where the stream stopped (the D2 disconnect), not at the end of the log.
    d2 = "2026-12-05T21:40:44"
    assert gap["mfe_time_utc"] < d2 and gap["mae_time_utc"] < d2
    assert [r["incomplete"] for r in (rows[0], rows[2])] == ["", ""]
    fills = result.fills
    assert [f.source for f in fills] == ["stream", "stream", "rest", "stream", "stream"]
    assert [f.kind for f in fills] == ["ENTRY", "REVERSE", "EXIT", "ENTRY", "EXIT"]
    assert fills[2].trade_no == 2

"""The stage 1 sandbox scenario fixture: anonymized, readable, and the API facts it pins down.

The fixture is the recorded raw log of 2026-12-02 (see fixtures/README.md), gzip-compressed.
Stage 2 rebuilds fills and trades from it; these tests only check the log itself.
"""

from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "scenario_2026-12-02.jsonl.gz"


@pytest.fixture(scope="module")
def raw() -> str:
    with gzip.open(FIXTURE, "rt", encoding="utf-8") as fh:
        return fh.read()


@pytest.fixture(scope="module")
def lines(raw: str) -> list[dict]:
    return [json.loads(ln) for ln in raw.splitlines()]


def account_frames(lines: list[dict], kind: str) -> list[dict]:
    return [
        ln["frame"] for ln in lines if ln["src"] == "account" and ln["frame"].get("type") == kind
    ]


def test_fixture_is_anonymized(raw):
    assert not re.search(r"\b[a-z0-9]{32}\b", raw)  # real account/order/position/stream ids
    assert "FP-" not in raw and "API Sandbox" not in raw
    assert "fp_test_" not in raw and "fp_live_" not in raw and "Bearer" not in raw


def test_every_line_is_a_raw_log_record(lines):
    assert len(lines) == 15116
    assert all(set(ln) == {"recv_ms", "src", "frame"} for ln in lines)
    assert {ln["src"] for ln in lines} == {"meta", "account", "market", "rest"}


def test_last_line_is_a_clean_stop(lines):
    assert lines[-1] == {
        "recv_ms": lines[-1]["recv_ms"],
        "src": "meta",
        "frame": {"type": "stop", "reason": "interrupted"},
    }


def test_stream_fill_id_equals_order_id_and_rest_item_id(lines):
    fills = [f["fill"] for f in account_frames(lines, "fill")]
    assert len(fills) == 20
    assert all(f["id"] == f["order_id"] for f in fills)
    rest_pages = [
        ln["frame"]
        for ln in lines
        if ln["src"] == "rest" and ln["frame"]["path"].startswith("/v1/fills?account_id=acc_1")
    ]
    rest_ids = {item["id"] for item in rest_pages[-1]["body"]["data"]}
    assert rest_ids == {f["id"] for f in fills}


def test_ticks_are_composite_mark_only(lines):
    kinds = {
        (e["provider"], e["symbol"], e["kind"])
        for ln in lines
        if ln["src"] == "market" and ln["frame"].get("op") == "events"
        for e in ln["frame"]["events"]
    }
    assert kinds == {("composite", "XYZ100", "mark")}

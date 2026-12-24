"""Day summary: console text after `rebuild` and when `record` stops."""

from __future__ import annotations

import gzip
import shutil
import time
from pathlib import Path

import blackbox.rebuild
from blackbox.__main__ import _rebuild_after_record, main
from blackbox.days import trading_day
from blackbox.summary import summary_lines

FIXTURE = Path(__file__).parent / "fixtures" / "scenario_2026-12-02.jsonl.gz"
FIXTURE_2 = Path(__file__).parent / "fixtures" / "scenario_2026-12-05.jsonl.gz"


def _row(no: int, account: str = "acc_1", **values: str) -> dict[str, str]:
    row = {
        "trade_no": str(no),
        "account_id": account,
        "exit_time_utc": "2026-12-06T15:00:00.000Z",
        "result_usd_net": "0",
        "result_r": "",
        "mae_usd": "0",
        "mae_r": "",
        "no_stop_sec": "0",
        "incomplete": "",
    }
    row.update(values)
    return row


def test_no_trades():
    assert summary_lines("2026-12-06", []) == ["day 2026-12-06 (New York): no trades"]


def test_one_account():
    rows = [
        _row(1, result_usd_net="25.5", result_r="0.5", mae_usd="10", mae_r="0.2"),
        _row(2, result_usd_net="-40", mae_usd="45.25", no_stop_sec="70"),
        _row(3, result_usd_net="-5", result_r="-0.25", mae_usd="6", no_stop_sec="5.4"),
        _row(4, exit_time_utc="", result_usd_net="0", mae_usd="", incomplete="restart"),
    ]
    assert summary_lines("2026-12-06", rows) == [
        "day 2026-12-06 (New York): 3 trades closed, 1 still open",
        "  net        -19.50 USD  (1 won, 2 lost; +0.25 R over 2 trades with a stop at entry)",
        "  worst move against you: 45.25 USD (trade 2)",
        "  no stop    2 trades, 1 min 15 s in total",
        "  incomplete 1 trade (restart): numbers not fully trusted",
    ]


def test_worst_mae_shows_r_when_known():
    rows = [_row(1, result_usd_net="-12", result_r="-1.2", mae_usd="15", mae_r="1.5")]
    lines = summary_lines("2026-12-06", rows)
    assert "  worst move against you: 15.00 USD (1.50 R, trade 1)" in lines
    assert not any(line.startswith("  no stop") for line in lines)


def test_a_grown_risk_is_said_beside_r():
    """R is of the entry risk: with adds it is less than what was at stake (D103)."""
    grown = {"initial_risk_usd": "8.61", "risk_usd_max": "69.28"}
    rows = [
        _row(1, result_usd_net="29.42", result_r="3.42", mae_usd="65", mae_r="7.6", **grown),
        _row(2, result_usd_net="5", result_r="0.5", initial_risk_usd="10", risk_usd_max="10.4"),
    ]
    lines = summary_lines("2026-12-06", rows)
    assert lines[1].endswith("+3.92 R over 2 trades with a stop at entry, risk grew x8)")
    # 7.6 R would read as a price past the stop
    assert "  worst move against you: 65.00 USD (trade 1)" in lines


def test_accounts_are_numbered_never_named():
    rows = [
        _row(1, account="acc_secret_b", result_usd_net="10"),
        _row(2, account="acc_secret_a", result_usd_net="-3"),
        _row(3, account="acc_secret_b", result_usd_net="2"),
    ]
    lines = summary_lines("2026-12-06", rows)
    assert lines[0] == "day 2026-12-06 (New York): 2 accounts"
    assert lines[1] == "  account 1: 2 trades closed"
    assert lines[2] == "    net        +12.00 USD  (2 won, 0 lost)"
    assert lines[3] == "  account 2: 1 trade closed"
    assert not any("secret" in line for line in lines)


def test_cli_rebuild_prints_summary_of_the_fixtures(tmp_path, capsys):
    assert main(["rebuild", "--file", str(FIXTURE), "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "day scenario_2026-12-02 (New York): 9 trades closed" in out
    net = "  net        +41.14 USD  (4 won, 5 lost; +0.02 R over 5 trades with a stop at entry"
    assert net + ", risk grew x1.1)" in out
    assert "  worst move against you: 39.52 USD (trade 2)" in out
    assert "  no stop    4 trades, 2 min 10 s in total" in out

    assert main(["rebuild", "--file", str(FIXTURE_2), "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "  incomplete 1 trade (gap, tick_gap): numbers not fully trusted" in out
    assert not any("acc_" in line for line in out)


def _today_log(tmp_path: Path) -> tuple[Path, int]:
    now = int(time.time() * 1000)
    log = tmp_path / f"events_{trading_day(now).isoformat()}.jsonl"
    with gzip.open(FIXTURE, "rb") as src, open(log, "wb") as dst:
        shutil.copyfileobj(src, dst)
    return log, now


def test_record_stop_rebuilds_the_day(tmp_path, capsys):
    log, now = _today_log(tmp_path)
    day = trading_day(now).isoformat()

    _rebuild_after_record(tmp_path, now, now)

    out = capsys.readouterr().out
    assert (tmp_path / f"fills_{day}.csv").is_file()
    assert (tmp_path / f"trades_{day}.csv").is_file()
    assert f"day {day} (New York): 9 trades closed" in out


def test_record_stop_without_a_log_prints_nothing(tmp_path, capsys):
    now = int(time.time() * 1000)
    _rebuild_after_record(tmp_path, now, now)
    assert capsys.readouterr().out == ""
    assert list(tmp_path.iterdir()) == []


def test_record_stop_covers_every_day_of_the_run(tmp_path, capsys):
    start = 1764979200000  # 2025-12-06 00:00 UTC = 2025-12-05 in New York
    stop = start + 2 * 86_400_000
    for day in ("2025-12-05", "2025-12-07"):  # no log for 2025-12-06
        (tmp_path / f"events_{day}.jsonl").write_text("", encoding="utf-8")

    _rebuild_after_record(tmp_path, start, stop)

    out = capsys.readouterr().out
    assert "day 2025-12-05 (New York): no trades" in out
    assert "day 2025-12-07 (New York): no trades" in out
    assert "2025-12-06" not in out


def test_record_stop_rebuild_failure_keeps_the_log(tmp_path, capsys, monkeypatch):
    log, now = _today_log(tmp_path)
    size = log.stat().st_size

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(blackbox.rebuild, "rebuild_file", broken)
    _rebuild_after_record(tmp_path, now, now)

    captured = capsys.readouterr()
    assert "rebuild failed: RuntimeError: boom" in captured.err
    assert "python -m blackbox rebuild --day" in captured.out
    assert log.stat().st_size == size

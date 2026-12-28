"""The synthetic sample in `examples/sample/` must match the code that produces it.

If `rebuild` changes, regenerate it (commands in `examples/README.md`) and review the diff.
"""

from __future__ import annotations

import csv
import importlib.util
import zipfile
from pathlib import Path

from blackbox.rebuild import rebuild_file

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
SAMPLE = EXAMPLES / "sample"
DAY = "2026-11-16"


def _generator(name="make_sample"):
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rows(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def test_sample_log_is_what_the_generator_writes(tmp_path):
    fresh = tmp_path / f"events_{DAY}.jsonl"
    _generator().write(fresh)
    committed = (SAMPLE / f"events_{DAY}.jsonl").read_text(encoding="utf-8")
    assert fresh.read_text(encoding="utf-8").splitlines() == committed.splitlines()


def test_the_ten_days_of_the_demo_are_what_the_generator_writes():
    """D197. The files do not say that the days are invented: the page beside them does."""
    days = _generator("make_trading_days")
    with zipfile.ZipFile(days.TARGET) as archive:
        packed = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
    assert packed == days.files()
    text = "".join(packed.values()).lower()
    for word in ("invent", "synthetic", "made up", "made-up", "sandbox", "acc_", "users"):
        assert word not in text, word


def test_sample_csv_is_what_rebuild_writes(tmp_path):
    rebuild_file(SAMPLE / f"events_{DAY}.jsonl", tmp_path, DAY)
    for name in (f"fills_{DAY}.csv", f"trades_{DAY}.csv"):
        assert _rows(tmp_path / name) == _rows(SAMPLE / name), name


def test_sample_covers_the_v01_columns():
    trades = _rows(SAMPLE / f"trades_{DAY}.csv")
    assert [t["exit_reason"] for t in trades] == ["TAKE", "STOP", "MANUAL_NO_STOP", "MANUAL"]
    assert all(t["incomplete"] == "" and t["sanity"] == "ok" for t in trades)
    assert {t["account_id"] for t in trades} == {"acc_demo"}
    assert trades[0]["result_r"] and trades[0]["mae_r"]  # stop at entry: R columns filled
    assert trades[1]["adds"] == "1" and trades[1]["no_stop_sec"] == "80"
    assert float(trades[2]["no_stop_sec"]) > 0 and trades[2]["stop_at_entry"]
    assert trades[3]["partial_exits"] == "1"


def test_sample_report_and_demo_page_are_what_rebuild_writes(tmp_path):
    from blackbox.dashboard import write_report

    fresh = write_report(SAMPLE / f"events_{DAY}.jsonl", tmp_path, DAY).read_text(encoding="utf-8")
    assert (SAMPLE / f"report_{DAY}.html").read_text(encoding="utf-8") == fresh
    demo = EXAMPLES.parent / "docs" / "demo" / "report.html"  # linked from the GitHub Pages demo
    assert demo.read_text(encoding="utf-8") == fresh


def test_sample_alerts_are_what_replay_writes(tmp_path):
    from blackbox.alerts import parse, replay, write_alerts
    from blackbox.rebuild import read_log

    settings = parse({}, "defaults")
    fresh = tmp_path / f"alerts_{DAY}.jsonl"
    write_alerts(fresh, settings, replay(read_log(SAMPLE / f"events_{DAY}.jsonl"), settings))
    committed = (SAMPLE / f"alerts_{DAY}.jsonl").read_text(encoding="utf-8")
    assert fresh.read_text(encoding="utf-8").splitlines() == committed.splitlines()


def _demo():
    spec = importlib.util.spec_from_file_location("make_demo", EXAMPLES / "make_demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_live_screen_is_the_live_page_at_that_moment():
    demo = _demo()
    view = demo.demo_view()
    assert view["status"]["mode"] == "live" and view["status"]["recording"]  # heartbeats: alive
    [pos] = view["positions"]
    assert pos["trade_no"] == 3 and not pos["has_stop"] and pos["no_stop_now_sec"] > 60
    assert ("no_stop", 3) in [(a["code"], a["trade_no"]) for a in view["alerts"]]  # just fired
    page = (EXAMPLES.parent / "docs" / "demo" / "index.html").read_text(encoding="utf-8")
    assert page == demo.demo_page()  # GitHub Pages demo: regenerate with examples/make_demo.py


def test_demo_assets_are_the_package_files():
    demo = _demo()
    for name, data in demo.demo_assets().items():
        path = EXAMPLES.parent / "docs" / "demo" / "assets" / name
        assert path.read_bytes() == data, f"{name}: regenerate with examples/make_demo.py"

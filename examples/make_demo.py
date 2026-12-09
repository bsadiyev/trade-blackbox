"""Write the GitHub Pages demo of the live screen: `docs/demo/index.html`.

The page is what `python -m blackbox dashboard` shows 815 s into the synthetic sample session
(`sample/events_2026-11-16.jsonl`, 09:43:35 New York): trade 3 is open, its stop was canceled
75 s earlier and the no-stop alert has just fired. Nothing on the page is made by hand. The code
of the live page builds it: the log up to that moment, the live alert loop of `record` on a fixed
clock, the day view in live mode, the dashboard template with the view embedded.

    python examples/make_demo.py

A test (`python/tests/test_example.py`) fails when the committed page no longer matches the code.
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from blackbox.alerts import parse
from blackbox.alerts.live import LiveAlerts, read_alert_file
from blackbox.dashboard import page
from blackbox.rebuild import read_log
from blackbox.view import day_view

DAY = "2026-11-16"
SAMPLE_LOG = Path(__file__).parent / "sample" / f"events_{DAY}.jsonl"
TARGET = Path(__file__).resolve().parents[1] / "docs" / "demo" / "index.html"
# 815 s after the session start (09:30 New York = 14:30 UTC); PC and server clocks agree here
NOW_MS = int(datetime(2026, 11, 16, 14, 43, 35, tzinfo=UTC).timestamp() * 1000)


def demo_view(log_path: Path = SAMPLE_LOG, now_ms: int = NOW_MS) -> dict[str, Any]:
    """The live day view at `now_ms`, with the alerts `record` would have written by then."""
    lines = log_path.read_text(encoding="utf-8").splitlines(keepends=True)
    with tempfile.TemporaryDirectory() as tmp:
        # the log as it stood at `now_ms`: the lines received by then, as they were written
        cut = Path(tmp) / f"events_{DAY}.jsonl"
        with open(cut, "w", encoding="utf-8", newline="\n") as fh:
            fh.writelines(line for line in lines if json.loads(line)["recv_ms"] <= now_ms)
        live = LiveAlerts(
            parse({}, "defaults"), Path(tmp), status=lambda _line: None, clock=lambda: now_ms
        )
        live.catch_up(cut, DAY)  # what `record` replays on start ...
        live.tick()  # ... and its timer step at `now_ms`: the no-stop alert fires here
        live.close()
        alerts = read_alert_file(Path(tmp) / f"alerts_{DAY}.jsonl")
        records = list(read_log(cut))
    return day_view(records, DAY, pc_now_ms=now_ms, alerts=alerts)


def demo_page() -> str:
    return page(demo_view())


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else TARGET
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(demo_page(), encoding="utf-8", newline="\n")
    print(f"wrote {target}")

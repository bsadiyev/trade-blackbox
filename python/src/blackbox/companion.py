"""The worker's side of the website's screens (stage H4 part C1, D75), beside `record --unattended`.

Every half second:
- the inputs the website queued (`inbox.py`) are applied to the trader's folder; saved rules are
  put in force under the settings lock, as at a new start of `record`;
- while a page of the trader is open, the day view is written to `view.json` every 2 s. It is
  built here, once per trader, not once per open page: the website only serves the file. When no
  page is open, the view and the rebuild it kept are let go. The view reads each new line of the
  day's log once (`dashboard.LiveView`, D77).

An error here is reported and the loop goes on: recording never waits for the screens.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .days import trading_day
from .inbox import DISPLAY_FILE, drain, watched, write_view

STEP_SEC = 0.5
VIEW_SEC = 2.0


def process_mode(data_dir: Path) -> bool:
    """The trader's screen setting (`display.json`), on by default as on the PC."""
    try:
        saved = json.loads((Path(data_dir) / DISPLAY_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return True
    mode = saved.get("process_mode") if isinstance(saved, dict) else None
    return mode if isinstance(mode, bool) else True


class Companion:
    def __init__(
        self,
        data_dir: Path,
        inputs_dir: Path,
        *,
        status: Callable[[str], None],
        reload_rules: Callable[[], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.inputs_dir = Path(inputs_dir)
        self.status = status
        self.reload_rules = reload_rules
        self.clock = clock
        self.live: Any = None  # dashboard.LiveView while a page is open
        self.view_at = 0.0
        self.failing: str | None = None

    def __repr__(self) -> str:
        return f"Companion(data_dir={str(self.data_dir)!r}, inputs_dir={str(self.inputs_dir)!r})"

    async def step(self) -> None:
        now = self.clock()
        today = trading_day(int(now * 1000)).isoformat()
        changed = drain(self.inputs_dir, self.data_dir, today=today, status=self.status)
        if "rules" in changed:
            self.reload_rules()
        if not watched(self.inputs_dir, now):
            self.live = None
            return
        if now - self.view_at < VIEW_SEC and not changed:  # a press shows at once
            return
        self.view_at = now
        if self.live is None:
            from .dashboard import LiveView

            self.live = LiveView(self.data_dir, process_mode=lambda: process_mode(self.data_dir))
        view = await asyncio.to_thread(self.live.current)
        view["written_ms"] = int(now * 1000)
        write_view(self.data_dir, view)

    async def run(self) -> None:
        while True:
            try:
                await self.step()
                self.failing = None
            except Exception as exc:  # the screens wait; recording goes on
                reason = f"{type(exc).__name__}: {exc}"
                if reason != self.failing:
                    self.status(f"screens: {reason}")
                self.failing = reason
            await asyncio.sleep(STEP_SEC)

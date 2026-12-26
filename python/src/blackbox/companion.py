"""The worker's side of the website's screens (stage H4 part C1, D75), beside `record --unattended`.

Every half second:
- the inputs the website queued (`inbox.py`) are applied to the trader's folder; saved rules are
  put in force under the settings lock, as at a new start of `record`;
- while a page of the trader is open, the day view is written to `view.json` every 2 s. It is
  built here, once per trader, not once per open page: the website only serves the file. The view
  reads each new line of the day's log once (`dashboard.LiveView`, D77). Once a page has asked for
  it, it is kept for the rest of the trading day and keeps reading the log every minute while no
  page is open, so a page opened again shows at once; a new trading day lets it go.

An error here is reported and the loop goes on: recording never waits for the screens.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .days import trading_day
from .files import guard
from .inbox import DISPLAY_FILE, drain, pending, watched, write_view

if TYPE_CHECKING:
    from .alerts.sound import Sound

STEP_SEC = 0.5
VIEW_SEC = 2.0
IDLE_SEC = 60.0  # how often a kept view reads the log while no page is open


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
        sound: Sound | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.inputs_dir = Path(inputs_dir)
        guard(self.inputs_dir, lambda text: status(f"an input from the website: {text}"))  # D175
        self.status = status
        self.reload_rules = reload_rules
        self.sound = sound  # what the open page plays (D134)
        self.sound_seen = 0
        self.clock = clock
        self.live: Any = None  # dashboard.LiveView, from the first open page to the day's end
        self.live_day = ""
        self.view_at = 0.0
        self.failing: str | None = None

    def __repr__(self) -> str:
        return f"Companion(data_dir={str(self.data_dir)!r}, inputs_dir={str(self.inputs_dir)!r})"

    async def step(self) -> None:
        now = self.clock()
        today = trading_day(int(now * 1000)).isoformat()
        changed: set[str] = set()
        if pending(self.inputs_dir):  # in a thread: a press reads the day's log
            changed = await asyncio.to_thread(
                drain,
                self.inputs_dir,
                self.data_dir,
                today=today,
                status=self.status,
                mute=self._mute,
            )
        if "rules" in changed:
            self.reload_rules()
        if self.live is not None and self.live_day != today:
            self.live = None  # a new trading day: the next open page starts the new day's view
        if not watched(self.inputs_dir, now):
            if self.live is not None and now - self.view_at >= IDLE_SEC:
                self.view_at = now  # keep up with the log, so the next page opens at once
                await asyncio.to_thread(self.live.current)
            return
        news = self.sound.changes if self.sound is not None else 0
        # a press shows at once, and a new alert or a cause that is gone is heard at once
        if now - self.view_at < VIEW_SEC and not changed and news == self.sound_seen:
            return
        self.view_at, self.sound_seen = now, news
        if self.live is None:
            from .dashboard import LiveView

            self.live = LiveView(
                self.data_dir, process_mode=lambda: process_mode(self.data_dir), sound=self.sound
            )
            self.live_day = today
        view = await asyncio.to_thread(self.live.current)
        view["written_ms"] = int(now * 1000)
        write_view(self.data_dir, view)

    def _mute(self, cause: str, on: bool) -> None:
        if self.sound is not None:
            self.sound.mute(cause, on)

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

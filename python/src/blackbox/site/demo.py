"""The demo of the website (stage H3 part B, D67): a recorded sandbox day replayed live.

The day is a raw log in the package (`demo/`): a copy of the anonymized test fixture of that day.
It is read once and shared. Each open demo has its own clock and its own folder for the alert
file and the presses, and nothing else:

- the clock starts a minute before the first fill of the day and runs at the real pace; the
  records received before it are given to the rules at once, as `record` replays a day on start;
- every request moves the demo to its time: the records received by then go to the same
  `LiveAlerts` that `record` runs, in steps of `TICK_SEC`, and the timers fire on time;
- the session screen gets the same day view as on the PC, with `demo` added for its banner;
- the presses ("Urge to enter", "I'm back", "End the day") go to the demo's folder and the rules
  see them, as on the PC.

A demo lives while its page asks: one not asked for `LEASE_SEC` is stopped and its folder deleted.
At most `max_demos` run at once, and one address starts at most `STARTS_PER_MINUTE` a minute.
No key, no network: a demo reads the package and writes only below its folder.
"""

from __future__ import annotations

import json
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from ..alerts import parse
from ..alerts.live import TICK_SEC, LiveAlerts, read_alert_file
from ..presses import KINDS, day_close, press_path, read_presses, record_press, start_presses
from ..rebuild import read_log
from ..session import PAUSE_CODES
from ..view import day_view
from .limits import Limited, Limits
from .store import digest

DEMO_DAY = "2026-12-02"
DEMO_LOG = f"demo/scenario_{DEMO_DAY}.jsonl.gz"  # the test fixture of that day
DEMO_MARKETS = "demo/markets_2026-12-11.json"
# the size hint works with a base risk; the other rules are at their defaults
DEMO_RULES = {"rules": {"size_vs_base": {"base_usd": 100}}}
LEAD_MS = 60_000  # the demo starts this long before the first fill
STEP_MS = int(TICK_SEC * 1000)
LEASE_SEC = 90  # a background tab asks about once a minute
MAX_DEMOS = 10
STARTS_PER_MINUTE = 10  # one office may share an address


class DemoError(Exception):
    def __init__(self, message: str, status: int, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class Day:
    """A recorded day, read once: its records and the stretch the demo plays."""

    day: str
    records: list[dict]
    start_ms: int  # PC time (`recv_ms`) the demo begins at
    end_ms: int  # PC time of the recorder's stop after that: the demo ends there


def load_day() -> Day:
    """The packaged day, with the market list of a later recording inserted at its start, as in
    the GitHub Pages demo (the day predates the list; the size hint needs it)."""
    root = resources.files("blackbox")
    with resources.as_file(root.joinpath(DEMO_LOG)) as path:
        records = list(read_log(Path(path)))
    markets = json.loads(root.joinpath(DEMO_MARKETS).read_text("utf-8"))
    markets["recv_ms"] = records[0]["recv_ms"]
    records.insert(1, markets)
    return day_from(DEMO_DAY, records)


def _is_fill(rec: dict) -> bool:
    frame = rec.get("frame")
    return rec.get("src") == "account" and isinstance(frame, dict) and frame.get("type") == "fill"


def _is_stop(rec: dict) -> bool:
    frame = rec.get("frame")
    return rec.get("src") == "meta" and isinstance(frame, dict) and frame.get("type") == "stop"


def day_from(day: str, records: list[dict]) -> Day:
    first_fill = next((r["recv_ms"] for r in records if _is_fill(r)), records[0]["recv_ms"])
    start = max(records[0]["recv_ms"], first_fill - LEAD_MS)
    end = next(
        (r["recv_ms"] for r in records if r["recv_ms"] > start and _is_stop(r)),
        records[-1]["recv_ms"],
    )
    return Day(day, records, start, end)


class Demo:
    """One open demo: its clock, its alert loop and its folder."""

    def __init__(self, day: Day, folder: Path, started: float, signed_in: bool) -> None:
        self.day = day
        self.folder = folder
        self.started = started  # monotonic seconds at the start of the replay
        self.signed_in = signed_in
        self.seen = started  # the last request, monotonic
        self.lock = threading.Lock()
        self._begin(started)

    def _begin(self, started: float) -> None:
        self.started = started
        if self.folder.exists():
            shutil.rmtree(self.folder)
        self.folder.mkdir(parents=True)
        self.vnow = self.day.start_ms  # the demo's PC time
        self.next = 0  # index of the first record not yet received
        self.alerts = LiveAlerts(
            parse(DEMO_RULES, "demo"), self.folder, status=lambda _line: None, clock=self._clock
        )
        self.alerts.catch_up(self.folder / "none.jsonl", self.day.day)  # the alert file, empty
        self._receive(self.day.start_ms)  # what came before the start, at once
        self.alerts.tick()

    def _clock(self) -> int:
        return self.vnow

    def _receive(self, upto: int) -> None:
        records = self.day.records
        while self.next < len(records) and records[self.next]["recv_ms"] <= upto:
            self.alerts.on_record(records[self.next])
            self.next += 1

    def advance(self, mono: float) -> None:
        """Move the demo to its time at monotonic `mono`, step by step as `record` would."""
        target = min(self.day.end_ms, self.day.start_ms + int((mono - self.started) * 1000))
        while self.vnow < target:
            self.vnow = min(target, self.vnow + STEP_MS)
            self._receive(self.vnow)
            self.alerts.tick()

    @property
    def ended(self) -> bool:
        return self.vnow >= self.day.end_ms

    def view(self, mono: float) -> dict[str, Any]:
        with self.lock:
            self.seen = mono
            self.advance(mono)
            return self._view()

    def _view(self) -> dict[str, Any]:
        day = self.day.day
        alerts = read_alert_file(self.folder / f"alerts_{day}.jsonl")
        press_file = press_path(self.folder, day)
        presses = read_presses(press_file)
        if presses is None and any(
            a.get("code") in PAUSE_CODES for a in (alerts or {}).get("feed", [])
        ):
            presses = start_presses(press_file)  # as on the PC: "I'm back" needs the file
        view = day_view(
            self.day.records[: self.next], day, pc_now_ms=self.vnow, alerts=alerts,
            presses=presses,
        )  # fmt: skip
        return {
            **view,
            "can_close": not self.ended,
            "demo": {
                "ended": self.ended,
                "signed_in": self.signed_in,
                "start_ms": self.day.start_ms,
                "end_ms": self.day.end_ms,
            },
        }

    def press(self, kind: str, mono: float) -> None:
        if kind not in KINDS:
            raise DemoError("Unknown press.", 400)
        with self.lock:
            self.seen = mono
            self.advance(mono)
            if self.ended:
                raise DemoError("The recorded day is over: replay it to press again.", 400)
            if kind == "close" and day_close(read_presses(press_path(self.folder, self.day.day))):
                return  # the first close stays, as on the PC
            record_press(self.folder, kind, self.vnow, self._view()["now_ms"])

    def restart(self, mono: float) -> None:
        with self.lock:
            self.seen = mono
            self.alerts.close()
            self._begin(mono)

    def close(self) -> None:
        with self.lock:
            self.alerts.close()
            shutil.rmtree(self.folder, ignore_errors=True)


class Demos:
    """The open demos of the site, by the hash of their cookie token."""

    def __init__(
        self,
        home: Path,
        day: Day | None = None,
        max_demos: int = MAX_DEMOS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.root = home / "demo"
        self._day = day
        self.max_demos = max_demos
        self.clock = clock
        self.limits = Limits(clock)
        self._open: dict[str, Demo] = {}
        self._lock = threading.Lock()
        shutil.rmtree(self.root, ignore_errors=True)  # folders left by a stopped site

    @property
    def day(self) -> Day:
        if self._day is None:
            self._day = load_day()
        return self._day

    def sweep(self) -> None:
        """Stop the demos whose page has not asked for `LEASE_SEC`."""
        now = self.clock()
        with self._lock:
            gone = [key for key, d in self._open.items() if now - d.seen > LEASE_SEC]
            done = [self._open.pop(key) for key in gone]
        for demo in done:
            demo.close()

    def find(self, token: str | None) -> Demo | None:
        self.sweep()
        if not token:
            return None
        with self._lock:
            return self._open.get(digest(token))

    def start(self, ip: str, signed_in: bool) -> tuple[str, Demo]:
        """A new demo and its cookie token; DemoError when the site is full or the address busy."""
        self.sweep()
        day = self.day  # read outside the lock: the first time takes a moment
        try:
            self.limits.hit(f"demo:{ip}", STARTS_PER_MINUTE, 60)
        except Limited as exc:
            raise DemoError("Too many demos started from here. Try again in a minute.", 429,
                            exc.retry_after) from None  # fmt: skip
        token = secrets.token_urlsafe(24)
        key = digest(token)
        with self._lock:
            if len(self._open) >= self.max_demos:
                raise DemoError("The demo is full right now. Try again in a minute.", 503, 60)
            demo = Demo(day, self.root / key[:32], self.clock(), signed_in)
            self._open[key] = demo
        return token, demo

    def count(self) -> int:
        with self._lock:
            return len(self._open)

    def close(self) -> None:
        with self._lock:
            done = list(self._open.values())
            self._open.clear()
        for demo in done:
            demo.close()

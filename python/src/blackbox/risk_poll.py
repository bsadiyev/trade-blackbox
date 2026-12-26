"""Account risk snapshots: `GET /accounts/{id}` at chosen moments, written to the raw log (D25).

The account stream carries no equity or rule room (api-notes); the REST account read does.
Responses go to the raw log like every REST call; nothing here parses them.

When a snapshot is requested for an account:
- once after each `snapshot_end` (start-up and every new stream);
- about 1 s after a `position` event (entry, add, partial or full exit), one read per burst;
- half a minute after New York midnight for an account that holds a position (D168): it says from
  which equity the firm counts the new day's loss. `record --unattended` makes only this one.
There is no periodic read while a position is open (D60): the firm allows 60 GET requests per
rolling hour on the sandbox and 120 live, for all keys of the user together.

Limits (api-notes, request budgets): at least 6 s between reads of one account, at most 20 reads
per rolling minute, no reads during the pause after an HTTP 429, and none once the run has sent
two thirds of the hourly limit (`HOURLY_CAP`, all GET requests counted). The rest is left for the
fills pages that repair an outage.

Fields read from account frames (confirmed in the 2026-12-02 scenario fixture):
`type`, `event`, `account_id`.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from .midnight import META as MIDNIGHT
from .rest import RestReader, account_path

AFTER_EVENT_S = 1.0
AFTER_MIDNIGHT_S = 30.0
MIN_GAP_S = 6.0
MAX_PER_WINDOW = 20
WINDOW_S = 60.0
HOURLY_CAP = {"sandbox": 40, "live": 80}


@dataclass
class _Account:
    due: float | None = None
    last_read: float | None = None


class RiskPoller:
    def __init__(
        self,
        rest: RestReader,
        *,
        after_event: float = AFTER_EVENT_S,
        min_gap: float = MIN_GAP_S,
        max_per_window: int = MAX_PER_WINDOW,
        window: float = WINDOW_S,
        hourly_cap: int = HOURLY_CAP["sandbox"],
        clock: Callable[[], float] = time.monotonic,
        status: Callable[[str], None] | None = None,
    ) -> None:
        self.rest = rest
        self.after_event = after_event
        self.min_gap = min_gap
        self.max_per_window = max_per_window
        self.window = window
        self.hourly_cap = hourly_cap
        self.clock = clock
        self.status = status or (lambda _msg: None)
        self.accounts: dict[str, _Account] = {}
        self._recent: deque[float] = deque()
        self._held = False  # the hourly cap was reported and still holds
        self._wake = asyncio.Event()

    # --- input from the account stream (must never raise into it) ---

    def handle_frame(self, frame: dict) -> None:
        with contextlib.suppress(Exception):
            self._handle(frame)

    def on_record(self, rec: dict) -> None:
        """A line of the raw log: the one of midnight names the accounts with a position."""
        frame = rec.get("frame")
        if rec.get("src") != "meta" or not isinstance(frame, dict) or frame.get("type") != MIDNIGHT:
            return
        with contextlib.suppress(Exception):
            due = self.clock() + AFTER_MIDNIGHT_S
            for account_id in dict.fromkeys(account for account, _ in frame["open"]):
                acc = self._account(account_id)
                acc.due = due if acc.due is None else min(acc.due, due)
            self._wake.set()

    def _handle(self, frame: dict) -> None:
        kind = frame.get("type")
        account_id = frame.get("account_id")
        if kind == "snapshot" and isinstance(account_id, str):
            self._account(account_id)
        elif kind == "snapshot_end":
            now = self.clock()
            for acc in self.accounts.values():
                acc.due = now
            self._wake.set()
        elif kind == "position" and isinstance(account_id, str):
            acc = self._account(account_id)
            target = self.clock() + self.after_event
            if acc.due is None or acc.due > target:
                acc.due = target
            self._wake.set()
        elif kind == "account" and frame.get("event") == "removed" and isinstance(account_id, str):
            self.accounts.pop(account_id, None)

    def _account(self, account_id: str) -> _Account:
        return self.accounts.setdefault(account_id, _Account())

    # --- scheduling ---

    def _ready_at(self, acc: _Account, now: float) -> float | None:
        if acc.due is None:
            return None
        budget = self.rest.budget
        at = max(acc.due, budget.blocked_until, budget.ready_at(self.hourly_cap))
        if acc.last_read is not None:
            at = max(at, acc.last_read + self.min_gap)
        while self._recent and self._recent[0] <= now - self.window:
            self._recent.popleft()
        if len(self._recent) >= self.max_per_window:
            at = max(at, self._recent[0] + self.window)
        return at

    def next_read(self) -> tuple[str | None, float | None]:
        """The account to read next and the clock time it may be read, or ``(None, None)``."""
        now = self.clock()
        best: tuple[str | None, float | None] = (None, None)
        for account_id, acc in self.accounts.items():
            at = self._ready_at(acc, now)
            if at is not None and (best[1] is None or at < best[1]):
                best = (account_id, at)
        return best

    async def run(self) -> None:
        """Run until cancelled."""
        while True:
            account_id, at = self.next_read()
            now = self.clock()
            if account_id is not None and at is not None and at <= now:
                await self._read(account_id)
                continue
            self._report_hold(now)
            self._wake.clear()
            timeout = None if at is None else max(at - now, 0.0)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout)

    def _report_hold(self, now: float) -> None:
        """One console line when the hourly cap starts to hold a snapshot back."""
        until = self.rest.budget.ready_at(self.hourly_cap)
        wait = until - now
        if wait <= 0:
            self._held = False
        elif not self._held and any(
            acc.due is not None and acc.due < until for acc in self.accounts.values()
        ):
            self._held = True
            self.status(f"risk snapshots: hourly request limit, next in {wait / 60:.0f} min")

    async def _read(self, account_id: str) -> None:
        acc = self.accounts[account_id]
        try:
            path = account_path(account_id)
        except ValueError:
            acc.due = None
            self.status("risk snapshot: account id is not a plain path segment, skipped")
            return
        now = self.clock()
        acc.last_read = now
        acc.due = None
        self._recent.append(now)
        status, _ = await self.rest.get(path, quiet=True)
        if status == 429:
            acc.due = self.rest.budget.blocked_until

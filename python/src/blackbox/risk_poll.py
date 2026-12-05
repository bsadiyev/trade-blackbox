"""Account risk snapshots: `GET /accounts/{id}` at chosen moments, written to the raw log (D25).

The account stream carries no equity or rule room (api-notes); the REST account read does.
Responses go to the raw log like every REST call; nothing here parses them.

When a snapshot is requested for an account:
- once after each `snapshot_end` (start-up and every new stream);
- about 1 s after a `position` event (entry, add, partial or full exit), one read per burst;
- every 15 s while the account has an open position.

Limits, below the sandbox per-key budget of 30 GET/min (api-notes, request budgets):
at least 6 s between reads of one account, at most 20 reads per rolling minute in all,
and after HTTP 429 no reads until `Retry-After` (60 s when absent) has passed.

Fields read from account frames (confirmed in the 2026-12-02 scenario fixture):
`type`, `event`, `account_id`, `position.id`. Snapshot `positions` were always empty in recorded
frames, so their items are only counted; an item `id` is used if present, otherwise a placeholder.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .rest import RestReader, account_path

OPEN_INTERVAL_S = 15.0
AFTER_EVENT_S = 1.0
MIN_GAP_S = 6.0
MAX_PER_WINDOW = 20
WINDOW_S = 60.0
DEFAULT_RETRY_AFTER_S = 60.0

_PLACEHOLDER = "snapshot#"


@dataclass
class _Account:
    open_ids: set[str] = field(default_factory=set)
    due: float | None = None
    last_read: float | None = None


class RiskPoller:
    def __init__(
        self,
        rest: RestReader,
        *,
        open_interval: float = OPEN_INTERVAL_S,
        after_event: float = AFTER_EVENT_S,
        min_gap: float = MIN_GAP_S,
        max_per_window: int = MAX_PER_WINDOW,
        window: float = WINDOW_S,
        default_retry_after: float = DEFAULT_RETRY_AFTER_S,
        clock: Callable[[], float] = time.monotonic,
        status: Callable[[str], None] | None = None,
    ) -> None:
        self.rest = rest
        self.open_interval = open_interval
        self.after_event = after_event
        self.min_gap = min_gap
        self.max_per_window = max_per_window
        self.window = window
        self.default_retry_after = default_retry_after
        self.clock = clock
        self.status = status or (lambda _msg: None)
        self.accounts: dict[str, _Account] = {}
        self._recent: deque[float] = deque()
        self._paused_until = 0.0
        self._wake = asyncio.Event()

    # --- input from the account stream (must never raise into it) ---

    def handle_frame(self, frame: dict) -> None:
        with contextlib.suppress(Exception):
            self._handle(frame)

    def _handle(self, frame: dict) -> None:
        kind = frame.get("type")
        account_id = frame.get("account_id")
        if kind == "snapshot" and isinstance(account_id, str):
            positions = frame.get("positions")
            ids: set[str] = set()
            if isinstance(positions, list):
                for i, item in enumerate(positions):
                    pid = item.get("id") if isinstance(item, dict) else None
                    ids.add(pid if isinstance(pid, str) else f"{_PLACEHOLDER}{i}")
            self._account(account_id).open_ids = ids
        elif kind == "snapshot_end":
            now = self.clock()
            for acc in self.accounts.values():
                acc.due = now
            self._wake.set()
        elif kind == "position" and isinstance(account_id, str):
            acc = self._account(account_id)
            pos = frame.get("position")
            pid = pos.get("id") if isinstance(pos, dict) else None
            event = frame.get("event")
            if isinstance(pid, str):
                if event == "closed":
                    acc.open_ids.discard(pid)
                    if all(i.startswith(_PLACEHOLDER) for i in acc.open_ids):
                        # Positions known only from a snapshot cannot be matched to this close.
                        acc.open_ids.clear()
                elif event in ("opened", "changed"):
                    acc.open_ids.add(pid)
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
        at = max(acc.due, self._paused_until)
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
            self._wake.clear()
            timeout = None if at is None else max(at - now, 0.0)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout)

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
            wait = self.rest.last_retry_after
            if wait is None:
                wait = self.default_retry_after
            self._paused_until = self.clock() + wait
            acc.due = self._paused_until
            self.status(f"risk snapshot: rate limited, pause {wait:g} s")
            return
        if acc.open_ids and account_id in self.accounts:
            acc.due = now + self.open_interval

    def summary(self) -> dict[str, Any]:
        """For tests and debugging: open position count and due flag per account."""
        return {k: (len(v.open_ids), v.due is not None) for k, v in self.accounts.items()}
